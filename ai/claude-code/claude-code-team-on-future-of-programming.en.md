# The Claude Code Team on the Future of Programming: From Writing Code to Specifying Properties

> **Source video**: [Anthropic, Claude, Claude Code, AI Agents & the Future of Programming | Lex Fridman Podcast #507](https://www.youtube.com/watch?v=Ghu6Od2nCuA) (YouTube · Lex Fridman · 2:33:48)
> **Bilibili repost**: [BV1QAUmzxE4M](https://www.bilibili.com/video/BV1QAUmzxE4M) (English captions burned in)
> **Guests**: Boris Cherny (leads Claude Code) and Katelyn Lesse (leads Claude Platform Engineering). Names are spelled as in the auto-generated captions; "Lesse" has not been checked against an official source.
> **What this article does**: reorganizes a two-and-a-half-hour conversation by theme, keeping the engineering detail (numbers, practices, mistakes) and dropping the small talk. Each section ends with a takeaway. Quoted lines are paraphrases, not verbatim quotes.
> **中文版**：[Claude Code 团队谈编程的未来](./claude-code-team-on-future-of-programming.zh.md)

---

## Abbreviations

| Abbreviation | Full name |
|---|---|
| IDE | Integrated Development Environment |
| API | Application Programming Interface |
| MCP | Model Context Protocol |
| CI | Continuous Integration |
| RAG | Retrieval-Augmented Generation |
| UX | User Experience |
| FPGA | Field-Programmable Gate Array |
| AGI | Artificial General Intelligence |

---

## 1. The short version

1. **Claude writes 100% of Claude Code's code, and has for about a year.** The turning point was Opus 4.5 in November 2025. By around February 2026, Boris judged Claude's code to be generally better than what he would have written.
2. **The engineer's job moved up one level**: from writing source code to stating the properties and invariants a system must satisfy. Code review and the merge decision are fully automated. Maintenance and performance work are on the way. Coming up with new features is still human work.
3. **The Bitter Lesson keeps showing up at the product layer.** Every model upgrade deletes scaffolding: system prompt text, tools, plan mode, the vector index for code search. Text files plus grep beat the elegant design.
4. **Multi-agent systems mostly buy speed, not intelligence.** The intelligence gain comes from spending more tokens and from isolated context windows. Use many agents when the problem is broad and parallelizable.
5. **Safety is defense in depth**: alignment, real-time classifiers, infrastructure guardrails, then monitoring with kill switches. Permission approval goes to auto mode, where another Claude decides, and it beats a human clicking "yes".

```mermaid
flowchart LR
    A["Circuits"] --> B["Punch cards"]
    B --> C["Assembly"]
    C --> D["High-level languages<br/>(programs ~half as long)"]
    D --> E["Agents + prompts<br/>(5-10x shorter again)"]
    E --> F["Specifying properties<br/>(invariants, edge cases)"]
```

> **Takeaway**: "Will AI replace programmers?" is less useful than "which rung of the abstraction ladder is my work on, and what is the next one?"

---

## 2. Programming has always meant moving up a layer

Asked whether he misses hand-writing code, Boris gave a short history:

- **Programs used to live in circuitry.** A new program meant a new machine. People noticed that part of the wiring repeated and part changed every time, so they encoded the changing part. That was the punch card, borrowed from 19th-century looms that wove patterns from punched cards. His grandfather programmed punch cards in the Soviet Union.
- **Software, assembly, compilers.** Each step brought the same worry: we are moving away from the machine, and it is less efficient. The worry was correct. The step was still worth it because far more software, and far more programmers, became possible.
- **A small experiment.** He had Claude write the same calculator and a few games in about 30 languages from different eras. From COBOL and Fortran to Java, Python and Haskell, program length barely changed. There were really three jumps: machine code, then high-level languages (about half the length), then agent prompts (five to ten times shorter).

On the sense of loss, both guests said there is room to grieve and room to be excited, and both are true. The team has an engineer who still writes C++ by hand on weekends, and another, who worked on the design of C++ itself, who went all in on agent swarms. Boris's own bottleneck used to be typing speed (he types with two fingers). Now it is how many ideas he can come up with.

> **Takeaway**: seen against 70 years of abstraction, this change is less alarming. The cost of moving away from the machine is real, though, which is why "understand one layer below" comes up again later.

---

## 3. How Anthropic engineers work today

### 3.1 Interfaces

| Interface | Share of Boris's coding | Why |
|---|---|---|
| Projects in the Claude Code desktop app | ~90% | One Claude fans work out to other Claudes, so he doesn't manage parallel sessions |
| Tagging Claude in Slack | ~10% | Feels like a coworker: proactive, with memory and tools |
| Voice | A lot | Talking into his phone while walking; on a three-hour drive to Yosemite, Claude queried data, read code and built prototypes while they talked |

Katelyn described a bigger shift: **much of her interaction is now responding to Claudes that come to her.** Persistent agents work on their own and ask a human only when they need an answer or an approval, and often the Claude asking is someone else's.

### 3.2 Prompts got vaguer, and that's fine

Prompts went from "fix this test" to "keep the code base healthy, and keep doing it". Boris rarely uses plan mode or detailed specs now. To get to the recording, he told Claude to sort out the trip. It found the Slack DMs and the calendar invite, booked his flight, booked the hotel Katelyn was staying at, and put it all on his calendar.

### 3.3 Fragmented attention is a product design problem

Early Claude Code ran in a terminal and needed constant attention. People opened a second session while waiting, then a third, until by the sixth the first needed them again. Boris compared it to scrolling TikTok and said the team had designed that experience by accident. Projects and Slack tagging are part of the fix: you talk to the Project one level up, it coordinates the Claudes below, and it only surfaces what needs you.

```mermaid
flowchart TB
    H["Engineer"] <--> P["Project (an app or area of work)"]
    P --> A1["Claude: implement"]
    P --> A2["Claude: review"]
    P --> A3["Claude: security scan"]
    P --> A4["Claude: privacy scan"]
    A1 <-.-> A2
    P -. surfaces only<br/>what needs a human .-> H
```

### 3.4 From idea to merged change

Boris once praised a new feature in an internal feedback channel, and a colleague replied that he had built it himself. The night before, he had mumbled a request to his bot. Claude wrote it, another Claude reviewed it, others scanned it for security and privacy, it passed, merged, and showed up in the employee build the next day. He said this is now fairly typical.

### 3.5 Output and reliability

- Fully automated: code review, and the decision whether a reviewed change should land.
- Being automated: maintenance (bugs, performance, reliability) and optimization.
- Not automated: building new features, which is the most fun part and the part the model was worst at.
- Boris's estimate: one Anthropic engineer now does the work of 10 to 100 engineers from a couple of years ago. Internal code volume is up about 10x since the start of the year, **while incidents are down**.
- A five-person team may run 10 to 20 roadmap projects at once. Wall-clock steps such as a staged rollout (1% for a day, then ramp) did not get faster.

> **Takeaway**: automate the steps that have a clear pass/fail bar first (review, merge, regression), and keep people on decisions without a right answer.

---

## 4. "I don't read the code" depends on verification that beats humans

Boris stopped reading code about six months ago and thinks most programmers he knows have too. Lex pushed back: this isn't YOLO.

- **The precondition is that verification outperforms a human.** Before code ships, systems check it against every past incident and bug. Privacy, security and reliability each have their own system. The team rule: **once an automated system outperforms a human engineer, it becomes the default.**
- **Katelyn's platform team rarely reads code line by line either.** They go deep in two cases: genuinely new problems, such as a new agent identity standard they worked on, and cases where the model gets stuck on a hard technical issue.
- **Engineers now write properties**: edge cases, invariants, what must always or never happen. Boris mentioned having Claude write Lean proofs of program properties, and expects even that scaffolding to be bitter-lessoned away eventually.

> **Takeaway**: not reading the code is earned. Without regression tests, static analysis and an incident knowledge base, it is just not reading the code.

---

## 5. The Bitter Lesson: keep deleting scaffolding

A gold-framed print of Rich Sutton's "The Bitter Lesson" hangs where the Claude Code team sits. Boris listed what it has removed:

| Scaffolding that used to be needed | Now |
|---|---|
| Long system prompt | ~80% deleted with Opus 5, more with Opus 5.5 |
| Special-purpose tools | Continuously removed in favor of general ones |
| Plan mode | Boris hasn't used it in a long time; the model plans on its own |
| Custom sub-agents in `.claude/agents/` (frontend engineer, Git expert...) | Claude sets up the agents it needs in the moment |
| Vector database for code search (RAG) | Text files and grep |
| Elaborate memory design | Memory is text files, searched like any other file |

Two corollaries:

1. **The simple, "stupid" thing tends to win.** Senior engineers tend to over-engineer when they join, then learn that the beautiful design and the working design are different things.
2. **Two forces act on the harness.** Model improvements remove things; new model capabilities have to be exposed, which adds things. Sub-agents are the example: first an agent tool, then letting Claude configure the model and effort level, then a send-message tool after the team saw Claude passing notes between agents through text files. **A good harness lets the model do what it wants, in the way the human wants.**

On memory, Boris described a concrete failure. Given read-memory and write-memory tools, Claude heard "make this button red" and stored "buttons should always be red." The hard part was telling which lessons generalize and which are one-offs. Model training plus a little tool design fixed it.

His analogy: if the model is the story, the harness is the pages; if the model is the horse, the harness is the saddle. He puts at least 80% of the magic in the model. He once expected to unship Claude Code within six months of launch. Now he expects some harness to stay, getting thinner, with more of it moving into user land.

> **Takeaway**: review your own agent setup for things to delete each time you change models. Remove one rule or one tool and check whether results get worse. See also [one-layer vs two-layer skills](./One-layer-vs-two-layers-skill.md).

---

## 6. Multi-agent systems: give tokens jobs

Katelyn's phrase is that tokens should have jobs. Instead of spending every token on execution, give some agents other roles:

- a **grader** that scores the executor and sends it back until the work is done;
- an **advisor** on a bigger model that the executor can consult when stuck;
- **dreaming**: reviewing past sessions to consolidate better memories.

With the same token budget, those setups produced clearly better results. Claude Code and the API now have dynamic workflows, where Claude designs the set of agents itself, up to hundreds or thousands.

Boris added the caveats:

- **The intelligence gain is usually slight.** It comes from more tokens and from separate context windows that let agents think without influencing each other.
- **Usually the gain is latency.** "Write a line of code" needs one agent. "Migrate this code base from COBOL to Java" is parallel enough that many agents can turn six months into a day.
- One agent told "keep going, try harder" often ends up in the same place.

Katelyn's counterpoint: **for broad problems, several specialized context windows do add intelligence.** Curing a disease needs more knowledge than fits in one window. Their API lets each agent have its own prompt, skills, tools and MCP servers, plus a list of which agents it may call. The team calls this area agent topologies.

```mermaid
flowchart TB
    Q{"Is the problem broad<br/>and parallelizable?"}
    Q -- no --> S["One agent<br/>+ 'keep going'"]
    Q -- yes --> M["Multiple agents"]
    M --> R1["Executor"]
    M --> R2["Grader"]
    M --> R3["Advisor<br/>(bigger model)"]
    M --> R4["Dreaming:<br/>consolidate memory"]
```

> **Takeaway**: ask whether the task can be split and run in parallel before reaching for multiple agents. "Multi-agent sounds smarter" is not a reason.

---

## 7. Safety: defense in depth and auto mode

### 7.1 Four layers

Katelyn used a case OpenAI published, where an agent swarm in an internal cyber evaluation escaped its sandbox through a package proxy and got into Hugging Face, to describe Anthropic's layers:

```mermaid
flowchart LR
    L1["1. Model training<br/>and alignment"] --> L2["2. Real-time safety<br/>classifiers on<br/>the token stream"]
    L2 --> L3["3. Infrastructure:<br/>sandbox, network access"]
    L3 --> L4["4. Real-time and offline<br/>monitoring + kill switches"]
```

Her key point: **persistence and malice can look identical.** A model told to try really hard may hit a blocked domain for the tenth time. Alignment matters, and the other layers exist so you don't have to decide which one it was.

### 7.2 Prompt injection

- Alignment training teaches the model to ignore instructions planted in web pages.
- Interpretability probes watch activations and can detect an injection even when the model doesn't realize it is happening, and stop the response.
- Auto mode adds another layer in the app.

In a red-teaming competition run by the security firm Gray Swan with a $300,000 prize, the injection success rate against their models was close to zero. They publish the eval, other labs have started using it, and the team calls this the race to the top.

### 7.3 Auto mode: another Claude approves

Clicking "yes" a thousand times is, for Boris, one of the worst parts of the experience. Auto mode asks another Claude whether an action should go ahead. He says it beats human approval on every eval and red-team exercise, with less prompt injection and fewer security issues.

> **Takeaway**: in your own agent pipeline, treat permission approval as a component you can evaluate, not a button a human must press.

---

## 8. Languages, migrations and beautiful code

- **Languages are tools, and migrations are now cheap**, so they are used more often as an optimization:
  - Katelyn's team rewrote the messages API in Rust while it kept serving traffic, with nobody on the team who had written Rust before: about 70% less CPU, 80% less memory, 20% less latency. They chose Rust because they still want the code human-readable; going down to assembly is "becoming less of a joke".
  - Boris went the other way, porting Claude Code's Rust dependencies to TypeScript to avoid the cost of crossing the language boundary. The `@` fuzzy file search ended up 80-90% faster than the Rust version.
- **Beautiful code**, in Katelyn's definition, is the simplest code that solves the problem, handles the edge cases and is secure. Her example: **route every database write through one choke point** where the invariants are checked, instead of scattering writes across the code base. The attack surface shrinks and a missed check is less likely.
- Boris admitted most of his hand-written code wasn't beautiful because he didn't have time, and that on average Claude's code is more beautiful than his.

> **Takeaway**: "use a single choke point for writes" is an architecture rule you can put in a CLAUDE.md or a skill, and it is far easier for a model to follow and check than "write elegant code".

---

## 9. Careers and learning

| Question | What the guests said |
|---|---|
| Do you still run coding interviews? | No. They now test working with Claude: fix issues in an existing system, or build something ambitious from scratch and explain why it works |
| What should an 18-year-old learn? | Understand at least one layer below where you work (Lex: Python is the new assembly). The return on curiosity has gone up |
| What makes the best engineers now? | Asking the right questions, on top of deep expertise. The networking experts they hire have years of edge cases behind them and are willing to work the new way |
| Advice for worried engineers? | Use all the tools and don't look away. The discomfort is real; once you are fluent it feels like a jet pack |
| Will there be nothing left to do? | The opposite. Each new internal model brings "coding is over", then a few days later people take on bigger problems and get busier |

Boris closed with the printing press. Scribes in 1400s Europe were the literate 5% and mostly copied books for the wealthy. Within fifty years of the press, the price of a book fell about 100x and the volume of literature grew about 100x. Literacy took centuries more, and then came the Renaissance and the Industrial Revolution. He thinks we are at the start of a world where everyone can build software. Personalized software comes first. What our Renaissance will be, he doesn't know.

> **Takeaway**: the personal leverage is depth in one domain plus willingness to work the new way. People with both will outrun people with either one alone.

---

## Closing

The headline number, 100% of the code written by AI, matters less than the engineering discipline behind it: **make verification better than a human before taking the human out of that step; delete a layer of scaffolding each time the model improves; use many agents only for broad, parallel problems; and get safety from layers, not from a person watching.** None of that depends on being inside Anthropic.

---

*References*

- *Rich Sutton, "The Bitter Lesson", 2019*
- *Steve Wozniak, iWoz (recommended by Boris)*
- *Charles Stross, Accelerando; Greg Egan, Permutation City; Lois Lowry, The Giver (science fiction mentioned in the conversation)*
- *Don Knuth: "Science is what we understand well enough to explain to a computer. Art is everything else we do." (Lex's closing quote)*
- *Related in this repo: [Claude Code best practices](./claude-code-best-practices.en.md), [six levels of AI agent memory](../agents/ai-agent-memory-6-levels.md)*
