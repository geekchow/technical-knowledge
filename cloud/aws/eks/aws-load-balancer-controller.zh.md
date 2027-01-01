# AWS Load Balancer Controller 工作原理：一个 Ingress 如何变成一台 ALB

*在 EKS 上写一个 Ingress，几分钟后就多出一台 ALB、几个目标组和两个安全组。中间是谁、按什么顺序、调了哪些 AWS API？本文把 AWS Load Balancer Controller 拆成几个角色：协调器、模型构建器、部署器、TargetGroupBinding 和 Webhook。再用一个贯穿全文的例子，从 kubectl apply 一路跟到 ALB 把请求送进 Pod，最后讲删除和各种故障时它怎么表现。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| LBC | AWS Load Balancer Controller | AWS 负载均衡控制器 |
| EKS | Elastic Kubernetes Service | 亚马逊托管 Kubernetes 服务 |
| ALB | Application Load Balancer | 应用负载均衡器（七层） |
| NLB | Network Load Balancer | 网络负载均衡器（四层） |
| CLB | Classic Load Balancer | 经典负载均衡器 |
| ELBv2 | Elastic Load Balancing version 2 API | 第二代弹性负载均衡 API |
| TG | Target Group | 目标组 |
| TGB | TargetGroupBinding | 目标组绑定（LBC 的 CRD） |
| CRD | Custom Resource Definition | 自定义资源定义 |
| SG | Security Group | 安全组 |
| IAM | Identity and Access Management | 身份与访问管理 |
| IRSA | IAM Roles for Service Accounts | 服务账号绑定 IAM 角色 |
| ACM | AWS Certificate Manager | AWS 证书管理服务 |
| AZ | Availability Zone | 可用区 |
| ENI | Elastic Network Interface | 弹性网卡 |
| VPC | Virtual Private Cloud | 虚拟私有云 |
| CNI | Container Network Interface | 容器网络接口 |

---

## 1. Why：没有它时，Kubernetes 和 AWS 负载均衡器之间隔着什么

Kubernetes 的 `Ingress` 和 `Service type: LoadBalancer` 只是**声明**：「我希望外面有个入口，把 `/orders` 转到这个 Service」。它们本身不产生任何网络设备，必须有一个控制器把声明翻译成真实的基础设施。

在 AWS 上，这个翻译面对的是一堆彼此有依赖的资源：

- 一台 ALB 需要**至少两个不同 AZ（Availability Zone，可用区）的子网**，而且要分清公有还是私有；
- 它需要一个**前端 SG（Security Group，安全组）**放行客户端，后端的节点或 Pod 的 SG 又要放行 ALB；
- 每个后端 Service 对应一个 **TG（Target Group，目标组）**，里面的目标要随 Pod 的扩缩、滚动发布**实时增删**；
- HTTPS 监听器要挂上 ACM（AWS Certificate Manager，AWS 证书管理服务）证书，路径和主机规则要排好优先级；
- Ingress 被删掉时，上面这些要**按依赖的逆序**清理干净，不能留下孤儿 ALB 继续计费。

手写 Terraform 可以搭出静态结构，但它解决不了最后两条：**Pod IP 每次发布都在变**，而 Terraform 不会盯着 Kubernetes 的 Endpoints 看。Kubernetes 早期内置的 in-tree 云提供商代码只能为 `Service type: LoadBalancer` 建 CLB（Classic Load Balancer，经典负载均衡器）或 NLB，而且只能注册节点，不能注册 Pod，也不认识 Ingress。

所以需要一个**常驻集群、同时看得见 Kubernetes 对象和 AWS API 的控制器**：持续比较「声明的入口」和「AWS 上实际存在的资源」，把差异补齐。这就是 AWS Load Balancer Controller（下称 LBC）。它的前身是 `aws-alb-ingress-controller`（v1），v2 改名后加入了 NLB、TargetGroupBinding 和 IngressGroup。

## 2. What：定义与边界

**一句话定义**：LBC 是一个运行在 EKS 集群里的 Kubernetes 控制器，它监听 Ingress、Service 和自定义资源，把它们翻译成 ALB/NLB、监听器、规则、目标组和安全组，并持续把 Pod 或节点注册进目标组，解决「Kubernetes 声明的入口」和「AWS 负载均衡资源」之间的同步问题。

**它不做什么：**

- **不转发流量。** 数据面完全是 ALB/NLB 自己。LBC 挂了，已有的 ALB 照样转发，只是不再跟随变化。这一点和 ingress-nginx 完全不同，后者本身就在数据路径上（两者的组合见 [EKS 两层入口](../../../devops/kubernetes/ingress/alb-to-ingress-nginx-fan-in.zh.md)）。
- **不管 DNS。** 它只把 ALB 的 DNS 名写回 Ingress 的 `status`；把 `shop.example.com` 指过去是 ExternalDNS 或你自己的事。
- **不签证书。** 它只引用 ACM 里已有的证书，或者按主机名去 ACM 里自动发现匹配的证书。
- **不管应用健康。** 它把 Kubernetes 的 readiness 和 ALB 健康检查这两个信号连起来，但两个信号本身由你配置（见 [新 Pod 尚未就绪就被挂到 ALB 上导致 502](./alb-502-new-pods-not-ready.zh.md)）。

**在生态里的位置：**

```mermaid
flowchart LR
    subgraph k8s["EKS 集群"]
        ing["Ingress / Service<br/>TargetGroupBinding"]
        lbc["LBC<br/>（Deployment）"]
        ep["EndpointSlice<br/>Pod"]
    end
    subgraph aws["AWS API"]
        elb["ELBv2<br/>ALB/NLB/TG/Listener"]
        ec2["EC2<br/>子网/安全组"]
        acm["ACM / WAF<br/>Shield"]
    end
    ing -->|watch| lbc
    ep -->|watch| lbc
    lbc -->|IRSA 凭证调用| elb
    lbc --> ec2
    lbc --> acm
```

*图注：LBC 站在 Kubernetes API 与 AWS API 之间，两边都读，只往 AWS 那一侧写基础设施。*

近邻对比：

| 方案 | 和 LBC 的区别 |
|---|---|
| in-tree 云提供商（`Service type: LoadBalancer` 不带任何 LBC 标识时） | 只建 CLB/NLB、只注册节点，不支持 Ingress；LBC 接管后二者不要混用 |
| ingress-nginx / Traefik | 自己就是数据面代理，跑在 Pod 里；LBC 只编排 AWS 托管的负载均衡器 |
| Terraform 直接建 ALB | 静态结构可以，但不跟随 Pod 变化；常与 LBC 的 TargetGroupBinding 配合使用 |
| EKS Auto Mode 的内置负载均衡能力 | 由 AWS 托管运行等价的控制逻辑，不需要自己装 LBC；概念基本一致 |

## 3. Concept Map：全貌

### 3.1 领域映射：问题里的元素对应 LBC 的哪个概念

按依赖顺序排列，后面的概念只依赖前面的：

| 现实问题里的元素 | LBC 概念 | 为什么这样抽象 |
|---|---|---|
| 「这个入口归哪个控制器管」 | **IngressClass / IngressClassParams**（控制器名 `ingress.k8s.aws/alb`） | 一个集群里可以同时有 LBC、ingress-nginx，靠 class 划清边界；Params 把 scheme、group 等默认值集中到集群级别 |
| 「多个团队共用一台 ALB」 | **IngressGroup**（`alb.ingress.kubernetes.io/group.name`） | 协调的单位从「一个 Ingress」变成「一组 Ingress」，组内所有规则合并进一台 ALB |
| 「期望的 AWS 资源长什么样」 | **Stack 模型**（LoadBalancer、Listener、ListenerRule、TargetGroup、SecurityGroup、TargetGroupBinding 组成的内存对象图） | 先算出完整的期望状态，再统一比对和执行，避免边算边调 API 导致的半成品 |
| 「Pod 要随时进出目标组」 | **TargetGroupBinding（TGB）** CRD | 把「目标组 ARN ↔ Service 端口」的绑定变成集群里的一个对象，由专门的循环维护目标列表 |
| 「流量打到节点还是直接打到 Pod」 | **目标类型** `instance` / `ip` | `instance` 走 NodePort 多一跳；`ip` 直接注册 Pod IP（依赖 VPC CNI 让 Pod 拥有 VPC IP），Fargate 只能用它 |
| 「ALB 放进哪些子网、谁放行谁」 | **基于标签的发现**：子网标签 `kubernetes.io/role/elb` / `kubernetes.io/role/internal-elb`，资源归属标签 `elbv2.k8s.aws/cluster`、`ingress.k8s.aws/stack` | 用 AWS 标签代替硬编码 ID，让同一份 Ingress 在不同环境可移植，也让控制器认得哪些资源是自己建的 |
| 「删 Ingress 时先把 AWS 资源清掉」 | **Finalizer**（如 `ingress.k8s.aws/resources`，IngressGroup 下为 `group.ingress.k8s.aws/<组名>`） | 阻止 Kubernetes 在 AWS 资源清理完之前真的删除对象 |

### 3.2 关键角色

LBC 以一个 Deployment（默认 2 副本，靠 leader election 选主，只有 leader 做协调）运行在 `kube-system`。进程内部可以拆成五个角色：

| 角色 | 负责（Owns） | 掌握（Knows） | 刻意不做（Does not do） |
|---|---|---|---|
| **协调器**（Ingress / Service reconciler） | 把一个 IngressGroup 或一个 Service 的声明翻译成 Stack 模型 | 组内所有 Ingress、它们引用的 Service、注解、IngressClassParams | 不直接调用 AWS 的增删改 API，只产出模型 |
| **部署器**（Stack deployer） | 把 Stack 模型和 AWS 上带同样 stack 标签的现存资源比对，按依赖顺序增删改 | AWS 上现存的 ALB、监听器、规则、TG、SG 及其标签 | 不关心 Pod，不注册目标 |
| **TGB 协调器** | 让目标组里的目标与 Service 背后就绪的 Endpoints 一致；维护后端 SG 规则 | TGB 对象、EndpointSlice、节点列表、目标组当前的目标健康 | 不创建 ALB 或目标组本身 |
| **Webhook** | 准入阶段校验与变更：校验 Ingress/TGB，给 Pod 注入 readiness gate | 命名空间标签 `elbv2.k8s.aws/pod-readiness-gate-inject` | 不参与协调循环，不调 AWS 写 API |
| **身份**（IRSA 或 Pod Identity） | 给控制器 Pod 提供调用 ELBv2、EC2、ACM、WAF 等 API 的临时凭证 | 官方 IAM 策略（`iam_policy.json`）里列出的权限 | 不决定建什么，权限不足只会让部署器报错 |

### 3.3 协作总览

```mermaid
sequenceDiagram
    participant U as kubectl
    participant API as kube-apiserver
    participant WH as LBC Webhook
    participant R as 协调器
    participant D as 部署器
    participant T as TGB 协调器
    participant AWS as ELBv2 / EC2
    U->>API: apply Ingress
    API->>WH: 准入校验
    WH-->>API: 通过
    API-->>R: watch 事件
    R->>R: 构建 Stack 模型
    R->>D: 交付模型
    D->>AWS: 建 SG / ALB / TG<br/>监听器 / 规则
    D->>API: 创建 TGB，写回<br/>Ingress status
    API-->>T: watch TGB 与<br/>EndpointSlice
    T->>AWS: RegisterTargets
```

*图注：回答「从 apply 到 Pod 进入目标组，谁在什么时候动手」。*

两条最重要的非正常路径，在第 5 节展开：**删除路径**（finalizer 驱动的逆序清理）和**部署失败路径**（IAM 权限或子网发现失败时，错误写进 Ingress 的 Events，ALB 停在半成品或根本不出现）。

## 4. Running Example：贯穿全文的场景

一个电商团队在 EKS 集群 `prod-eks` 上做三件事：

1. 在命名空间 `shop` 里发布 Ingress `shop-public`：`shop.example.com/orders` 转到 Service `orders:8080`，公网 HTTPS，`ip` 目标类型，加入 IngressGroup `public-web`。
2. 后来另一个团队在命名空间 `admin` 发布 Ingress `admin-portal`，也加入 `public-web`，于是两者共用同一台 ALB。
3. `orders` 做了一次滚动发布；再后来 `admin-portal` 下线被删除。

浅层走一遍：

- `kubectl apply` 之后，**Webhook** 先校验 Ingress；
- **协调器**发现 `ingressClassName: alb`，把 `public-web` 组里的 Ingress 全部读出来，构建一个 **Stack 模型**：一台 internet-facing ALB、443 和 80 两个监听器、一条 `/orders` 规则、一个 `ip` 类型的 **TG**、一个前端 **SG**；
- **部署器**按子网标签找到三个公有子网，调用 ELBv2 和 EC2 API 把模型变成真实资源，并在集群里创建一个 **TGB** 对象；
- **TGB 协调器**读 `orders` 的 EndpointSlice，把三个就绪 Pod 的 IP 注册进目标组，同时在 Pod 所用的 SG 上放行 ALB；
- 部署器把 ALB 的 DNS 名写回 Ingress `status`，ExternalDNS 据此建 Route 53 记录；
- 第 2 步时协调器重建模型，只多出一条规则和一个 TG；第 3 步时只有 TGB 协调器在忙；删除 `admin-portal` 时 **finalizer** 保证它的规则和 TG 先被清掉。

下面每一节都回到这个例子。

## 5. Depth Dives：逐个角色深入

### 5.1 协调器：把一组 Ingress 翻译成 Stack 模型

**角色回顾：** 负责把声明翻译成期望状态，出场于例子的第 1、2 步和删除。

**内部设计。** 协调器的工作单位不是单个 Ingress，而是一个 **IngressGroup**。没有写 `group.name` 的 Ingress 自成一个隐式组。每轮协调大致是：

1. **归组**：根据事件找到受影响的组，列出组内所有 `ingressClassName` 属于 LBC 的 Ingress，按 `group.order`（默认 0，数值小的规则排前面）排序；
2. **合并配置**：组级别的设置（scheme、子网、IP 地址类型等）要求组内一致，冲突就报错；IngressClassParams 里的值优先于注解；
3. **解析后端**：对每条路径找到 Service、端口，按 `target-type` 决定后端是 NodePort（instance）还是 Pod 端口（ip）；
4. **构建模型**：生成 LoadBalancer、Listener（由 `listen-ports` 决定）、ListenerRule（主机 + 路径 + 条件 + 动作）、TargetGroup（每个「Service + 端口 + 目标类型」组合一个）、前端 SecurityGroup，以及每个 TG 对应的 TargetGroupBinding 模型。

模型是一个**纯内存的对象图**，资源之间用「引用」表达依赖（例如规则引用 TG 的 ARN，而 ARN 要等部署器创建 TG 后才知道），构建阶段完全不写 AWS。

**交互。** 输入是 Kubernetes 对象，输出是 Stack 模型，交给部署器。同时，协调器给组内每个 Ingress 加上 finalizer，保证删除时有机会清理。

**⚓ 回到例子。** 第 1 步 `shop-public` 的清单：

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: shop-public
  namespace: shop
  annotations:
    alb.ingress.kubernetes.io/scheme: internet-facing
    alb.ingress.kubernetes.io/target-type: ip
    alb.ingress.kubernetes.io/group.name: public-web
    alb.ingress.kubernetes.io/group.order: "10"
    alb.ingress.kubernetes.io/listen-ports: '[{"HTTP":80},{"HTTPS":443}]'
    alb.ingress.kubernetes.io/ssl-redirect: "443"
    alb.ingress.kubernetes.io/certificate-arn: arn:aws:acm:ap-southeast-1:111122223333:certificate/abcd-1234
    alb.ingress.kubernetes.io/healthcheck-path: /actuator/health/readiness
spec:
  ingressClassName: alb
  rules:
    - host: shop.example.com
      http:
        paths:
          - path: /orders
            pathType: Prefix
            backend:
              service:
                name: orders
                port:
                  number: 8080
```

协调器读到它后得出的模型可以概括成：

| 模型对象 | 内容 |
|---|---|
| LoadBalancer | 类型 application，scheme internet-facing，子网待发现 |
| Listener :80 | 默认动作：301 重定向到 443（来自 `ssl-redirect`） |
| Listener :443 | HTTPS，证书 `abcd-1234`，默认动作 404 |
| ListenerRule | 条件 host=`shop.example.com` 且 path=`/orders*`，转发到 TG-orders |
| TargetGroup | 协议 HTTP，端口 8080，目标类型 ip，健康检查 `/actuator/health/readiness` |
| SecurityGroup（前端） | 入站 0.0.0.0/0 的 80、443 |
| TargetGroupBinding | `shop/orders:8080` ↔ TG-orders |

第 2 步 `admin-portal` 加入同一个组（`group.order: "20"`）后，协调器重新构建**整个组**的模型：LoadBalancer 和监听器不变，多出一条 `admin.example.com` 的规则和一个 TG-admin。正因为模型覆盖全组，部署器才能算出「只需增加一条规则和一个 TG」。

**失败行为。** 组内配置冲突（例如一个 Ingress 写 internet-facing，另一个写 internal）时，模型构建直接失败，Ingress 上会出现 `FailedBuildModel` 之类的 Warning 事件，AWS 侧不发生任何变化。一个团队写错注解会阻塞整个组的变更，这是 IngressGroup 的代价；`group.name` 应当只在互相信任的团队之间共享。

### 5.2 部署器：把模型变成 AWS 资源

**角色回顾：** 负责对 AWS 做实际的增删改，出场于例子的第 1、2 步和删除。

**内部设计。** 部署器不依赖本地状态文件，靠**标签**认领资源。它建的每个资源都带上：

- `elbv2.k8s.aws/cluster: prod-eks`：哪个集群建的；
- `ingress.k8s.aws/stack: public-web`：哪个 stack（隐式组则是 `命名空间/Ingress名`）；
- `ingress.k8s.aws/resource: LoadBalancer`（或具体 TG 的标识）：在模型里是哪一个。

每轮部署，它先按 cluster 和 stack 标签查出 AWS 上的现存资源，再和模型一一配对，得出「新建 / 修改 / 删除」三个集合，然后**按依赖顺序**执行：

```mermaid
flowchart LR
    A["安全组"] --> B["目标组"]
    B --> C["负载均衡器<br/>（等待子网）"]
    C --> D["监听器"]
    D --> E["监听器规则"]
    E --> F["TGB 对象<br/>（写入集群）"]
    F --> G["回写 Ingress<br/>status"]
```

*图注：创建顺序。删除时方向相反：先删规则和监听器，再删负载均衡器，最后删目标组和安全组。*

另外两件在部署阶段完成的事：

- **子网发现**：没写 `alb.ingress.kubernetes.io/subnets` 时，按 scheme 找带 `kubernetes.io/role/elb=1`（公网）或 `kubernetes.io/role/internal-elb=1`（内部）标签的子网，每个 AZ 选一个，至少要两个 AZ；
- **附加能力**：WAF（Web Application Firewall，Web 应用防火墙）关联、Shield Advanced、访问日志、ALB 属性等，都由对应注解驱动，在 LoadBalancer 创建后逐项设置。

**交互。** 输入是 Stack 模型；输出是 AWS 资源、集群里的 TGB 对象，以及 Ingress 的 `status.loadBalancer.ingress[].hostname`。所有 AWS 调用使用 IRSA 提供的凭证。

**⚓ 回到例子。** 第 1 步的部署，在 CloudTrail 里大致能看到这样的调用序列：

```text
ec2:DescribeSubnets            (filter tag:kubernetes.io/role/elb=1)
ec2:CreateSecurityGroup        k8s-publicweb-xxxx        # 前端 SG
ec2:AuthorizeSecurityGroupIngress  80,443 from 0.0.0.0/0
elasticloadbalancing:CreateTargetGroup   k8s-shop-orders-xxxx  (TargetType=ip, Port=8080)
elasticloadbalancing:CreateLoadBalancer  k8s-publicweb-xxxx    (Scheme=internet-facing, 3 subnets)
elasticloadbalancing:CreateListener      :80  (redirect)  / :443 (HTTPS, cert abcd-1234)
elasticloadbalancing:CreateRule          host=shop.example.com path=/orders* -> TG
elasticloadbalancing:AddTags             elbv2.k8s.aws/cluster=prod-eks ...
```

随后 `kubectl get ingress -n shop shop-public` 的 ADDRESS 一栏出现 `k8s-publicweb-xxxx-123456.ap-southeast-1.elb.amazonaws.com`。资源名里的 `k8s-` 前缀、stack 名缩写和哈希后缀是 LBC 生成名称的惯例，看到它们就能判断资源来自哪个集群。

第 2 步时，部署器查到的现存资源里已有 ALB、两个监听器、一条规则和 TG-orders，与新模型配对后只剩「新建 TG-admin + 新建一条规则」两项差异，ALB 不会重建，DNS 名保持不变。

**失败行为。**

- **权限不足**：例如 IAM 策略版本过旧，缺少新版本需要的权限，调用返回 `AccessDenied`，Ingress 上出现 `FailedDeployModel` 事件，错误信息里带着被拒的 action。已经建成的资源保留，下一轮重试。
- **子网发现失败**：报错类似 `couldn't auto-discover subnets`，ALB 根本不会被创建。九成是公有子网漏打 `kubernetes.io/role/elb` 标签。
- **有人在控制台手改了 ALB**：下一轮协调时，由 LBC 管理的属性会被改回模型里的值。手工修改不持久，要改就改注解。

### 5.3 TGB 协调器：让目标组跟上 Pod

**角色回顾：** 负责目标组里「谁在里面」，出场于例子的第 1 步末尾和第 3 步的滚动发布。

**内部设计。** 每个 TGB 对象把一个目标组 ARN 绑定到一个 Service 端口。TGB 协调器 watch 三类对象：TGB 本身、Service 对应的 EndpointSlice、节点（instance 模式需要），然后：

1. 算出**期望目标集合**：`ip` 模式是就绪 Endpoint 的 Pod IP + 容器端口；`instance` 模式是符合条件的节点实例 ID + NodePort；
2. 调 `DescribeTargetHealth` 取**实际目标集合**；
3. 差集分别调用 `RegisterTargets` / `DeregisterTargets`；
4. 维护**后端 SG 规则**：默认情况下 LBC 创建一个集群共享的后端 SG 挂到 ALB 上，再在节点或 Pod 所用的 SG 上加一条「允许来自后端 SG 访问目标端口」的入站规则。这一步要求 LBC 能找到目标 ENI 上那个带 `kubernetes.io/cluster/<集群名>` 标签的 SG（可用 `manage-backend-security-group-rules` 注解关闭，改为自己管理）。

如果命名空间打了 readiness gate 注入标签，TGB 协调器还会在目标于 ALB 侧变为 healthy 后，把 Pod 上 `target-health.elbv2.k8s.aws/<TG名>` 这个 condition 置为 True，Pod 这时才真正 Ready。

TGB 也可以**单独使用**：ALB 和 TG 由 Terraform 建，集群里只写一个 TGB 指向这个 TG 的 ARN，LBC 只负责注册目标。这是「基础设施归平台团队、目标归应用」的常见分工：

```yaml
apiVersion: elbv2.k8s.aws/v1beta1
kind: TargetGroupBinding
metadata:
  name: orders-tgb
  namespace: shop
spec:
  serviceRef:
    name: orders
    port: 8080
  targetGroupARN: arn:aws:elasticloadbalancing:ap-southeast-1:111122223333:targetgroup/tf-orders/0123456789abcdef
  targetType: ip
```

**⚓ 回到例子。** 第 3 步，`orders` 从 v1 滚动到 v2（`maxSurge: 1`，`maxUnavailable: 0`），命名空间 `shop` 已开启 readiness gate：

```mermaid
sequenceDiagram
    participant K as kubelet
    participant ES as EndpointSlice
    participant T as TGB 协调器
    participant ALB as ALB 目标组
    participant RS as ReplicaSet
    K->>ES: 新 Pod 10.0.3.17<br/>容器就绪
    ES-->>T: 端点变化
    T->>ALB: RegisterTargets 10.0.3.17
    ALB-->>T: initial → healthy
    T->>K: readiness gate<br/>置为 True
    K->>RS: Pod Ready
    RS->>RS: 缩掉一个旧 Pod
    RS-->>ES: 旧 Pod 终止中
    ES-->>T: 端点移除
    T->>ALB: DeregisterTargets<br/>进入 draining
```

*图注：readiness gate 把「ALB 认为健康」接进 Kubernetes 的发布节奏；没有它时，新 Pod 可能在 ALB 确认健康之前就被算作可用。*

对应地，可以用下面的命令观察：

```bash
kubectl get targetgroupbindings -n shop
kubectl get pod -n shop -l app=orders \
  -o custom-columns=NAME:.metadata.name,GATES:.status.conditions[*].type
aws elbv2 describe-target-health --target-group-arn <TG-orders 的 ARN>
```

**失败行为。**

- **Pod SG 没有放行 ALB**：目标注册成功，但健康检查一直超时。如果全部目标 unhealthy，ALB 会 fail open 把流量发给所有目标，结果仍是 502。先查后端 SG 规则有没有加上。
- **LBC 宕机**：已注册的目标不变，ALB 继续转发；但新 Pod 进不来、旧 Pod 出不去，滚动发布在 readiness gate 上卡住。这是「LBC 要两副本」的根本原因。
- **注销与终止的竞态**：Pod 收到 SIGTERM 的同时目标才开始注销，ALB 可能仍向它发送请求。需要 `preStop` 睡眠和合适的 deregistration delay，细节见 [新 Pod 尚未就绪就被挂到 ALB 上导致 502](./alb-502-new-pods-not-ready.zh.md) 的 §4.6。

### 5.4 Webhook：准入阶段的守门人

**角色回顾：** 在对象写入 etcd 之前介入，出场于例子第 1 步的 apply 和第 3 步新 Pod 的创建。

**内部设计。** LBC 随 Helm chart 注册了几类 webhook，服务端就是 LBC 自己的 Pod（证书由 chart 生成或由 cert-manager 签发）：

| Webhook | 类型 | 作用 |
|---|---|---|
| Pod mutator | Mutating | 对打了 `elbv2.k8s.aws/pod-readiness-gate-inject=enabled` 标签的命名空间，给新 Pod 注入 readiness gate |
| TGB mutator / validator | Mutating + Validating | 补全默认值；禁止修改不可变字段（如目标组 ARN） |
| Ingress validator | Validating | 拒绝明显非法的组合，例如把一个 Ingress 从一个 IngressGroup 挪到另一个时产生的冲突 |

**⚓ 回到例子。** 第 3 步 v2 的 Pod 被创建时，Pod mutator 往 spec 里加了：

```yaml
readinessGates:
  - conditionType: target-health.elbv2.k8s.aws/k8s-shop-orders-xxxx
```

这就是上一节时序图里「置 readiness gate 为 True」那个 condition 的来源。注意：只有**打标签之后新建**的 Pod 才会被注入，存量 Pod 要重建一次。

**失败行为。** Webhook 服务不可达（例如 LBC 两个副本都没起来，或者 webhook 证书过期）时，对应的准入请求按 webhook 的 failurePolicy 处理：可能直接被拒，表现为「开启了注入的命名空间里 Pod 创建失败」。排查时先看 `kubectl get events` 里有没有 `failed calling webhook`，再看 LBC Pod 状态和 `ValidatingWebhookConfiguration`、`MutatingWebhookConfiguration`。

### 5.5 身份：LBC 凭什么调用 AWS API

**角色回顾：** 为协调器和部署器提供 AWS 凭证，贯穿例子的每一步。

**内部设计。** LBC 的 ServiceAccount（通常叫 `aws-load-balancer-controller`）通过 IRSA（注解 `eks.amazonaws.com/role-arn`）或 EKS Pod Identity 绑定一个 IAM 角色，角色上挂项目提供的 `iam_policy.json`。这份策略要**跟着 LBC 版本走**：新版本用到新 API 时，旧策略就会出现 `AccessDenied`。策略里对删除、修改类操作一般带条件，要求资源上有 `elbv2.k8s.aws/cluster` 标签，这既是最小权限，也是 LBC 用标签认领资源的另一面。

**⚓ 回到例子。** 第 1 步 CloudTrail 里那串调用的 `userIdentity` 是 `assumed-role/AmazonEKSLoadBalancerControllerRole/...`，而不是节点角色。如果误把权限给了节点角色，节点上任何 Pod 都能删你的 ALB。IRSA 把权限收窄到这一个 ServiceAccount，这是它存在的意义。

**失败行为。** 信任策略里 OIDC（OpenID Connect）提供方或 ServiceAccount 名写错时，LBC 启动后第一次调 AWS 就报 `WebIdentityErr` 或 `AccessDenied`，所有 Ingress 都停在没有 ADDRESS 的状态。

## 6. Walkthrough：把例子完整走一遍

把五个角色拼起来，完整重演一次。

```mermaid
sequenceDiagram
    participant Dev as 开发者
    participant API as kube-apiserver
    participant WH as Webhook
    participant R as 协调器
    participant D as 部署器
    participant T as TGB 协调器
    participant AWS as AWS API
    Dev->>API: apply shop-public<br/>group=public-web
    API->>WH: 校验 Ingress
    API-->>R: 事件：组 public-web
    R->>API: 加 finalizer
    R->>D: 模型：ALB+2 监听器<br/>+1 规则+1 TG+SG
    D->>AWS: 发现 3 个公有子网<br/>建 SG/TG/ALB/规则
    D->>API: 建 TGB，写回 ADDRESS
    API-->>T: TGB + orders 端点
    T->>AWS: 注册 3 个 Pod IP<br/>加后端 SG 规则
    Dev->>API: apply admin-portal<br/>同组
    API-->>R: 事件：组 public-web
    R->>D: 新模型：多 1 规则 1 TG
    D->>AWS: 只建 TG-admin 和规则
    Dev->>API: delete admin-portal
    API-->>R: 带 finalizer 的删除
    R->>D: 模型：去掉 admin 部分
    D->>AWS: 删规则，再删 TG-admin
    R->>API: 移除 finalizer
```

*图注：例子三个阶段的全过程，每一跳上标注了真实的数据。*

**阶段一：首次创建。** 开发者 apply `shop-public`。apiserver 先调用 Ingress validator，通过后写入 etcd。协调器收到事件，发现它属于组 `public-web`，给它加上 `group.ingress.k8s.aws/public-web` finalizer，读出组内唯一的成员，解析出 `orders:8080` 和 `ip` 目标类型，产出模型。部署器按 `ingress.k8s.aws/stack=public-web` 查 AWS，一个都没有，于是按「SG → TG → ALB → 监听器 → 规则」顺序全量创建，子网由 `kubernetes.io/role/elb` 标签发现。所有调用都用 IRSA 角色的凭证。部署器在 `shop` 命名空间创建 TGB，把 ALB DNS 写回 Ingress。TGB 协调器看到新 TGB，读 `orders` 的 EndpointSlice，注册三个 Pod IP，在 Pod 的 SG 上加入来自后端 SG 的 8080 入站规则。大约一两分钟后 ALB 变为 active、目标变为 healthy，ExternalDNS 把 `shop.example.com` 指向 ALB。

**阶段二：另一个团队加入。** `admin-portal` 加入同一组。协调器重建整个组的模型，部署器配对后发现只差一条规则和一个 TG，于是只做这两项；ALB 和 DNS 不变，`shop` 团队无感知。

**阶段三：滚动发布与删除。** `orders` 滚动发布时，协调器和部署器都没有工作：Service 和 Ingress 没变，模型不变。只有 TGB 协调器按 5.3 节的时序逐个注册新 Pod、注销旧 Pod，并通过 readiness gate 控制节奏。删除 `admin-portal` 时，apiserver 只给它打上 `deletionTimestamp`；协调器看到后构建去掉 admin 部分的模型，部署器先删规则再删 TG-admin（规则引用着 TG，顺序反了会失败），成功后协调器移除 finalizer，Ingress 才真正消失。

**删除的反例。** 如果先 `helm uninstall` 了 LBC，再删 Ingress：finalizer 没人处理，Ingress 一直停在 Terminating；手动去掉 finalizer 可以让它消失，但 ALB、TG、SG 会留在 AWS 上继续计费。正确的拆除顺序是**先删 Ingress 和 LoadBalancer 类型的 Service，等 AWS 资源清完，再卸载 LBC**。要找漏网资源，可以按 `elbv2.k8s.aws/cluster=<集群名>` 标签搜索。

**排障速查**：

| 现象 | 先看哪里 | 常见原因 |
|---|---|---|
| Ingress 一直没有 ADDRESS | `kubectl describe ingress` 的 Events；LBC leader 的日志 | IAM 权限、子网标签、组内配置冲突、`ingressClassName` 写错导致没人认领 |
| ALB 有了，但 502/503 | 目标组健康状态；后端 SG | Pod SG 没放行、健康检查路径不对、没有就绪的 Endpoint |
| 发布卡住，Pod 一直不 Ready | Pod conditions 里的 readiness gate | LBC 宕机，或目标在 ALB 侧一直 unhealthy |
| 开启注入的命名空间里 Pod 创建失败 | Events 里的 `failed calling webhook` | LBC 不可用或 webhook 证书问题 |
| Ingress 删不掉 | finalizer | LBC 已卸载或无权限删除 AWS 资源 |

**回到起点。** 第 1 节的问题是：Kubernetes 只有声明，AWS 负载均衡器需要一组有依赖、要随 Pod 实时变化、要按序清理的资源。LBC 的回答是把它拆成几层：协调器把声明算成完整的期望模型，部署器靠标签认领并按依赖顺序执行，TGB 协调器专门追 Pod，Webhook 把 ALB 的健康信号接回 Kubernetes，IRSA 把这一切的权限收窄到一个 ServiceAccount。理解了这几层，Ingress 没地址、502、发布卡住、删不掉这几类问题，都能直接定位到是哪一层出了错。

---

*延伸阅读：[EKS 两层入口：用一个 ALB 汇聚流量到 ingress-nginx](../../../devops/kubernetes/ingress/alb-to-ingress-nginx-fan-in.zh.md) · [新 Pod 尚未就绪就被挂到 ALB 上导致 502](./alb-502-new-pods-not-ready.zh.md) · [用 Internet Gateway 和公网 ALB 把私有子网里的服务暴露给公网用户](../../networking/public-alb-with-private-subnets.zh.md) · [EKS 访问控制：IAM 与 Kubernetes RBAC 的双层授权](./eks-iam-and-kubernetes-rbac.zh.md)*

*说明：本文依据 AWS Load Balancer Controller v2.x 的公开文档与源码结构整理，写作时未能联网逐条核对最新版本。注解名、标签名和 finalizer 名称在不同小版本间可能略有差异，落地前请以所用版本的官方文档为准。*
