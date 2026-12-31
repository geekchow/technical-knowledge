# OpenTelemetry 原理：一条 Trace 如何从 SDK 穿过 Collector 到达后端

*OpenTelemetry 不是又一个监控后端，而是一套把遥测数据的「产生」和「去向」解耦的标准。理解 API 与 SDK 的分层、上下文传播和 Collector 流水线这三件事，就理解了它的全部设计。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| OTel | OpenTelemetry | 开放遥测标准 |
| OTLP | OpenTelemetry Protocol | OpenTelemetry 传输协议 |
| SDK | Software Development Kit | 软件开发工具包 |
| API | Application Programming Interface | 应用程序编程接口 |
| APM | Application Performance Monitoring | 应用性能监控 |
| W3C | World Wide Web Consortium | 万维网联盟 |
| HTTP | Hypertext Transfer Protocol | 超文本传输协议 |
| gRPC | gRPC Remote Procedure Calls | gRPC 远程过程调用框架 |
| MDC | Mapped Diagnostic Context | 映射诊断上下文（日志框架） |
| EKS | Elastic Kubernetes Service | 亚马逊托管 Kubernetes 服务 |
| JVM | Java Virtual Machine | Java 虚拟机 |
| OOM | Out Of Memory | 内存溢出 |

---

## 1. 问题从哪里来

一个请求在微服务架构里会穿过网关、订单服务、库存服务、消息队列和数据库。出问题时，运维手里通常只有三样东西：

- **指标**：告诉你「慢了」「错了」，但不告诉你慢在哪一跳；
- **日志**：每个服务各写各的，靠时间戳人工拼接；
- **链路追踪**：能还原一次请求的完整调用树，但过去每家 APM（Application Performance Monitoring，应用性能监控）厂商都有自己的探针和数据格式。

第三点是历史包袱的根源：一旦在代码里埋了某厂商的 SDK（Software Development Kit，软件开发工具包），换后端就意味着改代码。OpenTelemetry（下文简称 OTel）由 OpenTracing 与 OpenCensus 两个项目在 2019 年合并而来，目标很朴素：**埋点只做一次，数据想送去哪就送去哪**。

为此它定义了四样东西：

1. 一套与语言无关的数据模型（Trace、Metric、Log 三种信号）；
2. 每种语言的 API 与 SDK；
3. 一个独立进程 Collector；
4. 一种传输协议 OTLP（OpenTelemetry Protocol，OpenTelemetry 传输协议）。

## 2. 总体架构

```mermaid
flowchart LR
    subgraph app["应用进程"]
        code["业务代码 / 框架"] --> api["OTel API"]
        api --> sdk["OTel SDK<br/>采样 · 批处理 · 导出"]
    end
    sdk -->|"OTLP gRPC 4317<br/>或 HTTP 4318"| agent["Collector Agent<br/>DaemonSet / Sidecar"]
    agent --> gw["Collector Gateway<br/>集中处理"]
    gw --> b1["Jaeger / Tempo"]
    gw --> b2["Prometheus"]
    gw --> b3["Splunk / Datadog"]
```

这张图里有两条关键的「解耦线」：

- **API 与 SDK 之间**：库作者只依赖 API，应用所有者决定装不装 SDK；
- **应用与后端之间**：应用只会说 OTLP，后端换成什么由 Collector 的配置决定。

下面逐层拆开。

## 3. 第一性原理一：API 与 SDK 的分离

OTel 的 API 包只有接口和一个「什么都不做」的默认实现。如果进程里没有注册 SDK，调用 `tracer.spanBuilder(...).startSpan()` 返回的是一个 no-op Span，开销接近于零。

这个设计解决的是**依赖传递**问题。设想 Spring、gRPC、Kafka 客户端这些库都想内置埋点：

- 如果它们直接依赖某个具体实现，应用就被迫接受这个实现及其版本；
- 依赖 API 则不同——库只描述「这里有一个 Span」，至于这个 Span 被采样、被丢弃还是被发往哪里，完全由应用启动时注册的 SDK 决定。

SDK 内部的组件链如下：

```mermaid
flowchart LR
    tp["TracerProvider"] --> tr["Tracer"]
    tr --> sp["Span"]
    sp -->|"结束时"| proc["SpanProcessor<br/>Simple / Batch"]
    proc --> exp["SpanExporter<br/>OTLP / Console"]
    tp -.配置.-> smp["Sampler"]
    tp -.配置.-> res["Resource<br/>service.name 等"]
```

- **Resource** 描述「谁在产生数据」：`service.name`、`service.version`、`k8s.pod.name`、`cloud.region`。它挂在每一条遥测数据上，是后端按服务聚合的依据。
- **Sampler** 在 Span 创建时决定要不要记录。
- **SpanProcessor** 在 Span 结束时拿到它。生产环境几乎总是用 `BatchSpanProcessor`：先放进有界队列，攒够一批或到时间再导出，队列满了就丢弃——**宁可丢数据也不阻塞业务线程**。
- **SpanExporter** 负责序列化和发送。

## 4. 第一性原理二：Span 与上下文传播

### 4.1 一个 Span 里有什么

```text
Span
├── trace_id        16 字节，同一请求的所有 Span 共享
├── span_id          8 字节，本 Span 的唯一标识
├── parent_span_id   8 字节，指向调用方
├── name             如 "GET /orders/{id}"
├── kind             SERVER / CLIENT / PRODUCER / CONSUMER / INTERNAL
├── start / end      纳秒时间戳
├── attributes       http.request.method=GET, db.system=postgresql ...
├── events           带时间戳的事件，如异常
└── status           UNSET / OK / ERROR
```

整条链路其实就是一棵靠 `parent_span_id` 串起来的树。后端拿到同一个 `trace_id` 下的所有 Span，就能画出瀑布图。

### 4.2 进程内传播：Context

同一个进程里，「当前 Span 是谁」保存在一个隐式的 Context 中。Java 用 `ThreadLocal`，Go 显式传 `context.Context`，Python 用 `contextvars`。新建 Span 时 SDK 自动把当前 Span 当作父节点。

这也是异步代码最容易断链的地方：任务被提交到线程池后，新线程的 `ThreadLocal` 里没有父 Context。Java Agent 会对常见的 `Executor` 做字节码增强来自动传递；自己写的回调则需要用 `Context.current().wrap(runnable)` 手动包一层。

### 4.3 跨进程传播：traceparent

跨进程时，Context 必须被**序列化进请求头**。OTel 默认使用 W3C（World Wide Web Consortium，万维网联盟）的 Trace Context 标准：

```text
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
             │  │                                │                │
             │  trace_id（32 个十六进制字符）      parent span_id    flags（01=已采样）
             version
```

调用链如下：

```mermaid
sequenceDiagram
    participant GW as API 网关
    participant OS as 订单服务
    participant IS as 库存服务
    GW->>GW: 创建根 Span A<br/>trace_id=T
    GW->>OS: HTTP 请求<br/>traceparent: 00-T-A-01
    OS->>OS: Extract 得到父 A<br/>创建 SERVER Span B
    OS->>OS: 创建 CLIENT Span C
    OS->>IS: HTTP 请求<br/>traceparent: 00-T-C-01
    IS->>IS: Extract 得到父 C<br/>创建 SERVER Span D
    Note over GW,IS: A→B→C→D 共享 trace_id=T
```

负责注入（Inject）和提取（Extract）的组件叫 **Propagator**。与 `traceparent` 并列的还有 `baggage` 头，用于跨服务传递业务键值（如租户 ID）。注意 baggage 会出现在每一跳的请求里，**不要放敏感数据**。

消息队列同理：Kafka 的 Producer 把 `traceparent` 写进消息头，Consumer 取出后创建 CONSUMER Span，从而把异步链路也串起来。

## 5. 埋点：自动与手动

### 5.1 自动埋点

以 Java 为例，自动埋点靠的是 `-javaagent`。JVM（Java Virtual Machine，Java 虚拟机）在加载类时把字节码交给 Agent，Agent 用 ByteBuddy 在 Servlet、Spring MVC、JDBC、HttpClient、Kafka 等上百个库的关键方法前后插入「开始 Span / 结束 Span / 注入提取头」的逻辑。业务代码一行不改：

```dockerfile
FROM eclipse-temurin:21-jre
ADD https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar /otel/agent.jar
COPY app.jar /app/app.jar
ENTRYPOINT ["java", "-javaagent:/otel/agent.jar", "-jar", "/app/app.jar"]
```

配置全部走标准环境变量，这一点在所有语言的 SDK 中都一致：

```yaml
# Kubernetes Deployment 片段
env:
  - name: OTEL_SERVICE_NAME
    value: order-service
  - name: OTEL_RESOURCE_ATTRIBUTES
    value: service.version=1.4.2,deployment.environment=prod
  - name: OTEL_EXPORTER_OTLP_ENDPOINT
    value: http://$(NODE_IP):4317        # 发给本节点的 Collector Agent
  - name: OTEL_EXPORTER_OTLP_PROTOCOL
    value: grpc
  - name: OTEL_TRACES_SAMPLER
    value: parentbased_traceidratio
  - name: OTEL_TRACES_SAMPLER_ARG
    value: "0.1"
  - name: NODE_IP
    valueFrom:
      fieldRef:
        fieldPath: status.hostIP
```

在 Kubernetes 里还可以更进一步：安装 OpenTelemetry Operator，给命名空间加上 `instrumentation.opentelemetry.io/inject-java: "true"` 注解，Operator 会用 init container 把 Agent 拷进 Pod 并自动加上 `JAVA_TOOL_OPTIONS`，连 Dockerfile 都不用改。

### 5.2 手动埋点

自动埋点只认识框架边界。业务内部的关键步骤（如「计算优惠」「风控校验」）需要手动加 Span 和属性：

```java
import io.opentelemetry.api.GlobalOpenTelemetry;
import io.opentelemetry.api.trace.Span;
import io.opentelemetry.api.trace.StatusCode;
import io.opentelemetry.api.trace.Tracer;
import io.opentelemetry.context.Scope;

public class PricingService {
    private static final Tracer tracer =
        GlobalOpenTelemetry.getTracer("com.example.pricing", "1.0.0");

    public Money price(Order order) {
        Span span = tracer.spanBuilder("pricing.calculate").startSpan();
        try (Scope ignored = span.makeCurrent()) {      // 设为当前 Span，子调用自动挂到它下面
            span.setAttribute("order.item_count", order.items().size());
            span.setAttribute("customer.tier", order.customerTier());
            Money result = applyRules(order);
            span.setAttribute("pricing.discount", result.discount().toString());
            return result;
        } catch (RuntimeException e) {
            span.recordException(e);
            span.setStatus(StatusCode.ERROR, e.getMessage());
            throw e;
        } finally {
            span.end();                                  // 不 end 的 Span 永远不会被导出
        }
    }
}
```

和 Java Agent 同时使用时，`GlobalOpenTelemetry` 会自动拿到 Agent 注册的 SDK，手动 Span 和自动 Span 出现在同一棵树里。

属性名尽量遵循**语义约定**（Semantic Conventions），例如 `http.response.status_code`、`db.system`、`messaging.destination.name`。后端的默认仪表盘和服务拓扑都是按这些标准名称识别的，自创名字会让它们失效。

## 6. 采样：头部采样与尾部采样

全量记录每个请求的 Trace，在高流量系统里成本不可接受，所以需要采样。采样决策放在哪里，决定了你能留下什么样的数据。

| | 头部采样（Head-based） | 尾部采样（Tail-based） |
|---|---|---|
| 决策时机 | 根 Span 创建时 | 整条 Trace 结束后 |
| 决策位置 | 应用内 SDK | Collector |
| 依据 | 只有 trace_id（随机） | 耗时、错误、属性等完整信息 |
| 优点 | 开销最小，下游跟随即可 | 能保证「错误和慢请求一条不漏」 |
| 缺点 | 错误请求可能恰好被丢掉 | 需缓存整条 Trace，有状态、耗内存 |

`parentbased_traceidratio` 是最常用的头部采样器：根节点按 `trace_id` 计算概率，非根节点直接跟随父节点 `traceparent` 里的 flags。这样**一条链路要么全采要么全不采**，不会出现残缺的树。

尾部采样有个容易忽略的前提：**同一个 trace_id 的所有 Span 必须落到同一个 Collector 实例**。因此要在 Agent 层用 `loadbalancing` exporter 按 trace_id 做一致性哈希，再交给后面的 Gateway 做 `tail_sampling`。

## 7. 第一性原理三：Collector 流水线

Collector 是一个独立的 Go 进程，内部只有三类组件，用 pipeline 串起来：

```mermaid
flowchart LR
    subgraph p["traces pipeline"]
        r1["receivers<br/>otlp · jaeger · zipkin"] --> pr1["memory_limiter"]
        pr1 --> pr2["k8sattributes"]
        pr2 --> pr3["batch"]
        pr3 --> e1["exporters<br/>otlp · debug"]
    end
```

- **receivers**：接收数据（被动监听 OTLP，或主动拉取 Prometheus 指标、读取日志文件）；
- **processors**：按顺序处理，顺序就是配置里的书写顺序；
- **exporters**：发往一个或多个后端。

一个典型的 Agent 配置：

```yaml
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318

processors:
  memory_limiter:            # 必须放第一个：内存超限时拒收，而不是 OOM 被杀
    check_interval: 1s
    limit_percentage: 80
    spike_limit_percentage: 20
  k8sattributes:             # 根据来源 IP 查 Kubernetes API，补上 pod、namespace、deployment
    extract:
      metadata: [k8s.namespace.name, k8s.pod.name, k8s.deployment.name, k8s.node.name]
  resource:
    attributes:
      - key: deployment.environment
        value: prod
        action: upsert
  batch:                     # 放最后：攒批后再发，减少网络往返
    send_batch_size: 8192
    timeout: 5s

exporters:
  otlp:
    endpoint: otel-gateway.observability.svc:4317
    tls:
      insecure: true
  debug:
    verbosity: basic

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, resource, batch]
      exporters: [otlp]
    metrics:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, batch]
      exporters: [otlp]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, batch]
      exporters: [otlp]
```

两条顺序规则值得记住：`memory_limiter` 放最前，在 OOM（Out Of Memory，内存溢出）之前先拒收；`batch` 放最后，让前面的处理器逐条处理，最后统一攒批。

### 7.1 Agent 与 Gateway 两层部署

```mermaid
flowchart TB
    subgraph node1["节点 1"]
        a1["App Pod"] --> ag1["Agent<br/>DaemonSet"]
    end
    subgraph node2["节点 2"]
        a2["App Pod"] --> ag2["Agent<br/>DaemonSet"]
    end
    ag1 -->|"按 trace_id 哈希"| g["Gateway 集群<br/>Deployment + HPA"]
    ag2 -->|"按 trace_id 哈希"| g
    g -->|"尾部采样 · 脱敏<br/>统一出口凭证"| be["后端"]
```

- **Agent**（每节点一个）：离应用最近，负责接收、补充 Kubernetes 元数据、缓冲。应用重启或后端抖动时，数据不会直接丢在应用进程里。
- **Gateway**（集中部署）：负责尾部采样、敏感字段脱敏、统一持有后端 Token。后端凭证只存在于 Gateway，不必分发到每个节点。

在 EKS（Elastic Kubernetes Service，亚马逊托管 Kubernetes 服务）Fargate 这类没有节点概念的环境里，DaemonSet 不可用，Agent 要改成 Sidecar，或者让应用直连 Gateway。

## 8. 三种信号如何关联

OTel 的价值不仅是统一格式，更在于让三种信号能互相跳转：

- **Trace → Log**：Java Agent 会把当前的 `trace_id`、`span_id` 写进日志框架的 MDC（Mapped Diagnostic Context，映射诊断上下文）。日志格式里加上 `%X{trace_id}`，就能从一条慢 Span 直接查到它打印的所有日志。
- **Metric → Trace**：直方图指标可以附带 Exemplar，即「这个桶里有一个样本来自 trace_id=xxx」。在延迟 P99 的尖刺上点一下，就能跳到具体的慢请求。
- **统一 Resource**：三种信号共享同一组 `service.name`、`k8s.pod.name` 等属性，后端才能把它们对齐到同一个服务、同一个 Pod。

```xml
<!-- logback.xml：把链路标识写进每一行日志 -->
<pattern>%d{ISO8601} %-5level [%thread] trace_id=%X{trace_id} span_id=%X{span_id} %logger{36} - %msg%n</pattern>
```

指标侧的模型与 Prometheus 有一处关键差异：**聚合时间性**（Temporality）。Prometheus 是累计值（Cumulative），每次上报从进程启动到现在的总数；部分后端偏好增量值（Delta），每次只报上个周期的变化。SDK 和 Collector 都可以在两者之间转换，但如果后端统计结果出现锯齿或负数，首先要检查这一项。

## 9. 常见陷阱

| 现象 | 根因 | 处理 |
|---|---|---|
| 链路在线程池或回调处断开 | 父 Context 没有跨线程传递 | 用 `Context.wrap` 或 Agent 支持的 Executor |
| 同一请求出现多个 trace_id | 网关或代理丢掉了 `traceparent` 头 | 检查 Nginx、Envoy 的头部透传与 Propagator 配置 |
| Span 偶发丢失 | `BatchSpanProcessor` 队列满被丢弃 | 调大 `OTEL_BSP_MAX_QUEUE_SIZE`，或检查导出端是否阻塞 |
| 后端服务名显示 unknown_service | 未设置 `OTEL_SERVICE_NAME` | 每个 Deployment 显式设置 |
| Collector 被 OOMKilled | 缺少 `memory_limiter` 或尾部采样窗口过长 | 加限流，缩短 `decision_wait`，横向扩容 |
| 指标基数爆炸 | 把用户 ID、URL 原文放进指标属性 | 指标只用低基数属性，高基数信息放到 Span |

## 10. 结论

- OTel 的核心设计是**两次解耦**：API 与 SDK 分离，让库可以放心内置埋点；应用与后端分离，让后端可以随时替换。
- 一条链路之所以能串起来，靠的是进程内的 Context 和跨进程的 `traceparent` 头。断链问题几乎都出在这两处传递上。
- 采样策略决定了你能留下什么数据：头部采样便宜但「盲」，尾部采样精准但要求 Collector 有状态且按 trace_id 路由。
- Collector 是 OTel 的「可编程路由器」。生产环境推荐 Agent 加 Gateway 两层部署，`memory_limiter` 打头、`batch` 收尾。
- 真正的收益来自关联：日志里带 `trace_id`，指标上挂 Exemplar，三种信号共享 Resource，排障才能从「看到异常」一路跳到「找到那一行代码」。

## 参考

- OpenTelemetry 官方文档：https://opentelemetry.io/docs/
- W3C Trace Context：https://www.w3.org/TR/trace-context/
- OpenTelemetry Collector 配置：https://opentelemetry.io/docs/collector/configuration/
- OpenTelemetry Java Instrumentation：https://github.com/open-telemetry/opentelemetry-java-instrumentation
- 同目录相关文章：[Splunk Observability Cloud 在 EKS Fargate 上的 Java 可观测性架构](./splunk-o11y-eks-fargate-java-architecture.md)
