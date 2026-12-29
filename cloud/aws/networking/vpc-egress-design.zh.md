# AWS VPC 出站流量设计：NAT Gateway、Egress-Only IGW 与集中式出口 VPC

*私有子网里的服务要调用外部 API、拉取软件包、访问 AWS 公共端点，流量怎样离开 VPC？本文从路由表出发，讲清 IGW、NAT Gateway、Egress-Only IGW 三种出口组件的分工，再展开多 VPC 场景下基于 Transit Gateway 的集中式出口架构，以及成本、可用性和出站过滤的取舍。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| VPC | Virtual Private Cloud | 虚拟私有云 |
| IGW | Internet Gateway | 互联网网关 |
| NAT | Network Address Translation | 网络地址转换 |
| EIGW | Egress-Only Internet Gateway | 仅出口互联网网关 |
| EIP | Elastic IP | 弹性公网 IP |
| TGW | Transit Gateway | 中转网关 |
| AZ | Availability Zone | 可用区 |
| CIDR | Classless Inter-Domain Routing | 无类别域间路由（地址块表示法） |
| SG | Security Group | 安全组 |
| NACL | Network Access Control List | 网络访问控制列表 |
| SNI | Server Name Indication | 服务器名称指示（TLS 扩展） |
| DNS | Domain Name System | 域名系统 |
| ECR | Elastic Container Registry | 弹性容器镜像仓库 |
| S3 | Simple Storage Service | 简单存储服务 |

---

## 1. 问题：私有子网里的服务怎么出网

一个典型的生产 VPC，应用实例、EKS 节点、数据库都放在私有子网里——它们没有公网 IP，外部无法主动连进来。这正是我们想要的安全姿态。但这些服务几乎都需要**主动向外**发起连接：

- 调用第三方支付、短信、身份认证等外部 API；
- 拉取操作系统补丁、`pip` / `npm` / Maven 依赖；
- 访问 ECR、S3、STS、CloudWatch 等 AWS 服务的公共端点；
- 向外部 SaaS 上报监控和日志。

「出站可以，入站不行」就是 VPC 出口（Egress）设计要解决的问题。它要同时回答四件事：**流量走哪条路、出去时用什么源地址、花多少钱、能不能管住它去哪**。

## 2. 第一性原理：出口由路由表决定

子网本身没有「公有」或「私有」属性，区别只在于它关联的路由表里 `0.0.0.0/0`（以及 IPv6 的 `::/0`）指向哪里：

| 子网类型 | 默认路由目标 | 效果 |
|---|---|---|
| 公有子网 | `igw-xxxx` | 实例有公网 IP 时可双向通信 |
| 私有子网（IPv4） | `nat-xxxx` | 只能主动出站，源地址被换成 NAT 的 EIP |
| 私有子网（IPv6） | `eigw-xxxx` | 只能主动出站，保留实例自己的 IPv6 地址 |
| 隔离子网 | 无默认路由 | 只能访问 VPC 内部和 VPC 终端节点 |
| 多 VPC 辐射子网 | `tgw-xxxx` | 把出站流量交给中心出口 VPC 处理 |

后面所有的架构，都只是在这张表上换不同的目标。

## 3. 三种出口组件

### 3.1 Internet Gateway：VPC 与互联网之间的门

IGW 是一个水平扩展、高可用的 VPC 级组件，本身不收小时费。它做两件事：为拥有公网 IPv4 的实例执行**一对一**的地址转换（实例看到的是私有 IP，互联网看到的是公网 IP），以及原样转发 IPv6 流量。

IGW 是**双向**的：只要实例有公网 IP、安全组放行，外部就能主动连进来。所以它只适合放 ALB、NAT Gateway、堡垒机这类本就该面向公网的组件，而不适合直接挂应用实例。

### 3.2 NAT Gateway：私有 IPv4 的出站代理

NAT Gateway 部署在**公有子网**里，绑定一个 EIP。私有子网的默认路由指向它，出站连接的源地址被改写成这个 EIP，回包再由 NAT 按连接表转回给原实例；外部主动发起的连接没有对应的表项，直接被丢弃。

```mermaid
flowchart LR
    subgraph vpc["VPC 10.0.0.0/16"]
        subgraph priv["私有子网"]
            App["应用实例<br/>10.0.11.25"]
        end
        subgraph pub["公有子网"]
            NAT["NAT Gateway<br/>EIP 203.0.113.10"]
        end
    end
    IGW["Internet Gateway"]
    Ext["外部 API<br/>api.example.com"]

    App -- "0.0.0.0/0 → nat" --> NAT
    NAT -- "0.0.0.0/0 → igw" --> IGW
    IGW --> Ext
```

几个必须了解的特性：

- **它是可用区级资源。** 一个 NAT Gateway 只存在于一个 AZ。生产环境应该**每个 AZ 一个**，并让每个 AZ 私有子网的路由表指向**本 AZ** 的 NAT。否则一个 AZ 故障会拖垮其他 AZ 的出网能力，跨 AZ 流量还要额外付数据传输费。
- **托管且自动扩展。** 带宽从 5 Gbps 起自动扩展到最高 100 Gbps，无需打补丁、不用做高可用配对——这是它取代自建 NAT 实例的主要原因。
- **端口有上限。** 每个 NAT 公网 IP 对**同一个目的地**（目的 IP + 端口 + 协议）最多同时维持约 55,000 个连接。大量请求打向同一个外部 API 时，可能出现 `ErrorPortAllocation`。解决办法是给 NAT 关联更多辅助 IP，或把流量分散到多个 NAT。
- **空闲超时 350 秒。** 长连接如果超过 350 秒没有数据，NAT 会删掉连接表项，之后再发包会收到 RST。数据库连接池、长轮询要开 TCP keepalive，间隔小于 350 秒。
- **私有 NAT Gateway。** 连接类型选 `private` 时不绑定 EIP，用于把源地址转换成 VPC 内另一段可路由的地址，常见于和本地机房或其他 VPC 地址重叠时通过 TGW 互通，与出网无关。
- **区域模式。** AWS 后来为 NAT Gateway 推出了区域（Regional）可用性模式，单个网关可随工作负载跨 AZ 扩展，减少「每 AZ 一个」的维护工作。是否可用、计费与限制以当前官方文档为准。

**计费结构**是 NAT Gateway 最容易被低估的地方：每个网关按**小时**收费，再按**处理的每 GB 数据**收费，两项单价相近（以 us-east-1 为例约为每小时 0.045 美元、每 GB 0.045 美元，具体以官方定价页为准）。三个 AZ 各一个 NAT 就有三份小时费；而真正吓人的往往是数据处理费——一个节点频繁从 ECR 拉大镜像、或者把日志经 NAT 发到 S3，每月账单就会多出一大截。

### 3.3 Egress-Only Internet Gateway：IPv6 的「NAT」

IPv6 地址全局唯一，不需要地址转换，但「只许出不许进」的需求依旧存在。EIGW 是**有状态**的 IPv6 出口：放行内部发起的连接和回包，拒绝外部发起的连接。它和 IGW 一样水平扩展、没有小时费（数据传输费照常）。

```text
私有子网路由表
  10.0.0.0/16      local
  2600:1f18::/56   local
  0.0.0.0/0        nat-0abc...    # IPv4 走 NAT
  ::/0             eigw-0def...   # IPv6 走 EIGW
```

对于大量访问支持 IPv6 的外部服务的工作负载，双栈 + EIGW 可以直接省掉这部分 NAT 数据处理费。纯 IPv6 子网要访问仅支持 IPv4 的目的地时，则需要 DNS64 配合 NAT Gateway 的 NAT64 能力。

## 4. 多 VPC 场景：集中式出口

### 4.1 为什么要集中

当组织有几十个 VPC（按账号、环境、团队划分）时，每个 VPC 每个 AZ 都放 NAT Gateway 会带来三个问题：

- **小时费成倍增长**：30 个 VPC × 3 个 AZ = 90 个 NAT 的小时费；
- **出口 IP 分散**：外部合作方要求 IP 白名单时，你得报出几十个 EIP，而且每加一个 VPC 就要通知对方改一次；
- **管控分散**：想统一做出站检查、域名过滤，就得在每个 VPC 都部署一套。

集中式出口（Hub-and-Spoke）的思路是：辐射 VPC（Spoke）不再有自己的出口，所有出站流量经 Transit Gateway 汇聚到一个专门的**出口 VPC**，由那里的 NAT Gateway 统一出网。

### 4.2 架构与路由

```mermaid
flowchart LR
    subgraph spokeA["Spoke VPC A 10.1.0.0/16"]
        A["工作负载"]
    end
    subgraph spokeB["Spoke VPC B 10.2.0.0/16"]
        B["工作负载"]
    end
    TGW["Transit Gateway"]
    subgraph egress["Egress VPC 10.100.0.0/16"]
        TA["TGW 挂载子网"]
        FW["Network Firewall<br/>（可选）"]
        N["NAT Gateway<br/>每 AZ 一个"]
    end
    IGW["Internet Gateway"]

    A --> TGW
    B --> TGW
    TGW --> TA --> FW --> N --> IGW
```

要让这条链路通，需要**四张路由表**各司其职：

| 位置 | 目的地 | 目标 | 作用 |
|---|---|---|---|
| Spoke VPC 私有子网 | `0.0.0.0/0` | TGW | 出站流量交给 TGW |
| TGW 路由表（Spoke 关联） | `0.0.0.0/0` | Egress VPC 挂载 | 默认路由指向出口 VPC |
| Egress VPC 的 TGW 挂载子网 | `0.0.0.0/0` | 本 AZ 的 NAT（或防火墙端点） | 进入 NAT |
| Egress VPC 公有子网 | `0.0.0.0/0` → IGW；`10.0.0.0/8` → TGW | — | 出网，以及**回包回到 TGW** |

最后一行的回程路由最容易漏：NAT 把回包转换回 Spoke 的私有地址后，公有子网必须知道 `10.x` 要回给 TGW，否则回包会被丢弃，表现为「连接超时但 NAT 指标显示有流量」。

另外两个细节：

- **隔离 Spoke 之间的流量。** 如果 TGW 路由表里同时传播了所有 Spoke 的 CIDR，Spoke A 就能直接访问 Spoke B。需要隔离时，Spoke 关联的路由表只保留默认路由，或对内网段加黑洞（blackhole）路由。
- **插入防火墙时开启设备模式（Appliance Mode）。** TGW 默认尽量让流量留在源所在的 AZ，去程和回程可能落到不同 AZ 的防火墙端点，有状态检查会因只看到半条连接而丢包。在出口（检查）VPC 的 TGW 挂载上开启 appliance mode，才能保证同一条流的往返对称。

### 4.3 成本账：不一定更便宜

集中式出口省掉了大量 NAT 小时费，但**每 GB 流量多付了一次 TGW 数据处理费**（以 us-east-1 为例约每 GB 0.02 美元，另有每个挂载的小时费）。粗略判断：

- VPC 多、每个 VPC 出站流量小 → 省下的 NAT 小时费占大头，集中更划算；
- VPC 少、出站流量大 → 多出来的 TGW 处理费可能吃掉节省，分散部署反而便宜；
- 无论哪种，**先把不该走 NAT 的流量剥离出去**，往往比架构选择本身省得更多。

## 5. 把不该走 NAT 的流量剥离出去

很多 NAT 账单里，最大头的流量其实是访问 AWS 自己的服务。VPC 终端节点可以让这些流量不经 NAT、不出 AWS 网络：

| 终端节点类型 | 支持服务 | 费用 | 注意 |
|---|---|---|---|
| Gateway 终端节点 | S3、DynamoDB | 免费 | 以路由表条目实现，**只对本 VPC 生效**，不能经 TGW 给其他 VPC 共享 |
| Interface 终端节点 | ECR、STS、CloudWatch、SQS、Secrets Manager 等大多数服务 | 每 AZ 小时费 + 每 GB 处理费（低于 NAT） | 可以集中部署在共享服务 VPC，配合 Route 53 私有托管区给多个 VPC 使用 |

一个 EKS 集群的典型组合是：S3 Gateway 终端节点（ECR 镜像层实际存在 S3 上）+ `ecr.api`、`ecr.dkr`、`sts`、`logs` 等 Interface 终端节点。这样镜像拉取、IRSA 换凭证、日志上报都不经 NAT，NAT 只承载真正访问互联网的流量。

## 6. 出站过滤：不只是能出去，还要管住去哪

默认情况下，NAT 对目的地不加任何限制。一旦实例被入侵，攻击者可以把数据传到任意外部地址。按控制粒度从粗到细：

| 手段 | 粒度 | 特点 |
|---|---|---|
| 安全组出站规则 | IP / 端口 | 有状态，挂在 ENI 上；默认放行全部出站，生产应收紧到必要端口 |
| NACL | IP / 端口（子网级） | **无状态**，回包要单独放行临时端口 1024–65535；适合做粗粒度的子网级阻断 |
| Route 53 Resolver DNS Firewall | 域名（DNS 解析层） | 阻止解析恶意或未授权域名；拦不住直接用 IP 连接的流量 |
| AWS Network Firewall | 域名（TLS SNI / HTTP Host）、IP、协议 | 放在集中出口 VPC 里，对所有 Spoke 统一实施允许列表 |
| 显式代理（如 Squid） | URL 级 | 控制最细，但需要应用配置代理，且代理自身要做高可用 |

比较务实的组合是：安全组收紧端口 + DNS Firewall 拦截已知恶意域名 + 集中出口处用 Network Firewall 的域名允许列表，只放行业务确实需要访问的外部域名。

## 7. 设计清单

1. **每个 AZ 一个 NAT，路由不跨 AZ。** 既保证可用性，也避免跨 AZ 数据费（或评估区域模式 NAT 是否适用）。
2. **能用终端节点的先用终端节点。** S3 / DynamoDB 的 Gateway 终端节点免费，没有理由不加。
3. **双栈工作负载的 IPv6 流量走 EIGW。** 不付 NAT 数据处理费。
4. **VPC 多时考虑集中出口，并算清 TGW 处理费。** 别忘了 Egress VPC 公有子网的回程路由。
5. **出口 IP 要被外部白名单时，集中出口 + 固定 EIP。** 新增 VPC 不再影响合作方配置。
6. **监控 NAT 指标。** 关注 `ErrorPortAllocation`、`PacketsDropCount`、`BytesOutToDestination`；结合 VPC Flow Logs 找出流量大户。
7. **长连接开 keepalive，间隔小于 350 秒。**
8. **出站默认拒绝，按需放行。** 至少在集中出口处做域名允许列表。

## 8. 小结

| 组件 | 解决的问题 | 一句话 |
|---|---|---|
| IGW | VPC 与互联网连通 | 双向的门，只给面向公网的组件用 |
| NAT Gateway | 私有 IPv4 主动出站 | 按小时 + 按 GB 收费，每 AZ 一个 |
| EIGW | 私有 IPv6 主动出站 | 有状态、免小时费的 IPv6 出口 |
| VPC 终端节点 | 访问 AWS 服务不经 NAT | 最直接的降本手段 |
| TGW + Egress VPC | 多 VPC 统一出口与管控 | 省 NAT 小时费，多付 TGW 处理费 |
| Network Firewall / DNS Firewall | 控制流量去哪 | 在集中出口处统一实施 |

出口设计的本质是**用路由表决定流量走哪条路，再在那条路上决定花多少钱、管多严**。先剥离 AWS 服务流量，再按 VPC 规模选择分散或集中，最后在出口处加上过滤——按这个顺序做，既能控制账单，也能让「私有子网」名副其实。

*NAT Gateway 的带宽、端口与空闲超时数值，区域可用性模式，以及 NAT Gateway / Transit Gateway 的定价会随时间调整，文中价格仅作量级参考，落地前请对照 Amazon VPC 用户指南（NAT gateways、Egress-only internet gateways）与 Building a Scalable and Secure Multi-VPC AWS Network Infrastructure 白皮书的集中式出口章节确认。*
