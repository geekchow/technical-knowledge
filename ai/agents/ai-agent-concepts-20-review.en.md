# "20 AI Agent Concepts to Learn in 2027": A Fact-Checked Review

> **Post**: [20 AI Agent concepts to learn in 2027](https://x.com/AparnaSoneja/status/2138312441100689835), Aparna Soneja (@AparnaSoneja) on X, 2026-12-30. Twenty single-page image slides, each with a definition, a diagram, a code or prompt snippet, a table and an exercise.
> **Reach when reviewed** (2026-12-31): ~21.7k views, 460 likes, 106 reposts, **687 bookmarks**. More bookmarks than likes means people are saving it as reference material, so its accuracy matters.
> **How it was checked**: every factual claim about Claude models, prices, SDK calls and Claude Code behaviour was compared with the Claude API reference (model table cached 2026-11-03), the MCP (Model Context Protocol) Python SDK source (v2.4.1) and the Claude Code changelog. The self-contained Python snippets (slides 5, 7, 16, 19) were run locally.

---

## 1. Verdict

**It's a good syllabus and it's mostly accurate.** It's one of the better "N concepts" posts: every slide pairs an idea with runnable code and a concrete exercise, cites a primary source (mostly Anthropic's engineering posts and the Claude Code docs), and argues for engineering discipline over prompt tricks. Its recurring message is **put the safeguard in code, not in the prompt**, and that is the right lesson.

Its limits:

- **It is Anthropic-centric.** Every code sample uses the Anthropic SDK and Claude Code, and nearly every source is Anthropic. The concepts carry over to other stacks, but the code doesn't.
- **"2027" is branding.** These are the fundamentals as of 2025–2026, not a forecast. That's fine: fundamentals are what a learner needs.
- **The code is deliberately minimal.** It's teaching code, with no observability, no streaming, no async, and in places no handling for edge-case stop reasons (see §4).
- **A few things are missing** for running agents in production: tracing, cost and latency budgets, durable state, model and effort selection (§5).
- The author runs an AI agency, so it doubles as marketing. That doesn't make the content wrong.

---

## 2. The 20 concepts, regrouped

The post orders them as a four-week course (slide 20). Grouping them by what they are about shows its structure better:

```mermaid
flowchart TB
    subgraph core["Core mechanics"]
        C1["1 Agent loop"] --- C2["2 Tool calling"] --- C3["3 Structured output"]
    end
    subgraph ctx["What the model sees"]
        C4["4 Context engineering"] --- C5["5 Compaction"] --- C6["6 Memory"] --- C7["7 RAG"]
    end
    subgraph cap["Reusable capability"]
        C8["8 MCP"] --- C9["9 Skills"]
    end
    subgraph flow["Control flow"]
        C10["10 Planning"] --- C11["11 Routing"] --- C12["12 Sub-agents"] --- C13["13 Check and retry"]
    end
    subgraph harness["The harness"]
        C14["14 Harness / AGENTS.md"]
    end
    subgraph safe["Safety"]
        C15["15 Human approval"] --- C16["16 Prompt injection"] --- C17["17 Permissions"] --- C18["18 Safe retries"]
    end
    subgraph ops["Cost and quality"]
        C19["19 Prompt caching"] --- C20["20 Evals"]
    end
    core --> ctx --> cap --> flow --> harness --> safe --> ops
```

Slide 14 ("the harness is everything around the model") is the thesis that the other 19 elaborate: you rent the model and you build everything else.

---

## 3. Slide-by-slide notes

✅ = accurate · ⚠️ = accurate but needs a caveat · ❌ = wrong

| # | Concept | Core claim | Check | Note |
|---|---|---|---|---|
| 1 | Agent loop | Your code runs the loop; the model only picks the next step. Cap it with `max_turns` | ⚠️ | Right model. The loop treats any `stop_reason` other than `tool_use` as a final answer, so `refusal`, `max_tokens` and `pause_turn` silently return partial or empty text (§4.1). Table 1.1 (use a plain script when the steps are always the same) matches Anthropic's "start simple" advice |
| 2 | Tool calling | The model never runs the tool; the description is what it reads to choose | ✅ | Good advice on helpful errors ("IDs look like A1"). Could add `is_error: true` on failed `tool_result`s |
| 3 | Structured output | Give a schema and you get fields back; the schema guarantees shape, not truth | ✅ | `client.messages.parse(..., output_format=Ticket)` and `r.parsed_output` match the documented Python helper. Table 3.1 ("the right shape is not the right answer") is the best line in the post |
| 4 | Context engineering | Give the model the right things and little else; context rot is real | ✅ | The prompt template (Goal / Look at / Don't touch / Rules / Done when) is worth copying as is |
| 5 | Compaction | Clear old tool results first, summarize second, start a new session for a new task | ✅ | Ran the snippet: with `keep=3`, the two oldest of five results are cleared. With `keep=0` it clears **nothing** (`r[:-0]` is empty), which is why the slide says "use 1 or more". The API now does this server-side too (context editing `clear_tool_uses_20250919`, compaction beta) |
| 6 | Memory | Memory is anything saved outside the chat and loaded next time; start with a text file | ✅ | Its "don't save" column (passwords, guesses about the user, things you can look up) is the right default. See [memsearch](./memsearch-shared-agent-memory.en.md) and [the six levels of agent memory](./ai-agent-memory-6-levels.md) for where this goes next |
| 7 | RAG (Retrieval-Augmented Generation) | Search first, then answer from what you found, and name the source | ⚠️ | The toy search only matches exact words. Running it, "Can I get a refund?" returns **nothing**, because "refund" ≠ "refunds". That's a perfect demonstration of why the slide's own exercise (test retrieval before touching the prompt) matters; see [why RAG projects fail](../concepts/why-rag-projects-fail.en.md) |
| 8 | MCP | Write a server once and any MCP app can use it | ✅ | I suspected `from mcp.server import MCPServer` was wrong, since older code imports `FastMCP`, but it's correct for MCP Python SDK 2.x (`mcp.server.__init__` exports `MCPServer`). Its "check who made it and what it can reach" row is the right warning; see [Agent, Skill and MCP](./agent-skill-and-mcp.md) |
| 9 | Skills | A `SKILL.md` folder opened only when needed; the description decides when | ✅ | The 500-line limit and lowercase-hyphen `name` match the agentskills.io spec |
| 10 | Planning | Plan first, correct the plan, then build; "unsure about" is the most useful section | ✅ | Matches Claude Code plan mode |
| 11 | Routing | Classify first, then send down the right path; unknown or urgent goes to a person | ✅ | "If you can't sort 30 requests by hand, a router can't either" is a sharp exercise; see [model routing](../model-routing/) |
| 12 | Sub-agents | A second agent with a clean context sends back only a short answer | ✅ | "About 4× tokens for one agent, about 15× for multi-agent" matches Anthropic's multi-agent research write-up. The `tools: Read, Grep, Glob` frontmatter is valid Claude Code syntax |
| 13 | Check and retry | One part writes, another checks; plain-code checks first; cap tries, then a person | ✅ | Also called evaluator-optimizer |
| 14 | The harness | Rules + tools + model + checks; fix the harness when the agent errs | ✅ | Claude Code did add AGENTS.md support in **v2.1.277** (it reads AGENTS.md when the project has no CLAUDE.md; otherwise import it with `@AGENTS.md`). Table 14.1 is the most useful table: *didn't know a rule → write it down; knew it and broke it anyway → block it in code*. See the [DeepSeek Harness series](../deepseek-harness/) and [Claude Code best practices](../claude-code/claude-code-best-practices.en.md) |
| 15 | Human approval | Pause before irreversible actions, enforced in code, with specific details | ✅ | Its warning about approval fatigue ("if you ask about everything, people just click yes") is important and often missed |
| 16 | Prompt injection | Private data + untrusted text + a way out = Simon Willison's "lethal trifecta"; remove one leg | ✅ | Ran it: `DANGER` / `ok` as stated. One extra lesson from running it: `browse_web` alone covers **two** legs (untrusted + send), so *any* private-data tool next to it is dangerous. Tag what each tool can reach, not what it's for |
| 17 | Permissions | Least privilege; Claude Code checks deny → ask → allow, and the first match wins | ✅ | Matches the docs. The caveat that Bash rules match command text and can be bypassed ("use a sandbox too") is correct and important |
| 18 | Safe retries | Retry, but make retrying idempotent with a key the payment provider also sees | ⚠️ | Correct core idea. Two gaps: it only catches `TimeoutError`, not 429 or 5xx; and the Anthropic SDK already retries twice by default (`max_retries=2`), so wrapping it in another 4-try loop multiplies attempts and wait time |
| 19 | Prompt caching | Keep the fixed part first; pay much less for it | ⚠️ | The multipliers are right for the newest models: write 1.25× (5 min) / 2× (1 h), read **0.05×** (that's Claude Opus 5.5 and Sonnet 5.5; most other models read at 0.1×), 512-token minimum (newest models; older Opus models need 1,024–4,096). The cost script prints 200,000 vs 22,000 (89% less) as stated; at 0.1× reads it would be 31,500 (84%). **`claude-opus-5-6` / "Opus 5.6, December 2026" isn't in my reference model table (cached 2026-11-03).** It may have shipped since; check `client.models.list()` before copying the model ID |
| 20 | Evals | Run each case several times and count; build cases from real failures | ✅ | "0 of 5 often means the test is broken" is good practical advice; 20–50 tasks from real failures matches Anthropic's evals guidance |

**No claim was outright wrong.** The weak points are edge-case handling in the code and one model ID I couldn't confirm.

---

## 4. Code issues worth fixing before you copy it

### 4.1 The agent loop (slide 1) swallows non-tool stop reasons

```python
if r.stop_reason != "tool_use":
    return "".join(b.text for b in r.content if b.type == "text")
```

On current models this also triggers on `refusal` (safety classifier declined), `max_tokens` (cut off mid-answer) and `pause_turn` (a server tool paused and wants the turn continued). All three come back as if they were a finished answer. Branch explicitly:

```python
if r.stop_reason == "tool_use":
    ...                                   # run tools, continue
elif r.stop_reason == "pause_turn":
    continue                              # resend to let the server tool finish
elif r.stop_reason in ("refusal", "max_tokens"):
    raise RuntimeError(f"stopped early: {r.stop_reason}")
else:                                     # end_turn
    return "".join(b.text for b in r.content if b.type == "text")
```

Also: Claude Opus 5.5 defaults to **medium** effort. For agent work, set `output_config={"effort": "high"}` (or `xhigh` for coding) rather than relying on the default.

### 4.2 Retries stack (slide 18)

The SDK retries 408/409/429/5xx and connection errors twice by default. A hand-written `retry(fn, tries=4)` around it means up to 12 attempts. Pick one layer: either set `max_retries` on the client, or set it to 0 and own the retry loop. Keep the idempotency key either way; that's the part that actually protects the user.

### 4.3 Toy search (slide 7)

As the run shows, exact-word matching misses plurals and synonyms. The slide says "for real use, swap search() for a keyword index, embeddings or both", and both is the right answer: hybrid BM25 (Best Matching 25) + vector search, as covered in the [memsearch article's RRF (Reciprocal Rank Fusion) section](./memsearch-shared-agent-memory.en.md#41-how-rrf-merges-the-two-result-lists).

---

## 5. What a 2027 list should add

| Missing concept | Why it matters |
|---|---|
| **Observability / tracing** | You can't fix (slide 14) or evaluate (slide 20) what you can't see. Log every model call, tool call, token count and stop reason, e.g. with OpenTelemetry spans |
| **Cost and latency budgets** | Slide 12 warns sub-agents cost 4–15× tokens, but nothing caps spend per task. Task budgets, `max_turns` and per-run cost limits belong in the harness |
| **Model and effort selection** | Choosing a model tier and effort level per route is now a bigger cost lever than prompt wording; slide 11 hints at it ("easy ones go to a cheaper model") but doesn't cover effort |
| **Durable state / resumability** | Long-running agents crash, time out and get interrupted. Checkpointing (slide 10's PLAN.md is a start) and resumable sessions are a real design concern |
| **Streaming** | Large `max_tokens` requests need streaming to avoid HTTP timeouts, and users need progress |
| **Sandboxing as a first-class concept** | Slide 17 mentions containers in one table row. Given slide 16, an isolated execution environment deserves its own slide |
| **Hosted agent platforms** | Managed agent services (hosted loop + sandbox) change what you build yourself versus configure; the post assumes you write the loop |

---

## 6. How it maps to this knowledge base

| Post concept | Where it's covered here |
|---|---|
| 4–7 Context, compaction, memory, RAG | [The six levels of agent memory](./ai-agent-memory-6-levels.md) · [memsearch in depth](./memsearch-shared-agent-memory.en.md) · [Why RAG projects fail](../concepts/why-rag-projects-fail.en.md) |
| 8–9 MCP, Skills | [Agent, Skill and MCP](./agent-skill-and-mcp.md) · [Claude skills](../claude-code/claude-skill.md) |
| 11 Routing | [Model routing](../model-routing/) |
| 14 Harness | [DeepSeek Harness series](../deepseek-harness/) · [Claude Code best practices](../claude-code/claude-code-best-practices.en.md) |
| 10, 12, 17 Planning, sub-agents, permissions | [Claude Code best practices](../claude-code/claude-code-best-practices.en.md) |
| 1, 10–13 Loop and control flow | [From prompts to graphs: agent / loop / graph (in Chinese)](../claude-code/agent-loops-graphs.zh.md) |
| §5 Observability (missing from the post) | [OpenTelemetry mechanics (in Chinese)](../../devops/observability/opentelemetry-mechanics.zh.md) |

Gaps in this knowledge base the post exposes: **prompt injection / the lethal trifecta (16)**, **idempotent retries for agents (18)** and **evals (20)** have no dedicated article yet. Those three would be the most valuable additions.

---

## 7. Conclusion

- **Worth sharing and worth working through**, especially the exercises. The strongest slides are 3 (shape ≠ truth), 4 (the prompt template), 14 (fix the harness), 15–17 (safety in code) and 20 (evals from real failures).
- **Before copying the code**: handle every `stop_reason` in the loop, don't stack retries on top of the SDK's own, confirm the model ID exists with `client.models.list()`, and set effort explicitly.
- **Read it as fundamentals, not a 2027 forecast**, and add observability, budgets and model/effort selection to complete the picture.

---

## Sources

- The post: [x.com/AparnaSoneja/status/2138312441100689835](https://x.com/AparnaSoneja/status/2138312441100689835)
- MCP Python SDK: [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) (`src/mcp/server/__init__.py`, v2.4.1)
- Claude Code changelog: [anthropics/claude-code CHANGELOG.md](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md) (AGENTS.md support in 2.1.277)
- Prompt caching, structured outputs, stop reasons, model IDs: Claude API documentation ([platform.claude.com/docs](https://platform.claude.com/docs))
- Simon Willison, [The lethal trifecta for AI agents](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/), June 2025
- Anthropic, [How we built our multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)
- Anthropic, [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- Lewis et al., [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401), 2020
