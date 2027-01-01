# Agent Harness and Long-Term Memory: Seven Layers, Files vs Databases, and How Mem0 Scores Retrieval

> **Source videos (two)**:
> 1. [Total Recall: Agent Memory and Harness Engineering — Ignacio Martinez, Oracle](https://www.youtube.com/watch?v=xs-ob87TTzg) (YouTube · AI Engineer · ~61-minute workshop; the first 30 minutes are the lecture) → Bilibili [BV1HEkQzgEzP](https://www.bilibili.com/video/BV1HEkQzgEzP)
> 2. [Agent Memory EXPLAINED - Complete Architecture](https://www.youtube.com/watch?v=aYfZN8t6AQs) (YouTube · Hugging Face · 28:33) → Bilibili [BV1pfk6zVELr](https://www.bilibili.com/video/BV1pfk6zVELr)
> **What this article does**: the first video gives the overall harness framework and the files-vs-databases argument (the speaker is from Oracle and has a product to sell; those parts are marked). The second takes the open-source memory library Mem0 apart down to its scoring formula. Together: a framework, then one concrete implementation. Mem0 details follow the video and **have not been checked line by line against the Mem0 source**; they may change between versions.
> **Related**: [six levels of AI agent memory](./ai-agent-memory-6-levels.md), [memsearch in depth](./memsearch-shared-agent-memory.en.md)
> **中文版**：[Agent Harness 与长期记忆](./agent-harness-and-long-term-memory.zh.md)

---

## Abbreviations

| Abbreviation | Full name |
|---|---|
| LLM / SLM | Large / Small Language Model |
| MCP | Model Context Protocol |
| RAG | Retrieval-Augmented Generation |
| ACID | Atomicity, Consistency, Isolation, Durability |
| POSIX | Portable Operating System Interface |
| ANN | Approximate Nearest Neighbor |
| HNSW | Hierarchical Navigable Small World |
| BM25 | Best Matching 25 (Okapi BM25) |
| DBFS | Database File System |

---

## 1. The short version

1. **Agent = model + harness.** The model is a frozen reasoning core you rent and don't control. You control the harness: storage, memory, the semantic layer, the agent loop, context engineering. Its job is to **turn a non-deterministic model into reliable, repeatable output.**
2. **Long-term memory is not conversational memory.** Conversational memory is the harness resending the history every turn. Long-term memory is a separate service that **persists across sessions** and can be shared by several agents.
3. **A bigger context window doesn't replace memory.** The longer the window, the less attention each item gets (context rot), and the attention matrix grows quadratically.
4. **Files vs databases isn't either/or.** Files suit how models work and are trivial to write; databases bring transactions, hybrid search, backups and availability. A sensible split: **short-term memory in files, anything worth keeping long term (user preferences) promoted into a database.**
5. **Mem0 retrieves wide, then reranks**: it pulls max(4 × top_k, 60) candidates by vector search, adds a keyword score (BM25) and an entity boost, normalizes, and keeps top_k.

---

## 2. The framework: the agent stack and the harness

### 2.1 Five layers, and only data is really yours

Ignacio splits the AI application stack into application (product surface), data (memory, knowledge, retrieval, encoding, search), model, infrastructure (orchestration, choosing a model by reasoning effort) and compute (cloud, GPUs, the database engine). His view: **every layer except data is being commoditized**, with platforms absorbing the complexity. Data is where developers have the most control, and it is where the harness lives.

At the bottom of the data layer is the **gateway and MCP**. A model is isolated until you expose a few functions through MCP and it can talk to an outside program (his example was Outlook). Memory, semantics, retrieval, context, tools and skills all sit on top.

### 2.2 Four shapes of AI application

| Shape | How active | Example |
|---|---|---|
| LLM chatbot | Passive: answers when asked | Plain chat |
| RAG app | Semi-passive: background processing | Document Q&A |
| LLM-driven workflow | Active: **automation** (reliability) | Fixed pipelines |
| AI agent | Active: **autonomy** (flexibility) | Coding agents |

Tools like Claude Code and Codex combine the last two: automation for reliability, autonomy for flexibility.

### 2.3 The harness components

```mermaid
flowchart TB
    M["Model layer<br/>(frozen reasoning core,<br/>swappable)"]
    subgraph H["Agent harness (the part you control)"]
        S["1 Storage<br/>where memory lives"]
        E["2 Memory engineering<br/>encode, search, retrieve"]
        SEM["3 Semantic layer<br/>the organization's unsaid knowledge"]
        L["4 Agent loop<br/>observe, reason, act"]
        C["5 Context engineering<br/>toolbox / skillbox"]
        G["6 Gateway and MCP<br/>data and tools"]
        CL["7 Continual learning<br/>skill promotion"]
    end
    M <--> L
    L --> C
    C --> E
    E --> S
    G --> L
    CL -.-> E
```

> The speaker says "seven layers", but the split isn't fully clear from the talk alone. The diagram follows the components he discussed; the numbering is not his.

Points worth pulling out:

- **The model is swappable** given a common interface (the OpenAI protocol or the Anthropic API spec).
- **The semantic layer.** He borrows Jakob von Uexküll's *Umwelt*: every organism perceives the world through its own sensory lens, and an agent's lens is its training plus the context you give it. The semantic layer captures **what goes unsaid**: the tribal knowledge colleagues share without mentioning it, such as how data is modeled, how queries run, what the metadata means.
- **The agent loop** is observe, reason, act, repeated, and it must tolerate failure without exiting. In his demo the cap is 8–12 tool calls before giving up, tuned to the model's accuracy, a "patience" setting he calls hysteresis.
- **Toolbox / skillbox pattern.** Don't load every tool and skill into context; retrieve only what the current iteration needs and drop it afterwards. With thousands of tools, put the descriptions in an HNSW vector index and retrieving from 1,000 is as easy as from 10,000. If two descriptions are too similar, have an LLM rewrite them to separate them.
- **Routing.** Send hard problems to a frontier model and easy ones to an open-weights SLM. He expects a "mixture of small experts" with an orchestrator routing queries to be the most token-efficient design.

---

## 3. Types of memory, and whether a huge context window is enough

His definition: agent memory is **all the mechanisms that let an agent retain, reuse, refine and recall information**, so that a problem that took three hours is easier next time.

| Type | Lifetime | Example | Where it lives |
|---|---|---|---|
| Short-term | Current task | A coding agent's to-do list; the context window itself | Files / in memory |
| Episodic | Long | Past conversations | Database |
| Procedural | Long | Workflows that went well, e.g. a front-end design you liked, turned into a reusable process | Skill files / database |
| Shared | Varies | A sub-agent talking to its parent; two agents collaborating | Storage that is safe under concurrency |

Against "just use a 15-million-token window", he points to context rot: attention is sharp at the start of a conversation and gone by hour eight. The attention matrix relates every token to every other one, so doubling the length doubles both rows and columns. **Keep the window small and relevant.**

---

## 4. Files or databases: a real engineering trade-off

| | Files | Database |
|---|---|---|
| Fit with models | High: models read and write files naturally; POSIX semantics work everywhere | Needs tool wrappers |
| Writing | Append-only, unstructured, trivial | Structured (though JSON and vectors fit too) |
| Concurrency | **No transactional consistency.** Agents editing one file collide; today's workaround is a git worktree per agent, merged afterwards | ACID transactions |
| Search | Regex / grep | Vector and hybrid search |
| Reliability | Lost if the system is corrupted; no backups | Backups, replicas, high availability ("solved 35–40 years ago, and people forgot") |

His recommendation is hybrid: **short-term memory in files, with anything worth keeping long term promoted into a database.** The workshop includes a demo of three agents racing to update a counter in the same file, to show what missing transactions costs you.

> **Vendor note**: after this point the speaker pitches Oracle products: DBFS (files stored inside the database), in-database embeddings (the embedding model runs in the database so data doesn't leave it), the "converged database" (relational, JSON, vector, graph and spatial in one engine), and the Oracle Agent Memory Package (OAMP), which builds a "context card" in one call (topics, summary, facts/preferences/memories, open questions, recent messages). The trade-off reasoning is useful; evaluate the products on their own merits.
>
> For contrast, in [the Claude Code team on the future of programming](../claude-code/claude-code-team-on-future-of-programming.en.md), Boris Cherny says Claude Code's memory ended up as plain text files plus search, because the simple thing wins. The two views fit together: for one user and one coding agent, files are enough; for many agents writing concurrently, with hybrid search and compliance needs, a database starts to pay off.

---

## 5. A concrete implementation: Mem0's three stores

Mem0 is a popular open-source long-term memory library. Here is how the video breaks it down.

```mermaid
flowchart LR
    subgraph stores["Mem0's three stores"]
        V["Main memory (vector store)<br/>memory sentences + metadata"]
        EN["Entity store (vector store)<br/>people, places...<br/>each linked to memories"]
        SQ["SQLite<br/>change history<br/>+ last 10 messages"]
    end
    EN -- links --> V
```

Each **main memory** is a short sentence, such as "the user prefers vegan restaurants", with metadata:

| Metadata | Purpose |
|---|---|
| Created / updated / expiry dates | Lifecycle |
| Owner (user / agent / run) | Separates facts about the user from what the agent learned about the world or about procedures |
| Hash | Deduplication |
| Lemmatized text | Keyword search |
| Author | Which agent wrote it, in multi-agent setups |

The **entity store** holds entities (places, proper names, people) extracted from memories, each as its own vector point linked to one or more memories. "My favorite neighborhood in Paris is the Marais" yields the entities Paris and the Marais.

**SQLite** keeps a change log and the 10 most recent messages sent to the pipeline.

---

## 6. Ingestion: extract memories with an LLM after each turn

Ingestion runs after each agent turn, with that turn's messages as input. There are three modes:

| Mode | What it does | Speaker's view |
|---|---|---|
| Procedural memory | Summarizes the steps, tool calls and results so the procedure can be repeated | Used less now; extracting a skill from the transcript works better |
| `infer=False` | Embeds the messages as-is and stores them | Simplest |
| `infer=True` | **LLM-based extraction** (the focus) | The most capable mode |

With `infer=True`, the extraction prompt is built from:

```mermaid
flowchart TB
    IN["This turn's messages"] --> P["Extraction prompt"]
    R["Role: memory extractor"] --> P
    U["User summary"] --> P
    REL["Relevant existing memories<br/>(messages flattened,<br/>embedded, searched)"] --> P
    LAST["Last 10 messages<br/>(from SQLite,<br/>to resolve 'it' / 'he')"] --> P
    D["Conversation date<br/>and current date"] --> P
    P --> J["LLM returns structured JSON<br/>e.g. user prefers vegan restaurants"]
    J --> W["Write to main memory:<br/>dates, owner, hash dedup,<br/>lemmatized text"]
```

Practical details:

- **The last 10 messages handle coreference.** "It's great" or "he's really good at this" mean nothing without the preceding turns.
- **Hash deduplication only catches identical wording**, which the speaker admits is "probably not the most useful deduplication system". Paraphrased duplicates survive.
- Extraction is a simple task, so **a 1B–12B model running locally** is enough (he suggests something like Qwen3 8B; by his account Mem0 defaults to GPT-5 mini).

---

## 7. Retrieval: pull wide, then score and rerank

There are two entry points into the same pipeline:

1. **Explicit**: expose memory search as a tool (`search_memory`) and let the agent decide when to call it;
2. **Automatic**: on every turn, use the user's message as the query and add the results to the context.

Inputs: the query, top_k, a minimum score threshold, and the **identity** being searched (memories about the user, the agent, or a run).

```mermaid
flowchart TB
    Q["Query"] --> EMB["Embed with the same<br/>embedding model"]
    EMB --> ANN["ANN search on main store<br/>max(4 x top_k, 60) candidates<br/>semantic score 0-1"]
    ANN --> KW["Keyword score 0-1<br/>lemmatized query vs memory,<br/>BM25"]
    ANN --> ENT["Entity boost 0-0.5<br/>extract query entities,<br/>search entity store,<br/>boost candidates only"]
    KW --> SUM["Sum of three / 2.5"]
    ENT --> SUM
    ANN --> SUM
    SUM --> TOP["Keep top_k by score"]
```

Key points:

- **Reranking never adds memories.** The keyword and entity scores only apply to the first-stage pool, which is why the pool is much larger than top_k (60 for top_k = 10).
- **The entity boost is inversely related to how common the entity is.** If Paris links to a thousand memories, the boost is small; if it links to two, it approaches the 0.5 ceiling.
- **Mem0 does no query rewriting by default.** The speaker recommends adding a small model in the harness to turn the user's words into a better search query.
- Embedding models can be local open-source ones; use the MTEB leaderboard to pick by language and domain (e.g. medical). For long-term use, fine-tuning your own small models for extraction and embedding is worth it.

> The speaker first says "between zero and five" for the entity boost, then computes with a 0.5 maximum and a 2.5 total. This article uses the latter. Check the Mem0 source for the exact formula.

---

## 8. Continual learning: promote what worked into skills

Model weights essentially never change unless you have millions of dollars and a lot of GPUs. He lists three ways an agent can improve over time: change the weights (expensive), change representations (embeddings and reranking), or **change the context and token space (cheapest and most realistic).**

The workshop implements **skill promotion**: when a workflow that took three or four hours finally succeeds, store it in memory, then distill it into a better `SKILL.md` and retire the old version. Skills drift toward your tone, your way of working and your preferences (a library whose look you like, a database engine with fewer bugs).

---

## 9. What to do with this

| Situation | Suggestion |
|---|---|
| Personal coding agent | Text files plus search are enough; spend the effort on what to remember (see [six levels](./ai-agent-memory-6-levels.md)) |
| Adding cross-session memory to an assistant | Start with a library like Mem0; run extraction and embedding on small local models; add query rewriting in the harness |
| Many agents writing the same memory | Don't use bare files; you need transactions or locks, or separate writes merged later |
| Many tools or skills | Toolbox / skillbox: descriptions in a vector index, loaded per iteration |
| Growing pile of duplicate memories | Hash dedup only catches exact repeats; add semantic dedup or periodic consolidation (the Claude Code team calls it "dreaming") |

---

## Closing

The two videos approach the same problem from opposite ends. Ignacio gives the frame: the model is rented, the harness is yours, and memory is the part of the harness most worth investing in. The Mem0 walkthrough gives one concrete answer: three stores, one LLM extraction step, and a retrieve-wide-then-rerank scoring scheme. Taken together, the hard part of long-term memory isn't storage. It is **deciding what to remember (extraction) and when to bring it back (retrieval and ranking).**

---

*References*

- *Jakob von Uexküll's concept of the Umwelt*
- *Mem0 (github.com/mem0ai/mem0); details here follow the video*
- *MTEB (Massive Text Embedding Benchmark) leaderboard*
- *The DeepLearning.AI agent memory course with Andrew Ng that the speaker mentions*
- *Related in this repo: [six levels of AI agent memory](./ai-agent-memory-6-levels.md), [memsearch in depth](./memsearch-shared-agent-memory.en.md), [harness, loops and graphs](./harness-loops-graphs-review.en.md)*
