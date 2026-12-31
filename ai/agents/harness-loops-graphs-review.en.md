# "Harness, Loops and Graphs": What the Viral Agent-Architecture Post Says, and What's Worth Keeping

> **Post**: [Harness, Loops and Graphs: How to Build AI Agents That Actually Finish the Job (full guide)](https://x.com/thedelost/status/2130631025994629299), an X long-form Article posted by @thedelost on 2026-12-09.
> **Reach when reviewed** (2026-12-31): ~10.2M views, 3.3k likes, **14.4k bookmarks**. A bookmark rate over 4× the like rate marks it as reference material people mean to come back to.
> **How it was read**: full article text (~22k characters) and all code blocks, via the public fxtwitter API (the 8 embedded diagrams illustrate the text and were not analysed separately). The loop and verification ideas were turned into a runnable demo, [`harness_loop_demo.py`](./harness_loop_demo.py), to check they hold up.
> **Related**: [From prompts to graphs (in Chinese)](../claude-code/agent-loops-graphs.zh.md) covers the same three-layer idea from a different source (a summary of Boris Cherny's views); [the 20-concepts review](./ai-agent-concepts-20-review.en.md) covers the broader fundamentals.

---

## 1. What the post describes

One sentence: **stop trying to make the agent smarter; build the system around it so it can tell when its own work isn't ready yet.**

It opens with a thought experiment. Two agents with the same model, prompt and documents write the same research report. One returns a convincing report with three invented citations. The other finds its unsupported claims, retrieves missing evidence and repairs the draft. The difference is the architecture around the model, which the post splits into three responsibilities:

| Layer | Question it answers | Owns |
|---|---|---|
| **Harness** | What resources and powers does the agent have? | The execution environment: tools, permissions, state, boundaries |
| **Loop** | What happens when the first attempt isn't good enough? | Repeated attempts, feedback, and termination |
| **Graph** | How does one piece of work become the input to another? | Dependencies, branching, and the workflow's lifecycle |

It stresses that these are **responsibilities, not libraries**: one Python script can implement all three, a framework can hide them behind one API, but "the responsibilities do not disappear".

```mermaid
flowchart LR
    Q["Research question"] --> D["discover<br/>(supporting evidence)"]
    Q --> C["challenge<br/>(counter-evidence)"]
    D --> S["synthesize"]
    C --> S
    S --> V{"verify"}
    V -->|defects| R["repair loop<br/>max 3 attempts"]
    R --> V
    V -->|passed| H["human approval"]
    V -->|blocked or exhausted| E["escalate"]
```

The running example is a research agent that writes a brief from an approved document collection, built up section by section.

---

## 2. The ideas, section by section

### 2.1 Harness: "design the world before the worker"

- **A run contract.** Before any work starts, write down the task, inputs, allowed sources, output location, *required* properties ("cite evidence for factual claims", "disclose unresolved contradictions"), *forbidden* actions ("publish externally", "modify source documents") and limits (3 attempts, 40 tool calls). The payoff: **"the agent no longer invents its own definition of done."**
- **Narrow tools.** Instead of a shell, expose workflow-shaped operations: `search_corpus`, `read_passage(source_id, start, end)`, `save_artifact`, `validate_citations`. Return stable IDs and passage boundaries; return structured errors so the worker has a recovery path. A shell is allowed, but "additional power should be an explicit decision, not the default."
- **State outside the conversation.** "A transcript is useful evidence of how a run unfolded. It is a terrible database for the current state." Persist a small state record (`phase`, `draft_version`, `evidence_ids`, `unresolved_claims`, `attempts_remaining`) so a restart loads the contract, artifacts and open work instead of rereading thirty pages of chat.
- **Permissions outside the prompt.** "A sentence saying 'never publish' is helpful guidance. It is not access control." The worker shouldn't hold a publishing credential at all; retrieved text is data even when it looks like an instruction.

### 2.2 Loop: "make failure useful"

- **Feedback is a work order.** Not "write a better brief", but a structured verdict: `{"verdict": "repair", "defects": [{"claim": "claim-04", "code": "MISSING_SOURCE", "action": "retrieve evidence or remove claim"}]}`. Otherwise "you are paying for variations of the same answer."
- **Three terminal states**, and only one of them is success:

  | State | Meaning |
  |---|---|
  | **Accepted** | Required evidence and checks are present |
  | **Blocked** | The next useful step needs access, information or authorization the agent doesn't have; it may be *correctly* refusing to invent |
  | **Exhausted** | Progress stalled, or the run hit its time, tool or cost limit; it may need a narrower task, not another try |

- **Three rules in the controller**: the producer doesn't decide it's finished; previous work carries into the next attempt; and running out of attempts never turns the last output into an accepted result.
- **Measure progress, not movement.** Track unresolved defects across attempts; a *changed* artifact isn't necessarily an *improved* one. If the same defect comes back twice with no new evidence, stop and change strategy: narrower search, another source, or escalate. "Do not reward the loop for being busy."

### 2.3 Graph: "stop asking one agent to do everything"

- **A node is a bounded operation; an edge is a dependency.** The design question for each node: "What information must exist before this operation becomes valid?" A node can be an agent, a script, a query, a human decision or a whole loop.
- **An edge is an information contract.** Define what a node *produces* (typed packets: `sourceId`, `passage`, `locator`, `claim`, `limitations`), pass artifact references rather than transcripts, and keep transcripts only for debugging. That gives smaller contexts and swappable workers.
- **Parallelism is not automatically an optimization.** Run nodes concurrently only when their inputs are ready and their outputs don't collide; if the second needs the first's result, running them in parallel "is speculation". Every worker adds setup, coordination and verification cost.

### 2.4 The return path: where graphs become production systems

- **Invalidate selectively.** If one branch returns stale evidence, invalidate that branch and everything downstream of it, not the whole run. The post compares this to incremental builds.
- **Verify versions, not green ticks.** Record which input versions each artifact was built from; a verifier must check *the current artifact with its current inputs*, otherwise "you can approve a document that has never actually passed verification."
- **Make retries safe.** Separate preparation from external commitment; give external actions unique IDs and use idempotency where the destination supports it; if you can't tell whether a consequential action succeeded, *reconcile before retrying*.

### 2.5 Operating it

- **Debug the layer that owns the failure**, not the model. Its failure → layer table is the most reusable artifact in the post:

  | Failure | Layer to investigate |
  |---|---|
  | Wrong document collection | Harness: resource scope |
  | Fabricated citations | Harness + loop: validation |
  | Identical failures repeating | Loop: feedback and progress |
  | Premature synthesis | Graph: dependencies |
  | Correct branches reset | Graph: invalidation policy |
  | Unauthorized action | Harness: permissions |
  | Exhausted run marked successful | Loop: terminal states |
  | Outdated verification result | Graph: artifact versioning |

- **Open the trace before touching the prompt**: which contract loaded, which input versions, what the model requested vs what actually ran, why the controller continued or stopped. "You should be able to answer those questions without asking the agent what it remembers."
- **Evaluate the workflow**, with a regression suite that includes contradictory sources, insufficient evidence, malformed references and a simulated tool failure. Measure **cost per accepted artifact**, not per call ("a cheaper model that needs five unsuccessful retries can make the full workflow more expensive"), and **false rejections as well as false acceptances**.
- **Build order**: one repeated task with a usable definition of done → smallest tool set → collect real failures and write validators → bounded repair loop → split into nodes only where there are real dependencies → scheduling and approval gates last. "A graph scales the behavior of the nodes inside it. If those nodes cannot distinguish a valid result from an invalid one, the graph will scale uncertainty."

---

## 3. Assessment

### 3.1 What's genuinely good

- **It's correct, and it's the mainstream view among people who build agents.** The three-layer split, permissions in code, state outside the transcript and evals on your own workload all match what Anthropic's agent guidance, Claude Code's design and this repo's [DeepSeek Harness series](../deepseek-harness/) say. Nothing in it is wrong.
- **Several ideas are sharper than the usual telling:**
  1. **Three terminal states.** Most agent loops have two outcomes (done / gave up) and quietly return the last draft on "gave up". Naming *blocked* as a legitimate, even desirable outcome is the single most useful idea here.
  2. **Stall detection on defects, not attempts.** Ending a loop when the *same defect repeats* is cheaper and more honest than burning the whole attempt budget.
  3. **Version-aware verification.** Very few agent write-ups mention that a pass recorded against an earlier draft can approve a later, never-checked one. It's a real bug in pipelines that cache verdicts.
  4. **The failure → layer table.** A concrete debugging map instead of "try a better model".
  5. **Cost per accepted artifact** and **false rejections** as metrics. Both correct the most common evaluation mistakes.

### 3.2 Caveats

- **It's a funnel for a course.** The article links `agentlayers.site` three times. It was posted by @thedelost but asks readers to "follow me @hanakoxbt", which suggests ghostwritten or shared promotional content. That doesn't make the ideas wrong, but treat the 10M views as a measure of distribution, not authority.
- **No sources, no data.** Unlike the [20-concepts post](./ai-agent-concepts-20-review.en.md), it cites nothing and shows no measurements. The claims are reasonable engineering judgment, not evidence.
- **The code is pseudocode by its own admission** ("implementation-shaped pseudocode"). `harness.generate`, `runtime.repair_until_valid` and the rest are left to you. The demo in §4 fills in the loop and verification parts.
- **The hard part is waved past.** It notes that checking a citation *exists* is mechanical, while checking it *supports the claim* "needs a separate evaluation step". That second step, an LLM-as-judge or a human, is where most real systems struggle, and the post doesn't cover how to make it reliable.
- **It assumes a verifiable output.** Research briefs with citations are a friendly example: defects are discrete and checkable. For outputs with no mechanical checks (strategy memos, UX copy), the loop has much less to work with.
- **It's tool-agnostic to a fault.** No mention of existing runtimes that already provide much of this (durable workflow engines, graph frameworks, Claude Code hooks and sub-agents, managed agent platforms), so a reader may rebuild what they could adopt.

---

## 4. Proof that the core ideas work: a runnable demo

[`harness_loop_demo.py`](./harness_loop_demo.py) implements the post's `run_worker` with a real verifier (do cited passages exist in the corpus?), a fake worker that can or can't repair particular claims, stall detection on repeated defect sets, and a version-aware approval check. No model or API key needed:

```bash
python3 harness_loop_demo.py
```

```
fixable  -> ready version 2
one stuck -> exhausted stalled ['claim-09']
no access -> blocked
v2 with v1 inputs: True
v2 after supporting->v2: False
v3 never verified: False
```

What it shows:

- **Fixable defects** are repaired from a structured work order, accepted on the second version.
- **An unfixable defect** ends as `exhausted / stalled` as soon as the same defect set repeats; with `max_attempts=10` it would still stop at attempt 3 instead of spending all 10.
- **Missing access** ends as `blocked`, not as a fabricated answer.
- **Version-aware approval**: a pass recorded for `brief-v2` with `v1` inputs stops counting once an input moves to `v2`, and `brief-v3` (never verified) can't be approved at all.

One refinement over the post's pseudocode: its `run_worker` relies on the evaluator to set a `stalled` flag. The demo computes it in the controller from the defect history instead, which keeps the "measure progress" rule out of the model's hands, in line with the post's own principle that the producer shouldn't judge itself.

---

## 5. What to take away

**Yes, there's something meaningful to learn here**, mostly as design checklists:

1. **Write a run contract before the prompt**: required, forbidden, limits, output location. It's the definition of done the verifier checks against.
2. **Give every loop three exits**: accepted, blocked, exhausted. Never let "out of attempts" return the last draft as if it passed.
3. **Feed back defects, not encouragement**: claim ID, error code, required action. Stop when the same defect repeats.
4. **Store state in files, not the transcript**: phase, versions, open defects, remaining budget. That's also what makes a run resumable and inspectable.
5. **Record input versions on every verdict**, and invalidate downstream artifacts when an input changes.
6. **Split into a graph only for real dependencies**, independent branches or distinct context needs, not to have more agents.
7. **When it fails, ask which layer broke an invariant** (use the table in §2.5) before changing model or prompt.
8. **Judge cost per accepted result, and count false rejections too.**

How it fits with what's already in this knowledge base:

| Idea from the post | Where it connects here |
|---|---|
| Harness owns tools, permissions, state | [DeepSeek Harness series](../deepseek-harness/) · [Claude Code best practices](../claude-code/claude-code-best-practices.en.md) |
| Agent / loop / graph evolution | [From prompts to graphs (in Chinese)](../claude-code/agent-loops-graphs.zh.md) |
| State outside the conversation, memory | [The six levels of agent memory](./ai-agent-memory-6-levels.md) · [memsearch in depth](./memsearch-shared-agent-memory.en.md) |
| Open the trace first | [OpenTelemetry mechanics (in Chinese)](../../devops/observability/opentelemetry-mechanics.zh.md) |
| Safe retries, permissions, evals | [The 20-concepts review](./ai-agent-concepts-20-review.en.md), slides 15–20 |

---

## Sources

- The post: [x.com/thedelost/status/2130631025994629299](https://x.com/thedelost/status/2130631025994629299) (X Article id 2130589683679690753)
- Anthropic, [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) (the evaluator-optimizer and orchestrator-worker patterns the post's loop and graph correspond to)
