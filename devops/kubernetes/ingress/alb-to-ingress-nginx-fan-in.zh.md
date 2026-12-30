# EKS 两层入口：用一个 ALB 汇聚流量到 ingress-nginx

*每建一个 Ingress 就多一个 ALB，账单和规则数都会失控。常见的解法是两层入口：外层只有一个 ALB，由 AWS Load Balancer Controller 管理，所有流量汇聚到集群内的 ingress-nginx；内层由 ingress-nginx 按 Host 和 Path 再分发到各业务 Service。本文从两个控制器各自的协调循环讲起，拆解 IngressClass 如何让它们互不干扰，给出完整清单，并逐条指出手写清单时最容易漏掉的 RBAC、健康检查、客户端 IP 与超时问题。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| EKS | Elastic Kubernetes Service | 弹性 Kubernetes 服务 |
| ALB | Application Load Balancer | 应用负载均衡器（七层） |
| NLB | Network Load Balancer | 网络负载均衡器（四层） |
| LBC | AWS Load Balancer Controller | AWS 负载均衡控制器 |
| TG | Target Group | 目标组 |
| ACM | AWS Certificate Manager | AWS 证书管理服务 |
| TLS | Transport Layer Security | 传输层安全协议 |
| RBAC | Role-Based Access Control | 基于角色的访问控制 |
| ENI | Elastic Network Interface | 弹性网络接口 |
| CIDR | Classless Inter-Domain Routing | 无类别域间路由（地址块表示法） |
| XFF | X-Forwarded-For | 记录客户端原始 IP 的 HTTP 头 |
| WAF | Web Application Firewall | Web 应用防火墙 |

---

## 1. 问题：一个 Ingress 一个 ALB

在 EKS 上，AWS Load Balancer Controller（下称 LBC）默认把**每个** `ingressClassName: alb` 的 Ingress 变成**一个独立的 ALB**。集群里服务一多，问题就出来了：

- **成本**：每个 ALB 都有固定的小时费和容量单位费，几十个服务就是几十份固定开销。
- **规则上限**：单个 ALB 监听器的规则数有配额（默认 100 条），复杂路由很快撞线。
- **能力差异**：ALB 的路由只支持 Host、Path、Header、Query 等匹配，不支持正则重写、按请求限流、复杂的 `auth_request` 外部认证这类 NGINX 擅长的事。
- **治理分散**：证书、WAF、访问日志散落在几十个 ALB 上，审计和变更都很痛苦。

LBC 自带的 **IngressGroup**（`alb.ingress.kubernetes.io/group.name`）可以把多个 Ingress 合并进同一个 ALB，解决了成本问题，但规则上限和能力差异仍在。于是出现了两层入口架构：

```mermaid
flowchart LR
    Client["客户端 / 内网调用方"] --> ALB["ALB（internal）<br/>TLS 终止 · WAF"]
    subgraph eks["EKS 集群"]
        subgraph gw["网关命名空间"]
            NG1["ingress-nginx Pod 1"]
            NG2["ingress-nginx Pod 2"]
        end
        SvcA["Service A"]
        SvcB["Service B"]
        SvcC["Service C"]
    end
    ALB -- "target-type: ip<br/>直达 Pod IP" --> NG1
    ALB --> NG2
    NG1 --> SvcA
    NG1 --> SvcB
    NG2 --> SvcC
```

外层 ALB 只有**一条**规则：`/` 全部转给 ingress-nginx。内层的所有 Host 和 Path 路由都写成 `ingressClassName: internal-nginx` 的普通 Ingress，由 NGINX 处理。ALB 负责它擅长的事（托管 TLS、WAF、与 VPC 网络集成），NGINX 负责它擅长的事（细粒度七层路由）。

## 2. 第一性原理：两个控制器，各自协调各自的 Ingress

理解这套架构的关键是：**Ingress 只是一份声明，谁来实现它取决于 IngressClass。** 集群里同时跑着两个控制器，它们都 watch Ingress 对象，但只认领属于自己的那部分。

```mermaid
flowchart TB
    API["kube-apiserver<br/>Ingress / IngressClass / EndpointSlice"]

    subgraph lbc["AWS Load Balancer Controller"]
        L1["watch class=alb 的 Ingress"] --> L2["调用 ELB API<br/>创建 ALB、监听器、规则、TG"]
        L2 --> L3["把 nginx Pod IP<br/>注册为 TG 目标"]
    end

    subgraph ngx["ingress-nginx controller"]
        N1["watch class=internal-nginx<br/>的 Ingress"] --> N2["渲染 nginx.conf<br/>（server / location）"]
        N2 --> N3["Endpoint 变化走 Lua<br/>动态更新，无需 reload"]
    end

    API --> L1
    API --> N1
```

| | AWS Load Balancer Controller | ingress-nginx |
|---|---|---|
| 认领哪些 Ingress | `spec.controller: ingress.k8s.aws/alb` 对应的 IngressClass | `spec.controller: k8s.io/ingress-nginx` 且名称匹配 `--ingress-class` |
| 实现产物 | 集群**外**的 AWS 资源：ALB、监听器、规则、目标组 | 集群**内**自身 Pod 里的 `nginx.conf` |
| 数据面 | AWS 托管 | 自己的 Deployment |
| 后端发现 | TargetGroupBinding，`ip` 模式直接注册 Pod IP | watch EndpointSlice，Lua 负载均衡器直连 Pod IP |

两条协调循环串起来，请求路径就是：**ALB → nginx Pod IP → 业务 Pod IP**。注意第二跳 NGINX 默认也不经过 Service 的 ClusterIP，而是直接把请求发到业务 Pod，所以 Service 只是「端点发现」的载体。

### 2.1 为什么用 `target-type: ip`

LBC 支持两种目标类型：

- **instance**：注册节点，流量先到 NodePort，再由 kube-proxy 转发，多一跳且可能跨节点、跨 AZ。
- **ip**：借助 VPC CNI 给 Pod 分配的 VPC 原生 IP，直接把 Pod 注册进目标组。

两层架构里第一层用 `ip` 模式：ALB 直达 nginx Pod，后端 Service 可以是 `ClusterIP`，不必暴露 NodePort，健康检查也直接反映 Pod 状态。

### 2.2 IngressClass 是隔离的边界

如果两个控制器都认领了同一个 Ingress，就会出现「一个 Ingress 同时生成 ALB 和 nginx 规则」的混乱。隔离靠三件事：

1. 每个控制器有自己的 IngressClass，`spec.controller` 不同。
2. ingress-nginx 启动参数 `--ingress-class=internal-nginx`、`--controller-class=k8s.io/ingress-nginx`，只认领名称和控制器都匹配的 class。
3. 每个 Ingress 用 `spec.ingressClassName` 明确归属。**不要再用已废弃的 `kubernetes.io/ingress.class` 注解**，它和 `ingressClassName` 混用时，不同控制器的优先级处理并不一致。

另外，**不要给任何一个 IngressClass 打 `ingressclass.kubernetes.io/is-default-class: "true"`**，除非你确定所有未声明 class 的 Ingress 都该归它；否则业务方漏写 class 时，流量会被意外地挂到 ALB 上。

## 3. 完整清单

下面的清单基于 Kustomize 组织，命名空间用 `gateway` 作示例。

### 3.1 两个 IngressClass

```yaml
# LBC 安装时通常已创建，这里列出以便对照
apiVersion: networking.k8s.io/v1
kind: IngressClass
metadata:
  name: alb
spec:
  controller: ingress.k8s.aws/alb
---
apiVersion: networking.k8s.io/v1
kind: IngressClass
metadata:
  name: internal-nginx
spec:
  controller: k8s.io/ingress-nginx
```

### 3.2 ingress-nginx Deployment 与 Service

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: gateway-nginx
  namespace: gateway
spec:
  replicas: 2
  selector:
    matchLabels: { app: gateway-nginx }
  template:
    metadata:
      labels: { app: gateway-nginx }
    spec:
      serviceAccountName: gateway-nginx-sa
      terminationGracePeriodSeconds: 300
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels: { app: gateway-nginx }
      containers:
        - name: controller
          image: registry.k8s.io/ingress-nginx/controller:<固定到已审计的版本>
          args:
            - /nginx-ingress-controller
            - --ingress-class=internal-nginx
            - --controller-class=k8s.io/ingress-nginx
            - --watch-ingress-without-class=false
            - --configmap=$(POD_NAMESPACE)/gateway-nginx-config
            - --publish-service=$(POD_NAMESPACE)/gateway-nginx
            - --election-id=gateway-nginx-leader
          env:
            - name: POD_NAME
              valueFrom: { fieldRef: { fieldPath: metadata.name } }
            - name: POD_NAMESPACE
              valueFrom: { fieldRef: { fieldPath: metadata.namespace } }
          ports:
            - { name: http, containerPort: 80 }
            - { name: metrics, containerPort: 10254 }
          readinessProbe:
            httpGet: { path: /healthz, port: 10254 }
          livenessProbe:
            httpGet: { path: /healthz, port: 10254 }
          lifecycle:
            preStop:
              exec: { command: ["/wait-shutdown"] }
          resources:
            requests: { cpu: 100m, memory: 128Mi }
            limits: { memory: 512Mi }
---
apiVersion: v1
kind: Service
metadata:
  name: gateway-nginx
  namespace: gateway
spec:
  type: ClusterIP
  selector: { app: gateway-nginx }
  ports:
    - { name: http, port: 80, targetPort: 80 }
```

几个与原始草稿不同、值得解释的参数：

- `--publish-service`：让 nginx 把 Ingress 的 `status.loadBalancer` 回填成这个 Service 的地址，否则内层 Ingress 的 `ADDRESS` 一直为空，依赖它的工具（如 external-dns）会出问题。
- `--watch-ingress-without-class=false`：拒绝认领没写 class 的 Ingress，与 2.2 的隔离原则一致。
- `topologySpreadConstraints`：两个副本分散到不同 AZ，避免单 AZ 故障时入口全挂。
- `terminationGracePeriodSeconds` + `preStop`：配合 ALB 的注销延迟优雅下线，见第 5 节。

### 3.3 RBAC：手写时最容易漏的部分

手写 RBAC 是这套架构最常见的坑。较新版本的 ingress-nginx 通过 **EndpointSlice** 发现后端，还需要读取 **Secret** 来加载 TLS 证书。只给 `endpoints` 不给 `endpointslices`、或漏了 `secrets`，控制器会不断报 `forbidden`，路由不生效。

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: gateway-nginx
rules:
  - apiGroups: [""]
    resources: ["configmaps", "endpoints", "nodes", "pods", "secrets", "namespaces"]
    verbs: ["list", "watch"]
  - apiGroups: [""]
    resources: ["nodes"]
    verbs: ["get"]
  - apiGroups: [""]
    resources: ["services"]
    verbs: ["get", "list", "watch"]
  - apiGroups: ["discovery.k8s.io"]
    resources: ["endpointslices"]
    verbs: ["get", "list", "watch"]
  - apiGroups: ["networking.k8s.io"]
    resources: ["ingresses", "ingressclasses"]
    verbs: ["get", "list", "watch"]
  - apiGroups: ["networking.k8s.io"]
    resources: ["ingresses/status"]
    verbs: ["update"]
  - apiGroups: [""]
    resources: ["events"]
    verbs: ["create", "patch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: gateway-nginx
  namespace: gateway
rules:
  - apiGroups: ["coordination.k8s.io"]
    resources: ["leases"]
    verbs: ["get", "create", "update"]
  - apiGroups: [""]
    resources: ["configmaps", "pods", "secrets", "endpoints"]
    verbs: ["get"]
```

> 绑定（ClusterRoleBinding / RoleBinding）把以上角色授予 `gateway-nginx-sa`，此处从略。**生产环境更推荐用官方 Helm Chart 渲染清单**，它会随版本同步维护 RBAC；手写清单的维护成本就在于每次升级都要比对这一段。

### 3.4 外层 ALB Ingress

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: gateway-alb-fanin
  namespace: gateway
  annotations:
    alb.ingress.kubernetes.io/scheme: internal
    alb.ingress.kubernetes.io/target-type: ip
    alb.ingress.kubernetes.io/group.name: shared-internal-alb
    alb.ingress.kubernetes.io/group.order: "1"
    alb.ingress.kubernetes.io/listen-ports: '[{"HTTPS":443}]'
    alb.ingress.kubernetes.io/certificate-arn: arn:aws:acm:<region>:<account>:certificate/<id>
    alb.ingress.kubernetes.io/backend-protocol: HTTP
    alb.ingress.kubernetes.io/healthcheck-port: "10254"
    alb.ingress.kubernetes.io/healthcheck-path: /healthz
    alb.ingress.kubernetes.io/target-group-attributes: deregistration_delay.timeout_seconds=60
spec:
  ingressClassName: alb
  rules:
    - http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: gateway-nginx
                port: { number: 80 }
```

- `group.name` 让这个 Ingress 加入一个可被其他团队共享的 ALB；`group.order` 决定它的规则在组内的优先级。兜底的 `/` 规则应排在**最后**，否则会吞掉组内其他 Ingress 的更具体规则——如果组里还有别的 Ingress，把它的 order 调大。
- TLS 在 ALB 用 ACM 证书终止，ALB 到 nginx 走 HTTP。若合规要求端到端加密，把 `backend-protocol` 改成 HTTPS 并让 nginx 监听 443（ALB 不校验后端证书，自签即可）。
- 健康检查显式指向 **10254 端口的 `/healthz`**，这是 nginx 控制器自身的健康端点，与 Pod 的 readinessProbe 一致。若只写 path 不写 port，ALB 会去打流量端口 80，结果取决于 nginx 默认 server 的行为，不够确定。

### 3.5 内层业务 Ingress

业务团队只需写普通 Ingress，归属 `internal-nginx`：

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: sample-api
  namespace: team-a
  annotations:
    nginx.ingress.kubernetes.io/rewrite-target: /$2
    nginx.ingress.kubernetes.io/limit-rps: "50"
spec:
  ingressClassName: internal-nginx
  rules:
    - host: sample.internal.example.com
      http:
        paths:
          - path: /sample(/|$)(.*)
            pathType: ImplementationSpecific
            backend:
              service:
                name: sample-api
                port: { number: 8080 }
```

正则重写和按客户端限流正是 ALB 做不到、需要第二层的理由。

> 原始草稿用了 `--watch-namespace` 把 nginx 限制在自己的命名空间。这样 nginx 只能看到**同命名空间**的 Ingress 和 Service，业务团队的 Ingress 放在别的命名空间就不会生效。若要做多团队共享网关，应去掉该参数（或改用 `--watch-namespace-selector` 按标签圈定命名空间）。

## 4. 客户端 IP：两层代理后的 X-Forwarded-For

两层代理后，业务 Pod 看到的 TCP 对端是 nginx，nginx 看到的对端是 ALB 的私有 IP。原始客户端 IP 只存在于 ALB 追加的 `X-Forwarded-For` 头里。ingress-nginx **默认不信任**传入的 XFF，需要在 ConfigMap 中显式开启，并且只信任 VPC 内的来源：

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: gateway-nginx-config
  namespace: gateway
data:
  use-forwarded-headers: "true"
  compute-full-forwarded-for: "true"
  proxy-real-ip-cidr: "10.0.0.0/16"   # 改成 VPC CIDR，只信任来自 ALB 子网的 XFF
  keep-alive: "75"                    # 必须大于 ALB 空闲超时（默认 60 秒）
```

`proxy-real-ip-cidr` 很关键：若设成 `0.0.0.0/0`，任何能直连 nginx 的调用方都能伪造 XFF，基于客户端 IP 的限流和白名单就形同虚设。

## 5. 超时与优雅下线：502 的两个来源

两层入口下最常见的故障是间歇性 502，通常来自两个时间窗口没有对齐：

```mermaid
sequenceDiagram
    participant ALB
    participant NGX as nginx Pod
    participant K8s as kubelet
    K8s->>NGX: 发送 SIGTERM（Pod 删除）
    Note over ALB,NGX: LBC 同时把该 Pod<br/>从目标组注销
    ALB->>NGX: 注销生效前仍有请求进入
    NGX-->>ALB: preStop 期间继续服务
    Note over NGX: wait-shutdown 等待<br/>在途请求完成
    ALB->>ALB: 注销延迟结束，不再路由
    NGX->>K8s: 进程退出
```

1. **空闲连接超时**：ALB 与目标之间复用长连接。如果 nginx 的 `keep-alive` 比 ALB 的空闲超时（默认 60 秒）短，nginx 会先关闭连接，ALB 恰好在这条连接上发出的请求就会得到 502。原则是**后端的 keep-alive 必须长于前端的空闲超时**。
2. **下线竞态**：Pod 删除时，「目标组注销」与「容器收到 SIGTERM」是并行发生的。若 nginx 立即退出，注销生效前进来的请求会失败。用 `preStop` 执行 `/wait-shutdown` 让 nginx 优雅退出，并保证 `terminationGracePeriodSeconds` 大于目标组的 `deregistration_delay`。再进一步，可以给 nginx 所在命名空间打上 `elbv2.k8s.aws/pod-readiness-gate-inject=enabled` 标签，让 Pod 只有在 ALB 健康检查通过后才算 Ready，滚动更新时就不会出现新 Pod 尚未注册、旧 Pod 已经下线的空窗。

## 6. 现状提醒：ingress-nginx 已停止维护

需要特别指出的是，Kubernetes SIG Network 于 2025 年 11 月宣布 **ingress-nginx 项目退役**，维护期到 2026 年 3 月为止，此后不再发布新版本和安全修复。原始草稿中的 `controller:v1.10.1` 本就是较旧的版本，而 ingress-nginx 在 2025 年还披露过可导致集群内 Secret 泄露的高危漏洞（如 CVE-2025-1974）。

这并不否定两层入口的**架构**，它否定的是继续选用这个**实现**。可选的方向：

| 方向 | 说明 |
|---|---|
| 迁移到 Gateway API | 用 `Gateway` / `HTTPRoute` 表达两层路由，选择仍在维护的实现（如 Envoy Gateway、Istio、NGINX Gateway Fabric 等）；LBC 也在推进对 Gateway API 的支持 |
| 换用其他 Ingress 控制器 | 如 F5 的 NGINX Ingress Controller（与社区 ingress-nginx 是不同项目）、Traefik、HAProxy Ingress，注解需要整体改写 |
| 只用 ALB + IngressGroup | 路由需求简单时，直接取消第二层，接受 ALB 的规则上限 |

存量集群若暂时无法迁移，至少要：关闭不需要的特性（如 snippet 注解）、限制 admission webhook 只对 kube-apiserver 可达、把控制器固定在最后一个已修复版本，并尽快排期迁移。

## 7. 设计清单

1. **外层一个 ALB，`target-type: ip`，只有一条兜底规则。** 共享 ALB 时用 IngressGroup，兜底规则 order 最大。
2. **IngressClass 严格隔离。** 用 `ingressClassName`，不用旧注解，不设默认 class，nginx 加 `--watch-ingress-without-class=false`。
3. **RBAC 覆盖 EndpointSlice 和 Secret。** 能用 Helm Chart 就别手写。
4. **健康检查显式指向 10254 端口的 `/healthz`。**
5. **XFF 只信任 VPC CIDR。** 开 `use-forwarded-headers`，收紧 `proxy-real-ip-cidr`。
6. **nginx keep-alive 长于 ALB 空闲超时；优雅下线时长大于注销延迟。** 配合 Pod Readiness Gate。
7. **副本跨 AZ 分布。** 入口是全局单点，两副本起步。
8. **评估实现的维护状态。** 新建集群优先 Gateway API，存量 ingress-nginx 排期迁移。

## 8. 小结

| 层 | 组件 | 负责 |
|---|---|---|
| 外层 | ALB + AWS Load Balancer Controller | TLS 终止、WAF、与 VPC 集成、把流量直达 nginx Pod |
| 内层 | ingress-nginx（或其后继实现） | 按 Host / Path 细粒度路由、重写、限流、认证 |
| 契约 | IngressClass | 决定哪个控制器实现哪个 Ingress |

两层入口的本质是**用一个托管负载均衡器换掉 N 个，再把七层路由的复杂度收进集群内一个可编程的代理里**。它成立的前提是两个控制器边界清晰（IngressClass）、两跳之间时间窗口对齐（keep-alive 与注销延迟）、信任链收紧（XFF）。把这三件事做对，再为内层选一个仍在维护的实现，这套架构才能长期稳定运行。

*LBC 注解、ALB 规则配额、ingress-nginx 的 RBAC 要求与项目维护状态会随版本变化，文中清单仅作结构参考，落地前请对照 AWS Load Balancer Controller 文档、ingress-nginx 官方 Helm Chart 以及 Kubernetes 官方博客中关于 ingress-nginx 退役的公告确认。*
