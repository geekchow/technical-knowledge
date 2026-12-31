# LightRAG 原理：用知识图谱和双层检索补上向量 RAG 的短板

*向量检索擅长回答「这句话在哪」，却不擅长回答「这些事之间有什么关系」。LightRAG 的做法是在索引阶段让大模型抽出实体和关系建成图，在查询阶段同时按实体和按主题去图上取上下文，并且新增文档时不必重建整张图。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| RAG | Retrieval-Augmented Generation | 检索增强生成 |
| LLM | Large Language Model | 大语言模型 |
| KG | Knowledge Graph | 知识图谱 |
| KV | Key-Value | 键值 |
| API | Application Programming Interface | 应用程序编程接口 |
| HKU | The University of Hong Kong | 香港大学 |
| PG | PostgreSQL | PostgreSQL 数据库 |
| GPU | Graphics Processing Unit | 图形处理器 |

---

## 1. 问题从哪里来

最常见的 RAG（Retrieval-Augmented Generation，检索增强生成）流程是这样的：把文档切成若干块（chunk），用嵌入模型把每块变成向量存进向量库；用户提问时把问题也变成向量，取最相近的 top-k 块拼进提示词，交给 LLM（Large Language Model，大语言模型）生成答案。

这套流程有两个结构性的盲区：

1. **跨块关系丢失**。「A 服务依赖 B 服务」写在第 3 篇文档，「B 服务上周升级了 TLS 策略」写在第 17 篇。问「A 服务为什么突然连不上」，两块文本与问题的向量相似度可能都不高，检索很难把它们同时召回。
2. **全局问题答不了**。「这批事故复盘里反复出现的根因有哪些」是一个关于整个语料的问题，答案不在任何单独一块里。top-k 只能看到 k 个局部片段。

问题的本质是：**向量检索的最小单元是文本块，而很多问题的答案存在于块与块之间**。

## 2. 前辈的做法：GraphRAG 与它的代价

微软的 GraphRAG 先给出了图方案：

1. 用 LLM 从每个文本块抽取实体和关系，建成 KG（Knowledge Graph，知识图谱）；
2. 用 Leiden 算法对图做层次化社区划分；
3. 让 LLM 为每个社区写一份摘要；
4. 回答全局问题时，对相关层级的社区摘要做 map-reduce：先逐个社区生成部分答案，再汇总。

它确实解决了全局问题，但带来了两个工程代价：

- **查询昂贵**：一次全局查询要对大量社区摘要分别调用 LLM；
- **增量更新困难**：新文档加入会改变社区结构，往往需要重新划分社区、重写摘要。

LightRAG（由 HKU，即 The University of Hong Kong，香港大学团队在 2024 年提出）想保留图的表达力，同时砍掉这两项代价。它的答案是：**不做社区划分，而是把图的节点和边本身向量化，用两套关键词分别去检索**。

## 3. 总体架构

```mermaid
flowchart TB
    subgraph idx["索引阶段（离线）"]
        d["文档"] --> c["切块<br/>默认约 1200 token"]
        c --> ex["LLM 抽取<br/>实体与关系"]
        ex --> pf["生成键值画像"]
        pf --> dd["同名去重合并"]
    end
    dd --> g[("图存储<br/>节点与边")]
    dd --> ve[("实体向量库")]
    dd --> vr[("关系向量库")]
    c --> vc[("文本块向量库")]
    subgraph qry["查询阶段（在线）"]
        q["用户问题"] --> kw["LLM 抽取<br/>两层关键词"]
        kw -->|"低层关键词"| ve
        kw -->|"高层关键词"| vr
        ve --> ctx["组装上下文"]
        vr --> ctx
        g --> ctx
        vc --> ctx
        ctx --> ans["LLM 生成答案"]
    end
```

四个存储各有分工：

| 存储 | 内容 | 作用 |
|---|---|---|
| 图存储 | 实体节点、关系边及其描述 | 提供邻居展开和结构信息 |
| 实体向量库 | 实体名加描述的向量 | 按具体对象检索 |
| 关系向量库 | 关系关键词加描述的向量 | 按主题和概念检索 |
| 文本块向量库 | 原始文本块的向量 | 提供原文证据，兼作朴素 RAG |

## 4. 索引阶段：从文本到图

### 4.1 实体与关系抽取

每个文本块都会被送进 LLM，提示词要求它按固定格式输出两类元组：

```text
("entity" | 订单服务 | 服务 | 负责下单和库存预占的后端服务，依赖库存服务和支付网关)
("entity" | 库存服务 | 服务 | 维护 SKU 库存的服务，2026 年 12 月升级为仅支持 TLS 1.3)
("relationship" | 订单服务 | 库存服务 | 订单服务在下单时同步调用库存服务预占库存 | 服务依赖, 同步调用 | 9)
```

实体包含名称、类型、描述；关系包含两个端点、描述、**关系关键词**和强度分。关系关键词是后面「高层检索」的关键：它把一条具体的边概括成主题词，比如「服务依赖」「安全策略变更」。

抽取一遍往往有遗漏，所以 LightRAG 支持 **gleaning**：把上一轮的结果连同原文再交给 LLM，问它「还有没有漏掉的实体」，补抽若干轮（参数 `entity_extract_max_gleaning`，默认 1 轮）。

### 4.2 键值画像（Profiling）

抽取结果会被整理成 KV（Key-Value，键值）对：

- **实体**：键是实体名，值是一段总结性描述；
- **关系**：键是关系关键词（可以有多个），值是关系描述。

这样做的意义是让图上的每个元素都**同时可以被文本检索和被图遍历**：键用来做向量匹配，值作为最终放进上下文的文本。

### 4.3 去重与合并

不同文本块会抽出同名实体，比如十篇文档都提到「库存服务」。LightRAG 按名称合并节点，把多处描述拼接起来；如果拼接后过长，再调用 LLM 把它们总结成一段。边也按端点对合并，关键词取并集，强度累加。

这一步决定了图的质量：「库存服务」和「Inventory Service」如果没被识别成同一个实体，图就断成了两片。实践中通常在抽取提示词里约定命名规范，或者对实体名做一层别名归一。

### 4.4 增量更新

新文档到来时，流程完全相同：切块、抽取、画像，然后把新的节点和边**并入**现有图，同名节点合并描述，并为新增或变化的节点与边更新向量。

由于没有社区结构需要维护，不存在「牵一发而动全身」的重算。这是 LightRAG 相对 GraphRAG 最实际的工程优势：知识库可以像普通向量库一样持续追加。

## 5. 查询阶段：双层检索

### 5.1 两层关键词

查询的第一步不是直接把问题向量化，而是让 LLM 从问题中抽出两组关键词：

```json
{
  "high_level_keywords": ["服务间调用失败", "安全策略变更"],
  "low_level_keywords": ["订单服务", "库存服务", "TLS"]
}
```

- **低层关键词**是问题里提到的具体对象：实体名、产品名、专有名词；
- **高层关键词**是问题关心的主题和概念。

这一步调用的输入输出都很短，成本远低于 GraphRAG 那种对大量社区摘要逐个调用的方式。

### 5.2 两条检索路径

```mermaid
flowchart LR
    q["问题"] --> kw["关键词抽取"]
    kw --> ll["低层关键词"]
    kw --> hl["高层关键词"]
    ll -->|"匹配实体向量"| en["相关实体"]
    hl -->|"匹配关系向量"| re["相关关系"]
    en --> nb1["展开一跳邻居<br/>及关联关系"]
    re --> nb2["取关系两端<br/>的实体"]
    nb1 --> src["回溯来源文本块"]
    nb2 --> src
    src --> ctx["按 token 预算<br/>截断拼接"]
```

- **local（低层检索）**：低层关键词去实体向量库找 top-k 个实体，再从图上取这些实体的邻边和邻居，以及它们出自哪些文本块。适合「某个东西是什么、和谁有关」这类问题。
- **global（高层检索）**：高层关键词去关系向量库找 top-k 条边，再取这些边两端的实体和来源文本块。适合「有哪些共同模式、整体趋势如何」这类问题。

第 1 节的例子里，「订单服务」「库存服务」通过 local 路径命中两个实体，而它们之间的「服务依赖」边和库存服务描述里的「升级为仅支持 TLS 1.3」会被一起带进上下文。原本散落在两篇文档里的事实，经由图上的一条边连在了一起。

### 5.3 上下文组装

检索到的实体描述、关系描述和原始文本块会分三段放进提示词，每段各有 token 预算，超出部分按相关度截断。LLM 拿到的不再是孤立的 k 个文本块，而是「相关对象 + 它们之间的关系 + 原文证据」。

### 5.4 查询模式

| 模式 | 检索内容 | 适用场景 |
|---|---|---|
| `naive` | 只查文本块向量库 | 对照基线，或问题本身很局部 |
| `local` | 低层检索（实体及其邻域） | 针对具体对象的问题 |
| `global` | 高层检索（关系及其端点） | 主题性、概括性问题 |
| `hybrid` | local 加 global | 不确定问题类型时的默认选择 |
| `mix` | hybrid 加文本块向量检索 | 既要图上的关系，也要原文细节 |

## 6. 动手：最小可运行示例

安装：

```bash
pip install lightrag-hku
export OPENAI_API_KEY=sk-...        # 示例使用 OpenAI 兼容接口
```

索引与查询（LightRAG 的初始化接口在不同版本间有过调整，以所装版本的 README 为准）：

```python
import asyncio
from lightrag import LightRAG, QueryParam
from lightrag.llm.openai import gpt_4o_mini_complete, openai_embed
from lightrag.kg.shared_storage import initialize_pipeline_status

WORKING_DIR = "./rag_storage"

async def main():
    rag = LightRAG(
        working_dir=WORKING_DIR,
        llm_model_func=gpt_4o_mini_complete,   # 抽取和回答都用它
        embedding_func=openai_embed,           # 实体、关系、文本块共用同一个嵌入模型
    )
    await rag.initialize_storages()
    await initialize_pipeline_status()

    # 1) 索引：可以分多次调用，后插入的文档会增量并入图
    with open("postmortems.md", encoding="utf-8") as f:
        await rag.ainsert(f.read())

    # 2) 查询：同一个问题换不同模式对比
    question = "订单服务近期调用库存服务失败的根因可能是什么？"
    for mode in ["naive", "local", "global", "hybrid"]:
        answer = await rag.aquery(question, param=QueryParam(mode=mode))
        print(f"===== {mode} =====\n{answer}\n")

    # 3) 只看检索到的上下文，不生成答案，便于调试召回质量
    ctx = await rag.aquery(question, param=QueryParam(mode="hybrid", only_need_context=True))
    print(ctx)

    await rag.finalize_storages()

asyncio.run(main())
```

默认存储全部落在 `working_dir` 下的本地文件：键值用 JSON，向量用 nano-vectordb，图用 NetworkX（导出为 GraphML，可以直接用 Gephi 等工具打开查看）。生产环境可以按存储类型分别替换：

```python
rag = LightRAG(
    working_dir=WORKING_DIR,
    llm_model_func=gpt_4o_mini_complete,
    embedding_func=openai_embed,
    graph_storage="Neo4JStorage",          # 读取 NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD
    vector_storage="PGVectorStorage",      # 读取 POSTGRES_* 环境变量
    kv_storage="PGKVStorage",
)
```

图放 Neo4j 之后，可以直接用 Cypher 检查抽取质量，例如找出孤立实体或疑似重复命名的节点：

```cypher
// 没有任何关系的实体：通常是抽取噪声
MATCH (n) WHERE NOT (n)--() RETURN n.entity_id LIMIT 50;

// 度数最高的实体：图的核心概念，值得人工核对描述是否准确
MATCH (n)-[r]-() RETURN n.entity_id, count(r) AS degree ORDER BY degree DESC LIMIT 20;
```

项目还提供了 `lightrag-server`（安装 `lightrag-hku[api]`），带 Web 界面、图谱可视化和兼容 Ollama 的 API（Application Programming Interface，应用程序编程接口），方便直接接入现有聊天前端。

## 7. 工程上的取舍

### 7.1 成本主要在索引

每个文本块至少一次抽取调用，加上 gleaning 和描述总结，索引的 LLM 调用量是朴素 RAG 的数倍（朴素 RAG 索引只需要嵌入，不需要 LLM）。对百万字级语料，先用小样本估算 token 消耗再决定是否全量索引。

### 7.2 抽取模型决定上限

图的质量完全取决于抽取。参数量太小的模型常见三类问题：输出格式不合规导致解析失败、实体漏抽、关系描述空泛。官方建议抽取模型至少具备 32B 级别的能力，且上下文窗口足够容纳提示词加文本块。可以用较强的模型做索引，用较便宜的模型做在线回答。

### 7.3 嵌入模型一经选定不要更换

实体、关系、文本块三个向量库都依赖同一个嵌入模型。换模型意味着向量空间变了，必须清空 `working_dir` 重新索引。如果要用本地模型降低成本（例如在 GPU，即 Graphics Processing Unit，图形处理器上跑开源嵌入模型），在第一次索引前就定下来。

### 7.4 适用与不适用

| 适合 LightRAG | 朴素 RAG 就够 |
|---|---|
| 实体密集、关系重要：系统架构文档、事故复盘、合同、医疗病历 | FAQ、产品手册等「一问对一段」的场景 |
| 需要跨文档串联事实 | 问题与答案原文高度相似 |
| 需要回答概括性问题 | 对索引成本敏感、语料频繁大改 |
| 语料持续追加 | 只需要关键词或精确匹配 |

## 8. 结论

- 向量 RAG 的检索单元是文本块，所以它天生看不到块与块之间的关系，也答不了需要全局视角的问题。
- LightRAG 在索引阶段用 LLM 把文本变成实体和关系，并给每个节点和每条边配上可检索的键和可阅读的值，让图结构和向量检索在同一套数据上工作。
- 查询时先把问题拆成低层关键词和高层关键词，分别去实体库和关系库检索，再沿图展开邻域、回溯原文，从而同时照顾「具体对象」与「整体主题」。
- 它放弃了 GraphRAG 的社区划分，换来更便宜的查询和真正的增量更新，代价是全局摘要的完整性不如 map-reduce 式汇总。
- 落地时最重要的三件事：选一个够强的抽取模型、尽早固定嵌入模型、用 `only_need_context` 和图数据库查询持续检查召回与抽取质量。

## 参考

- 论文：LightRAG: Simple and Fast Retrieval-Augmented Generation（Guo 等，2024），https://arxiv.org/abs/2410.05779
- 源码：https://github.com/HKUDS/LightRAG
- 微软 GraphRAG：https://github.com/microsoft/graphrag
- 同目录相关文章：[为什么大量公司上了 RAG，却很少真正做成？](./why-rag-projects-fail.zh.md)
