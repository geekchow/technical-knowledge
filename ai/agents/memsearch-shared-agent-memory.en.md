# memsearch in Depth: How a Conversation Becomes Memory Shared Across Agent Tools

> **Based on**: [memsearch：给 Claude Code、OpenClaw、Codex 接上一套共享记忆](https://zhuanlan.zhihu.com/p/2057116955669182286) (Zhihu, AgentTeam2026, 2026-07-06, in Chinese)
> **What this adds**: the original explains what memsearch is and why it matters. This article follows the source code and docs further down: what each hook actually does, how indexing deduplicates, how hybrid search scores results, how to configure sharing across tools, how it compares with claude-mem and Claude Code's built-in memory, and the risks to handle before rolling it out.
> **Verified**: 2026-12-13 against the `zilliztech/memsearch` main branch and PyPI v0.4.30. The project moves fast, so re-check before relying on details.
> **中文版**：[memsearch 深入拆解](./memsearch-shared-agent-memory.zh.md)

---

## Abbreviations

| Abbreviation | Full name |
|---|---|
| BM25 | Best Matching 25 (Okapi BM25), a classic keyword relevance scoring function |
| RRF | Reciprocal Rank Fusion |
| ONNX | Open Neural Network Exchange |
| RAG | Retrieval-Augmented Generation |
| MCP | Model Context Protocol |
| CLI | Command-Line Interface |
| LLM | Large Language Model |
| SHA-256 | Secure Hash Algorithm, 256-bit |
| JSONL | JSON Lines (one JSON object per line) |
| WSL2 | Windows Subsystem for Linux 2 |
| TTL | Time To Live |
| ACL | Access Control List |
| RBAC | Role-Based Access Control |

---

## 1. What the original says, and what changed in five months

The original article boils down to three claims:

1. **Markdown is the ledger; Milvus is a rebuildable shadow index.** Memories stay readable, diffable and revertible.
2. **Recall works in three layers** (L1 snippet → L2 section → L3 original transcript), using dense vectors plus BM25 merged with RRF, so context is expanded on demand instead of dumped in all at once.
3. **Several agent tools write the same format and query the same index**, which turns memory from one tool's private feature into a layer of infrastructure. The project is also moving into procedural memory: distilling skills from what it remembers.

Those claims still hold. But the article is from 2026-07-06, and several facts have moved:

| Item | Original (July 2026) | Now (verified 2026-12-13) |
|---|---|---|
| GitHub stars | ~2,188 | ~3,045 |
| PyPI version | 0.4.12 | **0.4.30** (released 2026-12-11) |
| Open issues | 216 | 258 (GitHub's count includes open PRs) |
| Platforms | Claude Code, OpenClaw, OpenCode, Codex CLI | plus **Antigravity, DeepSeek Harness (DSH), WorkBuddy, Pi** |
| Windows | Milvus Lite unsupported; use remote Milvus or WSL2 | Milvus Lite 3.x runs on Windows and memsearch **no longer blocks** the local backend, but the maintainers call it best-effort and it's outside the formal support matrix |
| Default embedding | ONNX bge-m3 int8, ~558 MB | unchanged |

> You can see the Windows change in the dependency list: `milvus-lite>=3.1.1; sys_platform == "win32"`, while other platforms still require `>=2.5.0`.

---

## 2. From conversation to memory: the Claude Code plugin's four hooks

The original says "Claude Code and Codex use hooks" but not what the hooks do, and that's exactly where memsearch's cost and risk live. The Claude Code plugin has **no MCP server and no long-running HTTP service**. It's 4 shell hooks, 1 recall skill and 1 file-watcher process:

```mermaid
sequenceDiagram
    participant U as User
    participant CC as Claude Code
    participant H as memsearch hooks
    participant S as claude -p (haiku)
    participant MD as .memsearch/memory/<br/>YYYY-MM-DD.md
    participant W as watch process
    participant M as Milvus

    CC->>H: SessionStart
    H->>W: start watch singleton
    H-->>CC: inject recent memory + recall hint
    U->>CC: prompt
    CC->>H: UserPromptSubmit
    H-->>CC: additionalContext:<br/>"Recall available if needed"
    CC-->>U: answer (may call memory-recall skill)
    CC->>H: Stop (end of every turn)
    H->>H: parse last turn of transcript
    H->>S: third-person summary prompt
    S-->>H: 2–10 bullet points
    H->>MD: append HH:MM section<br/>+ session anchor + bullets
    MD-->>W: file changed (1500 ms debounce)
    W->>M: incremental embed + upsert
    CC->>H: SessionEnd
    H->>W: stop watch,<br/>run maintenance in background
```

One hook at a time:

| Hook | What it does | Details worth knowing |
|---|---|---|
| `SessionStart` | Starts the watch singleton; on first run with no config, sets the embedding provider to `onnx`; injects recent memory | Without Python 3 it reports `memory capture disabled`. On Windows, hooks run in Git Bash, and Git for Windows doesn't ship Python |
| `UserPromptSubmit` | Injects a one-line capability hint. **It doesn't search** | The hint goes in both `systemMessage` (shown to you) and `additionalContext` (seen by the model); otherwise the model never gets it |
| `Stop` | Parses this turn from the transcript → runs `claude -p --model haiku` to summarize → appends to today's Markdown file | Three guards against recursion: checks `stop_hook_active`; sets `MEMSEARCH_DISABLE=1` and `MEMSEARCH_NO_WATCH=1` in the child process; clears the `CLAUDECODE` environment variable |
| `SessionEnd` | Stops the watcher; triggers background maintenance (PROJECT.md / USER.md / skill distillation, all off by default) | Runs asynchronously so exit isn't blocked |

The summary prompt is worth copying. It tells the model to act as a **third-person outside note-taker**: "Do NOT answer User's question, do NOT give suggestions". It must output 2–10 bullets starting with `- `, **in the user's primary language**. So a conversation in Chinese produces Chinese memories, and searching in Chinese works better for them.

A memory file looks like this:

```markdown
## Session 14:30

### 14:30
<!-- session:abc123def turn:ghi789jkl transcript:/home/user/.claude/projects/.../abc123def.jsonl -->
- User asked to add Redis caching to the /orders endpoint
- Chose a 5-minute TTL; cache keys include the tenant ID
- Added integration tests for expiry using fakeredis and pytest
```

The HTML comment is the bridge from L2 to L3: `memsearch expand` parses it to find the transcript path, and the agent then reads the original turns (tool calls included) with `memsearch transcript`.

> **Cost note**: `Stop` fires on **every turn**, not once per session. The comparison table in the plugin docs says "1 async haiku call at session end", but the current `stop.sh` summarizes the latest exchange each turn. A long session means many small Haiku calls. To turn it off, set `plugins.claude-code.summarize.enabled = false`, or route summarization to another LLM provider that memsearch manages.

---

## 3. Indexing: chunk by heading, use the hash as the key

### 3.1 Chunking

memsearch doesn't cut at a fixed token count. It **cuts at Markdown headings**: each `#` to `######` heading plus everything under it (until the next heading of the same or higher level) is one chunk, and text before the first heading is its own chunk. When a section exceeds `max_chunk_size` (default 1,500 characters), it's split further at blank lines, carrying `overlap_lines` (default 2) between pieces.

This fits the memory format above: each turn's summary sits under its own `### HH:MM` heading, so it's naturally one chunk, and recall returns "the conclusions of one turn".

Every chunk keeps provenance metadata: `source` (absolute file path), `heading`, `heading_level`, `start_line`, `end_line`, `content_hash`.

### 3.2 Deduplication: the primary key is the cache

```mermaid
flowchart LR
    C["Chunk content"] --> H["SHA-256<br/>truncated to 16 hex"]
    H --> ID["Composite ID = hash(<br/>source:lines:<br/>contentHash:model)"]
    ID --> Q{"Already in<br/>Milvus?"}
    Q -->|yes| SKIP["Skip:<br/>no embedding call"]
    Q -->|no| EMB["Embed + upsert"]
    ID -.->|gone from file| DEL["Delete stale chunk"]
```

- **No sidecar store.** No SQLite, no JSON tracking file: the composite ID is the Milvus primary key. Re-running `memsearch index` on unchanged content makes zero embedding calls.
- **The model name is part of the ID.** The original doesn't mention this, and it matters. Changing `embedding.model` or `embedding.provider` invalidates **every** ID at once, so the next index run re-embeds the whole corpus. If the new model's vector dimension differs, the old collection can't hold the vectors and has to be rebuilt. **Switching models is a migration, not a config tweak.**

### 3.3 How slow is a cold index?

The docs give a rough figure: the default bge-m3 (about 568M parameters) embeds **around 10 texts per second** on CPU. Estimate with `chunks × seconds per chunk`. A few thousand memories take minutes; hundreds of thousands take hours. A larger `embedding.batch_size` helps (on Apple M-series, batch 128 was about 20% faster than batch 32), or pick a smaller model for that collection.

---

## 4. Search: hybrid recall with RRF, run in a forked sub-agent

### 4.1 How RRF merges the two result lists

The query is embedded, then Milvus runs two searches at once:

- **Dense**: cosine similarity on the `embedding` field, for "means the same thing".
- **BM25**: on the `sparse_vector` field, generated automatically from `content` by Milvus's BM25 Function, for exact tokens like `AUTH_TIMEOUT`, port numbers and file names.

The two ranked lists are merged with RRF, k = 60:

```
score(d) = Σ  1 / (k + rank_i(d))      summed over each list that contains d
```

A concrete example. The query is "login timeout AUTH_TIMEOUT":

| Document | Dense rank | BM25 rank | RRF score |
|---|---|---|---|
| A: "Expired login session causes AUTH_TIMEOUT" | 1 | 3 | 1/61 + 1/63 ≈ **0.03227** |
| C: a config file that just contains `AUTH_TIMEOUT=30` | — | 1 | 1/61 ≈ **0.01639** |
| B: "After a session expires the user must re-authenticate" | 2 | — | 1/62 ≈ **0.01613** |

A, found by both, comes first. C, found only by its exact keyword, still beats B, found only by meaning. With vector search alone, C might not make the top few at all. RRF uses ranks, not raw scores, so cosine similarities and BM25 scores never need to be normalized onto one scale. That's why it's the common choice for hybrid search.

If you configure the optional reranker (a local cross-encoder or the remote Jev service), search first takes `3 × top_k` candidates from RRF and then reranks them. It's off by default.

### 4.2 Three layers of progressive disclosure

| Layer | Command | Returns | Context cost |
|---|---|---|---|
| L1 | `memsearch search` | top-k chunk snippets | low |
| L2 | `memsearch expand <chunk_hash>` | the full Markdown section around a chunk, with its anchor | medium |
| L3 | `memsearch transcript <path>` | the original turns, including tool calls | high |

L1 and L2 are the same on every platform. L3 needs a parser per platform: JSONL for Claude Code and OpenClaw, rollout JSONL for Codex, SQLite for OpenCode, a session database for DSH.

### 4.3 Why recall runs in `context: fork`

The `memory-recall` skill's frontmatter contains `context: fork`. Recall runs in a **forked sub-agent** with its own context window: it might search three times, expand twice and read a transcript, and all those intermediate results stay in the fork. **Only the curated conclusion returns to the main conversation.**

That's the core reason memsearch chose hooks plus a skill over MCP. MCP tool definitions sit in the main context permanently, and every call's result lands there too. A forked skill costs neither.

---

## 5. How sharing across tools actually works

The original says the tools "write the same Markdown format and point at the same retrieval backend". That needs a qualifier: **by default, different projects are isolated.** Wider sharing is something you configure.

### 5.1 Default collection names

Each plugin derives the collection name from the project path:

```
ms_<sanitized folder name>_<first 8 hex of SHA-256 of the absolute path>
e.g. /home/user/my-app → ms_my_app_a1b2c3d4
```

So:

- In one project folder, Claude Code and Codex compute the **same** collection by default, so cross-tool sharing just works.
- Different project folders (including different git worktrees of one repo) get different collections and stay isolated.
- The same project at different paths on two machines gets two different collection names.

### 5.2 Five configuration layers

```mermaid
flowchart LR
    D["1 Built-in defaults"] --> I["2 Plugin-derived<br/>collection name"]
    I --> G["3 Global config<br/>~/.memsearch/<br/>config.toml"]
    G --> P["4 Project config<br/>.memsearch.toml"]
    P --> C["5 CLI flags<br/>--collection etc."]
```

Each layer overrides the ones to its left. The derived collection name is only layer 2, so setting `milvus.collection` explicitly in global or project config overrides it. That gives you these options:

| Goal | Configuration |
|---|---|
| Several tools on one machine share one project's memory | Nothing; that's the default |
| Several projects share one memory pool | Pin `milvus.collection` in global config |
| Several machines or people share | Each person points `milvus.uri` at the same Milvus Server or Zilliz Cloud in their **global config**; `collection` can go in the project config and ship with the repo |

```bash
# Team sharing example
# 1) Each member runs this once (writes ~/.memsearch/config.toml)
memsearch config set milvus.uri http://milvus.internal:19530
# 2) Written to the project's .memsearch.toml and shipped with the repo
memsearch config set milvus.collection team_checkout_service --project
```

> **Why can't `milvus.uri` go in the project config?** `--project` only accepts an allowlist of low-risk local indexing keys: `milvus.collection`, `embedding.batch_size`, `chunking.*`, `indexing.*`, `watch.debounce_ms`. Trusted settings (providers, endpoints, API keys, prompt files, plugin automation) must live in global config or on the command line. That's a deliberate security choice: otherwise a stranger's repo could use its `.memsearch.toml` to send your conversation memories to their server, or swap in its own summary prompt.

> Note that only the **index** is shared. The Markdown ledger still lives in each machine's `.memsearch/memory/`. If several people share an index but not the Markdown (through a common git repo, say), you get hits whose source file isn't on your machine, and L2/L3 expansion fails.

### 5.3 Skill directories differ per tool

Where a distilled skill gets installed depends on the tool: Claude Code reads `.claude/skills/`; Codex, Antigravity, OpenCode and Cursor read `.agents/skills/` (**which Claude Code doesn't read**); OpenClaw reads `.openclaw/skills/`. To make a skill available everywhere, install it into several directories.

---

## 6. Growing skills from memory: the procedural-memory design

The original praises "Skills from Memory" because candidate skills are inert until a person approves them. The design notes in the docs are more instructive than that conclusion:

| Choice | How it's done |
|---|---|
| **Repetition is the signal** | The background pass waits until a workflow recurs `min_occurrences = 3` times before proposing it; when you ask explicitly ("make a skill from what we just did"), one session is enough |
| **Humans decide what becomes real** | It only produces candidates, in `.memsearch/skill-candidates/`, a folder no agent reads; installing means a person copies the `SKILL.md` into a skill directory |
| **The candidate store is a git repo** | Every distillation and revision is a commit you can diff and revert, so candidates can be improved aggressively without risk |
| **Only generation needs a model** | Saving and installing are plain file and git operations, so a skill written by a background model, the live agent or a human has the same structure |
| **Fidelity comes from the original, not the summary** | Daily memories are lossy summaries, and a skill written from a summary "tends to be plausible but wrong". Both paths read the real commands from the original transcript via `memsearch transcript`; when that fails, the step stays general instead of guessing a specific command |
| **Off by default** | Wrong procedural memory is worse than none, so the background pass must be switched on |

The semantic layer (`PROJECT.md` / `USER.md`) follows the same pattern. These are background maintenance tasks, off by default, that run only when **the digest of the input Markdown has changed** and `min_interval_hours` has passed since the last success. A failure doesn't mark the input as processed, so it retries next time. State lives in `.memsearch/.maintenance-state.json`.

```mermaid
flowchart LR
    E["Episodic<br/>daily session logs"] -->|"maintenance<br/>(off by default)"| S["Semantic<br/>PROJECT.md<br/>USER.md"]
    E -->|"recurs 3+ times<br/>or user asks"| CAND["Candidate skill<br/>(git repo, inert)"]
    T["Original transcript"] -.->|"source of fidelity"| CAND
    CAND -->|"human installs"| SK["Live skill<br/>/ command"]
```

---

## 7. memsearch vs claude-mem vs Claude Code's built-in memory

The memsearch docs include a comparison with claude-mem and built-in memory. **The memsearch team wrote it**, so it leans their way. Here is my version, built from how each one actually works, with each one's real strength:

| Aspect | Claude Code built-in | memsearch | claude-mem |
|---|---|---|---|
| Storage | `CLAUDE.md` + Markdown in the auto-memory folder | Daily Markdown (ledger) + Milvus (shadow index) | SQLite + ChromaDB |
| Capture | You write `CLAUDE.md`; the model decides what to save to auto memory | `Stop` hook summarizes each turn with Haiku | Hooks such as `PostToolUse` record an observation per tool call |
| Recall | Files loaded whole at session start; no search | Skill does hybrid search in a forked sub-agent | Skill + MCP tools (search / timeline / get_observations) |
| Exact-keyword matching | n/a | BM25 fused with dense via RRF | SQLite FTS5, separate from vector search |
| Main-context cost | Whole file always loaded | Only the curated conclusion | MCP tool definitions always loaded + call results in main context |
| Across tools | Claude Code only | Claude Code, Codex, OpenClaw, OpenCode, DSH and more | Mostly Claude Code |
| Auditable | Good (plain text) | Good (plain text + git) | Fair (needs export) |
| Extra dependencies | None | Python 3 + `uv`, ~558 MB model on first run | Node/Bun + a local worker service |
| **Real strength** | Free, deterministic, most reliable for rules | History depth not limited by file size; works across tools; rebuildable | Per-tool-call granularity; good timeline view |

My take:

- **They aren't mutually exclusive.** Rules, conventions and "never do X" must apply every time, so they belong in `CLAUDE.md`, not in something recall might miss. memsearch fills a different gap: "why did we decide this three weeks ago?"
- **Don't run memsearch and claude-mem on the same project.** Both hook into lifecycle events such as `Stop` and both call a model to summarize, so you'd pay twice to summarize the same conversation and give the model two overlapping memories at recall time.
- **"MCP costs context" is true, but check the scale.** A few tool definitions are usually a few hundred to a couple of thousand tokens. The bigger difference is where multi-step search's intermediate results go: the main context or a fork.

---

## 8. Checklist before rolling it out

The original lists four risks: install cost, Windows, a fast-moving project, and Zilliz's commercial interests. Here are the ones it leaves out that a team rollout will hit.

### 8.1 Secrets end up in memory

- Summaries are model-written, so **a token, connection string or customer data pasted into the chat can appear verbatim in a bullet**. memsearch has no built-in redaction.
- Anchors contain the **transcript's absolute path**, including your username and directory layout.
- Summarizing means every turn is sent once more to the summary model. With Haiku that's still Anthropic; switch to an OpenAI provider and your data goes to **a second vendor**, which needs a compliance review.

### 8.2 What under `.memsearch/` to commit

| File | Recommendation |
|---|---|
| `.memsearch/memory/*.md` | Fine for personal projects; in team repos, add to `.gitignore` by default and review by hand before sharing |
| `.memsearch/PROJECT.md` | Worth committing, since it's a project-status document; review first |
| `.memsearch/USER.md` | **Don't** commit to a team repo; it's a personal profile |
| `.memsearch/.watch.pid`, `.maintenance-state.json` | Don't commit |
| `.memsearch.toml` | Commit when sharing team config; it can only hold allowlisted indexing keys (see 5.2), so endpoints and API keys can't end up in it anyway |

### 8.3 A shared Milvus has no per-user permissions

A collection is the unit of isolation, and there's no per-person ACL inside one. Anyone who can reach a collection can search everyone's memories in it. For multiple tenants, give each person (or group) their own collection, or rely on Zilliz Cloud / Milvus RBAC at the collection level.

### 8.4 Operational traps

- **Changing the embedding model means a full rebuild** (see 3.2). Schedule it.
- **Written but not indexed is worse than no search.** If the watch process dies, new memories can't be found, and the agent concludes there's "no relevant history". Check with `memsearch stats` that the chunk count grows as new memories are written.
- **Windows**: local Milvus Lite works but is best-effort; for teams, prefer Milvus Server or WSL2. Install Python 3 and put it on Git Bash's `PATH`; the Microsoft Store `python3` placeholder alias doesn't count.
- **Slow model download**: if Hugging Face is slow from your network, set `export HF_ENDPOINT=https://hf-mirror.com`, or pre-warm:

```bash
uvx --from 'memsearch[onnx]' memsearch search --provider onnx "warmup" 2>/dev/null || true
```

### 8.5 Minimal install (Claude Code)

```bash
# Inside Claude Code
/plugin marketplace add zilliztech/memsearch
/plugin install memsearch
# Restart Claude Code, have one exchange, exit, then check the memory file
cat .memsearch/memory/$(date +%Y-%m-%d).md
```

---

## 9. Conclusion

The original concludes that agent memory will become team infrastructure, like Git, CI or logging. After reading the source, I'd put it more concretely:

1. **What's worth copying is three engineering rules, not Milvus.** Keep the source of truth in text a person can read. Key the index by content hash so it can be rebuilt at any time. Search in an isolated sub-context and hand back only the conclusion. All three work with any vector store.
2. **"Shared across tools" only holds within one project folder by default.** Sharing across projects, machines or people needs an explicit collection and `milvus.uri`, and the Markdown ledger has to be synced too.
3. **Most of the cost is on capture**: one summary call per turn, plus a ~558 MB model on first run, cold-index time, and a full migration whenever you switch models. Do that math before adopting it.
4. **The biggest risk is data, not technology.** Memory faithfully records whatever secrets were in the conversation. Redaction, `.gitignore` rules and collection-level permissions need to be in place before "team sharing".

If all you want is "the next session remembers what the last one did", Claude Code's built-in `CLAUDE.md` + auto memory plus a hook that writes memory is often enough (Level 2 in [the six levels of agent memory](./ai-agent-memory-6-levels.md), in Chinese). memsearch earns its cost once you start asking "why did we decide that three weeks ago?" while using two or more agent tools.

---

## References

- Original: [memsearch：给 Claude Code、OpenClaw、Codex 接上一套共享记忆 (Zhihu)](https://zhuanlan.zhihu.com/p/2057116955669182286)
- Repository: [zilliztech/memsearch](https://github.com/zilliztech/memsearch)
- Docs (in the repo's `docs/`): [Architecture](https://github.com/zilliztech/memsearch/blob/main/docs/architecture.md) · [Claude Code plugin: How It Works](https://github.com/zilliztech/memsearch/blob/main/docs/platforms/claude-code/how-it-works.md) · [Skills from Memory](https://github.com/zilliztech/memsearch/blob/main/docs/home/skills-from-memory.md) · [Configuration](https://github.com/zilliztech/memsearch/blob/main/docs/home/configuration.md) · [FAQ (Windows)](https://github.com/zilliztech/memsearch/blob/main/docs/faq.md)
- Plugin source: [plugins/claude-code/hooks](https://github.com/zilliztech/memsearch/tree/main/plugins/claude-code/hooks)
- PyPI: [memsearch](https://pypi.org/project/memsearch/)
- RRF paper: [Cormack et al., SIGIR 2009](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf)
- [claude-mem](https://github.com/thedotmack/claude-mem)
