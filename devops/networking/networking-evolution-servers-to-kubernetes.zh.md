# 从一台物理机到 Kubernetes：DevOps 必懂的网络概念演进

> **来源视频**：[Networking Concepts Every DevOps Engineer Must Know](https://www.youtube.com/watch?v=w0SQGCt-6Ro)（YouTube · TechWorld with Nana）→ B 站 [BV1pBn26xE3Q](https://www.bilibili.com/video/BV1pBn26xE3Q)
> **本文做了什么**：视频用一个虚构电商 ShopEasy 的成长史串起网络概念（物理机 → 虚拟机 → 云 → 容器 → Kubernetes），大量使用「房子、公寓、大楼」的比喻。本文保留这条主线和比喻对照表，修正视频里一处为了通俗而过度简化的说法（IP 地址的网络位），并补上每一层的排障命令。视频中间的赞助商段落（Tailscale）从略。
> **本库相关**：[正向代理与反向代理](./forward_reverse_proxy.md)、[Nginx 反向代理](./nginx-as-a-reverse-proxy.zh.md)
> **English version**: [From One Server to Kubernetes](./networking-evolution-servers-to-kubernetes.en.md)

---

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| IP | Internet Protocol | 互联网协议 |
| DNS | Domain Name System | 域名系统 |
| NAT | Network Address Translation | 网络地址转换 |
| VM | Virtual Machine | 虚拟机 |
| VPC | Virtual Private Cloud | 虚拟私有云 |
| CIDR | Classless Inter-Domain Routing | 无类别域间路由 |
| CNI | Container Network Interface | 容器网络接口 |
| veth | Virtual Ethernet | 虚拟以太网设备对 |
| LAN | Local Area Network | 局域网 |
| OS | Operating System | 操作系统 |

---

## 一、先给结论

视频结尾的总结是全篇最值得记住的部分——**工具从物理机一路变成 Kubernetes，网络的基本问题始终只有四个**：

| 基本问题 | 物理机 / VM | 云（AWS） | Docker | Kubernetes |
|---|---|---|---|---|
| **地址**：每个东西要有地址 | IP、网卡（eth0）、端口 | VPC、子网、私有 IP | 网桥上的容器 IP | 每个 Pod 一个 IP（CNI 分配） |
| **规则**：哪些流量被允许 | 防火墙 | 安全组 | 端口映射（只暴露映射的端口） | NetworkPolicy |
| **名字**：名字解析成地址 | DNS | Route 53 等 | Docker 内置 DNS（按容器名） | 集群 DNS（按 Service 名） |
| **路由**：流量走哪条路 | 路由器、默认网关 | 路由表、NAT 网关 | 网桥、overlay 网络 | kube-proxy、Ingress |

每加一层抽象，能力更强，复杂度也更高；懂了这四个问题，排障时就知道该在哪一层找。

```mermaid
flowchart LR
    P["一台物理机<br/>一个公网 IP"] --> V["虚拟化<br/>一台机器多个 VM"]
    V --> C["上云<br/>VPC + 子网"]
    C --> D["容器<br/>微服务各自打包"]
    D --> K["Kubernetes<br/>自动编排"]
```

---

## 二、一台物理机：IP、DNS、网卡与端口

ShopEasy 起步时，网站、数据库和所有服务跑在数据中心的一台物理机上，用一个公网 IP。

- **IP 地址**像街道门牌号：网络上的每台设备都要有唯一地址，别人才能把数据送到它这里。IPv4 由四段 0–255 的数字组成，例如 `203.0.113.10`。
- **网络**是一组可以直接通信的设备，像同一个街区的房子。
- **路由器（默认网关）**负责跨网络转发：设备要发往本网络以外的地址时，先交给自己网络的路由器，路由器根据 IP 的网络部分一跳一跳转发，像邮件经过分拣局。
- **DNS** 是互联网的通讯录：把 `shopeasy.com` 解析成 IP；服务器换了 IP，用户照样能访问。
- **网卡**是房子的大门：`eth0` 是外部流量进出的主门，另有 `eth1`、`wlan0`（Wi-Fi）、`lo`（本机回环，localhost）等。
- **端口**是房间：Web 服务在 80/443，MySQL 在 3306，PostgreSQL 在 5432。**操作系统**像管家，看包上写的端口号，把它送到对应程序。

> **修正一处简化**：视频说「IP 的前三段标识网络，最后一段标识设备」。这只在子网掩码为 `/24`（255.255.255.0）时成立。实际上网络位的长度由 **CIDR 前缀**决定：`10.0.0.0/16` 前两段是网络位，`10.0.0.0/24` 前三段是网络位，`10.0.0.0/28` 只有 16 个地址。在云上划分 VPC 和子网时，这个区别非常要紧，参见本库 [CIDR 分配](../../cloud/aws/cidr-allocation/)。

**单机的四个问题**：

| 问题 | 比喻 | 后果 |
|---|---|---|
| 单点故障 | 房子着火，没有备用房子 | 服务器一坏，整个生意停摆 |
| 无法扩容 | 节日排长队，门就一个 | 高峰变慢甚至宕机 |
| 资源浪费 | 没人来也要交房租 | 大部分时间资源闲置 |
| 维护停机 | 装修要关门 | 每次升级都要停服 |

---

## 三、虚拟化：把房子隔成公寓

**虚拟机**是由软件在物理机上造出来的一台完整计算机：有自己的虚拟 CPU、内存、磁盘、网卡和操作系统，彼此完全隔离。**虚拟机管理程序（hypervisor）**位于物理机和 VM 之间，分配资源，也负责虚拟网络。

收益：隔离（一个 VM 崩溃不影响别的）、资源利用率更高、**可移植**——VM 的整个状态可以存成快照，物理机坏了也能在另一台机器上恢复。

网络上的变化：

- 每个 VM 的虚拟网卡在「大楼内部走廊」里拿到一个**私有 IP**，如 Web 服务器 `10.0.0.5`、数据库 `10.0.0.6`、缓存 `10.0.0.7`。这些地址只在内部可见，VM 之间直接用它们通信，不上公网。
- 每个虚拟网卡前有**防火墙**，按规则检查进出的流量（来源、目标端口、是否允许）。
- VM 访问外网时，私有地址经过 **NAT** 转换成物理机的公网地址出去。

---

## 四、上云：在摩天楼里租一整层

自建机房要专人维护网络和服务器，成本越来越高，于是 ShopEasy 上了云——像在专业物业管理的摩天楼里租房，按需扩缩，物业负责维护、网络和安全。

| 云上概念 | 比喻 | 作用 |
|---|---|---|
| VPC | 大楼里属于你的一整层（私有侧翼） | 和其他租户隔离的网络空间 |
| 公有子网 | 临街店面 | 放需要被公网访问的 Web 服务器 |
| 私有子网 | 楼层深处的办公室 | 放数据库等只允许内部访问的服务 |
| 安全组 | 每扇门口的保安，按名单放行 | 细粒度防火墙规则 |
| 路由表 | 大楼的指引系统 | 决定流量往哪里走 |
| NAT 网关 | 可信的门房：替你出去取东西，但不暴露你的门牌 | 让私有子网能出网（如拉更新），外部却进不来 |

---

## 五、容器：每个工位自带工具箱

单体应用像一座大工厂，改一处就要停整个厂；拆成**微服务**后，每个小车间只负责一件事（支付、物流、库存）。但如果每个车间依赖厂房提供工具，搬家或复制时还是麻烦——**容器**就是「自带全部工具和图纸的便携工具箱」，打开就能在任何机器上开工。

容器比 VM 轻：**共享宿主机（或 VM）的内核**，只提供隔离的应用层，不用启动整个操作系统；镜像以 MB 计，VM 以 GB 计。

Docker 网络的三个概念：

| 概念 | 比喻 | 说明 |
|---|---|---|
| 虚拟网桥（bridge） | 公司内部走廊和分机电话 | 同一台主机上的容器用内部 IP 互通；内置 DNS 可以直接用容器名（如 `api`、`redis`） |
| overlay 网络 | 连接多栋楼的加密通道 | 不同主机上的容器也能互通 |
| 端口映射 | 大堂前台把总机来电转到分机 | `docker run -p 80:8080`：发到主机 80 端口的请求转给容器的 8080 端口 |

> 小提醒：Docker 默认的 `bridge` 网络**不提供**按容器名解析；容器名 DNS 只在用户自定义网络（`docker network create`）或 Compose 创建的网络里生效。视频没提这个区别，实际踩坑很常见。

---

## 六、Kubernetes：城市规划师

容器多到几十上百个之后，手工决定放在哪、盯着谁挂了、挂了就重启，已经不可能。Kubernetes 像城市规划师：知道每个容器的状态，把新容器放到最合适的节点，自动替换失败的，按需扩缩。

```mermaid
flowchart TB
    U["外部用户"] --> I["Ingress<br/>（按主机名 / 路径路由，<br/>TLS 终止）"]
    I --> S1["Service: frontend<br/>（稳定 IP + DNS 名）"]
    I --> S2["Service: api"]
    S2 --> P1["Pod"]
    S2 --> P2["Pod"]
    P1 -- "NetworkPolicy<br/>只允许 api 访问 5432" --> DB["Service: db"]
    P2 --> DB
```

| 概念 | 比喻 | 要点 |
|---|---|---|
| Pod | 办公室里的一个房间 | 最小运行单元，可含多个紧密协作的容器；**每个 Pod 一个 IP** |
| CNI | 给每个新房间拉网线的承包商 | 新 Pod 调度时，CNI 插件创建虚拟网卡（veth）、分配 IP、配路由；所有 Pod 像在一个扁平的局域网里，互通不需要端口映射或 NAT |
| Service | 部门的固定热线电话 | Pod 会重启、迁移、IP 会变；Service 提供不变的地址，由 kube-proxy 把请求负载均衡到健康的 Pod |
| 集群 DNS | 公司内部通讯录 | 前端直接访问 `backend-service` 这个名字即可 |
| Ingress | 带前台的正门 | 一个统一入口，按主机名或路径把外部请求送到对应 Service，并负责安全连接；具体工作由 Ingress Controller 完成 |
| NetworkPolicy | 每个房间的门锁和门禁卡 | **默认所有 Pod 互通**（所有门都没锁）；策略按标签、命名空间限制进出流量，例如「只有标签为 api-server 的 Pod 能访问数据库的 5432 端口」 |

> 小提醒：NetworkPolicy 需要 CNI 插件支持才会生效（如 Calico、Cilium）；某些插件（例如早期的 Flannel）不执行它，写了也不起作用。

---

## 七、每一层的排障命令

视频讲的是概念，这里补一张「出了问题先看什么」的速查表：

| 层 | 想确认什么 | 命令 |
|---|---|---|
| 主机 | 网卡和 IP | `ip addr`、`ip route` |
| 主机 | 哪个程序在监听哪个端口 | `ss -tlnp` |
| DNS | 名字解析到哪里 | `dig shopeasy.com`、`nslookup` |
| 连通性 | 路径上哪一跳断了 | `traceroute` / `mtr`、`curl -v` |
| 云 | 安全组、路由表是否放行 | 控制台或 `aws ec2 describe-security-groups`、`describe-route-tables` |
| Docker | 容器在哪个网络、IP 是多少 | `docker network ls`、`docker network inspect <网络名>`、`docker port <容器>` |
| Kubernetes | Service 背后有没有健康的 Pod | `kubectl get svc,endpoints`、`kubectl describe svc <名字>` |
| Kubernetes | 集群内 DNS 是否正常 | `kubectl run -it --rm dbg --image=busybox -- nslookup backend-service` |
| Kubernetes | 是否被策略挡住 | `kubectl get networkpolicy -A`、`kubectl describe networkpolicy <名字>` |
| Kubernetes | 外部入口 | `kubectl get ingress`、查看 Ingress Controller 日志 |

排障顺序可以直接套用第一节的四个问题：**地址对吗 → 规则放行了吗 → 名字解析对吗 → 路由通吗**。

---

## 结语

这个视频适合当「网络概念地图」：它不深入协议细节，但把物理机、VM、云、容器、Kubernetes 五个阶段里「同一个问题换了什么名字」讲得很清楚。读完之后，值得顺着地图往下补两块：CIDR 子网划分，以及所选 CNI 插件的具体实现。

---

*参考背景资料*

- *Kubernetes 官方文档：Services、Ingress、Network Policies、Cluster Networking*
- *Docker 官方文档：Networking overview（bridge、overlay、用户自定义网络）*
- *AWS 文档：VPC、子网、安全组、NAT 网关*
- *本库相关：[正向代理与反向代理](./forward_reverse_proxy.md)、[Nginx 反向代理](./nginx-as-a-reverse-proxy.zh.md)*
