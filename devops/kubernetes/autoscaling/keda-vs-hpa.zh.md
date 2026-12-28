# KEDA 与 HPA：从扩缩容控制循环到事件驱动的缩容到零

*HPA 是 Kubernetes 内置的副本数控制器，KEDA 并不是它的替代品，而是站在它前面的事件源适配器和零到一的开关。弄清这一点，选型和排障就都有了抓手。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| HPA | Horizontal Pod Autoscaler | Pod 水平自动扩缩容 |
| VPA | Vertical Pod Autoscaler | Pod 垂直自动扩缩容 |
| KEDA | Kubernetes Event-driven Autoscaling | Kubernetes 事件驱动自动扩缩容 |
| CRD | Custom Resource Definition | 自定义资源定义 |
| EKS | Elastic Kubernetes Service | 亚马逊托管 Kubernetes 服务 |
| SQS | Simple Queue Service | 亚马逊简单队列服务 |
| IRSA | IAM Roles for Service Accounts | 服务账号绑定 IAM 角色 |
| IAM | Identity and Access Management | 身份与访问管理 |
| API | Application Programming Interface | 应用程序编程接口 |
| CPU | Central Processing Unit | 中央处理器 |

---

## 1. 问题从哪里来

一个典型的 EKS 业务里通常有两类工作负载：

- **同步 API**：请求进来就要处理，负载和 CPU（Central Processing Unit，中央处理器）使用率高度相关。
- **异步消费者**：从 SQS（Simple Queue Service，亚马逊简单队列服务）或 Kafka 拉消息处理。它们的 CPU 可能一直很低，但队列里已经积压了十万条消息；夜里队列空了，它们还占着几个 Pod 空转。

用 HPA（Horizontal Pod Autoscaler，Pod 水平自动扩缩容）去扩第一类，几乎不用思考；用它去扩第二类，就会碰到两个硬伤：**它看不到队列长度**，以及**它不能把副本数降到 0**。KEDA（Kubernetes Event-driven Autoscaling，Kubernetes 事件驱动自动扩缩容）正是为这两个问题而生的。

要理解两者的关系，得先把 HPA 自己是怎么工作的弄清楚。

## 2. HPA 的第一性原理：一个比例控制器

HPA 是 kube-controller-manager 里的一个控制循环，默认每 15 秒（`--horizontal-pod-autoscaler-sync-period`）执行一次。每一轮它做三件事：

1. 通过指标 API（Application Programming Interface，应用程序编程接口）取到当前指标值；
2. 套用比例公式算出期望副本数；
3. 经过容忍度、稳定窗口和速率策略的修正后，改写目标对象的 `/scale` 子资源。

核心公式只有一行：

```text
desiredReplicas = ceil( currentReplicas × currentMetricValue / desiredMetricValue )
```

例如当前 4 个副本、平均 CPU 使用率 90%、目标 60%，则期望副本数为 `ceil(4 × 90 / 60) = 6`。

围绕这个公式有三个经常被忽略的修正：

| 机制 | 默认值 | 作用 |
|---|---|---|
| 容忍度（tolerance） | 0.1 | 比值落在 0.9～1.1 之间时不动，防止抖动 |
| 缩容稳定窗口 | 300 秒 | 取过去 5 分钟内算出的**最大**期望值作为缩容结果，避免流量一回落就砍副本 |
| 扩容速率策略 | 每 15 秒最多翻倍或加 4 个 Pod，取较大者 | 限制单轮扩容幅度 |

这三者都可以在 `spec.behavior` 里改写。

### 2.1 指标从哪里来

HPA 本身不采集任何数据，它只读三组聚合 API：

| API 组 | 典型提供者 | 指标类型 |
|---|---|---|
| `metrics.k8s.io` | metrics-server | `Resource`：CPU、内存 |
| `custom.metrics.k8s.io` | prometheus-adapter 等 | `Pods`、`Object`：与集群内对象关联的指标 |
| `external.metrics.k8s.io` | KEDA、云厂商适配器 | `External`：与集群无关的外部指标，如队列长度 |

```mermaid
flowchart LR
    MS["metrics-server"] --> R["metrics.k8s.io"]
    PA["prometheus-adapter"] --> C["custom.metrics.k8s.io"]
    EX["外部指标适配器<br/>(如 KEDA)"] --> E["external.metrics.k8s.io"]
    R --> HPA["HPA 控制循环<br/>每 15 秒"]
    C --> HPA
    E --> HPA
    HPA -->|"改写 /scale"| D["Deployment<br/>replicas"]
```

所以严格说，**HPA 并不是只能看 CPU**。只要有人把队列长度注册到 `external.metrics.k8s.io`，HPA 就能按队列长度扩缩。问题在于：这个适配器得有人写、有人运维；而且无论指标从哪来，HPA 都卡在下面这道坎上。

### 2.2 为什么 HPA 不能缩到 0

比例公式的分子里有 `currentReplicas`。副本数为 0 时：

- 对 `Resource` 和 `Pods` 类指标，没有 Pod 就没有样本，平均值无从计算；
- 即便是 `External` 指标，`0 × 任何值 = 0`，公式永远得不出大于 0 的结果。

因此 HPA 的 `minReplicas` 默认最小为 1。上游虽有 `HPAScaleToZero` 特性开关，但长期处于 alpha 阶段，托管集群（包括 EKS）一般不开放。**零到一这一步，必须由 HPA 之外的组件来完成。**

## 3. KEDA 做了什么

KEDA 以 CRD（Custom Resource Definition，自定义资源定义）加控制器的形式安装，核心是三个组件：

| 组件 | 职责 |
|---|---|
| keda-operator | 监听 `ScaledObject` / `ScaledJob`，为每个 `ScaledObject` 创建并维护一个名为 `keda-hpa-<名称>` 的 HPA；负责 **0 ↔ 1** 的激活与休眠 |
| keda-operator-metrics-apiserver | 把各触发器（SQS、Kafka、Prometheus……）的读数注册为 `external.metrics.k8s.io` 指标，供 HPA 读取 |
| admission webhooks | 校验资源，例如拒绝对同一个 Deployment 同时挂 KEDA 和手写 HPA |

把它们拼起来，就得到 KEDA 的分工模型：

```mermaid
flowchart TB
    SO["ScaledObject<br/>(用户编写)"] --> OP["keda-operator"]
    OP -->|"创建/维护"| H["HPA<br/>keda-hpa-xxx"]
    OP -->|"每 pollingInterval<br/>查询事件源"| SRC[("SQS / Kafka<br/>/ Prometheus")]
    OP -->|"0 ↔ 1 激活与休眠"| D["Deployment"]
    MAS["metrics-apiserver"] -->|"查询事件源"| SRC
    H -->|"读 external 指标"| MAS
    H -->|"1 ↔ N 扩缩"| D
```

一句话概括：**1 到 N 仍然交给 HPA，0 到 1 和 1 到 0 由 KEDA 自己做，指标由 KEDA 翻译成 HPA 能读的格式。**

### 3.1 一次完整的缩到零与唤醒

```mermaid
sequenceDiagram
    participant Q as SQS 队列
    participant OP as keda-operator
    participant H as HPA
    participant D as Deployment

    Note over D: 副本数 = 0<br/>HPA 处于非活动状态
    loop 每 pollingInterval<br/>（默认 30 秒）
        OP->>Q: 查询消息数
    end
    Q-->>OP: 消息数 > 激活阈值
    OP->>D: 副本数改为 1（激活）
    Note over H: 现在有了<br/>currentReplicas
    H->>D: 按公式扩到 N
    Q-->>OP: 消息数持续为 0
    Note over OP: 等待 cooldownPeriod<br/>（默认 300 秒）
    OP->>D: 副本数改回 0（休眠）
```

这里有两组容易混淆的参数：

- **激活阈值 vs 扩缩阈值**。以 `aws-sqs` 为例，`activationQueueLength`（默认 0）决定"要不要从 0 叫醒"，`queueLength`（默认 5）是"每个副本承担多少条消息"，后者才进入 HPA 的比例公式。
- **`cooldownPeriod` 只管最后一步 1 → 0**。N → 1 的缩容仍由 HPA 的稳定窗口（默认 300 秒）控制。很多示例把 `cooldownPeriod` 注释成"缩容前的等待时间"，这并不准确：想让 1 到 N 之间缩得更快，要改的是 `advanced.horizontalPodAutoscalerConfig.behavior`。

### 3.2 ScaledJob：另一种扩缩方式

对于"一条消息就是一个长任务"的场景（视频转码、批量导出），让常驻 Pod 处理并不合适：缩容时 Pod 可能正处理到一半被 SIGTERM 杀掉。`ScaledJob` 不创建 HPA，而是根据积压量直接创建 Kubernetes Job，每个 Job 处理完即退出，天然没有"缩容打断任务"的问题。

## 4. 两者的差异

| 维度 | HPA | KEDA |
|---|---|---|
| 本质 | 内置控制循环 | 事件源适配器 + 0 ↔ 1 控制器，底层仍是 HPA |
| 指标来源 | 需要自行部署 metrics-server / 适配器 | 内置 60 余种 scaler，开箱即用 |
| 缩到零 | 不支持（alpha 特性除外） | 支持，`minReplicaCount: 0` |
| 扩缩对象 | 任何实现 `/scale` 的对象 | 同左，另有 `ScaledJob` 按事件创建 Job |
| 安装 | 无需安装 | Helm 安装 CRD 与控制器 |
| 典型场景 | CPU、内存驱动的同步 API | 队列积压、流量、定时、Prometheus 查询驱动的工作负载 |

## 5. 在 EKS 上的实践

### 5.1 HPA：按 CPU 扩缩 API

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: api-a-hpa
  namespace: prod
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: api-a
  minReplicas: 2
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 60   # 相对于 Pod 的 requests.cpu
  behavior:
    scaleDown:
      stabilizationWindowSeconds: 300
      policies:
      - type: Pods
        value: 1
        periodSeconds: 60        # 每分钟最多缩 1 个
```

注意 `averageUtilization` 是相对于容器 `requests.cpu` 的百分比。**没有设置 requests 的 Pod，HPA 无法计算使用率**，会在事件里报 `missing request for cpu`。

### 5.2 安装 KEDA

```zsh
helm repo add kedacore https://kedacore.github.io/charts
helm repo update
helm install keda kedacore/keda --namespace keda --create-namespace
```

### 5.3 给 KEDA 访问 SQS 的权限

KEDA 需要调用 `sqs:GetQueueAttributes` 读取队列长度。在 EKS 上推荐用 IRSA（IAM Roles for Service Accounts，服务账号绑定 IAM 角色）或 EKS Pod Identity，而不是把密钥写进 Secret。IAM（Identity and Access Management，身份与访问管理）策略只需最小权限：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "sqs:GetQueueAttributes",
    "Resource": "arn:aws:sqs:ap-southeast-1:123456789012:api-a-queue"
  }]
}
```

`TriggerAuthentication` 决定"用谁的身份"去查询：

```yaml
apiVersion: keda.sh/v1alpha1
kind: TriggerAuthentication
metadata:
  name: keda-aws-auth
  namespace: prod
spec:
  podIdentity:
    provider: aws              # 使用 IRSA / EKS Pod Identity
    identityOwner: keda        # keda：用 keda-operator 自己的角色；workload：用被扩缩 Pod 的角色
```

`identityOwner: keda` 时，要把上面的策略挂到 keda-operator 的 ServiceAccount 所绑定的角色上；选 `workload` 则挂到业务 Pod 的角色上。权限挂错位置是 KEDA 在 EKS 上最常见的故障，表现为 `ScaledObject` 的 `READY` 为 `False`、operator 日志里出现 `AccessDenied`。

> 较早的 KEDA 版本使用 `provider: aws-eks`，在 2.13 前后被统一为 `provider: aws`，升级时请对照所用版本的文档。

### 5.4 ScaledObject：按 SQS 积压扩缩，空闲时缩到零

```yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: api-a-consumer-sqs
  namespace: prod
spec:
  scaleTargetRef:
    name: api-a-consumer
  minReplicaCount: 0
  maxReplicaCount: 20
  pollingInterval: 30          # operator 查询事件源的间隔（秒）
  cooldownPeriod: 120          # 仅用于最后一步 1 -> 0
  fallback:                    # 连续 3 次查询失败时，固定保持 2 个副本
    failureThreshold: 3
    replicas: 2
  advanced:
    horizontalPodAutoscalerConfig:
      behavior:
        scaleDown:
          stabilizationWindowSeconds: 60
  triggers:
  - type: aws-sqs
    metadata:
      queueURL: https://sqs.ap-southeast-1.amazonaws.com/123456789012/api-a-queue
      awsRegion: ap-southeast-1
      queueLength: "50"          # 每个副本承担 50 条
      activationQueueLength: "0" # 有任何消息就唤醒
    authenticationRef:
      name: keda-aws-auth
```

按这份配置，队列里有 600 条消息时，HPA 算出 `ceil(600 / 50) = 12` 个副本（外部指标默认按 `AverageValue` 计算，等价于总量除以每副本目标）。默认情况下，SQS scaler 统计的是"可见消息数 + 处理中消息数"，处理中的消息也算负载，避免消费者一拉走消息就被误判为空闲而缩容。

### 5.5 验证与排障

```zsh
kubectl get scaledobject -n prod
# NAME                 SCALETARGETNAME   MIN   MAX   READY   ACTIVE   ...
# api-a-consumer-sqs   api-a-consumer    0     20    True    False

kubectl get hpa -n prod keda-hpa-api-a-consumer-sqs     # KEDA 生成的 HPA
kubectl get --raw "/apis/external.metrics.k8s.io/v1beta1" | jq '.resources[].name'
kubectl logs -n keda deploy/keda-operator | grep -i error
```

- `READY=False`：多半是认证或队列地址错误，看 operator 日志。
- `ACTIVE=False` 而队列有消息：检查 `activationQueueLength` 是否设得过高。
- 副本数卡在 1 不归零：确认队列的"处理中消息数"也已为 0，并等满 `cooldownPeriod`。

## 6. 共存与陷阱

1. **同一个 Deployment 不要同时挂 KEDA 和手写 HPA。** 两个控制器会争抢 `/scale`，副本数来回跳。KEDA 的 webhook 会拒绝这种配置；想同时看 CPU 和队列长度，就在同一个 `ScaledObject` 里写两个触发器（KEDA 也提供 `cpu` 和 `memory` scaler），HPA 会对多个指标分别计算并取最大值。
2. **`external.metrics.k8s.io` 同一时刻只能由一个适配器提供。** 这是 Kubernetes 聚合 API 的限制：一个 APIService 只能指向一个后端。如果集群里已经让 prometheus-adapter 提供了 external 指标，安装 KEDA 会把它顶掉，反之亦然。解决办法是改用 KEDA 的 `prometheus` scaler 取代 adapter 的 external 指标。
3. **缩到零意味着冷启动。** 从消息到达到第一个 Pod 开始处理，最坏要经历 `pollingInterval` + 调度 + 拉镜像 + 应用启动。对延迟敏感的消费者，把 `minReplicaCount` 设为 1 是更稳妥的折中。
4. **只有 CPU 或内存触发器时无法缩到零。** 没有 Pod 就没有资源指标，KEDA 也无法判断何时唤醒，必须至少有一个外部事件源触发器。
5. **HPA 与 VPA（Vertical Pod Autoscaler，Pod 垂直自动扩缩容）不要基于同一个资源指标同时工作。** VPA 改 requests，HPA 按 requests 的百分比计算使用率，两者会相互放大。

## 7. 选型建议

```mermaid
flowchart TD
    A["负载与什么相关？"] -->|"CPU / 内存"| B["需要缩到零吗？"]
    A -->|"队列积压 / 外部事件"| K["KEDA ScaledObject"]
    A -->|"一事件一长任务"| J["KEDA ScaledJob"]
    B -->|"否"| H["原生 HPA"]
    B -->|"是"| K2["KEDA，但需外部<br/>触发器负责唤醒"]
```

## 8. 结论

- HPA 是一个按比例计算副本数的控制循环，它的能力边界由两件事决定：**它能读到什么指标**，以及**它需要至少一个副本才能计算**。
- KEDA 恰好补上这两块：把 60 余种事件源翻译成 `external.metrics.k8s.io` 指标，并接管 0 ↔ 1 的激活与休眠。1 到 N 的扩缩依旧是 HPA 在做，所以 HPA 的稳定窗口、速率策略在 KEDA 下依然有效。
- 同步 API 按 CPU 扩缩，用原生 HPA 足够；队列消费者、批处理和可以容忍冷启动的空闲服务，用 KEDA。两者可以在同一个集群里共存，但不要作用于同一个工作负载。
