# 在 VS Code 里用 PlantUML 和 Graphviz 画图：从一段文本到一张图的渲染链路

*装个 VS Code 插件、下载一个 jar、按一下 Alt+D，图就出来了。可一旦换台机器，就会遇到预览报「Cannot find Graphviz」、中文变成方块、公司代码被发到公网服务器这类问题。本文不只讲配置步骤，而是把这条渲染链路拆开：扩展、Java 运行时与 plantuml.jar、布局引擎（Graphviz dot 或 Smetana）、PlantUML Server。用一个例子从写下第一行文本跟到导出 SVG，最后给出每个环节的常见故障。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| UML | Unified Modeling Language | 统一建模语言 |
| DOT | DOT graph description language | Graphviz 的图描述语言 |
| JRE | Java Runtime Environment | Java 运行时环境 |
| JVM | Java Virtual Machine | Java 虚拟机 |
| SVG | Scalable Vector Graphics | 可缩放矢量图形 |
| PNG | Portable Network Graphics | 便携式网络图形 |
| PDF | Portable Document Format | 便携式文档格式 |
| CI | Continuous Integration | 持续集成 |
| PATH | PATH environment variable | 可执行文件搜索路径环境变量 |

---

## 1. Why：为什么要「用文本画图」

画架构图、时序图，最常见的做法是打开 draw.io、Visio 或 PPT 拖框连线。这种方式有几个绕不开的痛点：

- **没法 diff。** 图是二进制或一大坨 XML，代码评审时看不出「这次改了哪条箭头」；
- **和代码分离。** 图放在网盘或 Wiki 里，代码改了图没改，半年后没人敢信；
- **改一处要重排全图。** 在时序图中间插一个参与者，后面所有框都要手动挪；
- **风格不统一。** 十个人画出十种字体和配色。

「图即代码」（diagrams as code）的思路是：**图用纯文本描述，由工具自动布局并渲染**。文本能进 Git、能 diff、能评审；布局交给算法，插一个节点不用手动挪。

这一类工具里，最常见的有三个：

- **Graphviz**（1991 年起源于 AT&T 实验室）：用 DOT 语言描述任意有向或无向图，由 `dot` 等布局引擎自动排版。它是通用的「图布局内核」，但不懂 UML 语义，写时序图很别扭；
- **PlantUML**：专门面向 UML 和软件工程图（时序、类、组件、状态、部署、活动……）的文本语法。它自己画时序图，其他很多图类型的布局则**借用 Graphviz**；
- **Mermaid**：浏览器端 JavaScript 渲染，GitHub 和许多 Markdown 预览器原生支持。本仓库的文章大多用它。

PlantUML 和 Graphviz 的组合之所以值得单独讲，是因为它的渲染链路比 Mermaid 长：**需要 Java、需要 jar、某些图还需要 Graphviz 或它的替代品**。链路上任何一环缺失，预览就会失败，而且失败信息往往不指向真正的原因。

## 2. What：定义与边界

**一句话定义**：在 VS Code 里使用 PlantUML，是由一个编辑器扩展把 `.puml` 文本交给本地的 Java 程序 `plantuml.jar`（或远程的 PlantUML Server）渲染，`plantuml.jar` 在需要自动布局时再调用 Graphviz 的 `dot`（或内置的 Smetana 引擎），最终产出 SVG 或 PNG。这样就能把图像代码一样写在仓库里、实时预览、批量导出。

**边界：**

- **PlantUML 不是通用绘图工具。** 它擅长有固定语义的工程图；要画一张像素级排版的营销图，还是用 draw.io 或 Figma；
- **布局你只能「建议」，不能「指定」。** 可以用方向、隐藏连线、分组去影响 Graphviz，但不能把某个框钉在某个坐标上。这是自动布局的代价；
- **VS Code 扩展本身不渲染。** 它只负责调用、预览和导出。渲染质量、语法支持都由 `plantuml.jar` 的版本决定；
- **Graphviz 不懂 UML。** 直接写 DOT 适合依赖图、调用图、状态机草图这类「点和边」的图。

**与近邻的对比：**

| 工具 | 渲染位置 | 依赖 | 最适合 |
|---|---|---|---|
| PlantUML | 本地 JVM 或 PlantUML Server | Java；部分图需要 Graphviz | 完整的 UML 图族、大型时序图、需要统一主题的团队文档 |
| Graphviz（DOT） | 本地 `dot` 可执行文件 | Graphviz 安装包 | 依赖图、调用图、任意网络结构，节点多也能排得开 |
| Mermaid | 浏览器（JavaScript） | 无（平台原生支持） | 随 Markdown 渲染的轻量流程图、时序图，GitHub 即开即看 |
| draw.io | 编辑器里手工拖拽 | 无 | 需要精确摆放的复杂架构图 |

## 3. Concept Map：全貌

### 3.1 领域映射

| 现实问题里的元素 | 概念 | 为什么这样抽象 |
|---|---|---|
| 「一张图的描述」 | **图源文件**（`.puml` / `.pu` / `.plantuml` / `.wsd`，以及 `.dot` / `.gv`） | 纯文本、可 diff；一个文件里可以用多组 `@startuml ... @enduml` 放多张图 |
| 「这张图是哪种图」 | **图类型**：由内容推断（出现 `->` 和参与者就是时序图，出现 `class` 就是类图），或由 `@startmindmap`、`@startdot` 这类起始标记显式声明 | 不同图类型走不同的渲染路径，决定是否需要 Graphviz |
| 「把框和线摆放好」 | **布局引擎**：PlantUML 自带的时序图引擎；Graphviz `dot`；Smetana（`dot` 的 Java 移植，内置于 jar） | 布局是最难的部分，PlantUML 选择复用成熟的 Graphviz 算法，而不是自己重写 |
| 「统一字体、配色」 | **skinparam / 主题**（`!theme`、`skinparam defaultFontName`） | 把风格从图内容里抽出来，可放进公共 include 文件 |
| 「复用公共片段」 | **预处理器**：`!include`、`!define`、变量与函数 | 让几十张图共享同一套主题和组件定义 |
| 「产出物」 | **输出格式**：SVG、PNG、纯文本（ASCII 时序图）、PDF 等 | SVG 适合文档和缩放，PNG 适合贴到不支持 SVG 的地方 |

### 3.2 关键角色

| 角色 | 负责（Owns） | 掌握（Knows） | 刻意不做（Does not do） |
|---|---|---|---|
| **VS Code 扩展**（jebbs 的 PlantUML 扩展） | 识别光标所在的图、调用渲染器、显示预览、批量导出 | `plantuml.*` 配置项：渲染方式、jar 路径、java 路径、导出格式和目录 | 不解析 PlantUML 语法，不做布局 |
| **Java 运行时 + plantuml.jar** | 解析文本、执行预处理、选择布局方式、生成图形 | 语法、主题、字体、输出格式；Graphviz 在哪里 | 不自己实现通用图布局（交给 dot 或 Smetana） |
| **布局引擎**（Graphviz `dot` / Smetana） | 根据节点和边算出坐标与走线 | 纯图结构：节点、边、分组、方向 | 不懂 UML 语义，不管字体和样式 |
| **PlantUML Server**（可选） | 通过 HTTP 提供和 jar 相同的渲染能力 | 编码在 URL 里的图源文本 | 不存储你的图；但文本会经过网络 |
| **Graphviz 命令行**（直接渲染 `.dot`） | 把 DOT 文件渲染成 SVG/PNG | DOT 语法、多种布局引擎（dot、neato、fdp、circo 等） | 不理解 PlantUML 语法 |

### 3.3 协作总览

```mermaid
flowchart TD
    A["图源文件<br/>order-flow.puml"] --> B["VS Code 扩展"]
    B -->|render=Local| C["java -jar<br/>plantuml.jar"]
    B -->|render=PlantUMLServer| S["PlantUML Server<br/>（HTTP）"]
    C --> D{"图类型"}
    D -->|时序图| E["内置时序引擎"]
    D -->|类/组件/状态等| F{"布局引擎"}
    F -->|默认| G["Graphviz dot<br/>（外部进程）"]
    F -->|pragma smetana| H["Smetana<br/>（jar 内置）"]
    E --> I["SVG / PNG"]
    G --> I
    H --> I
    S --> I
    I --> J["预览面板 / 导出文件"]
```

*图注：一段文本变成一张图要经过哪几站，每个分叉由什么决定。*

两个最常见的故障路径在第 5 节展开：**「找不到 Graphviz」**（时序图正常、类图报错，是最典型的症状），以及**「渲染方式选错」**（无意间把内部图发到了公网服务器）。

## 4. Running Example：贯穿全文的场景

一位后端工程师要给订单服务补文档，在仓库里新建 `docs/diagrams/order-flow.puml`，里面放两张图：

1. **时序图**：用户下单 → API 网关 → 订单服务 → 库存服务 → 消息队列；
2. **组件图**：订单服务及其依赖的数据库、缓存、队列。

另外，为了看清模块之间的依赖，她还用脚本生成了一个 `docs/diagrams/deps.dot`。

浅层走一遍：

- 她把光标放在第一张图里按 Alt+D，**VS Code 扩展**找到光标所在的 `@startuml` 块，按配置 `render=Local` 调用 **Java 运行时**执行 **plantuml.jar**；
- jar 判断这是**时序图**，用内置引擎完成布局，返回 SVG，扩展在右侧显示预览；
- 光标移到第二张图，jar 判断这是**组件图**，需要**布局引擎**，于是去找 **Graphviz dot**。新电脑上没装 Graphviz，预览变成一张报错图；
- 她安装 Graphviz（或在图里加一行 `!pragma layout smetana`），预览恢复；中文在 PNG 导出里成了方块，她用 **skinparam** 指定字体解决；
- 最后用扩展的导出命令把两张图输出成 SVG 放进 `docs/`；`deps.dot` 则直接由 **Graphviz 命令行**渲染。如果她当初选的是 **PlantUML Server**，这些图源就会经过公网。

## 5. Depth Dives：逐个角色深入

### 5.1 VS Code 扩展：调度者

**角色回顾：** 负责「哪张图、交给谁渲染、结果放哪」，出场于例子的预览和导出。

**内部设计。** 市场上最常用的是 jebbs 开发的「PlantUML」扩展（扩展 ID `jebbs.plantuml`）。它做的事情是：

1. **定位图**：在当前文件里找到包住光标的 `@startXXX ... @endXXX` 块，一个文件多张图时只渲染当前这张；
2. **选择渲染器**：`plantuml.render` 为 `Local` 时启动一个 Java 子进程，为 `PlantUMLServer` 时把文本编码后请求 `plantuml.server` 指向的地址；
3. **预览**：在 Webview 面板里显示结果，保存或编辑时自动刷新；
4. **导出**：`PlantUML: Export Current Diagram`、`Export Current File Diagrams`、`Export Workspace Diagrams` 三档，格式由 `plantuml.exportFormat` 决定，输出到 `plantuml.exportOutDir`。

它还提供语法高亮、代码片段，以及在 Markdown 预览里渲染语言标记为 `plantuml` 的代码块的能力（具体行为随扩展版本和渲染设置变化）。

常用配置，按本地渲染写在工作区的 `.vscode/settings.json` 里：

```jsonc
{
  "plantuml.render": "Local",
  "plantuml.jar": "/Users/me/bin/plantuml.jar",        // 不设置则用扩展自带的 jar
  "plantuml.java": "/opt/homebrew/opt/openjdk/bin/java", // java 不在 PATH 时才需要
  "plantuml.commandArgs": [
    "-DGRAPHVIZ_DOT=/opt/homebrew/bin/dot",             // 显式告诉 jar 去哪找 dot
    "-DPLANTUML_LIMIT_SIZE=8192"                          // 大图不被截断
  ],
  "plantuml.exportFormat": "svg",
  "plantuml.exportOutDir": "docs/diagrams/out"
}
```

**交互。** 向下：本地模式下以子进程方式运行 `java -jar plantuml.jar`，把图源文本交给它，拿回图像字节；服务器模式下发 HTTP GET。向上：只和编辑器交互。它不缓存布局结果，每次刷新都是一次完整渲染。

**⚓ 回到例子。** 工程师按 Alt+D（macOS 上是 Option+D）时，光标在第一张图里，扩展只截取第一个 `@startuml ... @enduml` 交给 jar。这也解释了一个常见困惑：同一个文件里第二张图写错了，第一张图的预览照样正常。

**失败行为。**

- **`java` 找不到**：预览报 `spawn java ENOENT` 一类的错误。要么把 Java 加进 PATH，要么设置 `plantuml.java`。从 Dock 启动的 VS Code 不一定继承终端里的 PATH，这是「终端里能跑、编辑器里不行」的常见原因；
- **jar 路径写错**：扩展会退回自带的 jar，或者直接报错。先用 `java -jar <路径> -version` 在终端确认这个路径可用。

### 5.2 Java 运行时 + plantuml.jar：解析与渲染

**角色回顾：** 链路的核心，负责把文本变成图形，出场于例子的每一次渲染。

**内部设计。** `plantuml.jar` 是一个独立的 Java 程序（GPL、LGPL、MIT 等几种许可证的发行版都有）。一次渲染的内部步骤：

1. **预处理**：展开 `!include`、`!define`、变量、条件与函数，得到纯净的图源；
2. **识别图类型**：依据起始标记（`@startuml`、`@startmindmap`、`@startgantt`、`@startdot` 等）和内容中的关键字；
3. **选择布局方式**：时序图、甘特图、思维导图等由 PlantUML 自己的引擎排版；类图、组件图、用例图、状态图、部署图、对象图等「点和边」类型，交给 Graphviz 风格的布局引擎；
4. **应用样式**：`skinparam`、`!theme`、`<style>` 决定字体、颜色、线型；
5. **输出**：`-tsvg`、`-tpng`、`-ttxt` 等选项选择格式。

它也可以完全脱离 VS Code 使用，这正是 CI 里批量生成图片的方式：

```bash
# 查看版本，并检查 Graphviz 是否可用（输出最后应出现 "Installation seems OK"）
java -jar ~/bin/plantuml.jar -version
java -jar ~/bin/plantuml.jar -testdot

# 把目录下所有 .puml 渲染成 SVG，放到 out/
java -jar ~/bin/plantuml.jar -tsvg -o out docs/diagrams/*.puml

# 从标准输入读、向标准输出写：编辑器集成常用的模式
cat order-flow.puml | java -jar ~/bin/plantuml.jar -pipe -tsvg > order-flow.svg
```

**交互。** 上游是扩展或命令行；下游在需要时以**外部进程**的方式调用 `dot`：把 PlantUML 生成的 DOT 描述通过管道交给 `dot`，拿回带坐标的结果，再由 PlantUML 自己画出最终的 UML 样式。也就是说，`dot` 只负责算位置，画出来的箭头、图标和字体仍由 PlantUML 负责。

**⚓ 回到例子。** 第一张图的源文件：

```plantuml
@startuml order-sequence
skinparam defaultFontName "PingFang SC"
actor 用户
participant "API 网关" as GW
participant "订单服务" as Order
participant "库存服务" as Stock
queue "消息队列" as MQ

用户 -> GW : POST /orders
GW -> Order : 创建订单
Order -> Stock : 预占库存
Stock --> Order : 成功
Order -> MQ : 发布 OrderCreated
Order --> GW : 201 Created
GW --> 用户 : 订单号
@enduml
```

jar 看到 `actor`、`participant` 和 `->`，判定为时序图，由内置引擎完成排版，**全程不碰 Graphviz**。这就是为什么在没装 Graphviz 的机器上，时序图照样能预览。

第一行的 `skinparam defaultFontName` 在这里是刚需：PNG 输出时，JVM 用指定字体把文字画进位图；默认字体如果没有中文字形，就会画出方块。SVG 输出虽然由浏览器渲染文字，但字宽是 jar 按它选定的字体算出来的，字体不对也会导致文字溢出框外。

**失败行为。**

- **大图被截断**：PNG 默认的最大边长是 4096 像素，超出部分被裁掉。用 `-DPLANTUML_LIMIT_SIZE=8192` 放宽，或者改用 SVG；
- **语法错误**：jar 不会抛异常退出，而是输出一张红色的错误图，标出出错的行号。预览里看到红字，先看行号；
- **jar 版本太旧**：新语法（如 `<style>` 块、某些新的图类型）不被识别，报语法错误。团队内固定 jar 版本，并把它写进文档或 CI 镜像。

### 5.3 布局引擎：Graphviz dot 与 Smetana

**角色回顾：** 负责给「点和边」类的图算坐标，出场于例子的第二张图（组件图）。

**内部设计。** `dot` 是 Graphviz 里专门处理**分层有向图**的布局程序，其算法大致分四步：给节点分层（rank），层内排序以减少边交叉，计算具体坐标，最后用样条曲线画边。UML 的类图、组件图天然是「有方向的依赖」，正好适合。

PlantUML 对布局引擎有三种来源：

| 来源 | 如何启用 | 优点 | 代价 |
|---|---|---|---|
| 外部 Graphviz `dot` | 默认；jar 在常见路径或 `GRAPHVIZ_DOT` 指定的位置查找 | 最成熟，复杂图效果最好 | 每台机器都要安装，版本差异会导致布局细微不同 |
| Smetana | 图内写 `!pragma layout smetana` | 纯 Java，jar 自带，零外部依赖，CI 镜像更轻 | 是 `dot` 的移植版，个别复杂图的效果不如原版 |
| 其他实验性引擎 | 见所用版本的官方文档 | — | 稳定性随版本变化 |

Graphviz 本身还带有其他布局程序：`neato`、`fdp`（力导向，适合无明确方向的网状图）、`circo`（环形）、`twopi`（放射状）。直接写 DOT 时可以按图的形状选择。

**⚓ 回到例子。** 第二张图：

```plantuml
@startuml order-components
skinparam defaultFontName "PingFang SC"
' 没有安装 Graphviz 时，取消下一行注释，改用 jar 内置的 Smetana
' !pragma layout smetana
left to right direction

component "订单服务" as Order
database "订单库\nPostgreSQL" as DB
component "Redis 缓存" as Cache
queue "消息队列" as MQ
component "库存服务" as Stock

Order --> DB
Order --> Cache
Order --> MQ
Order ..> Stock : HTTP
@enduml
```

*注：PlantUML 的标签里换行写 `\n`，这是 PlantUML 自己的语法；本文 Mermaid 图里的换行则一律用 `<br/>`，两者不要混用。*

在新电脑上预览时，jar 需要 `dot`，按默认路径找不到，于是输出一张写着类似「Dot executable ... does not exist」「Cannot find Graphviz」的报错图。修复有两条路：

```bash
# 方案一：安装 Graphviz（macOS 示例），再确认 jar 能找到它
brew install graphviz
dot -V
java -jar ~/bin/plantuml.jar -testdot
```

方案二：取消 `!pragma layout smetana` 那行的注释，完全不依赖外部程序。对文档里这种十来个节点的图，两种结果几乎没有差别。

`deps.dot` 则绕开 PlantUML，直接交给 Graphviz：

```dot
digraph deps {
  rankdir=LR;
  node [shape=box, fontname="PingFang SC"];
  "api-gateway" -> "order-service";
  "order-service" -> "stock-service";
  "order-service" -> "payment-service";
  "payment-service" -> "stock-service" [style=dashed, label="回滚"];
}
```

```bash
dot -Tsvg docs/diagrams/deps.dot -o docs/diagrams/out/deps.svg
```

同样的内容也可以包进 PlantUML 的 `@startdot ... @enddot` 块，让同一个扩展预览；但这条路径仍然要调用外部的 `dot`。

**失败行为。**

- **Graphviz 装了但 jar 找不到**：常见于 Apple Silicon 上 Homebrew 装在 `/opt/homebrew/bin`，而旧版 jar 只在 `/usr/local/bin` 等路径查找。用 `-DGRAPHVIZ_DOT=...`（写进 `plantuml.commandArgs`）或环境变量 `GRAPHVIZ_DOT` 指定；
- **同一份源码不同机器布局不一样**：Graphviz 版本不同所致。需要稳定输出的场景（如 CI 生成并提交图片），固定 Graphviz 版本，或统一改用 Smetana；
- **布局「不听话」**：Graphviz 只接受建议。可以用 `left to right direction`、`-[hidden]->` 隐藏边、`together { }` 分组来影响它；再不行，说明这张图该拆了。

### 5.4 PlantUML Server：远程渲染

**角色回顾：** 本地渲染的替代方案，出场于例子的「如果当初选的是服务器模式」。

**内部设计。** PlantUML Server 是把 jar 包进一个 Web 应用。客户端把图源文本压缩，再用 PlantUML 专用的类 Base64 字母表编码，拼进 URL，例如 `https://www.plantuml.com/plantuml/svg/<编码后的文本>`，服务器解码、渲染后返回图像。扩展的 `PlantUMLServer` 模式就是这样工作的，一些 Markdown 平台嵌入 PlantUML 也是这个原理。

**⚓ 回到例子。** 如果工程师当初接受了「不用装 Java，直接用服务器」的建议，把 `plantuml.render` 设成 `PlantUMLServer` 且 `plantuml.server` 指向公网官方地址，那么她写下的服务名、内部接口路径、依赖关系，每预览一次都会编码进 URL 发给第三方服务器。对开源项目无所谓；对公司内部架构图，这就是一次信息外泄。

两种合规的做法：

```bash
# 方案一：在本机或内网跑一个私有 PlantUML Server
docker run -d -p 8080:8080 plantuml/plantuml-server:jetty
```

```jsonc
// 然后让扩展指向它
{
  "plantuml.render": "PlantUMLServer",
  "plantuml.server": "http://localhost:8080"
}
```

方案二：回到 `Local` 渲染，这也是本文例子采用的方式。

**失败行为。**

- **图太大**：文本全部编码在 URL 里，超长的图可能超出服务器或代理的 URL 长度限制而请求失败。这种图建议本地渲染；
- **网络或代理问题**：公司网络拦截外部服务时，预览会一直转圈或超时。没有网络的环境只能用本地渲染；
- **版本不可控**：公网服务器随时升级，渲染结果可能变化。自建服务器时可以固定镜像版本。

## 6. Walkthrough：把例子完整走一遍

```mermaid
sequenceDiagram
    participant Dev as 工程师
    participant Ext as VS Code 扩展
    participant JVM as java + plantuml.jar
    participant Dot as Graphviz dot
    participant FS as docs/ 目录
    Dev->>Ext: 光标在时序图<br/>按 Alt+D
    Ext->>JVM: 第 1 个 @startuml 块
    JVM->>JVM: 预处理，判定时序图<br/>内置引擎排版
    JVM-->>Ext: SVG
    Dev->>Ext: 光标移到组件图
    Ext->>JVM: 第 2 个 @startuml 块
    JVM->>Dot: DOT 描述
    Dot-->>JVM: 失败：未安装
    JVM-->>Ext: 报错图
    Dev->>Dev: brew install graphviz<br/>或启用 smetana
    Ext->>JVM: 重新渲染
    JVM->>Dot: DOT 描述
    Dot-->>JVM: 节点坐标与走线
    JVM-->>Ext: SVG
    Dev->>Ext: Export Current<br/>File Diagrams
    Ext->>JVM: 两张图，-tsvg
    JVM-->>FS: order-sequence.svg<br/>order-components.svg
```

*图注：例子的完整过程，包括一次故障和修复。*

**第一站：时序图。** 工程师写下 `order-sequence`，按 Alt+D。扩展读取 `.vscode/settings.json`，看到 `render=Local`，启动 `java -jar /Users/me/bin/plantuml.jar`，只把光标所在的那个 `@startuml ... @enduml` 交过去。jar 做完预处理，从 `actor`、`participant` 和箭头判定这是时序图，用内置引擎排版；`skinparam defaultFontName "PingFang SC"` 让它按苹方字体计算中文宽度。SVG 回到扩展，右侧出现预览。此时 Graphviz 是否存在无关紧要。

**第二站：组件图。** 光标移到 `order-components`。jar 判定这是组件图，需要布局引擎，生成一份 DOT 描述，尝试调用 `dot`，失败，于是输出一张报错图。工程师在终端执行 `java -jar ~/bin/plantuml.jar -testdot` 确认问题，然后二选一：`brew install graphviz`（Apple Silicon 上再在 `plantuml.commandArgs` 里加 `-DGRAPHVIZ_DOT=/opt/homebrew/bin/dot`），或者在图里启用 `!pragma layout smetana`。重新预览时，`dot`（或 Smetana）把节点坐标和边的走线交回 jar，jar 再画上组件图标、数据库圆柱和队列形状，输出 SVG。

**第三站：导出与提交。** 她执行 `PlantUML: Export Current File Diagrams`，扩展对文件里的两张图各跑一次 jar，按 `exportFormat=svg` 输出到 `docs/diagrams/out/`，文件名取自 `@startuml` 后面的图名。`deps.dot` 用 `dot -Tsvg` 单独生成。最后她把 `.puml`、`.dot` 源文件和导出的 SVG 一起提交；在 CI 里用同一条 `java -jar plantuml.jar -tsvg` 命令重新生成并比对，就能发现「改了源码忘了重新导出」的情况。

**第四站：没走的那条路。** 整个过程中没有任何图源离开她的电脑。如果 `render` 被设成指向公网的 `PlantUMLServer`，第一站和第二站的每一次预览都会把图源编码进 URL 发出去。对内部文档，要么 `Local`，要么自建服务器。

**排障速查：**

| 现象 | 出问题的环节 | 处理 |
|---|---|---|
| 所有图都预览失败，提示找不到 java | 扩展 → Java | 安装 JRE；设置 `plantuml.java`；从终端用 `code .` 启动 VS Code 以继承 PATH |
| 时序图正常，类图或组件图报 Graphviz 错误 | jar → dot | 安装 Graphviz 并用 `-testdot` 验证；指定 `GRAPHVIZ_DOT`；或 `!pragma layout smetana` |
| 中文是方块或溢出框外 | jar 的字体 | `skinparam defaultFontName` 指定系统中已安装的中文字体 |
| 大图右侧或底部被截断 | jar 的尺寸上限 | `-DPLANTUML_LIMIT_SIZE=8192` 或改用 SVG |
| 不同机器上布局不同 | dot 版本 | 固定 Graphviz 版本，或统一使用 Smetana |
| 预览一直转圈 | 服务器模式的网络 | 改为 Local 或自建服务器 |

**回到起点。** 第 1 节的问题是：拖拽画的图没法 diff、和代码脱节、改一处要重排全图。PlantUML 和 Graphviz 用文本描述图、用算法负责布局，解决了这些问题，代价是多出一条渲染链路：扩展负责调度，jar 负责解析和绘制，dot 或 Smetana 负责布局，服务器是可选的远程替身。按这条链路逐站排查，任何「预览不出来」的问题都能定位到具体哪一站。

---

*延伸阅读：[VS-Code](./VS-Code.md)*

*说明：扩展设置项名称、PlantUML 的默认尺寸上限和布局引擎选项依据 jebbs.plantuml 扩展与 PlantUML 官方文档整理，写作时未能联网核对最新版本；不同版本间可能略有差异，请以所装版本的文档为准。*
