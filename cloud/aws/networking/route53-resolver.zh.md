# AWS VPC DNS 解析：Route 53 Resolver 与多账号混合云 DNS 架构

*VPC 里的每一次域名解析都经过同一个组件：Route 53 Resolver。它决定一个名字是查私有托管区、转发到本地数据中心，还是走公网递归。本文从 VPC+2 地址讲起，拆解 Resolver 的解析优先级，再讲入站和出站终端节点如何打通混合云，以及在多账号环境下如何用 AWS RAM 共享转发规则、用 Route 53 Profiles 统一下发 DNS 配置。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| DNS | Domain Name System | 域名系统 |
| VPC | Virtual Private Cloud | 虚拟私有云 |
| PHZ | Private Hosted Zone | 私有托管区 |
| RAM | Resource Access Manager | 资源访问管理器 |
| ENI | Elastic Network Interface | 弹性网络接口 |
| TGW | Transit Gateway | 中转网关 |
| DX | Direct Connect | 专线连接 |
| VPN | Virtual Private Network | 虚拟专用网络 |
| AD | Active Directory | 微软活动目录 |
| SG | Security Group | 安全组 |
| QPS | Queries Per Second | 每秒查询数 |
| TTL | Time To Live | 缓存生存时间 |
| CIDR | Classless Inter-Domain Routing | 无类别域间路由（地址块表示法） |
| OU | Organizational Unit | 组织单元 |

---

## 1. 问题：混合云里的名字由谁来解析

单个 VPC、只用公网域名时，DNS 几乎不需要设计：实例默认把查询发给 AWS 提供的 DNS，一切自动完成。复杂度来自三个方向：

- **私有域名**：内部服务用 `orders.internal.example.com` 这类只在 VPC 内可见的名字。
- **混合云**：云上应用要解析本地数据中心的 `corp.example.com`（比如 AD 域控），本地应用也要解析云上的私有域名。
- **多账号**：几十上百个账号、每个账号若干 VPC，各自维护转发配置既重复又容易出错。

这三件事的答案都落在同一个组件上——**Route 53 Resolver**。

## 2. 第一性原理：每个 VPC 自带一个递归解析器

每个 VPC 都内置一个 Resolver，可通过三个地址访问：

| 地址 | 说明 |
|---|---|
| VPC 主 CIDR 的网段地址 + 2 | 例如 `10.0.0.0/16` 中的 `10.0.0.2`，DHCP 选项集默认下发的 AmazonProvidedDNS |
| `169.254.169.253` | 链路本地地址，在任何 VPC 内都可用 |
| `fd00:ec2::253` | IPv6 地址，需 Nitro 实例 |

它不是一台可以登录的服务器，而是由每台宿主机上的 Nitro 组件实现的分布式服务。由此带来两个重要特性：

1. **只在 VPC 内可达。** 本地数据中心无法直接把查询发到 `10.0.0.2`，这也是后面需要入站终端节点的原因。
2. **按 ENI 限速。** 每个网络接口发往 Resolver 的流量上限约为每秒 1024 个包，超出部分会被丢弃。高并发、短连接、不缓存 DNS 的应用（例如禁用了 JVM DNS 缓存的 Java 服务）很容易撞到这个上限，表现为间歇性解析超时。

VPC 上的两个属性控制它的行为：

- `enableDnsSupport`：是否启用 Resolver。关掉后 VPC+2 不再应答。
- `enableDnsHostnames`：是否为带公网 IP 的实例分配公网 DNS 主机名；使用私有托管区和接口终端节点的私有 DNS 时也需要开启。

## 3. 解析顺序：一个名字是怎么被决定的

收到查询后，Resolver 按下面的逻辑决定答案：

```mermaid
flowchart TD
    Q["实例发出查询<br/>orders.internal.example.com"] --> R["Route 53 Resolver<br/>（VPC+2）"]
    R --> M{"匹配到的<br/>最具体域名？"}
    M -- "转发规则<br/>（Forward）" --> OUT["出站终端节点<br/>转发到目标 DNS"]
    M -- "关联到该 VPC<br/>的私有托管区" --> PHZ["私有托管区应答"]
    M -- "VPC 内部名称<br/>ec2.internal 等" --> INT["Resolver 本地应答"]
    M -- "都不匹配" --> PUB["公网递归解析"]
```

关键规则只有两条：

1. **最长后缀匹配。** 转发规则、系统规则和私有托管区一起参与比较，谁的域名**最具体**谁生效。例如有一条转发 `example.com` 的规则，又有一个关联到 VPC 的私有托管区 `internal.example.com`，那么 `orders.internal.example.com` 由私有托管区应答，`www.example.com` 被转发。
2. **同名时转发规则优先。** 如果转发规则和私有托管区的域名完全相同，Resolver 使用转发规则。

还有一个常被忽略的细节：**私有托管区命中即终止。** 若 `internal.example.com` 托管区里没有 `orders` 记录，Resolver 直接返回 NXDOMAIN，不会再去公网或别处查找。把公网域名的子域同时建成私有托管区时，要把需要公网解析的记录也复制进去。

规则类型一共三种：

| 类型 | 作用 | 典型用途 |
|---|---|---|
| Forward | 把匹配的查询经出站终端节点转发到指定 IP | 解析本地数据中心的域名 |
| System | 让匹配的查询由 Resolver 自己处理 | 在被转发的大域名里「挖洞」，比如转发 `example.com` 但 `aws.example.com` 由私有托管区处理 |
| Recursive | 内置的公网递归规则 | 兜底，无需配置 |

## 4. 混合云：入站与出站终端节点

Resolver 只在 VPC 内可达，跨越 VPC 边界需要**终端节点**。终端节点本质上是放在你子网里的一组 ENI，每个 ENI 有一个私有 IP，挂着安全组。

```mermaid
flowchart LR
    subgraph onprem["本地数据中心"]
        ODNS["本地 DNS<br/>corp.example.com"]
        OApp["本地应用"]
    end
    subgraph vpc["VPC"]
        R["Route 53<br/>Resolver"]
        IN["入站终端节点<br/>10.0.1.10 / 10.0.2.10"]
        OUTEP["出站终端节点<br/>10.0.1.20 / 10.0.2.20"]
        App["云上应用"]
        PHZ["私有托管区<br/>aws.example.com"]
    end
    OApp --> ODNS
    ODNS -- "条件转发<br/>aws.example.com" --> IN
    IN --> R
    R --> PHZ
    App --> R
    R -- "转发规则<br/>corp.example.com" --> OUTEP
    OUTEP -- "DX / VPN" --> ODNS
```

| | 入站终端节点（Inbound） | 出站终端节点（Outbound） |
|---|---|---|
| 方向 | 本地 → AWS | AWS → 本地 |
| 工作方式 | 本地 DNS 配置条件转发，把云上域名发到终端节点 IP | Resolver 按转发规则，经终端节点 ENI 把查询发到本地 DNS |
| 安全组 | 入站放行来自本地 CIDR 的 TCP/UDP 53 | 出站放行到本地 DNS 的 TCP/UDP 53 |
| 前提 | DX 或 VPN 已打通路由 | 同左 |

设计要点：

- **至少两个 AZ。** 每个终端节点至少两个 IP，分布在不同可用区。每个 IP 大约能承载每秒一万次查询，按峰值 QPS 估算 ENI 数量。
- **转发目标也要多个。** 转发规则里写多个本地 DNS 的 IP，任一故障时 Resolver 会切换。
- **注意 TCP。** 大响应（如 DNSSEC 签名记录）会回退到 TCP，安全组和本地防火墙都要放行 TCP 53。
- **终端节点按 ENI 小时计费，查询另行计费。** 几十个 VPC 各建一套终端节点成本可观，这正是第 5 节集中式架构的动机。

## 5. 多账号：集中终端节点 + 共享规则

在多账号环境下，推荐把终端节点集中到**网络共享账号**的一个「DNS 中心 VPC」里，其他账号通过共享来复用：

```mermaid
flowchart TB
    subgraph net["网络共享账号"]
        HubVPC["DNS 中心 VPC<br/>入站 / 出站终端节点"]
        Rule["转发规则<br/>corp.example.com"]
    end
    subgraph a["应用账号 A"]
        VPCA["VPC A"]
        PHZA["私有托管区<br/>a.aws.example.com"]
    end
    subgraph b["应用账号 B"]
        VPCB["VPC B"]
    end
    Rule -- "AWS RAM 共享<br/>后关联到 VPC" --> VPCA
    Rule -- "AWS RAM 共享" --> VPCB
    PHZA -- "跨账号关联到<br/>中心 VPC" --> HubVPC
    VPCA <-->|TGW| HubVPC
    VPCB <-->|TGW| HubVPC
```

这里有两个方向，机制完全不同：

**方向一：应用账号解析本地域名——共享转发规则。** 转发规则是可以通过 AWS RAM 共享的资源。网络账号创建规则（指向自己的出站终端节点），共享给整个组织或某个 OU，应用账号接受后把规则**关联到自己的 VPC**。之后应用 VPC 里的查询命中规则时，流量会经由**网络账号的出站终端节点**发出——应用账号不需要任何终端节点，也不需要 TGW 承载 DNS 流量，转发由 Resolver 在 AWS 侧完成。

**方向二：本地解析应用账号的私有域名——把私有托管区关联到中心 VPC。** 本地 DNS 只把云上域名条件转发到**中心 VPC 的入站终端节点**，因此各账号的私有托管区都必须关联到中心 VPC，Resolver 才能应答。私有托管区跨账号关联需要两步：

```bash
# 在私有托管区所在的应用账号执行：授权中心 VPC 关联
aws route53 create-vpc-association-authorization \
  --hosted-zone-id Z0123456789ABC \
  --vpc VPCRegion=ap-southeast-1,VPCId=vpc-0hub0000000000000

# 在网络账号执行：完成关联
aws route53 associate-vpc-with-hosted-zone \
  --hosted-zone-id Z0123456789ABC \
  --vpc VPCRegion=ap-southeast-1,VPCId=vpc-0hub0000000000000

# 回到应用账号：删除已使用的授权（关联不受影响）
aws route53 delete-vpc-association-authorization \
  --hosted-zone-id Z0123456789ABC \
  --vpc VPCRegion=ap-southeast-1,VPCId=vpc-0hub0000000000000
```

### 5.1 用 Terraform 表达网络账号侧

```hcl
resource "aws_route53_resolver_endpoint" "outbound" {
  name               = "hub-outbound"
  direction          = "OUTBOUND"
  security_group_ids = [aws_security_group.dns_outbound.id]

  ip_address { subnet_id = aws_subnet.hub_a.id }
  ip_address { subnet_id = aws_subnet.hub_b.id }
}

resource "aws_route53_resolver_rule" "corp" {
  name                 = "forward-corp"
  domain_name          = "corp.example.com"
  rule_type            = "FORWARD"
  resolver_endpoint_id = aws_route53_resolver_endpoint.outbound.id

  target_ip { ip = "192.168.10.10" }
  target_ip { ip = "192.168.20.10" }
}

resource "aws_ram_resource_share" "dns_rules" {
  name                      = "dns-forwarding-rules"
  allow_external_principals = false
}

resource "aws_ram_resource_association" "corp" {
  resource_share_arn = aws_ram_resource_share.dns_rules.arn
  resource_arn       = aws_route53_resolver_rule.corp.arn
}

resource "aws_ram_principal_association" "org" {
  resource_share_arn = aws_ram_resource_share.dns_rules.arn
  principal          = "arn:aws:organizations::111111111111:organization/o-xxxxxxxxxx"
}
```

应用账号侧只需一个关联：

```hcl
resource "aws_route53_resolver_rule_association" "corp" {
  resolver_rule_id = var.shared_corp_rule_id
  vpc_id           = aws_vpc.app.id
}
```

### 5.2 Route 53 Profiles：把 DNS 配置打包下发

账号和 VPC 越来越多时，「每个 VPC 关联 N 条规则、M 个私有托管区、一套 DNS Firewall 规则组」本身就成了运维负担。**Route 53 Profiles** 把这些配置打包成一个对象：在网络账号里把转发规则、私有托管区、DNS Firewall 规则组、接口终端节点的私有 DNS 设置都加进 Profile，再通过 AWS RAM 共享出去；应用账号只要把 **一个 Profile 关联到 VPC**，就得到全部配置。后续在 Profile 里新增规则，所有已关联的 VPC 自动生效。

它特别解决了方向二里私有托管区跨账号关联步骤繁琐的问题。新建的多账号环境可以优先考虑 Profiles，规则共享方式仍适用于只需共享少数转发规则的场景。

## 6. 可观测与安全

| 能力 | 作用 |
|---|---|
| Resolver 查询日志 | 记录 VPC 内所有查询的域名、类型、响应码和来源实例，可投递到 CloudWatch Logs、S3 或 Firehose；也可通过 RAM 共享日志配置 |
| DNS Firewall | 按域名列表允许、阻止或告警，阻断恶意域名和基于 DNS 隧道的数据外泄；注意它拦不住直接用 IP 连接的流量 |
| CloudWatch 指标 | 终端节点的 `InboundQueryVolume` / `OutboundQueryVolume`，用于容量规划 |

排查时最常用的仍是 `dig`，关键是**明确指定向谁查**：

```bash
# 在 EC2 上：确认 VPC Resolver 的应答
dig @169.254.169.253 orders.internal.example.com +short

# 在本地：直接问入站终端节点，排除本地 DNS 条件转发配置问题
dig @10.0.1.10 orders.aws.example.com +short

# 对比 TCP 路径（大响应或防火墙问题）
dig @10.0.1.10 orders.aws.example.com +tcp
```

## 7. 常见陷阱

1. **私有托管区遮蔽公网记录。** 建了与公网同名的私有托管区却漏了记录，VPC 内解析直接 NXDOMAIN。
2. **规则已共享但没关联。** RAM 共享只是「可用」，应用账号必须把规则关联到 VPC 才生效。
3. **入站终端节点能通、私有托管区查不到。** 托管区没有关联到中心 VPC。
4. **间歇性超时。** 检查是否撞到每 ENI 每秒 1024 包的上限；在应用或节点上开启 DNS 缓存（如 EKS 的 NodeLocal DNSCache、JVM 的 `networkaddress.cache.ttl`）。
5. **自定义 DHCP 选项集指向自建 DNS。** 这会绕开 VPC Resolver，私有托管区和转发规则全部失效；除非有充分理由，保持 AmazonProvidedDNS。
6. **转发循环。** 本地把 `aws.example.com` 转发到入站终端节点，云上又有规则把同一域名转发回本地，查询会来回转发直到超时。

## 8. 小结

| 组件 | 解决的问题 | 一句话 |
|---|---|---|
| VPC Resolver（VPC+2） | VPC 内一切解析 | 分布式、按 ENI 限速、只在 VPC 内可达 |
| 私有托管区 | 私有域名 | 按 VPC 关联，命中即终止 |
| 转发 / 系统规则 | 决定一个域名去哪查 | 最长后缀匹配，同名时转发优先 |
| 入站 / 出站终端节点 | 跨越 VPC 边界 | 子网里的 ENI，按小时计费 |
| AWS RAM 共享规则 | 多账号复用出站转发 | 共享后还要关联 VPC |
| Route 53 Profiles | 多账号统一 DNS 配置 | 一个 VPC 关联一个 Profile |

VPC DNS 设计的本质是**为每个域名回答一个问题：由谁应答**。Resolver 用最长后缀匹配在私有托管区、转发规则和公网递归之间做选择；终端节点把这个决策延伸到 VPC 之外；RAM 和 Profiles 再把它复制到成百上千个 VPC。把终端节点集中、规则共享、托管区关联到中心 VPC，混合云 DNS 就能做到一处配置、处处一致。

*Resolver 的每 ENI 包速率上限、终端节点单 IP 的 QPS 容量、Route 53 Profiles 支持的资源类型以及定价会随时间调整，落地前请对照 Amazon Route 53 开发者指南的 Resolver 章节与 AWS Security Blog 中的多账号 Route 53 Resolver 实践文章确认。*
