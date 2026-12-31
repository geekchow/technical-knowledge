# Karpathy 的七层阶梯：从 94 行自动求导到彻夜跑实验的 Agent

> 来源：X 上 @mr_buzzoni 的推文（status 2138230234658811940）称 Andrej Karpathy 在 GitHub 上免费放出了"一个完整的 AI 学位"：**7 个仓库、合计 320,522 stars，按顺序学，能把你从 94 行 Python 带到一个能彻夜跑实验的 agent，每个仓库都是上一个的下一层**。本文把这个说法拆开，用认知模型流程（Why → What → 概念地图 → 贯穿示例 → 逐层深挖 → 完整走查）重新整理成一条可执行的学习路径。

## ⚠️ 先读：核实状态

写这篇文章时，**运行环境的所有联网渠道都被拒绝了**（网页抓取、网页搜索、GitHub API、`gh` CLI 都不可用），所以下面的内容**没能对照 GitHub 实时核对**。为了不把猜测写成事实，全文统一使用三档标注：

| 标注 | 含义 |
|---|---|
| ✅ 推文确认 | 推文原文里出现过（目前只有 micrograd、19.6K stars、"94 行"这几项） |
| 🟡 知识确认 | 仓库确实存在、内容如下文所述，依据是笔者截至 2026 年中的知识，但**本次没有实时核对** |
| ❓ 推断 | 推文里的"7 个仓库"具体是哪 7 个，原文被截断，下文的组合是**根据推文描述推断的**，不是原文 |

**Star 数一律没有核对**（micrograd 的 19.6K 除外，这个数字来自推文），所以文中不写其他仓库的具体 star 数。"合计 320,522 stars"是推文自己的说法，本文没能复算。

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| AI | Artificial Intelligence | 人工智能 |
| LLM | Large Language Model | 大语言模型 |
| GPT | Generative Pre-trained Transformer | 生成式预训练 Transformer |
| MLP | Multi-Layer Perceptron | 多层感知机 |
| RNN / LSTM / GRU | Recurrent Neural Network / Long Short-Term Memory / Gated Recurrent Unit | 循环神经网络 / 长短期记忆网络 / 门控循环单元 |
| CNN | Convolutional Neural Network | 卷积神经网络 |
| DAG | Directed Acyclic Graph | 有向无环图 |
| BPE | Byte Pair Encoding | 字节对编码 |
| GPU | Graphics Processing Unit | 图形处理器 |
| CUDA | Compute Unified Device Architecture | 英伟达 GPU 通用计算平台 |
| KV Cache | Key-Value Cache | 键值缓存 |
| SFT | Supervised Fine-Tuning | 监督微调 |
| RL | Reinforcement Learning | 强化学习 |
| BPB | Bits Per Byte | 每字节比特数（验证集指标） |
| API | Application Programming Interface | 应用程序编程接口 |

---

## 1. Why：深度学习学习里的那道断崖

### 1.1 断崖长什么样

想学 LLM 的工程师，通常会卡在两个世界之间：

- **框架世界**：`import torch`，`loss.backward()`，`model.generate()`。能跑，但每一行都是黑盒，出了问题（loss 不降、显存炸了、生成乱码）只能靠搜。
- **论文世界**：*Attention Is All You Need*、*Scaling Laws*、RLHF（Reinforcement Learning from Human Feedback，基于人类反馈的强化学习）论文。公式都看得懂，但不知道它们在代码里对应哪几行，也没法判断哪些细节决定成败。

两个世界之间缺的是**直觉**：梯度到底是怎么流回去的？为什么要切 token？注意力为什么要加因果掩码？一次完整训练里，时间和钱都花在哪？这些问题，框架替你藏起来了，论文默认你已经懂了。

### 1.2 现有资源为什么不够

| 资源 | 局限 |
|---|---|
| 框架官方教程 | 教的是 API 怎么用，不讲 API 底下在做什么 |
| 大学课程 / 教科书 | 数学完整，但离"训练一个能对话的模型"很远，工程细节缺失 |
| 工业级代码库（Megatron、HF Transformers 等） | 为生产服务，抽象层太多，初学者读不动 |
| 博客、单篇教程 | 碎片化，彼此不衔接，学完不知道下一步学什么 |

### 1.3 Karpathy 这条曲线为什么好

Karpathy 的仓库有三个共同的设计约束，正好对着上面的痛点：

1. **最小化**：每个仓库只解决一个问题，代码尽量短（micrograd 的自动求导引擎，按推文的说法只有 94 行）。
2. **可运行**：不是伪代码，每一层都能真的训练、真的出结果。
3. **层层递进**：下一个仓库默认你已经掌握了上一个的概念，只引入**一个新的维度**，比如从标量到张量、从字符到 token、从 Python 到 C/CUDA、从预训练到对话、从人到 agent。

所以推文说"每个仓库都是上一个的下一层"，这个说法在结构上是成立的。

---

## 2. What：一句话定义与边界

**一句话定义**：这是一条**从零手写神经网络开始、逐层叠加到"让 agent 自动跑训练实验"的渐进式课程**，它把"框架黑盒"和"论文公式"之间的断崖，拆成了七段每段都能亲手跑通的台阶。

**它不是什么**：

- **不是官方课程**："7 个仓库、一个完整 AI 学位"是推文作者的包装。Karpathy 本人的官方系列叫 *Neural Networks: Zero to Hero*（视频 + 配套仓库），覆盖的是前几层，不是全部七层。
- **不是生产工具**：这些仓库刻意牺牲通用性和性能来换可读性（llm.c 和 nanochat 对性能有追求，但目标依然是"可读的完整参考"）。
- **不覆盖全部 AI**：主线是**语言模型**。计算机视觉、扩散模型、经典机器学习、推荐系统都不在这条线上。

**生态位置**：下面接 Python、PyTorch、C/CUDA 这些基础，上面接论文阅读、工业级框架和自己的研究。从这条阶梯出来，再读 Megatron 或者 vLLM 的源码，就能认出每个抽象是在包装什么。

---

## 3. Concept Map：七个仓库与它们之间的递进

### 3.1 七个仓库清单（核实状态见文首的三档标注）

| 层 | 仓库 | 核实状态 | 它教什么（一句话） | 在路径中的位置 |
|---|---|---|---|---|
| L1 | [karpathy/micrograd](https://github.com/karpathy/micrograd) | ✅ 推文确认（★19.6K、94 行）<br/>🟡 内容为知识确认 | 标量级自动求导引擎 + 一个很小的神经网络库 | 起点：梯度与反向传播 |
| L2 | [karpathy/makemore](https://github.com/karpathy/makemore) | 🟡 存在；❓ 是否在推文清单中 | 字符级语言模型：从 bigram 到 MLP、RNN 和 Transformer | 第一次做"预测下一个字符" |
| L3 | [karpathy/minbpe](https://github.com/karpathy/minbpe) | 🟡 存在；❓ 是否在推文清单中 | 最小的字节级 BPE 分词器（GPT 系列的分词方式） | 从字符走到 token |
| L4 | [karpathy/nanoGPT](https://github.com/karpathy/nanoGPT) | 🟡 存在；❓ 是否在推文清单中（大概率在） | 训练和微调中等规模 GPT 的最简 PyTorch 实现 | 真正的 Transformer 预训练 |
| L5 | [karpathy/llm.c](https://github.com/karpathy/llm.c) | 🟡 存在；❓ 是否在推文清单中 | 用纯 C/CUDA 训练 GPT-2，不依赖 PyTorch | 拆掉框架，直面算子与显存 |
| L6 | [karpathy/nanochat](https://github.com/karpathy/nanochat) | 🟡 存在；❓ 是否在推文清单中（大概率在） | 约 100 美元跑通"类 ChatGPT"的全栈：分词、预训练、SFT、RL、评测、推理、网页界面 | 从基座模型到能对话的产品 |
| L7 | [karpathy/autoresearch](https://github.com/karpathy/autoresearch) | 🟡 存在（2026 年 3 月前后发布）；❓ 是否在推文清单中（与"彻夜跑实验的 agent"描述高度吻合） | 让 AI agent 自己改训练代码、跑短实验、保留更优改动 | 终点：人退到"写研究指令"的位置 |

**备选仓库**：以下几个仓库也都存在（🟡），而且与主线强相关。推文的 7 个里，可能有一两个位置是它们，而不是上表中的 L2、L3 或 L5：

- [karpathy/nn-zero-to-hero](https://github.com/karpathy/nn-zero-to-hero)：*Zero to Hero* 系列视频的配套 notebook 总仓库。
- [karpathy/minGPT](https://github.com/karpathy/minGPT)：2020 年的教学版 GPT，nanoGPT 是它"更注重能打"的重写。
- [karpathy/build-nanogpt](https://github.com/karpathy/build-nanogpt)：视频 *Let's reproduce GPT-2 (124M)* 的逐步提交仓库。
- [karpathy/llama2.c](https://github.com/karpathy/llama2.c)：用单个纯 C 文件做 Llama 2 推理。

**为什么这样推断**：推文明确给出了**起点**（micrograd，94 行 Python）和**终点**（能彻夜跑实验的 agent）。在 Karpathy 的仓库里，与终点吻合的只有 autoresearch。中间几层，按"每层只加一个新维度"的原则，最自然的顺序就是上表。

### 3.2 每一层的"所有 / 所知 / 不做"

| 仓库 | 负责什么（Owns） | 持有什么（Knows） | 刻意不做什么（Does not do） |
|---|---|---|---|
| micrograd | 反向传播的正确性 | 一张由标量 `Value` 节点构成的计算图 | 不做张量、不做 GPU（只用标量，好让每个梯度都能手算核对） |
| makemore | 语言建模这个任务本身 | 一个名字列表（`names.txt`）和逐级变复杂的模型族 | 不做子词分词、不做大规模训练 |
| minbpe | 文本与整数序列之间的双向映射 | 合并规则表（merges）和词表 | 不训练任何神经网络 |
| nanoGPT | 中等规模 GPT 的预训练和微调 | 模型（约 300 行）+ 训练循环（约 300 行） | 不做对话对齐、不做产品化 |
| llm.c | 不依赖框架的训练实现 | 手写的前向、反向算子和显存布局 | 不追求覆盖多种模型架构 |
| nanochat | "基座模型变成聊天助手"的全流程 | 分词器 → 预训练 → 中期训练 → SFT → 可选 RL → 评测 → 推理服务 | 不追求 SOTA（State of the Art，当前最佳）效果，只求一个脚本端到端跑通 |
| autoresearch | 实验循环的自动化 | 固定的数据与评测、可被修改的训练脚本、人写的研究指令 | 不替人决定研究方向，方向写在指令文件里 |

### 3.3 递进关系图

*这张图回答的问题：每一层在上一层的基础上，加了哪一个新维度？*

```mermaid
flowchart LR
    L1["L1 micrograd<br/>标量自动求导"] -->|"标量 → 张量<br/>+ 语言建模任务"| L2["L2 makemore<br/>字符级语言模型"]
    L2 -->|"字符 → token"| L3["L3 minbpe<br/>BPE 分词器"]
    L3 -->|"小模型 → GPT<br/>+ 规模化训练"| L4["L4 nanoGPT<br/>Transformer 预训练"]
    L4 -->|"PyTorch → C/CUDA"| L5["L5 llm.c<br/>无框架训练"]
    L4 -->|"基座 → 对话产品"| L6["L6 nanochat<br/>全栈 ChatGPT 克隆"]
    L5 -.->|"性能直觉"| L6
    L6 -->|"人跑实验 → agent 跑实验"| L7["L7 autoresearch<br/>自动化研究循环"]
```

注意 **L5 是一条支线**：llm.c 把你带到框架底下，培养的是性能和显存的直觉；nanochat 又回到了 PyTorch，所以它不严格依赖 llm.c。如果你的目标是做应用而不是写算子，L5 可以先跳过。

---

## 4. Running Example：一个贯穿七层的问题

**贯穿示例**：*"让模型学会'接着往下写'：给它一段文本，它预测下一个符号；然后我们不断改进它，直到这个改进过程本身也交给 agent 来做。"*

这个问题在七层里一直没有变，变的是"符号"有多大、"模型"有多复杂、"改进"由谁来做：

| 层 | "符号"是什么 | "模型"是什么 | 损失 / 指标 | 谁在改进 |
|---|---|---|---|---|
| L1 micrograd | 还没有符号，先拟合一个二分类玩具数据 | 小 MLP，由标量节点搭成 | 一个标量 loss | 你，手动调参 |
| L2 makemore | 字符（a–z 加结束符） | bigram → MLP → RNN → Transformer | 下一个字符的交叉熵 | 你 |
| L3 minbpe | BPE token | 不涉及模型（只造"符号"） | 压缩率 | 你 |
| L4 nanoGPT | BPE token（GPT-2 词表） | GPT | 验证集 loss | 你 |
| L5 llm.c | 同上 | 同一个 GPT-2，用 C/CUDA 重写 | 同上 + 吞吐量 | 你 |
| L6 nanochat | 自训的 BPE token | 基座模型 → 对话模型 | 验证 loss + 下游评测 | 你，一键脚本 |
| L7 autoresearch | 同 L6 体系 | agent 修改后的模型 | val_bpb（越低越好） | **agent** |

读后面的每一层时，都回到这个问题上来："这一层里，符号、模型、损失、改进者分别是什么？"

---

## 5. Depth：每一层引入的核心概念

### 5.1 L1 micrograd：梯度从哪里来

**角色回顾**：负责反向传播的正确性；在贯穿示例里，它对应"有了一个 loss，怎么让参数变好"。

**内部设计**（🟡）：

- 核心是一个 `Value` 类，包装一个标量。它记录三样东西：`data`（值）、`grad`（梯度），以及产生它的运算和父节点。
- 每次做 `+`、`*`、`tanh` 或 `relu`，都会新建一个 `Value`，并挂上一个局部的 `_backward` 闭包。这个闭包知道"我的梯度应该怎么分给父节点"，也就是链式法则的一小步。
- 调用 `loss.backward()` 时，先对计算图（一个 DAG）做拓扑排序，再逆序调用每个节点的 `_backward`。这就是**反向模式自动微分**。
- 在这个引擎之上，再搭一个 `Neuron` / `Layer` / `MLP` 的小库，API 刻意模仿 PyTorch。

**⚓ 回到贯穿示例**：下面是笔者按 micrograd 的思路写的**示意代码**（不是仓库原文），展示"一个 loss 怎么把梯度送回参数"：

```python
class Value:
    def __init__(self, data, _children=()):
        self.data, self.grad = data, 0.0
        self._prev, self._backward = set(_children), lambda: None

    def __mul__(self, other):
        out = Value(self.data * other.data, (self, other))
        def _backward():                      # 链式法则：d(out)/d(self) = other
            self.grad  += other.data * out.grad
            other.grad += self.data  * out.grad
        out._backward = _backward
        return out

    def backward(self):
        topo, seen = [], set()
        def build(v):
            if v not in seen:
                seen.add(v)
                for c in v._prev: build(c)
                topo.append(v)
        build(self)
        self.grad = 1.0
        for v in reversed(topo): v._backward()

w, x = Value(3.0), Value(2.0)
loss = w * x
loss.backward()
print(w.grad)   # 2.0 —— loss 对 w 的梯度等于 x
```

注意 `+=`：同一个节点被多处使用时，梯度要**累加**，不能覆盖。这是手写 autograd 时最常见的 bug。

**失败模式**：标量实现极慢，只能当教具，不能真的训练。这正是下一层要换成张量的原因。

### 5.2 L2 makemore：语言建模就是"预测下一个"

**角色回顾**：负责语言建模这个任务；在贯穿示例里，"符号"第一次变成了字符。

**引入的核心概念**（🟡）：

- **任务定义**：给前面的字符，输出下一个字符的概率分布，用交叉熵当 loss。输入一个名字列表，训练好的模型就能"生成更多像名字的东西"，仓库名就是这么来的（make more）。
- **模型阶梯**：bigram 计数表 → MLP（Bengio 2003 那一路）→ CNN（WaveNet 风格）→ RNN、LSTM、GRU → Transformer。**任务不变，只换模型**，你会亲眼看到验证 loss 一级一级往下降。
- **工程基本功**：训练、验证、测试集的划分，学习率，初始化，批归一化（BatchNorm），以及"看激活值和梯度的分布"这类诊断手段。在 *Zero to Hero* 的视频里，这部分讲得最细。

**⚓ 回到贯穿示例**：L1 里你只有一个标量 loss；到了这里，loss 变成了"整个数据集上、每个位置的下一字符交叉熵的平均值"，而且第一次可以**采样**，也就是让模型真的"接着往下写"。

**失败模式**：字符级的序列太长、语义太稀，模型很难学到词级别的结构。这就引出了 L3。

### 5.3 L3 minbpe：模型看到的不是文字，是 token

**角色回顾**：负责文本和整数序列之间的映射；它不训练神经网络，只决定"符号"是什么。

**引入的核心概念**（🟡）：

- **字节级 BPE**：从 256 个字节出发，反复统计最常见的相邻对，把它合并成一个新 token，直到词表达到目标大小。编码时按合并规则依次套用，解码时反向展开。
- 仓库里有几个层次的实现：最基础的版本，加了正则预切分的版本（GPT-2、GPT-4 的做法，避免跨越空格和标点乱合并），以及一个能复现 GPT-4 分词结果的版本。
- 很多"LLM 的怪毛病"，比如数不清字母、算术不稳、非英语更贵、尾随空格导致行为异常，根源都在分词。

**⚓ 回到贯穿示例**：从这一层起，"符号"从字符变成了 token。同样长的上下文窗口，能装下多得多的文本，模型也能直接学到词和词根这一级的规律。

**失败模式**：分词器在训练语料以外的语言或领域上压缩率很差，序列会变长，成本会上升。

### 5.4 L4 nanoGPT：真正的 Transformer 预训练

**角色回顾**：负责中等规模 GPT 的预训练和微调；这是整条阶梯的**中枢**，前三层的概念在这里第一次汇合。

**引入的核心概念**（🟡）：

- **Transformer 解码器**：token 嵌入 + 位置嵌入 → N 个 block（因果自注意力 + MLP，各自带残差连接和 LayerNorm）→ 输出到词表的 logits。模型文件约 300 行。
- **训练循环**：从二进制 token 文件里随机取 batch，使用 AdamW 优化器、学习率预热加余弦衰减、梯度累积、混合精度，以及多卡的分布式数据并行。训练文件也约 300 行。
- **可复现的基准**：在 OpenWebText 上复现 GPT-2（124M）；入门版是在莎士比亚文本上训练字符级小模型，单卡几分钟就能出结果。
- 这一层的前身是 minGPT，配套视频的逐步实现在 build-nanogpt 仓库里（见 3.1 的备选仓库）。

**⚓ 回到贯穿示例**：符号是 L3 的 BPE token，模型是 L2 结尾那个 Transformer 的放大版，损失还是"预测下一个"的交叉熵。不同的是，规模第一次大到需要认真考虑吞吐、显存和训练稳定性。

**失败模式**：loss 发散（学习率过大、初始化不当）、显存溢出、数据加载成为瓶颈。这些都是在这一层第一次真正碰到的。

### 5.5 L5 llm.c：拆掉框架

**角色回顾**：负责不依赖框架的训练实现；它是一条支线，培养性能直觉。

**引入的核心概念**（🟡）：

- 用纯 C 写一个 CPU 参考实现，再用 CUDA 写 GPU 版本，训练的是同一个 GPT-2。每个算子（矩阵乘、注意力、LayerNorm、GELU 激活函数、交叉熵）的**前向和反向都要手写**。
- 你会直面框架替你做掉的事：显存布局、算子融合、内核启动开销、混合精度下的数值稳定性。
- 它通常配一份 PyTorch 参考实现，用来逐层对齐数值，这本身就是一个很好的调试方法论。

**⚓ 回到贯穿示例**：模型和任务都和 L4 一样，只是 `loss.backward()` 不再是一行魔法，而是你自己写的一串反向内核。L1 里手算的链式法则，在这里放大到了张量和 GPU 的尺度。

**失败模式**：数值对不上（反向写错、精度溢出）。所以"和参考实现逐张量对比"是这一层的核心纪律。

### 5.6 L6 nanochat：从基座模型到聊天助手

**角色回顾**：负责"类 ChatGPT"的全流程；在贯穿示例里，"接着往下写"第一次变成了"和人对话"。

**引入的核心概念**（🟡，2025 年 10 月发布）：

- **一个脚本跑通全栈**：自训分词器 → 预训练 → 中期训练（让模型熟悉对话格式、工具调用标记等）→ SFT → 可选的 RL（在数学题这类可验证任务上）→ 评测 → 带 KV Cache 的推理引擎 → 网页聊天界面。
- 宣传口径是"100 美元能买到的最好的 ChatGPT"：在一台 8 卡 H100 节点上跑几个小时，最后生成一份评测报告。
- 代码量控制在一个人能通读的范围，刻意不做复杂的配置系统，改代码就是改配置。

**⚓ 回到贯穿示例**：模型先在海量文本上学会"接着往下写"（预训练），再通过 SFT 学会"按对话格式接着往下写"，最后通过 RL 学会"在可验证的任务上写对"。三个阶段的损失函数其实都是"预测下一个 token"的变体，只是数据和奖励信号不同。

**失败模式**：基座模型太小，SFT 救不回来；RL 奖励设计不当，模型学会钻空子（reward hacking，奖励投机）；评测集泄漏到训练数据里，分数虚高。

### 5.7 L7 autoresearch：把"改进"交给 agent

**角色回顾**：负责实验循环的自动化；在贯穿示例里，"谁在改进"第一次从人变成了 agent。

**设计**（🟡，2026 年 3 月前后发布，细节以仓库 README 为准）：

- 三个文件，职责分明：
  - **固定部分**：数据准备、分词器、评测函数，agent **不能改**，保证不同实验之间的指标可比。
  - **训练脚本**：模型结构、优化器、超参数、训练循环，agent **可以随便改**。
  - **研究指令**：一份人写的 Markdown 文件，告诉 agent 研究目标、规则和约束。人的工作从"写训练代码"变成了"写研究指令"。
- **固定时间预算**：每次实验只训练固定的几分钟，用验证集的 BPB 当唯一指标。BPB 与分词器无关，即使 agent 改动影响到 token 粒度，指标仍然可比。
- **保留或回滚**：指标变好就保留改动，变差就丢弃，然后进入下一轮。按"每轮约 5 分钟"粗算，一小时十来轮，一晚上能跑上百次实验。

**⚓ 回到贯穿示例**：任务（预测下一个符号）、模型（nanochat 体系的小 GPT）、指标（val_bpb）都是现成的，前六层你都亲手做过。现在你写下"去试试让验证 BPB 更低"，然后去睡觉，第二天早上看 agent 留下的实验日志。

**失败模式**：

- **指标投机**：如果评测部分没有锁死，agent 可能"优化"评测本身，而不是模型。这就是评测部分必须固定、不能让 agent 碰的原因。
- **短预算偏差**：几分钟训练里最优的改动，不一定在长训练里也最优。
- **噪声误判**：单次实验的随机波动可能被当成改进，需要重复运行或设置显著性门槛。

---

## 6. Walkthrough：按顺序学完一遍的心智路线

*这张图回答的问题：学完每一层，你手里多了什么能力？*

```mermaid
sequenceDiagram
    participant 你
    participant L1 as micrograd
    participant L2 as makemore
    participant L3 as minbpe
    participant L4 as nanoGPT
    participant L5 as llm.c
    participant L6 as nanochat
    participant L7 as autoresearch
    你->>L1: 手写 Value 与 backward
    L1-->>你: 能手算并验证任意梯度
    你->>L2: 同一任务换五种模型
    L2-->>你: 能读懂 loss 曲线与诊断训练
    你->>L3: 实现 BPE 编码与解码
    L3-->>你: 理解模型看到的世界
    你->>L4: 从零预训练一个小 GPT
    L4-->>你: 能独立训练 Transformer
    你->>L5: 选修：C/CUDA 重写
    L5-->>你: 具备性能与显存直觉
    你->>L6: 跑通 speedrun 全流程
    L6-->>你: 理解基座到对话的完整链路
    你->>L7: 写研究指令，交给 agent
    L7-->>你: 一夜的实验日志
```

按层展开，每层你实际在做的事：

1. **L1 micrograd（建议 1 周）**：跟着视频手写引擎，然后**不看代码重写一遍**。验收标准：给你任意一个由 `+`、`*`、`tanh` 组成的小表达式，能手算出每个叶子节点的梯度，并且和代码输出一致。
2. **L2 makemore（2–3 周）**：同一个 `names.txt`，依次实现 bigram、MLP、RNN 和 Transformer，把每个模型的验证 loss 记在一张表里。验收标准：能解释为什么每换一种模型 loss 会下降，以及初始化和 BatchNorm 解决了什么问题。
3. **L3 minbpe（3–5 天）**：先实现基础版，再加正则预切分，最后对照 GPT-4 的分词结果。验收标准：能说清楚为什么同一句话的中文比英文多出好几倍 token。
4. **L4 nanoGPT（2–3 周）**：先在莎士比亚文本上跑通字符级模型，再尝试小规模的 OpenWebText 训练；读懂模型文件和训练文件的每一行。验收标准：能不看代码画出一个 Transformer block 的数据流，并解释每个训练技巧（预热、梯度累积、混合精度）的作用。
5. **L5 llm.c（选修，2–4 周）**：至少读懂 CPU 参考实现里的一个完整前向和反向（例如 LayerNorm），并和 PyTorch 逐张量对齐。验收标准：能解释一个算子的反向为什么要那样写。
6. **L6 nanochat（2–3 周，需要租 GPU）**：先读 speedrun 脚本理清阶段，再逐个阶段读代码；如果预算有限，可以缩小模型和数据只跑流程。验收标准：能画出从原始文本到网页对话的完整流水线，并说出每个阶段的数据和目标。
7. **L7 autoresearch（1 周）**：先读研究指令文件，理解"人只写意图"的分工；再跑一晚，第二天逐条复盘 agent 的改动，看哪些改进是真的、哪些是噪声。验收标准：能写出一份约束清晰、指标不可被投机的研究指令。

**回扣第 1 节**：断崖之所以存在，是因为框架和论文之间缺一套"可运行、可读、层层递进"的中间件。这七层正好补上了：L1–L2 给梯度和训练的直觉，L3–L4 给现代 LLM 的骨架，L5 给性能的直觉，L6 给全流程，L7 把你从"跑实验的人"变成"设计实验的人"。

---

## 7. 与推文"彻夜跑实验的 Agent"的呼应及存疑点

### 7.1 "彻夜跑实验的 agent"不是纯修辞

推文终点的描述，与 Karpathy 的 **autoresearch** 仓库高度吻合：固定几分钟一轮的实验预算、agent 自主修改训练脚本、按验证指标决定保留还是回滚、一晚上跑上百轮。笔者的知识可以确认这个仓库存在（🟡），但本次没能联网核对它当前的 README 和 star 数。

### 7.2 存疑点清单

| # | 存疑点 | 状态 |
|---|---|---|
| 1 | 推文的 7 个仓库具体是哪 7 个 | ❓ 原文截断，3.1 的清单是推断；L2、L3、L5 的位置可能被 nn-zero-to-hero、minGPT、llama2.c 或 build-nanogpt 替代 |
| 2 | "合计 320,522 stars" | ❓ 推文说法，未复算 |
| 3 | 各仓库的 star 数 | ❓ 除 micrograd 的 19.6K（推文）外，均未核对 |
| 4 | micrograd "94 行" | ✅ 推文说法；仓库 README 的口径是"约 100 行的自动求导引擎 + 约 50 行的神经网络库"（🟡），两者量级一致 |
| 5 | "完整 AI 学位" | 推文的营销修辞：主线只覆盖语言模型，不覆盖视觉、扩散模型和经典机器学习；也没有作业、考核和证书 |
| 6 | 各层的时间建议 | 笔者的经验估计，不是任何官方说法 |
| 7 | nanochat 和 autoresearch 的细节（成本、时长、文件划分） | 🟡 依据发布时的公开信息，项目还在演进，以仓库 README 为准 |

### 7.3 结论

1. **这条路径的价值是真的**：起点和终点都有据可查，中间各层的仓库都确实存在，"每层只加一个新维度"的递进结构也成立。
2. **"7 个仓库"的具体组合需要自己核对**：最稳妥的做法是打开 [github.com/karpathy](https://github.com/karpathy) 按 star 排序，对照本文 3.1 的表格确认。
3. **学习顺序比仓库清单更重要**：即使推文的组合和本文不同，"标量梯度 → 语言建模 → 分词 → Transformer 预训练 →（选修：无框架）→ 对话全栈 → 自动化研究"这个顺序，依然是从框架用户走到研究者最平滑的一条路。
