# The Trust Pyramid and the "Software Factory": Lauren Tan on Getting Agent Code You Can Merge

> **Source videos (two)**:
> 1. [All Code Is Slop (Except Mine) - Lauren Tan, SpaceXSI](https://www.youtube.com/watch?v=O_zcc6Xl12g) (YouTube · AI Engineer · ~16-minute talk) → Bilibili [BV1aZ15zfEYv](https://www.bilibili.com/video/BV1aZ15zfEYv)
> 2. [Software factories, the future of engineering, and mindset with Lauren Tan](https://www.youtube.com/watch?v=7_kbBlaCQ9k) (YouTube · Matt Palmer · 1:32:41 livestream, recorded 2026-12-09) → Bilibili [BV1Jy2azxEEa](https://www.bilibili.com/video/BV1Jy2azxEEa)
> **Speakers**: Lauren Tan (@poteto, works on Grokbot at SpaceXSI), with host Matt Palmer in the second video. The auto-captions spell the product several ways (Grokbot, Graphbot, Growth Bot...); this article uses Grokbot throughout. Grok Build is the coding-agent product "formerly known as Cursor", in the speakers' words.
> **What this article does**: merges the method from the talk (the trust pyramid) with the livestream's take on software factories, ordered as quality first, automation second. Numbers and examples are kept; banter is dropped.
> **中文版**：[信任金字塔与「软件工厂」](./trust-pyramid-and-software-factory.zh.md)

---

## Abbreviations

| Abbreviation | Full name |
|---|---|
| PR | Pull Request |
| CI | Continuous Integration |
| API | Application Programming Interface |
| TLA+ | Temporal Logic of Actions (Plus) |
| CLI | Command-Line Interface |
| LLM | Large Language Model |
| GC | Garbage Collection |

---

## 1. The short version

1. **The core idea is trust, not factories.** Not blind trust, but investing in the agent's environment so you have reason to believe it does the right thing by default. It took Lauren six months to get there. After that she merged about 3,000 PRs to production in one month, many of them while she slept.
2. **The trust pyramid is inverted.** The top layers (the code base, static analysis) are deterministic and cheap; the bottom layers (prose rules, human review) are expensive. **Every time you correct an agent, turn the correction into a deterministic check** rather than another line in `AGENTS.md`.
3. **A software factory is a trigger plus a loop.** An event (email, crash, cron, webhook) starts an agent loop. **The loop has to be high-trust first.** Automating a loop that produces slop just produces more slop, faster.
4. **No product, no factory.** Ship something and get real feedback first. The factory is a by-product of improving the product, not the product.

---

## 2. The inverted trust pyramid

```mermaid
flowchart TB
    A["Code base<br/>(API design, architecture, refactoring)"] --> B["Static analysis<br/>(lint, types, compilers, tests, CI)"]
    B --> C["Verification<br/>(runtime, formal)"]
    C --> D["Prose<br/>(rules, skills, AGENTS.md)"]
    D --> E["Human review"]
```

The top layers are deterministic, cheap and enforceable. The bottom two are what Lauren labels "hella expensive".

| Layer | Examples | Why it sits here |
|---|---|---|
| Code base | Good API design, architectural constraints, directory conventions | Agents generate output from input, and the code base is the largest input |
| Static analysis | Lint rules, type systems, dependency-graph checks | Zero token cost, runs in CI, applies to every contributor |
| Verification | Runtime checks, TLA+ model checking, Lean proofs, property tests | Finds bugs and checks whether the agent understood your intent |
| Prose | Rules, skills, `AGENTS.md` | For things that genuinely need judgment |
| Human review | A person reading code | Most expensive: hourly salary times review time usually dwarfs token cost |

### 2.1 Why prose is expensive

- **Every session pays for it.** The harness injects `AGENTS.md` and the concatenated descriptions of every skill at the start of each conversation. With enough skills you are at 10% of the context window before typing anything, and so is everyone else working in the repo.
- **Proving a rule helps requires evals.** The usual method is LLM-as-a-judge: run the agent with the skill, have another agent score the transcript against a rubric. You should rerun it for every new model, which costs more tokens.
- **Prose can't be enforced.** The agent may skip it; a colleague may not have the skill installed. A lint rule always runs in CI.

> From the livestream: if you keep needing a skill to get consistent output, turn it into a script or a template generator. This works for non-coding work too, such as slide decks with a fixed format.

---

## 3. Layer one: tend the code base like a garden

Code used to arrive a few PRs at a time (in 2024 Lauren reviewed her colleagues' three PRs a day); now it is more like 300, a continuous, almost organic stream. **Your code base and its constraints are the concrete foundation the new code grows around**, and engineering looks more and more like gardening.

The corollary: **bad patterns get copied.** Workarounds, anti-patterns, deprecated code and tech debt all look like "the established way" to the next agent, and they spread like weeds. Keep the code base clean so agents copy the good stuff.

Her team built a client framework for Grokbot called Dune ("Next.js for Electron apps"). It is technically unremarkable; what matters is the constraints encoded in it:

| Problem | What they did | Result |
|---|---|---|
| React `useEffect` takes a lot of nuance to use well, and agents misuse it | Banned in product code; allowed only inside Dune's own APIs | The problem is categorically gone from review |
| Agents imported main-thread code into the renderer, causing long tasks and jank (seen at Cursor) | Top-level directories named `electron-renderer` and `electron-main`; the dependency analyzer and lint forbid imports between them | The directory structure carries the context |
| Agents patched over an architecture clash (VS Code's imperative style vs React's declarative style) with `setTimeout` / `requestAnimationFrame` timers | Fix the architecture; lint errors tell the agent to fix the root cause | Avoids the GC churn from rapidly created and destroyed timers |
| Agents use comments, docs and rules to justify not doing the right thing, or treat one small correction as an unbreakable law | 99% of comments banned | Comments go stale, humans don't read them, they can't be enforced, and they give agents an escape hatch |

The principle: **each correction becomes either a deterministic check or a change to the API or architecture that removes the problem.** Do this enough and there is less to look at in review, until there is nothing left and agents can merge most of their own PRs.

---

## 4. Verification turns review into checking evidence

Their code review has shrunk to looking at **verification artifacts**: videos, screenshots, diagrams, formal results.

- **Runtime verification.** The agent runs the code itself, with the same debugging tools a human uses (e.g. the Chrome DevTools Protocol). The skill includes a **feature map**, a user's-eye site map of every feature, so "the thingy in the left sidebar" needs no guessing. Custom CLIs inside the skill give the agent the same driver every time, which saves tokens and is testable.
- **Formal verification.** TLA+ model-checks major flows such as notifications across devices and platforms; Lean proves their custom virtualization library doesn't flicker or jitter. It has found real bugs, but she is clear it is **not a silver bullet**, just another layer.
- **UI property testing** with Bombadil, from Antithesis. The runner clicks randomly, types random characters very fast and tries every shortcut, covering edge cases far more exhaustively than a person or agent poking around.
- **Statecharts.** A skill in her pstack plugin draws the user-facing state machine, which is easier to review alongside videos and screenshots than code.

She cites a developer who, six months earlier, couldn't trust agents because subtle bugs kept getting merged, and now spends 70% of daily tokens on verification. Lauren's own usage looks similar. None of these techniques is new; they were just too expensive before. "We are entering a golden age of software testing and verification." Matt rephrased Eric S. Raymond: given enough tokens, all bugs are shallow.

---

## 5. The payoff: velocity without chaos

Numbers from the talk for the Grokbot team:

| Metric | Value |
|---|---|
| PRs shipped to production last month | ~11,000 |
| Stable release cadence | About once a day |
| People with at least one PR in October | ~227, including many low-context drive-by contributors |
| Revert rate | Down in relative terms, steady around 0.5% |
| Performance | Startup, typing, opening and switching chats all faster than at launch (still an Electron app) |

On every release cut, Grokbot spins up a coding project that fuzzes the whole build: it boots the production build in a VM, uses it like a real user, opens a fix PR for each bug and auto-merges it. That only works because PRs in this code base tend to be good by default.

---

## 6. What a software factory actually is

### 6.1 Why she dislikes the word

Lauren isn't against the concept, just the term. It is vague enough to mean anything, which makes it sound mysterious, like something you have to buy. She prefers to call it what it is: **automation**.

### 6.2 Low-trust loop vs high-trust loop

```mermaid
flowchart LR
    subgraph low["Low-trust loop (don't automate)"]
        L1["Agent writes<br/>mediocre code"] --> L2["Human runs it,<br/>clicks, reviews"]
        L2 --> L3["Human finds issues,<br/>prompts again"]
        L3 --> L1
    end
    subgraph high["High-trust loop (automate)"]
        T["Trigger<br/>email / crash / cron / webhook"] --> H1["Agent writes code in<br/>a well-kept code base"]
        H1 --> H2["Agent verifies<br/>its own work"]
        H2 --> H3["Auto-merge /<br/>human spot check"]
    end
```

In the low-trust loop the human is the bottleneck. Automating only the "write code" step gets you a thousand bad PRs to review and a pile of wasted tokens. Her recurring analogy: if your factory makes terrible T-shirts, throughput isn't the problem. Fix quality first.

The readiness test: when a project is "prompt a little, walk away, the agent merges its own PR," the inner loop is high-trust. That is when you add triggers.

### 6.3 Trigger examples

- Matt wired iOS crash events through a webhook to an agent with debugging skills for the app, so crashes can in principle repair themselves.
- He also uses Cloudflare rules on sensitive paths: unusual traffic (bots hitting certain endpoints) triggers a cloud agent that reads the observability logs and checks coverage.
- Lauren generalizes observability beyond engineering: it is just monitors and alerts. Her example is a car repair shop that records when a customer walks in, reaches the counter, explains the problem, gets a diagnosis and a fix. Once that is in a system, a bot can send a daily dashboard and flag the step that slowed down.

### 6.4 Developer experience is agent experience

Matt maps the classic developer-experience trio (flow state, feedback loops, cognitive load) onto agents: **give the agent the tools you have** (logs, database insights, tests, formal verification) so it can make progress without asking you. A pstack principle is "never block the human". Both prefer running everything as cloud agents: they keep working when the laptop is closed and aren't limited by battery or local disk (worktrees take space).

---

## 7. Mindset: no product, no factory

The second half of the livestream is really about learning and making things, and it follows from the factory argument:

- **The beginner trap**: the friend who buys a $5,000 tennis racket on day one, or spends a week researching microphones instead of recording. "You haven't shipped anything and yet you want a software factory? What does it produce? Nothing."
- **Do things that don't scale** (Paul Graham). Collecting feedback by hand and asking your agent to fix it is already a manual product factory. Automate when you are drowning in real feedback and velocity is the bottleneck.
- **Feedback loops set learning speed.** You learn a bicycle in days because feedback is instant; a college course tells you months later, at the exam. Matt won an office cappuccino contest by buying a home machine and making one every day to shorten the cycle.
- **Taste comes from making lots of mistakes.** They read Ira Glass on "the gap": your taste is good before your work is, which is why your work disappoints you. The way through is a lot of work.
- **Vocabulary limits what you can prompt.** If you have never built a framework, you don't know the terms to describe what you want. Agents can teach you the terms.
- **Ship at 85%**, and let intrinsic motivation carry you until the extrinsic rewards show up.

---

## 8. A checklist you can use

1. Before correcting an agent again, ask whether this can be a lint rule, a type constraint or an API change.
2. Ban easy-to-misuse APIs (like `useEffect`) in product code; allow them only inside a wrapper layer.
3. Express boundaries (main vs renderer process) in the directory structure and enforce them with dependency analysis.
4. Write fewer comments, and don't let agents use comments to justify workarounds.
5. Give agents a feature map and tools to run, screenshot and record the app, so review becomes checking evidence.
6. Audit your rules and skills: which can become scripts or templates? Drop the ones no eval shows to help.
7. Add webhooks and cron triggers only after "prompt and walk away" works.

---

## Closing

Lauren's argument fits in one line: **quality before throughput.** A software factory is just a trustworthy loop with a trigger attached. What makes the loop trustworthy is old-fashioned software engineering (the code base, static analysis, verification), which agents have made cheap enough to do properly.

---

*References*

- *Eric S. Raymond, The Cathedral and the Bazaar, "Linus's law": "Given enough eyeballs, all bugs are shallow."*
- *Ira Glass on "the gap"*
- *Paul Graham, "Do Things that Don't Scale", 2013*
- *Julia Cameron, The Artist's Way (recommended by Matt)*
- *Related in this repo: [The Claude Code team on the future of programming](../claude-code/claude-code-team-on-future-of-programming.en.md) (same point about verification first), [harness, loops and graphs](./harness-loops-graphs-review.en.md)*
