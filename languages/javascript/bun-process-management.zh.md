# 用 Bun 做进程编排：Bun.spawn、spawnSync 与子进程管理

> 写过 Node.js 构建脚本的人大概都踩过这几个坑：`child_process.spawn` 的 stdout 是一串被任意切开的 `Buffer` 分块，一行日志可能被劈成两半；`exit` 事件先于 `close` 触发，读到一半的输出就这么丢了；想等三个子进程都结束，得自己把回调包成 Promise。
>
> Bun 把这件事重新设计了一遍：子进程就是一个对象，标准流就是 Web 标准的 `ReadableStream`，退出就是一个可以 `await` 的 Promise。这篇从第一性原理讲清楚 Bun 的进程编排模型，用一个并发 HTTP 探测器把所有要点串起来，最后划清它与 pm2 / systemd / launchd 这类**守护进程管理器**的边界。
>
> 姊妹篇（Bun 总览）：[bun-runtime-and-toolkit.zh.md](./bun-runtime-and-toolkit.zh.md)

参考版本：**Bun v1.x**（文中 API 自 1.1 起稳定，v1.4 仍适用）。官方文档：<https://bun.sh/docs/api/spawn>

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|------|----------|------|
| API | Application Programming Interface | 应用程序编程接口 |
| I/O | Input / Output | 输入 / 输出 |
| stdio | Standard Input / Output（stdin、stdout、stderr） | 标准输入输出 |
| PID | Process Identifier | 进程号 |
| IPC | Inter-Process Communication | 进程间通信 |
| CLI | Command-Line Interface | 命令行界面 |
| OS | Operating System | 操作系统 |
| CPU | Central Processing Unit | 中央处理器 |
| HTTP | HyperText Transfer Protocol | 超文本传输协议 |
| JSON | JavaScript Object Notation | JavaScript 对象表示法 |
| TS | TypeScript | 带类型的 JavaScript 超集 |
| SIGINT / SIGTERM / SIGKILL | Signal Interrupt / Terminate / Kill | 中断 / 终止 / 强制杀死信号 |
| UTF-8 | Unicode Transformation Format, 8-bit | 8 位 Unicode 编码 |

---

## 一、Why：Node 里起子进程为什么这么累

### 1.1 一个子进程，其实是四个异步事件源

从操作系统的角度看，起一个子进程（`fork` + `exec`，或 `posix_spawn`）之后，父进程手里有**三根管道**（stdin、stdout、stderr）和**一个 PID**。父进程要关心的事情于是有四件：

1. 往 stdin 写数据，并在写完后关闭它（否则像 `gzip`、`sort` 这类程序会一直等输入）；
2. 从 stdout 读数据，直到 EOF；
3. 从 stderr 读数据，直到 EOF——**必须读**，不读的话管道缓冲区（Linux 上默认 64 KiB）写满，子进程会阻塞在 `write()` 上，表现为"卡死"；
4. 等子进程退出，拿到退出码或终止信号。

这四件事彼此独立、完成顺序不确定。Node 的 `child_process` 把它们原样暴露为**四组事件**：

```js
// Node.js：收集一个命令的完整输出
const { spawn } = require("node:child_process");

function run(cmd, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args);
    const out = [];
    const err = [];
    child.stdout.on("data", (chunk) => out.push(chunk)); // chunk 边界任意
    child.stderr.on("data", (chunk) => err.push(chunk));
    child.on("error", reject);                           // 程序不存在等
    child.on("close", (code, signal) => {                // 注意：不是 "exit"
      resolve({
        code,
        signal,
        stdout: Buffer.concat(out).toString("utf8"),
        stderr: Buffer.concat(err).toString("utf8"),
      });
    });
  });
}
```

### 1.2 三个经典痛点

| 痛点 | 表现 | 根因 |
|---|---|---|
| **分块任意切割** | `data` 事件给的 chunk 可能停在一行中间，甚至停在一个多字节 UTF-8 字符中间，直接 `toString()` 会出乱码 | 管道是字节流，没有"行"或"消息"的概念；chunk 大小取决于内核调度 |
| **`exit` 与 `close` 的时序** | 在 `exit` 里读结果，偶尔少最后几行 | `exit` 表示进程结束，`close` 表示 stdio 全部关闭；两者之间可能还有数据在路上 |
| **回调嵌套 / 手工 Promise 化** | 每个项目都有一份自己的 `run()` 封装，并发、超时、取消各写各的 | `child_process` 诞生于 Promise 进入语言之前，基础形态是 EventEmitter |

`execFile` / `exec` 帮你把输出攒成字符串，但带来新的坑：默认 `maxBuffer` 只有 1 MiB，超过就杀子进程报错；`exec` 走 shell，参数拼接就有注入风险。社区为此有了 `execa`、`zx` 这类库——说明**原生 API 的抽象层级不够**。

### 1.3 Bun 的回答

Bun 的判断是：既然运行时已经有了 Promise、`ReadableStream`、`Response`、`AbortSignal` 这些 Web 标准原语，子进程就应该**直接用它们来表达**：

| 进程的事实 | Node `child_process` | Bun |
|---|---|---|
| 进程本身 | `ChildProcess`（EventEmitter） | `Subprocess` 对象 |
| stdout / stderr | Node `Readable` + `data` 事件 | Web `ReadableStream<Uint8Array>` |
| stdin | Node `Writable` | `FileSink`（`write` / `flush` / `end`），或直接传数据源 |
| 退出 | `exit` / `close` 事件 | `proc.exited`：`Promise<number>` |
| 同步执行 | `spawnSync` / `execFileSync` | `Bun.spawnSync`，stdout 为 `Buffer` |
| 取消 | `child.kill()` + 自己管定时器 | `kill()`、`signal: AbortSignal`、`timeout` 选项 |

于是 1.1 节那二十行变成：

```ts
const proc = Bun.spawn(["git", "rev-parse", "HEAD"]);
const sha = await new Response(proc.stdout).text();
const code = await proc.exited;
```

---

## 二、What：Bun 进程编排的全景

```mermaid
flowchart LR
    subgraph parent["父进程（bun）"]
        direction TB
        S["Bun.spawn(argv, opts)"] --> P["Subprocess"]
        P --> IN["stdin：FileSink<br/>或数据源"]
        P --> OUT["stdout：<br/>ReadableStream"]
        P --> ERR["stderr：<br/>ReadableStream"]
        P --> EX["exited：<br/>Promise&lt;number&gt;"]
        P --> K["kill(signal)<br/>pid / ref / unref"]
    end

    subgraph child["子进程"]
        C["任意可执行文件<br/>curl / ffmpeg / bun"]
    end

    IN -- "管道" --> C
    C -- "管道" --> OUT
    C -- "管道" --> ERR
    C -. "退出码 / 信号" .-> EX
    K -. "OS 信号" .-> C
```

四个核心概念：

1. **`Bun.spawn`**：异步启动子进程，立即返回 `Subprocess`，不阻塞事件循环。
2. **`Subprocess`**：子进程在父进程里的"句柄"，集合了三根流、一个退出 Promise 和控制方法。
3. **`Bun.spawnSync`**：同步版，阻塞到子进程结束，一次性返回全部输出——适合脚本和 CLI 工具。
4. **编排**：子进程既然是 Promise，并发就是 `Promise.all`，限流就是一个简单的工作池，超时和取消用 `AbortSignal`。

此外还有两个相关的工具，第六节单独讲：**Bun Shell（`$` 模板字符串）** 和 **IPC / Worker**。

---

## 三、Concepts：逐个组件拆开

### 3.1 `Bun.spawn` 的参数：argv 数组包含程序本身

这是从 Node 迁移过来时**最容易写错**的地方：

```ts
// Node：程序名和参数分开
spawn("ffmpeg", ["-i", "in.mov", "out.mp4"]);

// Bun：一个数组，第 0 项就是程序
Bun.spawn(["ffmpeg", "-i", "in.mov", "out.mp4"]);

// 也可以用对象形式，数组放在 cmd 里
Bun.spawn({ cmd: ["ffmpeg", "-i", "in.mov", "out.mp4"], cwd: "/tmp" });
```

这其实就是 POSIX `execve(path, argv, envp)` 的原生形态——`argv[0]` 本来就是程序名。几个要点：

- **不经过 shell**。`argv` 里的每一项原样交给子进程，`"$HOME"`、`*.mp4`、`; rm -rf /` 都只是普通字符串，**天然免疫 shell 注入**。需要通配、管道、重定向时用 Bun Shell（6.1 节），而不是 `["sh", "-c", 拼接字符串]`。
- **`argv[0]` 通过 `PATH` 解析**。写 `"curl"` 即可；想预先检查程序是否存在，用 `Bun.which("curl")`，返回绝对路径或 `null`。
- 程序找不到时，`Bun.spawn` **同步抛异常**（而不是像 Node 那样异步发 `error` 事件），可以直接 `try/catch`。

常用选项：

| 选项 | 含义 | 默认值 |
|---|---|---|
| `cwd` | 子进程工作目录 | 父进程当前目录 |
| `env` | 环境变量（**整体替换**，要继承请 `{ ...process.env, FOO: "1" }`） | 继承 `process.env` |
| `stdin` | `"pipe"` / `"inherit"` / `"ignore"` / 数据源（见 3.3） | `"ignore"` |
| `stdout` | `"pipe"` / `"inherit"` / `"ignore"` / `Bun.file(...)` | `"pipe"` |
| `stderr` | 同上 | `"inherit"` |
| `onExit` | 退出回调 `(proc, exitCode, signalCode, error) => void` | — |
| `signal` | `AbortSignal`，中止时杀子进程 | — |
| `timeout` | 毫秒，超时后发送 `killSignal` | — |
| `killSignal` | 超时 / 中止时用的信号 | `"SIGTERM"` |
| `ipc` | 父子 IPC 消息回调（见 6.2） | — |

注意 **stderr 默认 `"inherit"`**：子进程的错误输出直接打到你的终端，而不是被吞掉。这个默认值很务实——它避免了 1.1 节说的"stderr 没人读导致管道写满卡死"；需要捕获时再显式写 `stderr: "pipe"`。

### 3.2 stdout / stderr：`ReadableStream` 带来的三种读法

`stdout: "pipe"` 时，`proc.stdout` 是 `ReadableStream<Uint8Array>`。因为它是 Web 标准流，所有接受流的 API 都能直接吃：

```ts
const proc = Bun.spawn(["ls", "-la"]);

// 读法 1：一次读完（最常用）
const text  = await new Response(proc.stdout).text();
// 或：await new Response(proc.stdout).json() / .arrayBuffer() / .bytes()
// 或：await Bun.readableStreamToText(proc.stdout)

// 读法 2：逐块读（chunk 边界依然任意）
for await (const chunk of proc.stdout) { /* chunk: Uint8Array */ }

// 读法 3：管道给别人——比如作为 HTTP 响应体流式返回
return new Response(proc.stdout, { headers: { "content-type": "text/plain" } });
```

`new Response(stream).text()` 这个写法看起来绕，原理却很直接：`Response` 是"一个字节流 + 一组读取方法"的标准封装，`.text()` 读到 EOF 后用 UTF-8 解码——**多字节字符被 chunk 劈开的问题在解码器内部处理掉了**。

**按行读**仍然要自己切，但用流组合很干净：

```ts
async function* lines(stream: ReadableStream<Uint8Array>) {
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      yield buf.slice(0, i);
      buf = buf.slice(i + 1);
    }
  }
  if (buf) yield buf; // 最后一行可能没有换行符
}

const tail = Bun.spawn(["tail", "-f", "/var/log/system.log"]);
for await (const line of lines(tail.stdout)) {
  if (line.includes("ERROR")) console.log("⚠", line);
}
```

`TextDecoderStream` 负责字节→字符（解决跨 chunk 的 UTF-8），`lines()` 负责字符→行（解决跨 chunk 的换行）。两层问题分开解决，各自都很简单。

### 3.3 stdin：要么一次性给数据，要么拿一个 FileSink 慢慢写

stdin 有两种使用方式。**数据已知时**，直接把数据源传给 `stdin`，Bun 负责写完并关闭：

```ts
// 字符串要先编码；Blob、BunFile、Response、ReadableStream、TypedArray 都可以
const proc = Bun.spawn(["gzip", "-c"], {
  stdin: Bun.file("access.log"),          // 文件直接作为输入
  stdout: Bun.file("access.log.gz"),      // 输出直接写文件，不经过 JS
});
await proc.exited;
```

这里有个容易忽略的性能点：`stdin: Bun.file(...)` + `stdout: Bun.file(...)` 时，数据**不穿过 JavaScript 堆**，Bun 在原生层直接连接文件描述符。

**数据边算边产生时**，用 `stdin: "pipe"`，得到一个 `FileSink`：

```ts
const sort = Bun.spawn(["sort", "-n"], { stdin: "pipe" });
for (const n of [42, 7, 19]) sort.stdin.write(`${n}\n`);
sort.stdin.flush();  // 把缓冲推给内核
sort.stdin.end();    // 关闭 stdin —— sort 读到 EOF 才会开始输出
console.log(await new Response(sort.stdout).text()); // 7 19 42
```

**忘记 `end()` 是最常见的"子进程挂住"原因**：像 `sort`、`gzip`、`wc` 这类读完全部输入才输出的程序，会一直等 EOF。

### 3.4 `.exited`、`exitCode`、`signalCode`：退出的三种表达

```ts
const proc = Bun.spawn(["sleep", "10"]);
proc.kill("SIGTERM");

const code = await proc.exited; // Promise<number>，进程结束后 resolve
proc.exitCode;    // 正常退出时的码；被信号杀死时为 null
proc.signalCode;  // 被信号终止时为 "SIGTERM" 等；正常退出时为 null
proc.killed;      // 是否已通过 kill() 发过信号
```

POSIX 规定一个进程**要么正常退出带退出码，要么被信号终止**，二者互斥。Bun 用 `exitCode` / `signalCode` 分别表达。`await proc.exited` 总会给出一个数字，被信号杀死时它也非零，只关心"成功与否"的代码判断 `=== 0` 就够了；但**要区分"正常失败"和"被杀"，请看 `signalCode`**，不要依赖 `exited` 在信号场景下的具体数值。

两个时序保证值得记住：

- **`.exited` 不负责等你读完 stdout**。正确的顺序是**先（或同时）读流，再 await exited**；先 await exited 再读，若输出超过管道缓冲区，子进程会阻塞在写管道上永远不退出——死锁。
- 稳妥写法是让两者并行：

```ts
const [stdout, stderr, code] = await Promise.all([
  new Response(proc.stdout).text(),
  new Response(proc.stderr).text(),
  proc.exited,
]);
```

非零退出码**不会自动抛异常**——这是 `Bun.spawn` 和 Bun Shell 的一个重要区别（后者默认抛）。检查退出码是调用方的责任。

### 3.5 `.kill()`、`.pid`、`ref` / `unref`

```ts
const server = Bun.spawn(["python3", "-m", "http.server", "8000"]);
console.log("child pid:", server.pid);

server.kill();           // 默认 SIGTERM，礼貌地请它退出
server.kill("SIGKILL");  // 或 server.kill(9)，强制杀死，不可捕获
server.unref();          // 父进程不再因为这个子进程而保持存活
```

- `kill()` 只是**发信号**，不等待退出；要确认已退出，仍然 `await proc.exited`。
- **SIGTERM 先于 SIGKILL**：给子进程一个收尾（刷缓冲、删临时文件）的机会，超时再升级。
- `unref()`：默认情况下，只要还有子进程在跑，Bun 父进程就不会退出。`unref()` 之后父进程的事件循环不再等它——适合"启动一个后台辅助进程，脚本自己先结束"。但这并不会让子进程脱离父进程的会话，终端关闭时它仍可能收到 SIGHUP；**真正的"后台常驻"是守护进程管理器的工作**（第七节）。

### 3.6 `Bun.spawnSync`：同步版本

```ts
const r = Bun.spawnSync(["git", "status", "--porcelain"]);
r.success;   // boolean，exitCode === 0
r.exitCode;  // number | null
r.stdout;    // Buffer（Uint8Array 子类），不是流
r.stderr;    // Buffer
r.stdout.toString(); // 转字符串

if (!r.success) {
  console.error(r.stderr.toString());
  process.exit(r.exitCode ?? 1);
}
```

和 `Bun.spawn` 相比：

| | `Bun.spawn` | `Bun.spawnSync` |
|---|---|---|
| 返回 | `Subprocess`（立即） | 结果对象（子进程结束后） |
| stdout / stderr | `ReadableStream` | `Buffer` |
| 事件循环 | 不阻塞 | **阻塞**整个线程 |
| 适用 | 服务端、并发、长时间运行、流式处理 | 构建脚本、CLI、一次性的短命令 |

为什么同步 API 在脚本里反而更好？因为脚本本来就是顺序逻辑："先 `git status`，干净了再 `bun build`，成功了再 `rsync`"。用异步写只是把顺序逻辑翻译成 `await` 链；同步版直接就是这个顺序，代码最短、出错时栈也最清楚。**规则很简单：只要你的进程同时还要服务别的事情（HTTP 请求、其他子进程），就别用 `spawnSync`。**

---

## 四、Running Example：并发 HTTP 探测器

需求：给一批 URL 做可用性探测，**最多同时跑 4 个**，每个最多 5 秒，收集状态码和耗时，按退出码区分"连不上 / 超时 / DNS 失败"，任一失败则脚本非零退出，按 Ctrl+C 时干净地杀掉所有在跑的子进程。

为了演示进程编排，探测本身交给 `curl`（实际中直接用 `fetch` 也可以——但把 `curl` 换成 `ffmpeg`、`convert`、`pg_dump`，就是批量转码、批量处理图片、批量备份，编排代码一行不用改）。

```ts
// probe.ts —— 运行：bun probe.ts
const URLS = [
  "https://bun.sh",
  "https://example.com",
  "https://httpbin.org/delay/10",          // 会超时
  "https://no-such-host.invalid",          // DNS 失败
  "https://github.com",
];
const CONCURRENCY = 4;
const TIMEOUT_MS = 5_000;

// curl 的退出码 → 人话
const CURL_ERRORS: Record<number, string> = {
  6: "DNS 解析失败",
  7: "无法连接",
  28: "超时",
  35: "TLS 握手失败",
};

type Result = { url: string; ok: boolean; detail: string; ms: number };

// 所有在跑的子进程，Ctrl+C 时统一清理
const running = new Set<Bun.Subprocess>();

async function probe(url: string): Promise<Result> {
  const started = performance.now();
  const proc = Bun.spawn(
    [
      "curl", "-sS", "-o", "/dev/null",
      "-w", "%{http_code}",
      "--max-time", String(TIMEOUT_MS / 1000),
      url,
    ],
    { stdout: "pipe", stderr: "pipe" },
  );
  running.add(proc);

  try {
    // 流和退出码并行等待，避免管道写满导致的死锁
    const [out, err, code] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    const ms = Math.round(performance.now() - started);

    if (proc.signalCode) {
      return { url, ok: false, detail: `被信号终止：${proc.signalCode}`, ms };
    }
    if (code !== 0) {
      const why = CURL_ERRORS[code] ?? `curl 退出码 ${code}：${err.trim()}`;
      return { url, ok: false, detail: why, ms };
    }
    const status = Number(out.trim());
    return { url, ok: status >= 200 && status < 400, detail: `HTTP ${status}`, ms };
  } finally {
    running.delete(proc);
  }
}

// 限流并发池：N 个 worker 从同一个队列里取任务
async function pool<T, R>(items: T[], n: number, fn: (x: T) => Promise<R>) {
  const results: R[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const i = next++;           // 单线程事件循环，这里不存在竞态
      results[i] = await fn(items[i]);
    }
  };
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, worker));
  return results;
}

// Ctrl+C / SIGTERM：把信号转发给所有子进程，再退出
for (const sig of ["SIGINT", "SIGTERM"] as const) {
  process.on(sig, async () => {
    console.error(`\n收到 ${sig}，终止 ${running.size} 个子进程…`);
    for (const p of running) p.kill("SIGTERM");
    await Promise.all([...running].map((p) => p.exited));
    process.exit(130);
  });
}

if (!Bun.which("curl")) {
  console.error("需要 curl");
  process.exit(2);
}

const results = await pool(URLS, CONCURRENCY, probe);
for (const r of results) {
  console.log(`${r.ok ? "✅" : "❌"} ${String(r.ms).padStart(5)} ms  ${r.detail.padEnd(16)} ${r.url}`);
}
process.exit(results.every((r) => r.ok) ? 0 : 1);
```

典型输出（耗时随网络变化）：

```text
✅   312 ms  HTTP 200         https://bun.sh
✅   245 ms  HTTP 200         https://example.com
❌  5004 ms  超时             https://httpbin.org/delay/10
❌    18 ms  DNS 解析失败     https://no-such-host.invalid
✅   401 ms  HTTP 200         https://github.com
```

### 4.1 执行时序

```mermaid
sequenceDiagram
    participant M as 主流程
    participant P as pool（4 个 worker）
    participant C as curl 子进程
    participant OS as 操作系统

    M->>P: pool(URLS, 4, probe)
    loop 每个 worker 循环取任务
        P->>C: Bun.spawn(argv)
        P->>P: running.add(proc)
        par 并行等待
            C-->>P: stdout 读到 EOF
        and
            C-->>P: stderr 读到 EOF
        and
            C-->>P: exited 返回退出码
        end
        P->>P: 按退出码归类<br/>running.delete
    end
    P-->>M: results[]（保持输入顺序）
    Note over M,OS: 若中途收到 SIGINT
    OS->>M: SIGINT
    M->>C: kill(SIGTERM)<br/>逐个转发
    C-->>M: exited
    M->>OS: process.exit(130)
```

### 4.2 逐段走读

1. **`argv` 数组**：URL 作为独立参数传入，即使它包含 `&`、`;` 也不会被 shell 解释。
2. **`-w "%{http_code}"`**：让 curl 把状态码写到 stdout，`-o /dev/null` 丢弃响应体——stdout 里**只有**我们要的数据，解析就是 `Number(out.trim())`。这是"子进程协议设计"的一个小原则：让 stdout 只承载机器可读的结果，诊断信息走 stderr。
3. **`Promise.all([stdout, stderr, exited])`**：3.4 节的防死锁写法。
4. **两层错误**：`code !== 0` 表示**进程层面**失败（curl 没完成请求），`status >= 400` 表示**应用层面**失败（请求完成了但服务端报错）。混为一谈是批处理脚本里很常见的 bug。
5. **`pool()`**：`Promise.all(items.map(fn))` 会一次性起全部子进程——100 个 URL 就是 100 个 curl，转码场景下就是 100 个 ffmpeg 抢 CPU。worker 池把并发上限固定为 N。因为 JavaScript 是单线程事件循环，`next++` 不需要锁。
6. **`running` 集合 + 信号转发**：父进程收到 Ctrl+C 时，终端其实会把 SIGINT 发给**整个前台进程组**，子进程多半也会收到；但父进程被 `kill <pid>` 单独发 SIGTERM 时，子进程收不到任何通知，会变成孤儿继续跑。显式转发 + 等待 `exited`，才是确定性的清理。
7. **退出码约定**：全部成功 0、有失败 1、缺依赖 2、被中断 130（128 + SIGINT 的 2）——让这个脚本自己也能被别的编排器（CI、Makefile、另一个 `Bun.spawn`）正确判断。

---

## 五、深入：并发、超时与取消

### 5.1 三种并发形态

| 形态 | 写法 | 何时用 |
|---|---|---|
| 全并发 | `await Promise.all(items.map(run))` | 任务少（个位数）且轻量 |
| 限流并发 | 第四节的 `pool()` | 任务多，或每个任务吃 CPU / 带宽 |
| 失败即停 | `Promise.all` + 一个共享 `AbortController`，任一失败就 `abort()` | 构建流水线：一步失败，后面没意义 |
| 全部跑完再汇总 | `Promise.allSettled` | 探测、批量校验：想要完整报告 |

CPU 密集任务（转码、压缩）的并发上限一般取 CPU 核数：`navigator.hardwareConcurrency`。

### 5.2 超时：`timeout` 选项与 `AbortSignal`

```ts
// 写法 1：spawn 自带的 timeout，超时发 killSignal
const p1 = Bun.spawn(["ffmpeg", "-i", "big.mov", "out.mp4"], {
  timeout: 60_000,
  killSignal: "SIGKILL",
});

// 写法 2：AbortSignal，可以和其他异步操作共享同一个取消源
const ac = new AbortController();
const p2 = Bun.spawn(["pg_dump", "mydb"], { signal: ac.signal, stdout: Bun.file("db.sql") });
setTimeout(() => ac.abort(), 30_000);

// AbortSignal.timeout 一行版本
Bun.spawn(["make"], { signal: AbortSignal.timeout(120_000) });
```

`AbortSignal` 的价值在于**组合**：一个 HTTP 请求处理函数里，客户端断开（`request.signal`）时，把它派生出来的子进程一并取消，不需要任何额外的簿记。

### 5.3 SIGTERM → SIGKILL 的优雅升级

```ts
async function stop(proc: Bun.Subprocess, graceMs = 5_000) {
  proc.kill("SIGTERM");
  const exited = await Promise.race([
    proc.exited.then(() => true),
    Bun.sleep(graceMs).then(() => false),
  ]);
  if (!exited) proc.kill("SIGKILL");
  return proc.exited;
}
```

这是 Docker（`docker stop` 默认 10 秒宽限期）、Kubernetes（`terminationGracePeriodSeconds` 默认 30 秒）、systemd（`TimeoutStopSec`）共同采用的模式——在你自己的编排代码里也应该这样做。

### 5.4 孙进程的问题

`proc.kill()` 只把信号发给**子进程本身**。如果子进程是 `sh -c "a | b"` 或者某个会再 fork 的程序，孙进程不会收到信号。Bun 没有内建的"杀整棵进程树"API；常见做法是：

- 尽量**不经 shell 间接启动**，直接 spawn 目标程序（argv 数组的风格本来就鼓励这样做）；
- 用 Bun Shell 表达管道（它自己管理管道两端的进程）；
- 必须管理整棵树时，交给容器或 systemd 的 cgroup——这正是下一节要讲的边界。

---

## 六、相关工具：Bun Shell 与 IPC / Worker

### 6.1 Bun Shell：需要 shell 语义时用它

```ts
import { $ } from "bun";

const branch = (await $`git branch --show-current`.text()).trim();
await $`ls *.log | wc -l`;                          // 通配和管道，跨平台
const file = "my file; rm -rf ~";                   // 插值会被自动转义
await $`cat ${file}`.nothrow();                     // 当作一个参数，不会被执行
const { exitCode } = await $`grep foo bar.txt`.nothrow().quiet();
```

| | `Bun.spawn` | Bun Shell `$` |
|---|---|---|
| 抽象层级 | 一个进程 | 一条 shell 命令（可含管道、重定向、通配） |
| 非零退出 | 不抛异常，自己查 | **默认抛 `ShellError`**，`.nothrow()` 关闭 |
| 插值 | 不适用（argv 本身就安全） | 自动转义，防注入 |
| 流式控制 | 完全可控（三根流、FileSink） | 以结果为主（`.text()`、`.json()`、`.lines()`） |
| 实现 | 真正的 `posix_spawn` | Bun 内建的跨平台 shell 解释器，常见命令内置 |

经验法则：**写脚本、一次性命令用 `$`；需要精细控制流、长时间运行、做服务端编排用 `Bun.spawn`。**

### 6.2 父子进程 IPC

当子进程本身也是 Bun（或 Node）程序时，可以开一条结构化消息通道，而不必在 stdout 上自己约定协议：

```ts
// parent.ts
const child = Bun.spawn(["bun", "child.ts"], {
  ipc(message, subprocess) {
    console.log("来自子进程：", message);   // 已反序列化的对象
    if (message.type === "done") subprocess.kill();
  },
  serialization: "json",                    // 与 Node 子进程互通时用 "json"
});
child.send({ type: "task", file: "a.mov" });

// child.ts
process.on("message", (msg) => {
  // ...做事...
  process.send({ type: "done", file: msg.file });
});
```

语义要点：

- 消息是**结构化克隆或 JSON 序列化**后的副本，不是共享内存；
- `send()` 是异步投递，不保证对方已处理；需要请求 / 响应语义就自己带 `id`；
- 与 Node 子进程互通时用 `serialization: "json"`（Bun 默认的 `"advanced"` 支持更多类型，但只在 Bun 之间可用）；
- `child.disconnect()` 关闭通道；子进程里没有挂着的 `message` 监听后即可自然退出。

### 6.3 Worker：不需要独立进程的时候

```ts
const worker = new Worker(new URL("./hash-worker.ts", import.meta.url));
worker.postMessage({ path: "big.iso" });
worker.onmessage = (e) => console.log("sha256:", e.data);
```

| | 子进程（`Bun.spawn`） | Worker 线程 |
|---|---|---|
| 隔离 | OS 进程级：独立内存、崩溃不连坐 | 同进程线程：独立 JS 堆，但共享进程 |
| 能跑什么 | **任意可执行文件** | 只能跑 JS / TS |
| 启动成本 | 较高（fork / exec） | 较低 |
| 通信 | stdio 管道、IPC | `postMessage`、`SharedArrayBuffer` |
| 典型用途 | 调用 ffmpeg、git、curl；隔离不可信代码 | CPU 密集的 JS 计算（哈希、解析）不阻塞主线程 |

---

## 七、边界：Bun 是进程编排，不是守护进程管理器

"进程管理工具"在运维语境里通常指 pm2、systemd、launchd、supervisord 这类东西。Bun 的子进程 API 和它们**解决的不是同一个问题**：

```mermaid
flowchart TB
    subgraph L1["监管层：守护进程管理器"]
        direction LR
        SD["systemd / launchd"]
        PM["pm2 / supervisord"]
        K8["容器运行时 /<br/>Kubernetes"]
    end

    subgraph L2["应用层：你的 Bun 进程"]
        B["bun app.ts"]
    end

    subgraph L3["编排层：spawn 的子进程"]
        direction LR
        C1["curl"]
        C2["ffmpeg"]
        C3["bun worker.ts"]
    end

    L1 -- "开机自启 / 崩溃重启<br/>日志 / 资源限制" --> L2
    L2 -- "spawn / await<br/>kill / 收集输出" --> L3
```

| 维度 | Bun.spawn（进程编排） | pm2 / systemd / launchd（进程监管） |
|---|---|---|
| 生命周期 | 子进程活不过父进程的这次运行 | 常驻，跨越登录、重启 |
| 谁来启动 | 你的代码，在运行时按需启动 | 开机、登录或 socket 激活时由 OS 启动 |
| 崩溃处理 | 你拿到退出码，**自己决定**怎么办 | 按策略自动重启（`Restart=on-failure`、`KeepAlive`） |
| 日志 | 你读 stdout / stderr | 统一收集（journald、pm2 logs、`StandardOutPath`） |
| 资源限制 | 无（只能靠 `timeout`、并发池） | cgroup 限制内存 / CPU、文件句柄上限 |
| 进程树 | 只管直接子进程 | cgroup 覆盖整棵树，停服务时一个不漏 |
| 典型问题 | "并发跑 8 个转码，汇总结果" | "这个服务必须一直活着" |

所以在实践中两者是**叠起来用**的：

- 用 systemd / launchd / 容器保证 `bun server.ts` 常驻、崩溃重启、日志落盘；
- 在 `server.ts` 内部用 `Bun.spawn` 按请求启动 ffmpeg、按定时任务启动 `pg_dump`；
- 正因为外层会发 SIGTERM 来停服务，内层才需要 4.2 节第 6 点那样**转发信号、等待子进程退出**——否则 systemd 的 cgroup 会在宽限期后用 SIGKILL 把它们一并清掉，正在写的文件可能只写了一半。

能不能用 Bun 写一个"迷你 pm2"——`while (true) { const p = Bun.spawn(...); await p.exited; await Bun.sleep(1000); }`？可以，几十行就能实现崩溃重启。但谁来保证这个监管进程自己活着、开机自启、限制资源？答案还是 OS。**进程级监管应该留给 OS 或容器**；Bun 负责的是你应用内部的那一层。

---

## 八、Walkthrough：一条命令从 spawn 到 exited

把前面所有内容串成一次完整生命周期，以 `Bun.spawn(["gzip", "-c"], { stdin: "pipe" })` 为例：

1. **解析 argv[0]**：`gzip` 经 `PATH` 解析为 `/usr/bin/gzip`；找不到则同步抛错。
2. **建管道**：stdin 为 `"pipe"` → 建一对管道，写端交给 `FileSink`；stdout 默认 `"pipe"` → 读端包成 `ReadableStream`；stderr 默认 `"inherit"` → 直接复用父进程的 fd 2。
3. **创建进程**：Bun 在原生层调用 `posix_spawn`（Windows 上是对应的系统 API），子进程的 fd 0/1/2 指向各自的管道端。`proc.pid` 此刻可用。
4. **注册退出监听**：Bun 把子进程的退出事件挂到自己的事件循环上（Linux 上用 pidfd，macOS 上用 kqueue），并 `ref` 住事件循环——父进程因此不会提前退出。
5. **写 stdin**：`proc.stdin.write()` 写入 `FileSink` 的缓冲，`flush()` 推给内核，`end()` 关闭写端——gzip 读到 EOF。
6. **读 stdout**：`new Response(proc.stdout).arrayBuffer()` 持续从读端拉数据直到 EOF（gzip 关闭 fd 1 或退出）。
7. **退出**：内核回收子进程，Bun 收到通知，填入 `exitCode` / `signalCode`，调用 `onExit`，resolve `proc.exited`，并对事件循环 `unref`。
8. **父进程退出**：事件循环上再没有活跃句柄，`bun` 自然结束。

---

## 九、小结

| 你想做的事 | 用什么 |
|---|---|
| 脚本里顺序执行几条命令 | `Bun.spawnSync`，或 Bun Shell `$` |
| 需要管道、通配、重定向 | Bun Shell `$`（自动转义插值） |
| 拿到一个命令的完整输出 | `Bun.spawn` + `Promise.all([new Response(stdout).text(), exited])` |
| 逐行处理长时间运行的输出 | `stdout.pipeThrough(new TextDecoderStream())` + 按 `\n` 切 |
| 批量并发、限制并发数 | `Bun.spawn` + worker 池 |
| 超时、取消 | `timeout` 选项，或 `signal: AbortSignal` |
| 优雅停止 | `kill("SIGTERM")` → 宽限期 → `kill("SIGKILL")`，并转发父进程收到的信号 |
| 父子都是 JS，要结构化通信 | `ipc` 选项 + `process.send` |
| CPU 密集的 JS 计算 | `Worker`，不必起进程 |
| 服务必须常驻、崩溃自动重启 | **不是 Bun 的事**——systemd / launchd / pm2 / 容器 |

核心思想只有一句：**Bun 把子进程翻译成了 Web 标准原语**——进程是对象，输出是 `ReadableStream`，退出是 Promise，取消是 `AbortSignal`。于是进程编排不再需要专门的库，它就是普通的 async 代码；而"让进程一直活着"这件事，依旧属于操作系统。

---

## 参考资料

- Bun 文档：Child processes（`Bun.spawn` / `Bun.spawnSync`）—— <https://bun.sh/docs/api/spawn>
- Bun 文档：Bun Shell —— <https://bun.sh/docs/runtime/shell>
- Bun 文档：Workers —— <https://bun.sh/docs/api/workers>
- Node.js 文档：`child_process` —— <https://nodejs.org/api/child_process.html>
- 本仓库：[Bun：把 JavaScript 工具链压缩成一个二进制](./bun-runtime-and-toolkit.zh.md)
