# memsearch 深入拆解：一段对话是怎么变成跨工具共享记忆的

> **原文**：[memsearch：给 Claude Code、OpenClaw、Codex 接上一套共享记忆](https://zhuanlan.zhihu.com/p/2057116955669182286)，知乎 · AgentTeam2026 · 2026-07-06
> **本文做了什么**：原文讲清了 memsearch「是什么、为什么值得看」。本文顺着它的源码和文档往下挖：每个 Hook 具体干了什么、索引怎么去重、混合检索怎么算分、跨工具共享要怎么配、和 claude-mem / Claude Code 原生记忆差在哪，以及落地前要处理的风险。
> **核实日期**：2026-12-13，对照 `zilliztech/memsearch` 主分支与 PyPI v0.4.30。版本迭代很快，使用前请复核。
> **姊妹篇**：[AI Agent 记忆的 6 个层级](./ai-agent-memory-6-levels.md) 在 Level 3 里简要介绍过 memsearch，本文是它的展开。
> **English version**: [memsearch in Depth](./memsearch-shared-agent-memory.en.md)

---

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| BM25 | Best Matching 25 (Okapi BM25) | 一种经典的关键词相关性打分算法 |
| RRF | Reciprocal Rank Fusion | 倒数排名融合 |
| ONNX | Open Neural Network Exchange | 开放神经网络交换格式 |
| RAG | Retrieval-Augmented Generation | 检索增强生成 |
| MCP | Model Context Protocol | 模型上下文协议 |
| CLI | Command-Line Interface | 命令行界面 |
| LLM | Large Language Model | 大语言模型 |
| SHA-256 | Secure Hash Algorithm 256-bit | 256 位安全哈希算法 |
| JSONL | JSON Lines | 每行一个 JSON 对象的日志格式 |
| WSL2 | Windows Subsystem for Linux 2 | Windows 的 Linux 子系统第 2 版 |
| TTL | Time To Live | 存活时间 |
| ACL | Access Control List | 访问控制列表 |

---

## 一、原文要点回顾，以及五个月后的变化

原文的核心判断可以压成三句话：

1. **Markdown 是主账本，Milvus 只是可重建的影子索引（shadow index）**。记忆可读、可 diff、可回滚。
2. **检索分三层（L1 片段 → L2 章节 → L3 原始对话）**，用 dense 向量 + BM25 + RRF 混合召回，按需展开，不一次灌满上下文。
3. **多个 Agent 工具写同一种格式、查同一个索引**，记忆从「某个工具的私有功能」变成「一层基础设施」；还在往 procedural memory（从记忆里提炼 skill）走。

这些判断今天依然成立。但原文发布于 2026-07-06，几项事实已经变了：

| 项目 | 原文（2026-07） | 现在（2026-12-13 核实） |
|---|---|---|
| GitHub Star | 约 2,188 | 约 3,045 |
| PyPI 版本 | 0.4.12 | **0.4.30**（2026-12-11 发布） |
| Open issues | 216 | 258（GitHub 此数字含 open PR） |
| 支持平台 | Claude Code / OpenClaw / OpenCode / Codex CLI | 另加 **Antigravity、DeepSeek Harness（DSH）、WorkBuddy、Pi** |
| Windows | Milvus Lite 不支持，需远程 Milvus 或 WSL2 | Milvus Lite 3.x 已能在 Windows 跑，memsearch **不再阻止**本地后端；但官方标注为 best-effort，未纳入正式支持矩阵 |
| 默认 embedding | ONNX bge-m3 int8，约 558 MB | 不变 |

> 依赖声明里能看到这个变化：`milvus-lite>=3.1.1; sys_platform == "win32"`，非 Windows 仍是 `>=2.5.0`。

---

## 二、一段对话怎么变成记忆：Claude Code 插件的四个 Hook

原文说「Claude Code 和 Codex 走 hook」，但没说 hook 里做了什么。这恰恰是理解 memsearch 成本和风险的关键。Claude Code 插件**没有 MCP server、没有常驻 HTTP 服务**，全部由 4 个 shell hook + 1 个检索 skill + 1 个文件监听进程组成：

```mermaid
sequenceDiagram
    participant U as User
    participant CC as Claude Code
    participant H as memsearch hooks
    participant S as claude -p (haiku)
    participant MD as .memsearch/memory/<br/>YYYY-MM-DD.md
    participant W as watch 进程
    participant M as Milvus

    CC->>H: SessionStart
    H->>W: 启动 watch 单例
    H-->>CC: 注入最近记忆 + 召回提示
    U->>CC: 提问
    CC->>H: UserPromptSubmit
    H-->>CC: additionalContext:<br/>"Recall available if needed"
    CC-->>U: 回答<br/>（可能调用 memory-recall skill）
    CC->>H: Stop（每轮结束）
    H->>H: 解析 transcript<br/>的最后一轮
    H->>S: 第三人称摘要 prompt
    S-->>H: 2–10 条要点
    H->>MD: 追加 HH:MM 小节<br/>+ session 锚点 + 要点
    MD-->>W: 文件变更（1500ms 防抖）
    W->>M: 增量 embed + upsert
    CC->>H: SessionEnd
    H->>W: 停止 watch，<br/>后台跑维护任务
```

逐个看：

| Hook | 做什么 | 值得注意的细节 |
|---|---|---|
| `SessionStart` | 启动 watch 单例；首次运行若无配置，自动把 embedding 设为 `onnx`；注入近期记忆 | 找不到 Python 3 会直接报 `memory capture disabled`。Windows 上 hook 跑在 Git Bash 里，而 Git for Windows 不带 Python |
| `UserPromptSubmit` | 只注入一句能力提示，**不做检索** | 提示要同时放进 `systemMessage`（给人看）和 `additionalContext`（给模型看），否则模型收不到 |
| `Stop` | 解析本轮 transcript → 调 `claude -p --model haiku` 生成摘要 → 追加到当天的 Markdown | 防递归三道闸：检查 `stop_hook_active`；子进程设 `MEMSEARCH_DISABLE=1`、`MEMSEARCH_NO_WATCH=1`；清空 `CLAUDECODE` 环境变量 |
| `SessionEnd` | 停 watch；后台触发维护任务（PROJECT.md / USER.md / skill 蒸馏，默认都关） | 异步执行，不阻塞退出 |

摘要 prompt 的写法也值得借鉴：它要求模型做**第三人称的外部记录者**，「不要回答 User 的问题、不要给建议」，输出 2–10 条以 `- ` 开头的要点，**语言跟随用户的主语言**。所以中文对话会产出中文记忆，检索时用中文查效果更好。

落盘后的文件长这样：

```markdown
## Session 14:30

### 14:30
<!-- session:abc123def turn:ghi789jkl transcript:/home/user/.claude/projects/.../abc123def.jsonl -->
- User 要求给 /orders 接口加 Redis 缓存
- 采用 5 分钟 TTL，缓存键包含租户 ID
- 用 fakeredis + pytest 补了过期场景的集成测试
```

那行 HTML 注释就是 L2 → L3 的桥：`memsearch expand` 解析它拿到 transcript 路径，Agent 再用 `memsearch transcript` 读原始对话（含工具调用）。

> **成本提示**：`Stop` 是**每轮**都触发，不是每个会话一次。插件文档对比表里写的是「会话结束时 1 次 haiku 调用」，但当前源码的 `stop.sh` 是逐轮摘要最后一个 exchange。长会话意味着很多次小的 haiku 调用。想关掉可以设 `plugins.claude-code.summarize.enabled = false`，或换成 memsearch 管理的其他 LLM provider。

---

## 三、写入索引：按标题分块，用哈希当主键

### 3.1 分块策略

memsearch 不按固定 token 数切，而是**按 Markdown 标题切**：每个 `#`～`######` 标题连同它下面的内容（直到下一个同级或更高级标题）是一个 chunk；第一个标题之前的内容单独成块。某一节超过 `max_chunk_size`（默认 1500 字符）时，再按空行切段，并带 `overlap_lines`（默认 2 行）的重叠。

这和上面的记忆格式是配套的：每轮摘要都在一个 `### HH:MM` 下，天然就是一个 chunk，召回粒度刚好是「一轮对话的结论」。

每个 chunk 带溯源元数据：`source`（文件绝对路径）、`heading`、`heading_level`、`start_line`、`end_line`、`content_hash`。

### 3.2 去重：主键本身就是缓存

```mermaid
flowchart LR
    C["chunk 内容"] --> H["SHA-256<br/>截 16 位"]
    H --> ID["复合 ID = hash(<br/>source:起止行:<br/>contentHash:model)"]
    ID --> Q{"Milvus 里<br/>已有？"}
    Q -->|有| SKIP["跳过，<br/>不调 embedding"]
    Q -->|没有| EMB["embed + upsert"]
    ID -.->|文件里已消失| DEL["删除陈旧 chunk"]
```

- **没有 sidecar**：不用 SQLite、不用 JSON 追踪文件，复合 ID 就是 Milvus 主键。对未改动的语料重跑 `memsearch index`，embedding 调用次数为 0。
- **模型名在 ID 里**：这是原文没提但很要紧的一点。改 `embedding.model` 或 `embedding.provider` 会让**所有** ID 同时失效，下一次索引等于冷启动全量重嵌；如果新模型向量维度不同，旧 collection 还装不下，要重建。**换模型是一次迁移，不是改个配置。**

### 3.3 冷索引有多慢

官方给的量级：默认 bge-m3（约 5.68 亿参数）在 CPU 上大约 **10 条/秒**。估算公式就是 `chunk 数 × 每条耗时`。几千条记忆是分钟级，几十万条就是小时级。调大 `embedding.batch_size` 有帮助（在 Apple M 系列上，batch 128 比 32 快约 20%），或者给这个 collection 选更小的模型。

---

## 四、检索：混合召回 + RRF，以及为什么放在 fork 出去的子 Agent 里

### 4.1 RRF 是怎么把两路结果合起来的

查询先被 embed，然后在 Milvus 里同时跑两路：

- **dense**：`embedding` 字段上的余弦相似度，负责「意思相近」；
- **BM25**：`sparse_vector` 字段，由 Milvus 的 BM25 Function 从 `content` 自动生成，负责 `AUTH_TIMEOUT`、端口号、文件名这类硬词。

两路结果用 RRF 合并，k = 60：

```
score(d) = Σ  1 / (k + rank_i(d))      对 d 出现的每一路排名求和
```

举个具体的例子。查询是「登录超时 AUTH_TIMEOUT」：

| 文档 | dense 排名 | BM25 排名 | RRF 得分 |
|---|---|---|---|
| A：「登录态过期导致 AUTH_TIMEOUT」 | 1 | 3 | 1/61 + 1/63 ≈ **0.03227** |
| C：只是配置文件里出现了 `AUTH_TIMEOUT=30` | — | 1 | 1/61 ≈ **0.01639** |
| B：「会话失效后需要重新认证」 | 2 | — | 1/62 ≈ **0.01613** |

两路都命中的 A 稳居第一；只靠精确关键词命中的 C 也能排在只靠语义命中的 B 前面。纯向量检索里，C 很可能根本进不了前几名。RRF 只看排名不看原始分数，所以不用把余弦相似度和 BM25 分数归一到同一尺度，这是它在混合检索里流行的原因。

如果配置了可选的重排器（本地 cross-encoder 或远程 Jev），会先从 RRF 取 `3 × top_k` 个候选再精排。默认关闭。

### 4.2 三层渐进披露

| 层 | 命令 | 返回 | 上下文成本 |
|---|---|---|---|
| L1 | `memsearch search` | top-k chunk 片段 | 低 |
| L2 | `memsearch expand <chunk_hash>` | 片段所在的完整 Markdown 小节 + 锚点 | 中 |
| L3 | `memsearch transcript <path>` | 原始对话轮次，含工具调用 | 高 |

L1/L2 对所有平台通用；L3 的解析器按平台不同：Claude Code 和 OpenClaw 是 JSONL，Codex 是 rollout JSONL，OpenCode 是 SQLite，DSH 是会话数据库。

### 4.3 为什么检索放在 `context: fork` 里

`memory-recall` skill 的 frontmatter 里有一行 `context: fork`。也就是说，检索由一个**分叉出去的子 Agent** 在独立上下文里完成：它可能 search 三次、expand 两次、再读一段 transcript，这些中间结果都留在子上下文里，**只有整理后的结论回到主对话**。

这是 memsearch 选择「hook + skill」而不是 MCP 的核心理由：MCP 工具的定义要常驻主上下文，每次调用的结果也进主上下文；fork 出去的 skill 两者都不占。

---

## 五、跨工具共享到底怎么配

原文说「它们最后写出的都是同一套 Markdown 记忆格式，并指向同一个检索后端」。这句话要打个折扣：**默认情况下，不同项目之间是隔离的。** 共享要你主动配置。

### 5.1 默认的 collection 命名

每个插件用项目路径派生 collection 名：

```
ms_<目录名清洗后>_<项目绝对路径 SHA-256 前 8 位>
例：/home/user/my-app → ms_my_app_a1b2c3d4
```

所以：

- 同一个项目目录，Claude Code 和 Codex 默认算出的是**同一个** collection，跨工具共享自动成立；
- 不同项目目录（包括同一仓库的不同 git worktree）会得到不同 collection，彼此隔离；
- 同一项目在两台机器上的路径不同，collection 名也不同。

### 5.2 五层配置优先级

```mermaid
flowchart LR
    D["1 内置默认"] --> I["2 插件派生的<br/>collection 名"]
    I --> G["3 全局配置<br/>~/.memsearch/<br/>config.toml"]
    G --> P["4 项目配置<br/>.memsearch.toml"]
    P --> C["5 命令行参数<br/>--collection 等"]
```

右边覆盖左边。插件派生的 collection 名优先级很低（第 2 层），只要在全局或项目配置里显式写了 `milvus.collection`，就会覆盖它。因此有两种共享方式：

| 目标 | 配置 |
|---|---|
| 同机多个工具共享一个项目的记忆 | 什么都不用做，默认就是 |
| 多个项目共享一个记忆池 | 在全局配置里写死 `milvus.collection` |
| 多台机器 / 多人共享 | 每人在**全局配置**里把 `milvus.uri` 指向同一个 Milvus Server 或 Zilliz Cloud；`collection` 可以写进项目配置随仓库分发 |

```bash
# 团队共享示例
# 1) 每个成员各自执行一次（写入 ~/.memsearch/config.toml）
memsearch config set milvus.uri http://milvus.internal:19530
# 2) 写进项目的 .memsearch.toml，随仓库分发
memsearch config set milvus.collection team_checkout_service --project
```

> **为什么 `milvus.uri` 不能写进项目配置？** `--project` 只接受一份白名单里的「低风险本地索引键」：`milvus.collection`、`embedding.batch_size`、`chunking.*`、`indexing.*`、`watch.debounce_ms`。provider、endpoint、API key、prompt 文件、插件自动化这类「受信设置」只能放全局配置或命令行。这是有意的安全设计：否则你 clone 一个陌生仓库，它的 `.memsearch.toml` 就能把你的对话记忆悄悄发到别人的服务器上，或者换掉摘要 prompt。

> 注意：共享的是**索引**。Markdown 主账本仍在各自机器的 `.memsearch/memory/` 下。多人共享时，若不把 Markdown 也纳入同一个 git 仓库，就会出现「索引里有、但我本地找不到原文」的情况，L2/L3 展开会失败。

### 5.3 skill 目录不通用

蒸馏出的 skill 安装位置按工具区分：Claude Code 读 `.claude/skills/`；Codex、Antigravity、OpenCode、Cursor 读 `.agents/skills/`（**Claude Code 不读这个目录**）；OpenClaw 读 `.openclaw/skills/`。要多端可用，就得同时装到多个目录。

---

## 六、从记忆长出技能：procedural memory 的设计

原文对「Skills from Memory」的评价是「候选技能默认 inert，需要人确认，比 AI 自动改自己的技能稳得多」。文档里还有几个设计细节，比结论本身更值得学：

| 设计取舍 | 具体做法 |
|---|---|
| **重复才是信号** | 后台蒸馏默认要同一工作流出现 `min_occurrences = 3` 次才提议；你主动说「把刚才的做成 skill」时，单次也行 |
| **人决定什么变成真的** | 只产出候选，放在 `.memsearch/skill-candidates/`，任何 Agent 都不读这个目录；安装 = 人工把 `SKILL.md` 拷到 skill 目录 |
| **候选库本身是 git 仓库** | 每次蒸馏、修订都是一个 commit，可 diff、可回滚，所以可以放心地持续改进候选 |
| **只有生成环节需要模型** | 保存、安装是纯文件 + git 操作，所以后台模型、在线 Agent、人手写出来的 skill 结构完全一致 |
| **从原文取保真度，不从摘要** | 每日记忆是有损摘要，照着摘要写的 skill「看似合理但是错的」；两条路径都通过 `memsearch transcript` 读原始对话里的真实命令；读不到时宁可写得笼统，也不编一条具体命令 |
| **默认关闭** | 错误的程序性记忆比没有更糟，后台蒸馏需要手动开启 |

semantic memory 那一层（`PROJECT.md` / `USER.md`）也是同样的思路：作为维护任务在后台跑，默认关闭；只在**输入 Markdown 的摘要哈希变了**且距上次成功运行超过 `min_interval_hours` 时才执行；失败不会把输入标成已处理，下次还会重试，状态记在 `.memsearch/.maintenance-state.json`。

```mermaid
flowchart LR
    E["Episodic<br/>每日会话记录"] -->|"维护任务<br/>（默认关）"| S["Semantic<br/>PROJECT.md<br/>USER.md"]
    E -->|"重复 ≥3 次<br/>或用户要求"| CAND["候选 skill<br/>（git 仓库，惰性）"]
    T["原始 transcript"] -.->|"保真来源"| CAND
    CAND -->|"人工安装"| SK["正式 skill<br/>/ 命令"]
```

---

## 七、和 claude-mem、Claude Code 原生记忆怎么比

memsearch 文档里自带一张和 claude-mem、原生记忆的对比表。**这是 memsearch 团队写的**，结论自然偏向自己。下面是我按架构事实重新整理的版本，并标出各自真正的优势：

| 维度 | Claude Code 原生 | memsearch | claude-mem |
|---|---|---|---|
| 存储 | `CLAUDE.md` + auto memory 目录下的 Markdown | 每日 Markdown（主账本）+ Milvus（影子索引） | SQLite + ChromaDB |
| 捕获 | 人写 `CLAUDE.md`；模型自己决定写 auto memory | `Stop` hook 每轮用 haiku 摘要 | `PostToolUse` 等 hook 按工具调用记录 observation |
| 召回 | 会话开始整文件加载，无检索 | skill 在 fork 子 Agent 里混合检索 | skill + MCP 工具（search / timeline / get_observations） |
| 关键词精确匹配 | 不适用 | BM25 与 dense 经 RRF 融合 | SQLite FTS5，与向量检索分开 |
| 主上下文占用 | 整个文件常驻 | 只有整理后的结论 | MCP 工具定义常驻 + 调用结果进入主上下文 |
| 跨工具 | 仅 Claude Code | Claude Code、Codex、OpenClaw、OpenCode、DSH 等 | 以 Claude Code 为主 |
| 可审计 | 好（纯文本） | 好（纯文本 + git） | 一般（需导出） |
| 额外依赖 | 无 | Python 3 + `uv`，首次约 558 MB 模型 | Node/Bun + 本地 worker 服务 |
| **真正的强项** | 零成本、确定性、规则类信息最可靠 | 历史深度不受文件大小限制，跨工具，可重建 | 粒度细到每次工具调用，时间线视图好用 |

几点判断：

- **三者不互斥。** 规则、约定、「永远不要做 X」这类必须每次生效的东西，应该放在 `CLAUDE.md`，而不是指望检索召回。检索可能漏召，`CLAUDE.md` 不会。memsearch 适合补的是「三周前我们为什么这么决定」这种历史。
- **memsearch 和 claude-mem 不要同时开在同一个项目上。** 两者都在 `Stop` 等生命周期上挂 hook、都调用模型做摘要，一起开等于为同一段对话付两份摘要成本，召回时还会给模型两套互相重叠的记忆。
- **「MCP 占上下文」这一点是真实的，但要看量级。** 几个工具定义通常是几百到一两千 token。真正拉开差距的是多步检索的中间结果：放在主上下文还是 fork 出去。

---

## 八、落地前的检查清单

原文列了安装成本、Windows、项目快速迭代、Zilliz 商业背景四个风险。下面补几条原文没提、但团队落地一定会遇到的：

### 8.1 敏感信息会被写进记忆

- 摘要由模型生成，**对话里贴过的 token、连接串、客户数据，可能原样出现在要点里**。memsearch 没有内置脱敏。
- 锚点里有 **transcript 的绝对路径**（含本机用户名和目录结构）。
- 摘要本身也意味着每轮对话要再发一次给摘要模型。用 haiku 时数据仍发往 Anthropic；改成 OpenAI 等 provider 时，数据就流向了**另一家厂商**，要过一遍合规。

### 8.2 `.memsearch/` 要不要进 git

| 文件 | 建议 |
|---|---|
| `.memsearch/memory/*.md` | 个人项目可以提交；团队仓库默认加进 `.gitignore`，需要共享时先人工审一遍 |
| `.memsearch/PROJECT.md` | 适合提交，它就是项目状态文档，提交前人工审 |
| `.memsearch/USER.md` | **不要**提交到团队仓库，它是个人偏好画像 |
| `.memsearch/.watch.pid`、`.maintenance-state.json` | 不提交 |
| `.memsearch.toml` | 团队共享配置时提交；它只能存白名单里的索引键（见 5.2），endpoint 和 API key 本来就写不进去 |

### 8.3 共享 Milvus 没有行级权限

collection 是隔离单位，但 collection 内没有按人的 ACL。能连上这个 collection 的人能检索到里面所有人的记忆。多租户场景要么一人（或一组）一个 collection，要么依赖 Zilliz Cloud / Milvus 自身的 RBAC 在 collection 级别控权。

### 8.4 运维上的坑

- **换 embedding 模型 = 全量重建**（见 3.2），提前排期。
- **写了没入库比没搜索更糟**：watch 进程挂了，新记忆就搜不到，Agent 会以为「没有相关历史」。排查用 `memsearch stats` 看 chunk 数是否随新记忆增长。
- **Windows**：本地 Milvus Lite 现在能跑但属 best-effort，团队环境优先用 Milvus Server 或 WSL2；记得装 Python 3 并放进 Git Bash 的 `PATH`，微软商店的 `python3` 占位别名不算数。
- **国内网络**：首次下载 bge-m3 慢的话，设 `export HF_ENDPOINT=https://hf-mirror.com`，或提前预热：

```bash
uvx --from 'memsearch[onnx]' memsearch search --provider onnx "warmup" 2>/dev/null || true
```

### 8.5 最小可用安装（Claude Code）

```bash
# 在 Claude Code 里
/plugin marketplace add zilliztech/memsearch
/plugin install memsearch
# 重启 Claude Code，聊一轮后退出，检查记忆是否落盘
cat .memsearch/memory/$(date +%Y-%m-%d).md
```

---

## 九、结论

原文的结论是「Agent 记忆层最终会像 Git、CI、日志系统一样，成为团队协作基础设施」。拆完源码之后，我会把它说得更具体一点：

1. **memsearch 最值得抄的是三条工程纪律，而不是 Milvus**：真相源用人能读的文本；索引用内容哈希当主键，可随时重建；检索在隔离的子上下文里做，只把结论交回主对话。这三条用任何向量库都能实现。
2. **「跨工具共享」默认只在同一项目目录内成立**。要跨项目、跨机器、跨人，需要显式配置 collection 和 `milvus.uri`，还要让 Markdown 主账本一起同步。
3. **它的成本主要在捕获端**：每轮一次摘要调用，加上首次约 558 MB 的模型、冷索引时间和换模型时的全量迁移。上线前先算这笔账。
4. **最大的风险不在技术，而在数据**：记忆会忠实地记下对话里的秘密。脱敏、`.gitignore` 和 collection 级权限要先于「团队共享」到位。

如果只想要「下次会话还记得上次做了什么」，Claude Code 原生的 `CLAUDE.md` + auto memory 加上一个写记忆的 hook 往往就够了（见 [6 个层级](./ai-agent-memory-6-levels.md) 的 Level 2）。当你开始问「三周前为什么这么定」，并且同时在用两个以上的 Agent 工具时，memsearch 这一层才真正值回它的成本。

---

## 参考链接

- 原文：[memsearch：给 Claude Code、OpenClaw、Codex 接上一套共享记忆（知乎）](https://zhuanlan.zhihu.com/p/2057116955669182286)
- 仓库：[zilliztech/memsearch](https://github.com/zilliztech/memsearch)
- 文档（仓库内 `docs/`）：[Architecture](https://github.com/zilliztech/memsearch/blob/main/docs/architecture.md) · [Claude Code 插件：How It Works](https://github.com/zilliztech/memsearch/blob/main/docs/platforms/claude-code/how-it-works.md) · [Skills from Memory](https://github.com/zilliztech/memsearch/blob/main/docs/home/skills-from-memory.md) · [Configuration](https://github.com/zilliztech/memsearch/blob/main/docs/home/configuration.md) · [FAQ（Windows）](https://github.com/zilliztech/memsearch/blob/main/docs/faq.md)
- 插件源码：[plugins/claude-code/hooks](https://github.com/zilliztech/memsearch/tree/main/plugins/claude-code/hooks)
- PyPI：[memsearch](https://pypi.org/project/memsearch/)
- RRF 原论文：[Cormack et al., SIGIR 2009](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf)
- [claude-mem](https://github.com/thedotmack/claude-mem)
