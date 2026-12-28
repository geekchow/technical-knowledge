# Kubernetes 蓝绿部署：一次 Service 选择器切换背后的流量机制

*蓝绿部署的本质，是把发布拆成部署与切流两个独立动作。在 Kubernetes 里，切流往往只是一条 kubectl patch，但这条命令生效的过程、它管不到的连接、以及它之外必须同时成立的条件，才是决定发布成败的地方。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| ALB | Application Load Balancer | 应用负载均衡器 |
| LBC | AWS Load Balancer Controller | AWS 负载均衡控制器 |
| EKS | Elastic Kubernetes Service | 亚马逊托管 Kubernetes 服务 |
| HPA | Horizontal Pod Autoscaler | Pod 水平自动扩缩容 |
| TCP | Transmission Control Protocol | 传输控制协议 |
| HTTP | Hypertext Transfer Protocol | 超文本传输协议 |
| gRPC | gRPC Remote Procedure Calls | gRPC 远程过程调用框架 |
| DNS | Domain Name System | 域名系统 |
| DNAT | Destination Network Address Translation | 目的地址转换 |
| IP | Internet Protocol | 互联网协议（此处指 Pod 地址） |
| QA | Quality Assurance | 质量保证 |
| SIGTERM | Signal Terminate | 终止信号（优雅关闭信号） |

---

## 1. 定义：两套环境，一个开关

蓝绿部署同时保留两套可承载全部生产流量的环境：

- **蓝（Blue）**：当前线上版本；
- **绿（Green）**：新版本，与蓝并行部署，但先不接用户流量。

绿环境部署好、验证通过之后，用**一次原子的变更**把流量从蓝整体切到绿；出了问题，再用同一个开关切回蓝。它用"暂时双倍资源"换来两样东西：**发布动作与上线动作解耦**，以及**秒级回滚**。

与另外两种常见策略对比：

| 策略 | 新旧版本是否同时接流量 | 回滚速度 | 额外资源 | 适用场景 |
|---|---|---|---|---|
| 滚动更新（RollingUpdate） | 是，逐步替换 | 慢，需要再滚一次 | 少，`maxSurge` 决定 | 默认选择，版本兼容性好 |
| 蓝绿 | 否，一次性切换 | 快，切回开关即可 | 多，峰值约为两倍 | 需要整体验证后上线、回滚要快 |
| 金丝雀（Canary） | 是，按比例 | 快 | 少 | 需要用小流量观察真实效果 |

## 2. 为什么需要两个 Deployment

直觉上，"换个镜像版本"应该改同一个 Deployment。但 Deployment 的语义是**滚动更新**：改了 Pod 模板，控制器就会按 `maxSurge` / `maxUnavailable` 逐步替换旧 Pod，新旧版本必然在一段时间内同时接流量，这恰恰是蓝绿要避免的。

此外，Deployment 的 `spec.selector` 创建后**不可修改**。所以蓝绿在 Kubernetes 里的标准做法是：**两个 Deployment 各自带一个颜色标签，由一个稳定的 Service 通过选择器决定流量去哪一边。**

```mermaid
flowchart LR
    C["客户端"] --> S["Service demo<br/>selector: color=blue"]
    S --> B["Deployment demo-blue<br/>v1.0.0 × 3"]
    S -.切换后.-> G["Deployment demo-green<br/>v2.0.0 × 3"]
    P["Service demo-green-preview<br/>selector: color=green"] --> G
    QA["QA / 冒烟测试"] --> P
```

## 3. 清单

### 3.1 蓝（当前线上）

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-blue
spec:
  replicas: 3
  selector:
    matchLabels: { app: demo, color: blue }
  template:
    metadata:
      labels: { app: demo, color: blue }
    spec:
      terminationGracePeriodSeconds: 30
      containers:
      - name: app
        image: myrepo/demo:1.0.0
        ports:
        - containerPort: 8080
        readinessProbe:
          httpGet: { path: /healthz, port: 8080 }
          initialDelaySeconds: 5
          periodSeconds: 5
        livenessProbe:
          httpGet: { path: /livez, port: 8080 }
          initialDelaySeconds: 10
          periodSeconds: 10
        lifecycle:
          preStop:
            exec:
              command: ["sh", "-c", "sleep 5"]   # 给端点摘除留出传播时间
```

### 3.2 绿（新版本，并行部署）

与蓝只有三处不同：`metadata.name: demo-green`、标签 `color: green`、镜像 `myrepo/demo:2.0.0`。生产上通常用 Kustomize overlay 或 Helm values 生成这两份，避免手工复制出现漂移。

### 3.3 稳定 Service 与预览 Service

```yaml
apiVersion: v1
kind: Service
metadata:
  name: demo
spec:
  selector: { app: demo, color: blue }    # 线上颜色
  ports:
  - port: 80
    targetPort: 8080
---
apiVersion: v1
kind: Service
metadata:
  name: demo-green-preview
spec:
  selector: { app: demo, color: green }
  ports:
  - port: 80
    targetPort: 8080
```

预览 Service 让 QA（Quality Assurance，质量保证）和自动化冒烟测试在切流前就能打到绿环境，而用户完全无感。

## 4. 切换的第一性原理：选择器改了之后发生了什么

切换命令只有一行：

```zsh
kubectl patch service demo -p '{"spec":{"selector":{"app":"demo","color":"green"}}}'
```

它在 API Server 层面是原子的，但**流量层面的生效是一个异步、分布式的过程**：

```mermaid
sequenceDiagram
    participant U as kubectl
    participant API as API Server
    participant EC as EndpointSlice<br/>控制器
    participant KP as 各节点 kube-proxy
    participant CT as 节点 conntrack 表

    U->>API: patch Service selector
    API-->>EC: watch 到 Service 变化
    EC->>API: 重写 EndpointSlice<br/>（只含绿 Pod IP）
    API-->>KP: watch 到 EndpointSlice 变化
    KP->>KP: 重写 iptables / IPVS 规则
    Note over KP,CT: 新建 TCP 连接 → 绿
    Note over CT: 已建立连接仍沿用<br/>旧 DNAT 结果 → 蓝
```

从这张图可以推出三个关键事实。

**事实一：切换不是瞬时的。** 每个节点的 kube-proxy 独立收到变更、独立重写规则，在一个短暂窗口内，不同节点上的客户端可能分别打到蓝和绿。这个窗口通常在秒级，但它确实存在，所以**蓝和绿在这一刻必须都能正确处理请求**。

**事实二：已建立的长连接不会被切走。** kube-proxy 用 DNAT（Destination Network Address Translation，目的地址转换）把 Service IP 改写成某个 Pod IP（Internet Protocol，此处指 Pod 地址），而这个决定只在连接建立时做一次，之后由内核 conntrack 记住。HTTP keep-alive、gRPC、WebSocket、数据库连接池这类长连接，**会一直留在蓝 Pod 上，直到连接关闭**。这就是为什么：

- 切流后不能马上删除蓝 Deployment；
- 蓝 Pod 被缩容时，要靠 `preStop` 和 `terminationGracePeriodSeconds` 让应用在收到 SIGTERM（Signal Terminate，终止信号）后主动关闭空闲连接、处理完在途请求；
- 对于 gRPC 这类长期复用连接的客户端，最好让服务端设置最大连接存活时间，促使客户端定期重连。

**事实三：DNS 不参与切换。** Service 的 ClusterIP 和 DNS（Domain Name System，域名系统）名称始终不变，客户端无需刷新任何缓存，这正是"用 Service 选择器做开关"的最大优点。

### 4.1 走 ALB 时多了一层

在 EKS（Elastic Kubernetes Service，亚马逊托管 Kubernetes 服务）上，如果入口是 ALB（Application Load Balancer，应用负载均衡器）且由 LBC（AWS Load Balancer Controller，AWS 负载均衡控制器）以 `target-type: ip` 管理，那么流量根本不经过 kube-proxy：LBC 监听同一份 EndpointSlice，把绿 Pod IP 注册进目标组、把蓝 Pod IP 注销。这时：

- 绿 Pod 要先通过 ALB 自己的健康检查才会收流量，切换窗口比集群内更长；
- 被注销的蓝目标进入 draining，持续 `deregistration_delay`（默认 300 秒），期间已有连接继续被服务。蓝 Pod 在这段时间内必须保持存活。

关于"已注册不等于已就绪"的细节，可参考 [新 Pod 尚未就绪就被挂到 ALB 上导致 502](../../../cloud/aws/eks/alb-502-new-pods-not-ready.zh.md)。

## 5. 一个带校验的切换脚本

把"确认绿已就绪 → 切换 → 冒烟 → 失败自动回滚"写成脚本，比在终端里手敲 patch 安全得多：

```zsh
#!/usr/bin/env zsh
set -euo pipefail

NS=prod
SVC=demo
TARGET=${1:?usage: switch.sh blue|green}
PREV=$([[ $TARGET == green ]] && echo blue || echo green)

# 1. 目标颜色的 Deployment 必须完全就绪
kubectl -n $NS rollout status deploy/demo-$TARGET --timeout=180s

# 2. 就绪副本数不少于当前线上副本数，避免切过去就容量不足
want=$(kubectl -n $NS get deploy demo-$PREV -o jsonpath='{.status.readyReplicas}')
have=$(kubectl -n $NS get deploy demo-$TARGET -o jsonpath='{.status.readyReplicas}')
(( have >= want )) || { echo "capacity: $TARGET=$have < $PREV=$want"; exit 1; }

# 3. 切换
kubectl -n $NS patch service $SVC \
  -p "{\"spec\":{\"selector\":{\"app\":\"demo\",\"color\":\"$TARGET\"}}}"

# 4. 确认 EndpointSlice 里只剩目标颜色的 Pod
sleep 3
kubectl -n $NS get endpointslice -l kubernetes.io/service-name=$SVC \
  -o jsonpath='{.items[*].endpoints[*].targetRef.name}'; echo

# 5. 冒烟测试，失败立即切回
if ! kubectl -n $NS run smoke-$RANDOM --rm -i --restart=Never --image=curlimages/curl --command -- \
     curl -fsS --max-time 5 http://$SVC/healthz; then
  echo "smoke test failed, rolling back to $PREV"
  kubectl -n $NS patch service $SVC \
    -p "{\"spec\":{\"selector\":{\"app\":\"demo\",\"color\":\"$PREV\"}}}"
  exit 1
fi
echo "switched to $TARGET"
```

回滚就是用相反的颜色再执行一次。在确认绿稳定运行一段时间（至少超过最长连接寿命和 ALB 注销延迟）之后，再把蓝缩到 0，等下一次发布时它会成为新的"绿"。

## 6. 让开关真正可逆的前提

选择器切换能秒级回滚，前提是**蓝随时都还能接住流量**。这在无状态层很容易做到，难点在状态层。

### 6.1 数据库：扩展—收缩（expand / contract）

如果 v2 把列 `name` 拆成 `first_name` 和 `last_name`，并在发布时直接删掉旧列，那么切回 v1 的瞬间 v1 就会报错——开关还在，但已经不可逆了。正确做法是把破坏性变更拆成多次发布：

```mermaid
flowchart LR
    A["发布 1：扩展<br/>新增列，v1 照常写旧列"] --> B["发布 2：蓝绿切到 v2<br/>v2 同时写新旧列"]
    B --> C["观察期<br/>随时可切回 v1"]
    C --> D["发布 3：收缩<br/>确认无需回滚后删旧列"]
```

原则是：**在任意时刻，线上数据库模式要同时兼容蓝和绿两个版本**。

### 6.2 其他需要对齐的状态

- **消息消费者**：蓝绿两边若都在消费同一个队列，"未切流"的绿也在处理真实消息。要么让绿的消费者在切换前保持关闭（例如副本为 0 或通过开关禁用），要么接受两边并行消费并保证消息处理幂等。
- **缓存与会话**：会话若保存在 Pod 内存里，切换会让用户掉线；应放到 Redis 等外部存储，并保证 v1、v2 的序列化格式互相兼容。
- **HPA（Horizontal Pod Autoscaler，Pod 水平自动扩缩容）**：为蓝、绿各配一个 HPA。不接流量的绿 CPU 很低，可能被缩到 `minReplicas`；切换前要先把绿的副本数拉到与蓝相当，否则切过去就是一次容量事故。上面脚本的第 2 步就是为此设置的。

## 7. 在入口层切换

另一种做法是保持两个 Service（`demo-blue`、`demo-green`）的选择器不变，在 Ingress 上改后端：

```yaml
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
          service:
            name: demo-green   # 由 demo-blue 改为 demo-green 即完成切换
            port: { number: 80 }
```

它的好处是开关集中在边缘，集群内部调用者不受影响；代价是**只对经过 Ingress 的流量生效**，集群内直接调用 Service 的流量需要另外处理。选择哪一层做开关，取决于你的"用户"是谁：外部用户为主就在入口层，内部微服务调用为主就在 Service 层。

## 8. 用 Argo Rollouts 声明式实现

手工维护两个 Deployment 和切换脚本，本质上是在重复实现一个控制器。Argo Rollouts 把这套流程收敛成一个 `Rollout` 资源：

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Rollout
metadata:
  name: demo
spec:
  replicas: 3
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
    blueGreen:
      activeService: demo                # 线上 Service
      previewService: demo-green-preview # 预览 Service
      autoPromotionEnabled: false        # 需人工或分析通过后才切换
      scaleDownDelaySeconds: 30          # 切换后旧版本保留的时间
```

控制器会为每个版本的 ReplicaSet 加上 `rollouts-pod-template-hash` 标签，并通过改写 Service 选择器完成切换——机制与本文手工做法完全相同，只是把就绪检查、提升（`kubectl argo rollouts promote demo`）和回滚（`kubectl argo rollouts undo demo`）都纳入了声明式管理。注意 `scaleDownDelaySeconds` 的默认值只有 30 秒，在 ALB 场景下应调到不小于注销延迟。

## 9. 结论

- 蓝绿部署把**部署**和**切流**拆开：先在不影响用户的前提下把新版本完整跑起来、验证完，再用一个开关整体切换。
- 在 Kubernetes 里这个开关就是 Service 选择器。它在 API 层是原子的，但流量层面是"EndpointSlice → kube-proxy / LBC"的异步传播，而且**只影响新建连接**；长连接和 ALB draining 都会让蓝在切换后继续接一段时间的流量。
- 因此蓝必须在切换后保留足够久，绿必须在切换前扩到足够的容量，数据库和消息等状态层必须同时兼容两个版本——满足这三条，"秒级回滚"才是真的。
- 规模上去之后，用 Argo Rollouts 之类的控制器接管这套流程，比维护脚本更可靠。
