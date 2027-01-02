# Kubernetes 金丝雀发布：从副本比例到按权重路由的流量切分机制

*金丝雀发布的本质，是让新版本先承担一小部分真实流量，用数据而不是信心决定要不要继续放量。在 Kubernetes 里，“一小部分”可以由副本数近似，也可以由入口层精确控制；两者的差别，决定了你能看到什么、能控制到多细、以及回滚有多快。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| SLI | Service Level Indicator | 服务等级指标 |
| SLO | Service Level Objective | 服务等级目标 |
| HPA | Horizontal Pod Autoscaler | Pod 水平自动扩缩容 |
| TCP | Transmission Control Protocol | 传输控制协议 |
| HTTP | Hypertext Transfer Protocol | 超文本传输协议 |
| gRPC | gRPC Remote Procedure Calls | gRPC 远程过程调用框架 |
| DNAT | Destination Network Address Translation | 目的地址转换 |
| IPVS | IP Virtual Server | IP 虚拟服务器（内核四层负载均衡） |
| CRD | Custom Resource Definition | 自定义资源定义 |
| QPS | Queries Per Second | 每秒请求数 |
| P99 | 99th Percentile | 第 99 百分位（延迟） |
| ALB | Application Load Balancer | 应用负载均衡器 |

---

## 1. 定义：先放一只金丝雀下矿井

金丝雀发布（Canary Release）是一种**渐进式交付（Progressive Delivery）**策略：新版本与稳定版本并行运行，先只让 5%、10% 这样的小比例流量进入新版本，观察它的错误率、延迟和业务指标；健康就逐步放量到 100%，异常就立即把流量收回。

名字来自早年矿工带金丝雀下井——金丝雀对有毒气体更敏感，它出问题时人还来得及撤离。对应到发布：**让少量用户先暴露在风险里，把故障的影响面（blast radius）限制在可接受范围内。**

和[蓝绿部署](./blue-green-deployment.zh.md)相比，金丝雀的关键区别在于：**新旧版本会在较长一段时间内同时接收真实流量**。

| 维度 | 蓝绿 | 金丝雀 |
|---|---|---|
| 切流方式 | 一次性整体切换 | 按比例逐步放量 |
| 新版本首次接触真实用户 | 100% 用户同时接触 | 先接触 1%–20% 用户 |
| 额外资源 | 峰值约两倍 | 只需少量金丝雀副本 |
| 能否用真实流量做对比分析 | 很难（没有并行对照组） | 能（稳定版天然就是对照组） |
| 对兼容性的要求 | 切换瞬间两版本都要可用 | 整个观察期两版本都要并存 |

金丝雀的价值不只在“少量”，更在于**有对照组**：同一时刻、同一批基础设施、同样的流量特征下，稳定版与金丝雀版的指标可以直接比较。

## 2. 三种切流层次

在 Kubernetes 里，“把 x% 的流量给新版本”可以在三个不同的层次实现，精度和代价各不相同：

```mermaid
flowchart TD
    C["客户端请求"] --> L1
    subgraph L1["层次 1：Service 负载均衡<br/>（副本比例）"]
        S["一个 Service<br/>selector: app=demo"] --> P1["v1 Pod × 4"]
        S --> P2["v2 Pod × 1"]
    end
    C --> L2
    subgraph L2["层次 2：Ingress 控制器<br/>（按权重 / 请求头）"]
        I["ingress-nginx<br/>canary 注解"] --> SV1["Service demo-v1"]
        I --> SV2["Service demo-v2"]
    end
    C --> L3
    subgraph L3["层次 3：Gateway API<br/>或服务网格<br/>（按权重 / 匹配规则）"]
        G["HTTPRoute<br/>backendRefs.weight"] --> SG1["Service demo-v1"]
        G --> SG2["Service demo-v2"]
    end
```

下面逐层拆开它们的工作原理。

## 3. 层次一：用副本比例近似切流

### 3.1 清单

最朴素的做法不需要任何额外组件：两个 Deployment 共享一个公共标签，一个 Service 只按公共标签选择。

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-v1
spec:
  replicas: 4
  selector:
    matchLabels: { app: demo, track: stable }
  template:
    metadata:
      labels: { app: demo, track: stable, version: v1 }
    spec:
      containers:
      - name: app
        image: myrepo/demo:1.0.0
        ports: [{ containerPort: 8080 }]
        readinessProbe:
          httpGet: { path: /healthz, port: 8080 }
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-v2-canary
spec:
  replicas: 1
  selector:
    matchLabels: { app: demo, track: canary }
  template:
    metadata:
      labels: { app: demo, track: canary, version: v2 }
    spec:
      containers:
      - name: app
        image: myrepo/demo:2.0.0
        ports: [{ containerPort: 8080 }]
        readinessProbe:
          httpGet: { path: /healthz, port: 8080 }
---
apiVersion: v1
kind: Service
metadata:
  name: demo
spec:
  selector: { app: demo }     # 只用公共标签，同时选中 v1 和 v2
  ports:
  - port: 80
    targetPort: 8080
```

两个 Deployment 的 `spec.selector` 必须**互不重叠**（这里靠 `track` 区分），否则两个控制器会争抢同一批 Pod；而 Service 的选择器要**只取交集部分**，才能同时选中两边。

### 3.2 为什么流量比例约等于副本比例

Service 本身不转发流量，转发发生在每个节点的 kube-proxy 规则里。以 iptables 模式为例，kube-proxy 为一个有 5 个端点的 Service 生成的规则大致是：

```text
-A KUBE-SVC-DEMO -m statistic --mode random --probability 0.20000 -j KUBE-SEP-1
-A KUBE-SVC-DEMO -m statistic --mode random --probability 0.25000 -j KUBE-SEP-2
-A KUBE-SVC-DEMO -m statistic --mode random --probability 0.33333 -j KUBE-SEP-3
-A KUBE-SVC-DEMO -m statistic --mode random --probability 0.50000 -j KUBE-SEP-4
-A KUBE-SVC-DEMO                                                  -j KUBE-SEP-5
```

逐条以 1/5、1/4、1/3、1/2、1 的条件概率命中，最终每个端点被选中的概率都是 1/5。kube-proxy 并不知道哪个 Pod 是金丝雀，它只是**在所有就绪端点之间均匀随机**；于是 4 个 v1 加 1 个 v2，v2 大约分到 20%。IPVS（IP Virtual Server，IP 虚拟服务器）模式的默认轮询算法结论相同。

这个机制直接决定了它的三个局限：

1. **粒度受副本数限制。** 想要 1% 的金丝雀流量，就得有 99 个稳定副本配 1 个金丝雀。小服务根本切不出细比例。
2. **按连接分配，而不是按请求。** DNAT（Destination Network Address Translation，目的地址转换）的决定只在 TCP（Transmission Control Protocol，传输控制协议）连接建立时做一次，之后由 conntrack 记住。HTTP（Hypertext Transfer Protocol，超文本传输协议）keep-alive、gRPC（gRPC Remote Procedure Calls）这类长连接客户端，会把一整串请求都压在同一个 Pod 上。如果上游只有几个网关实例、每个维持少量长连接，实际比例可能与 20% 相去甚远。
3. **HPA 会悄悄改掉比例。** 若为两个 Deployment 各配一个 HPA（Horizontal Pod Autoscaler，Pod 水平自动扩缩容），它们会按各自 CPU 独立扩缩，比例随之漂移；若不配 HPA，金丝雀在流量高峰时又可能容量不足。

所以副本比例法适合**内部服务、短连接、对比例精度要求不高**的场景，它的优点是零依赖、好理解。

## 4. 层次二：ingress-nginx 按权重精确切流

### 4.1 清单

要让比例与副本数脱钩，就得把“选哪个版本”的决定上移到能看到每个 HTTP 请求的组件——Ingress 控制器。ingress-nginx 的做法是：**一个主 Ingress，加一个打了 canary 注解的影子 Ingress**，两者的 host 和 path 完全相同，分别指向两个 Service。

```yaml
# 两个版本各有自己的 Service
apiVersion: v1
kind: Service
metadata: { name: demo-v1 }
spec:
  selector: { app: demo, track: stable }
  ports: [{ port: 80, targetPort: 8080 }]
---
apiVersion: v1
kind: Service
metadata: { name: demo-v2 }
spec:
  selector: { app: demo, track: canary }
  ports: [{ port: 80, targetPort: 8080 }]
---
# 主 Ingress：默认全部流量去 v1
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: demo
spec:
  ingressClassName: nginx
  rules:
  - host: demo.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service: { name: demo-v1, port: { number: 80 } }
---
# 金丝雀 Ingress：同 host、同 path，按权重分走 10%
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: demo-canary
  annotations:
    nginx.ingress.kubernetes.io/canary: "true"
    nginx.ingress.kubernetes.io/canary-weight: "10"
    nginx.ingress.kubernetes.io/canary-by-header: "X-Canary"
spec:
  ingressClassName: nginx
  rules:
  - host: demo.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service: { name: demo-v2, port: { number: 80 } }
```

注意这里用的是 `spec.ingressClassName`，而不是已废弃的 `kubernetes.io/ingress.class` 注解。

### 4.2 机制：金丝雀 Ingress 不会生成新的路由

ingress-nginx 的控制器在把 Ingress 渲染成 nginx 配置时，遇到 `canary: "true"` 的 Ingress **不会为它生成独立的 server / location**，而是找到 host 和 path 相同的主 Ingress，把金丝雀后端作为一个“备选 upstream”**合并**进主 location。真正的选择发生在请求时，由 nginx 里的 Lua 负载均衡代码对每个请求单独判断：

```mermaid
flowchart TD
    R["请求到达主 location"] --> H{"带 X-Canary 请求头？"}
    H -- "值为 always" --> V2["demo-v2（金丝雀）"]
    H -- "值为 never" --> V1["demo-v1（稳定）"]
    H -- "无此请求头" --> K{"canary-by-cookie<br/>指定的 Cookie？"}
    K -- "always" --> V2
    K -- "never" --> V1
    K -- "无此 Cookie" --> W{"随机数 < 权重 / 总权重？"}
    W -- "是" --> V2
    W -- "否" --> V1
```

由此得出几个关键事实：

- **优先级固定：请求头 > Cookie > 权重。** 这让你可以先把权重设为 0，只让带 `X-Canary: always` 的测试流量进入新版本（“暗发布”），验证后再开始放量。请求头的匹配值可以用 `canary-by-header-value` 自定义，不限于 `always` / `never`。
- **按请求分配，与副本数无关。** 金丝雀只有 1 个 Pod 也能精确拿到 10%，长连接也不再影响比例，因为决定是在 nginx 这一层对每个请求做的。总权重默认是 100，需要更细的比例时可以用 `canary-weight-total` 调大，比如设为 1000 来表达 0.5%。
- **每个 host + path 只能有一个金丝雀 Ingress。** 它描述的是“主路由的另一个分支”，不是一套通用的多版本路由系统。
- **纯权重模式下用户会在两个版本之间来回跳。** 同一用户的连续请求各自独立抽签，前端资源版本不一致、会话数据格式不兼容时尤其明显。需要“同一用户稳定落在同一版本”时，应由网关或前端为用户种一个 Cookie，再用 `canary-by-cookie` 路由。

### 4.3 放量与回滚

放量就是改注解，ingress-nginx 会在不重载 nginx 进程的情况下动态更新后端：

```zsh
kubectl annotate ingress demo-canary nginx.ingress.kubernetes.io/canary-weight="30" --overwrite
kubectl annotate ingress demo-canary nginx.ingress.kubernetes.io/canary-weight="60" --overwrite
```

**提升（promote）**的正确顺序是：把主 Ingress 的后端改成 `demo-v2`（或把 `demo-v1` 的 Deployment 镜像升到 v2）→ 确认流量正常 → 删除金丝雀 Ingress。如果先删金丝雀 Ingress，流量会瞬间全部回到 v1，等于一次意外回滚。

**回滚**只需把权重设回 0 或直接删除金丝雀 Ingress，新请求立即全部回到稳定版。

> 另需注意：Kubernetes 社区已宣布 ingress-nginx 项目停止维护（2026 年 3 月之后不再发布版本与安全修复）。存量集群可以继续使用上面的机制，新项目更建议直接采用下一节的 Gateway API。

## 5. 层次三：Gateway API 的权重路由

Gateway API 把“按权重分流”做成了标准字段，而不是某个控制器的私有注解。同样的 90 / 10 切分写作：

```yaml
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: demo
spec:
  parentRefs:
  - name: public-gateway
  hostnames: ["demo.example.com"]
  rules:
  # 规则 1：带 X-Canary 请求头的测试流量直接进金丝雀
  - matches:
    - headers:
      - name: X-Canary
        value: "always"
    backendRefs:
    - name: demo-v2
      port: 80
  # 规则 2：其余流量按 90 / 10 分配
  - backendRefs:
    - name: demo-v1
      port: 80
      weight: 90
    - name: demo-v2
      port: 80
      weight: 10
```

权重是相对值，比例等于 `weight / 所有 weight 之和`，所以 `990` 与 `10` 就能表达 1%。请求头、路径、查询参数等匹配条件都是标准语义，换一个 Gateway 实现（Envoy Gateway、Istio、Cilium、各云厂商的实现等）清单基本不用改。服务网格（如 Istio 的 VirtualService）提供类似能力，而且对集群内服务之间的东西向流量同样生效——这一点是 Ingress 层做不到的。

## 6. 决定放量的依据：指标怎么看

切流只是手段，**判断金丝雀是否健康**才是这套策略的核心。常见错误是只看全局仪表盘：金丝雀只占 5% 流量，它的错误率翻十倍，全局错误率也只会从 0.1% 升到 0.15%，很容易被淹没。

正确的做法是**按版本拆开 SLI（Service Level Indicator，服务等级指标），让金丝雀与稳定版做对照**：

1. **让每条指标带上版本维度。** 在 Pod 模板里打 `version` 标签，并通过 Prometheus relabel 或 OpenTelemetry 资源属性传到指标和日志里。
2. **比较同一时间窗口内的差异，而不是与固定阈值比较。** 例如“金丝雀的 5xx 比例不超过稳定版的 1.5 倍，且绝对值低于 SLO（Service Level Objective，服务等级目标）”。
3. **样本量要够。** 一个 QPS（Queries Per Second，每秒请求数）只有 20 的服务，5% 流量意味着每分钟约 60 个请求，一两个错误就会让比例剧烈波动。每一步应至少观察到几百到上千个请求，再做判断。

一个按版本对比错误率的 PromQL 示例：

```promql
# 金丝雀错误率 / 稳定版错误率，大于 1.5 视为异常
(
  sum(rate(http_requests_total{app="demo", version="v2", code=~"5.."}[5m]))
  / sum(rate(http_requests_total{app="demo", version="v2"}[5m]))
)
/
(
  sum(rate(http_requests_total{app="demo", version="v1", code=~"5.."}[5m]))
  / sum(rate(http_requests_total{app="demo", version="v1"}[5m]))
)
```

除了错误率，P99（99th Percentile，第 99 百分位）延迟、资源用量（新版本是否有内存泄漏）和业务指标（下单转化率、支付成功率）同样重要——很多回归并不表现为 5xx，而是表现为“用户不点了”。

## 7. 用 Argo Rollouts 把流程自动化

手工改权重、盯仪表盘、判断是否回滚，本质上是在人工执行一个控制循环。Argo Rollouts 用一个 `Rollout` CRD（Custom Resource Definition，自定义资源定义）把它声明化：

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Rollout
metadata:
  name: demo
spec:
  replicas: 5
  selector:
    matchLabels: { app: demo }
  template:
    metadata:
      labels: { app: demo }
    spec:
      containers:
      - name: app
        image: myrepo/demo:2.0.0
  strategy:
    canary:
      stableService: demo-v1
      canaryService: demo-v2
      trafficRouting:
        nginx:
          stableIngress: demo          # 控制器自动创建并维护金丝雀 Ingress
      analysis:                        # 后台持续分析，失败即中止并回滚
        templates:
        - templateName: error-ratio
        startingStep: 1
        args:
        - name: canary-hash
          valueFrom:
            podTemplateHashValue: Latest   # 注入金丝雀 ReplicaSet 的哈希
      steps:
      - setWeight: 5
      - pause: { duration: 10m }
      - setWeight: 20
      - pause: { duration: 10m }
      - setWeight: 50
      - pause: {}                      # 无限暂停，等人工 promote
---
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: error-ratio
spec:
  args:
  - name: canary-hash
  metrics:
  - name: error-ratio
    interval: 1m
    failureLimit: 2
    successCondition: result[0] < 0.01
    provider:
      prometheus:
        address: http://prometheus.monitoring:9090
        query: |
          sum(rate(http_requests_total{app="demo",code=~"5..",rollouts_pod_template_hash="{{args.canary-hash}}"}[2m]))
          / sum(rate(http_requests_total{app="demo",rollouts_pod_template_hash="{{args.canary-hash}}"}[2m]))
```

这里假设 Prometheus 抓取时已把 Pod 标签 `rollouts-pod-template-hash` 转成了指标标签 `rollouts_pod_template_hash`。

它的工作机制可以概括为：

```mermaid
sequenceDiagram
    participant U as 开发者
    participant RC as Rollouts 控制器
    participant ING as 金丝雀 Ingress
    participant AR as AnalysisRun
    participant PM as Prometheus

    U->>RC: 更新 Rollout 镜像
    RC->>RC: 创建新 ReplicaSet<br/>（金丝雀 Pod）
    RC->>ING: setWeight 5
    RC->>AR: 启动后台分析
    loop 每分钟
        AR->>PM: 查询金丝雀错误率
        PM-->>AR: 结果
    end
    alt 失败次数 > failureLimit
        AR-->>RC: Failed
        RC->>ING: 权重归零
        RC->>RC: 缩容金丝雀<br/>标记 Degraded
    else 各步骤通过
        RC->>ING: 20 → 50 → 人工 promote
        RC->>RC: 稳定 ReplicaSet<br/>切换为新版本
    end
```

几个值得注意的细节：

- 配置了 `trafficRouting` 时，权重由入口层精确控制，**金丝雀副本数与权重脱钩**；没有配置时，Rollouts 退化为第 3 节的副本比例法，`setWeight: 20` 实际意味着“把 20% 的副本换成新版本”。
- 控制器给每个 ReplicaSet 的 Pod 打上 `rollouts-pod-template-hash` 标签，并把它注入到 `stableService` / `canaryService` 的选择器里，从而保证两个 Service 各自只选中一个版本。这正是第 3 节“选择器互不重叠”原则的自动化版本。
- Flagger 是另一个常见选择，思路相同：监听 Deployment 变化，自动生成金丝雀副本与路由规则，并按指标逐步放量。

## 8. 让两个版本长期共存的前提

金丝雀比蓝绿对兼容性的要求**更高**：蓝绿只要求切换瞬间两个版本都能工作，金丝雀则要求在整个观察期（可能是几小时）里，**同一用户的连续请求可能被 v1 和 v2 交替处理**。

- **数据库模式**：必须遵循扩展—收缩（expand / contract）流程，任何时刻的表结构都要同时兼容 v1 和 v2。具体做法见[蓝绿部署](./blue-green-deployment.zh.md)第 6 节。
- **接口与消息格式**：v2 新增的字段 v1 要能忽略，v2 依赖的字段 v1 要继续写入；消息队列两边同时在消费，处理逻辑必须幂等。
- **缓存与会话**：v2 写入的缓存条目，v1 读到后不能崩溃；序列化格式要向前、向后都兼容。
- **功能开关（Feature Flag）**：对风险最高的新功能，可以让 v2 先带着关闭的开关上线，金丝雀只验证“代码本身能稳定运行”，功能放量再交给开关系统，从而把“发布”和“上线功能”彻底拆开。

## 9. 结论

- 金丝雀发布用**小比例真实流量 + 稳定版对照组**来降低发布风险，它的价值一半在“少量”，另一半在“可对比”。
- **副本比例法**依赖 kube-proxy 在端点间的均匀随机选择，零依赖，但粒度受副本数限制、按连接而非按请求分配，而且会被 HPA 打乱。
- **ingress-nginx canary 注解**把选择上移到按请求判断，优先级为请求头 > Cookie > 权重，可以先做仅测试流量可见的暗发布再放量；但它只覆盖入口流量，且项目已停止维护。**Gateway API 的 `backendRefs.weight`** 是更标准、可移植的替代方案。
- 放量的依据必须是**按版本拆开的指标对比**，并保证每一步有足够样本量；全局仪表盘会把金丝雀的异常淹没。
- 规模上去之后，用 Argo Rollouts 或 Flagger 把“改权重—等待—分析—回滚”交给控制器，比人工盯盘可靠得多。
- 无论用哪种机制，**两个版本必须在整个观察期内兼容共存**，这一条不满足，回滚按钮就只是心理安慰。
