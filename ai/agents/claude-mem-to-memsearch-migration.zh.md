# 从 claude-mem 迁移到 memsearch：Claude Code 记忆插件实操记录

> **本文做了什么**：记录一次真实迁移。把 Claude Code 的记忆插件从 claude-mem 换成 memsearch，并把 claude-mem 里积累的 3,855 条历史记录（3,280 条观察 + 575 条会话摘要）完整搬进 memsearch。
> **核实日期**：2026-12-13，memsearch CLI（Command-Line Interface，命令行界面）v0.4.30，Claude Code 插件 v0.4.14，claude-mem v13.11.0。两个项目迭代都很快，照做前请复核。
> **姊妹篇**：[memsearch 深入拆解](./memsearch-shared-agent-memory.zh.md) 讲原理，本文讲落地。
> **配套脚本**：[claude-mem-to-memsearch.py](./claude-mem-to-memsearch.py)

---

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| CLI | Command-Line Interface | 命令行界面 |
| ONNX | Open Neural Network Exchange | 开放神经网络交换格式 |
| SOCKS | Socket Secure | 套接字安全代理协议 |
| HF | Hugging Face | Hugging Face 模型托管平台 |
| LLM | Large Language Model | 大语言模型 |
| FTS | Full-Text Search | 全文检索 |
| JSON | JavaScript Object Notation | JavaScript 对象表示法 |
| MCP | Model Context Protocol | 模型上下文协议 |

---

## 1. 为什么迁移

claude-mem 和 memsearch 做的是同一件事：每轮对话结束时用 LLM（Large Language Model，大语言模型）把这一轮总结成记忆，下次会话开始时再注入回上下文。两个一起开会出现：

- 每次会话开头注入**两段**记忆上下文，白白占 token；
- 每轮对话触发**两次**摘要调用。

所以只能留一个。选 memsearch 的理由：

| 维度 | claude-mem | memsearch |
|---|---|---|
| 真相源 | SQLite 数据库 `~/.claude-mem/claude-mem.db` | 每个项目里的 Markdown 文件 `.memsearch/memory/YYYY-MM-DD.md` |
| 检索 | SQLite FTS（Full-Text Search，全文检索）+ MCP（Model Context Protocol，模型上下文协议）工具 | Milvus Lite 向量检索 + 关键词混合检索；索引可随时重建 |
| 常驻进程 | 有 worker 守护进程 | 无，只有 Hook 脚本 + Python CLI |
| 可读可改 | 要查库 | 直接打开 Markdown，能 grep、能手改 |
| 默认 embedding | — | 插件默认本地 ONNX（Open Neural Network Exchange），不需要 API key |

核心差别是 **Markdown 是真相源、向量库只是缓存**：数据不会被锁死在某个工具里。

---

## 2. 总体流程

```mermaid
flowchart TD
    A["安装 uv 和<br/>memsearch[onnx]"] --> B["设置 embedding<br/>为 onnx"]
    B --> C["安装 Claude Code<br/>插件 memsearch"]
    C --> D["预热 ONNX 模型<br/>约 558 MB"]
    D --> E["停用 claude-mem"]
    E --> F["全局 gitignore<br/>加 .memsearch/"]
    F --> G["盘点 claude-mem<br/>数据库"]
    G --> H["项目名映射<br/>到目录"]
    H --> I["转换为每日<br/>Markdown 文件"]
    I --> J["按插件规则逐个<br/>项目建索引"]
    J --> K["抽查检索结果"]
    K --> L["重启 Claude Code"]
```

---

## 3. 安装与配置 memsearch

### 3.1 安装 CLI

```sh
brew install uv
uv tool install "memsearch[onnx]" --with "httpx[socks]"
memsearch --version          # memsearch, version 0.4.30
```

- `[onnx]` extra 提供本地 embedding，不需要任何 API key。
- **坑：SOCKS 代理。** 如果 shell 里设置了 `all_proxy=socks5://...`（Clash 之类的代理很常见），第一次下载模型会报 `Using SOCKS proxy, but the 'socksio' package is not installed`。解决办法是安装时带上 `--with "httpx[socks]"`。
- 可执行文件装在 `~/.local/bin`，确认它在 `PATH` 里。

### 3.2 切换到本地 embedding

**CLI 的默认 provider 是 OpenAI，插件的默认才是 ONNX。** 手动指定一次，两边就一致了：

```sh
memsearch config set embedding.provider onnx
memsearch config list --resolved     # 确认 model = gpahal/bge-m3-onnx-int8
```

配置写在 `~/.memsearch/config.toml`（全局）；项目级覆盖用 `<project>/.memsearch.toml`。

### 3.3 安装 Claude Code 插件

```sh
claude plugin marketplace add zilliztech/memsearch
claude plugin install memsearch          # -> memsearch@memsearch-plugins
```

在 Claude Code 里等价于 `/plugin marketplace add zilliztech/memsearch` + `/plugin install memsearch`。**插件的 Hook 只在会话启动时加载，必须重启 Claude Code。**

插件注册了 4 个 Hook 和 1 个 skill：

| Hook | 行为 |
|---|---|
| `SessionStart` | 建立索引，把最近两天的日志注入上下文 |
| `UserPromptSubmit` | 只加一句「Recall available」提示，不检索 |
| `Stop` | 用 `claude -p --model haiku` 总结本轮，追加到当天的 Markdown |
| `SessionEnd` | 清理索引进程 |
| skill `memory-recall` | 在子 agent 里执行 search → expand → transcript |

### 3.4 预热模型

ONNX 模型大约 558 MB，而 `SessionStart` Hook 只有 10 秒超时。提前跑一次索引和检索，把模型下载下来：

```sh
mkdir -p /tmp/mstest && echo "# Test\nbackup runs at 02:37" > /tmp/mstest/t.md
memsearch index /tmp/mstest && memsearch search "when does backup run"
memsearch reset --yes        # 清掉测试数据（仅当索引原本为空时）
```

### 3.5 停用 claude-mem 并忽略 `.memsearch/`

```sh
claude plugin disable claude-mem@thedotmack
echo '.memsearch/' >> ~/.gitignore_global     # git config core.excludesfile 指向的文件
```

memsearch 会在每个项目里生成 `.memsearch/`。加到**全局** gitignore 一次就能覆盖所有仓库，不用每个仓库各加一遍。用 `git check-ignore -v .memsearch/x.md` 可以验证命中的是哪条规则。

---

## 4. 迁移历史数据

### 4.1 盘点 claude-mem 数据库

```sh
sqlite3 ~/.claude-mem/claude-mem.db ".tables"
sqlite3 ~/.claude-mem/claude-mem.db \
  "select project, count(*) from observations group by project order by 2 desc;"
```

需要迁移的两张表：

| 表 | 关键字段 | 数量 |
|---|---|---|
| `observations` | `project, type, title, subtitle, narrative, facts(JSON), concepts(JSON), files_read, files_modified, created_at_epoch(毫秒)` | 3,280 |
| `session_summaries` | `project, request, investigated, learned, completed, next_steps, notes, files_edited` | 575 |

`user_prompts`（原始提问）和 `sdk_sessions`（会话元数据）没有迁移：memsearch 的模型里只有「总结后的记忆」，原始对话可以通过 transcript 回查。

### 4.2 把项目名映射到目录（最关键的一步）

claude-mem 里的 `project` **只是目录的 basename**（例如 `aws-lambda`），没有存完整路径。memsearch 则是按目录隔离的，所以要先解决两个问题：

**问题 1：插件会在哪个目录找记忆？** 看插件 `hooks/common.sh` 的逻辑：

```sh
_GIT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || echo "")"
_PROJECT_DIR="${_GIT_ROOT:-${CLAUDE_PROJECT_DIR:-.}}"
MEMORY_DIR="$_PROJECT_DIR/.memsearch/memory"
```

也就是**有 git 仓库就用仓库根目录，否则用启动 Claude Code 的目录**。因此：

- `technical-knowledge/ai` 是 `technical-knowledge` 仓库的子目录，记忆要写到 `technical-knowledge/.memsearch/`；
- `blogs/` 不是仓库，但 `blogs/aws-lambda` 是独立仓库，要分别对待；
- 符号链接（例如 `humanities` 指向 iCloud）会被 `git rev-parse` 解析成真实路径。

**问题 2：目录已经不在了怎么办？** 有几个项目的目录被改名或删除了（例如旧的 `~/ML/...`）。处理方式：

- 改名的：用 `files_read` / `files_modified` 里的历史路径推断新位置，例如 `~/ML/blogs/ai` → `technical-knowledge/ai`；
- 彻底消失的：统一放到工作区根目录 `~/workspace/.memsearch/`，从工作区根目录启动会话时仍可检索；
- 没有内容的（只有一句打招呼的摘要）：直接跳过。

最终 25 个 claude-mem 项目落到 21 个 memsearch 记忆目录。

### 4.3 转换格式

memsearch 的每日文件格式（取自 `hooks/stop.sh` 和 `session-start.sh`）：

```markdown
## Session 13:54

### 14:02
<!-- session:<id> turn:<uuid> transcript:<path> -->
- 本轮摘要要点……
```

迁移时按同样的结构输出，一条 claude-mem 记录对应一个 `### HH:MM` 块：

```markdown
## Session 11:05 (imported from claude-mem · xdl)

### 11:05
<!-- claude-mem obs:2661 type:discovery project:xdl mem_session:3da6... -->
**[discovery] Market analysis for XDL ...** — subtitle
narrative 正文
- fact 1
- fact 2
Concepts: ...
Files modified: ...
```

设计要点：

- **时间转换成本地时区**：`created_at_epoch` 是毫秒级 UTC 时间戳，按本地时间归到对应日期的文件里。
- **注释锚点用 `claude-mem` 前缀，不用 `session:`**：`memory-recall` skill 会把 `session:` 锚点当作 transcript 线索去查。导入的记录没有 transcript，换个前缀可以避免误解析，同时保留回溯到原 ID 的能力。
- **按 `memory_session_id` 分组**生成 `## Session` 标题，标题里注明来源项目，同一个目录合并了多个 claude-mem 项目时也分得清。
- **追加，不覆盖**：已有的每日文件（比如之前用 memsearch 时留下的）只在末尾追加。
- **幂等**：写入前检查文件里是否已经有 `claude-mem obs:<ID>` 标记，重跑不会重复。

```sh
python3 claude-mem-to-memsearch.py            # dry run，打印每个目录的记录数
python3 claude-mem-to-memsearch.py --write    # 写入
python3 claude-mem-to-memsearch.py            # 再跑一次，应该输出 total records: 0
```

dry run 的总数要能和数据库对上：3,280 + 575 − 1（跳过的空记录）= 3,854。

### 4.4 按插件规则建索引

插件给每个项目用一个**独立的 Milvus collection**，名字由 `scripts/derive-collection.sh` 生成：

```
ms_<目录 basename 小写化，非字母数字替换为 _>_<完整路径 sha256 前 8 位>
```

如果用默认 collection 建索引，插件根本搜不到。所以要逐个目录算出 collection 名再建索引：

```sh
D=~/.claude/plugins/cache/memsearch-plugins/memsearch/0.4.14/scripts/derive-collection.sh
while read t; do
  root=$(git -C "$t" rev-parse --show-toplevel 2>/dev/null || realpath "$t")
  c=$(bash "$D" "$root")
  memsearch index "$t/.memsearch/memory" --collection "$c"
done < targets.txt
```

21 个 collection 一共约 11,000 个 chunk，本地 ONNX 跑了几分钟。

### 4.5 验证

```sh
memsearch search "vault backup unmaintained" --collection ms_how_to_ai_46592f3b
```

第一条结果就是对应的迁移记录（score 1.0）。另外用 `git status` 确认 `.memsearch/` 没有出现在任何仓库的改动里。

---

## 5. 踩坑汇总

| 坑 | 现象 | 解决 |
|---|---|---|
| SOCKS 代理 | 下载模型时报 `socksio` 缺失 | `uv tool install ... --with "httpx[socks]"` |
| CLI 和插件默认 provider 不同 | CLI 默认走 OpenAI，没有 key 时报错 | `memsearch config set embedding.provider onnx` |
| 模型 558 MB | 第一次会话 `SessionStart` 10 秒超时 | 提前跑一次 index/search 预热 |
| claude-mem 只存 basename | 不知道写到哪个目录 | 按 git 根目录规则映射，用历史文件路径推断改名后的位置 |
| 插件按目录分 collection | 用默认 collection 建的索引插件搜不到 | 用 `derive-collection.sh` 算出名字再 `--collection` |
| `session:` 锚点会被当成 transcript | recall 时去查不存在的 transcript | 导入记录改用 `claude-mem` 前缀 |
| 子目录 vs 仓库根目录 | 记忆写进子目录，插件读不到 | 一律写到 `git rev-parse --show-toplevel` |
| Hook 只在启动时加载 | 装完插件看不到效果 | 重启 Claude Code |

---

## 6. 回滚

迁移全程**只读** claude-mem 数据库，所以回滚很简单：

```sh
claude plugin disable memsearch@memsearch-plugins
claude plugin enable claude-mem@thedotmack
```

确认 memsearch 用得顺手之后，再考虑删除 `~/.claude-mem/`。在那之前它就是一份完整备份。

---

## 7. 结论

- 迁移真正的难点不在格式转换，而在**路径语义**：claude-mem 按项目名存，memsearch 按「git 根目录 + 路径哈希」隔离。读懂插件 `common.sh` 和 `derive-collection.sh` 这两个脚本，映射和索引才能一次做对。
- 迁移后的记忆全部是普通 Markdown，可以 grep、可以手改、可以纳入自己的备份体系，索引坏了也能随时重建。
- 两个记忆插件不要同时开：重复注入、重复摘要，没有任何收益。
