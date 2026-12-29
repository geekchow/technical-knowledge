# EKS 访问控制：IAM 与 Kubernetes RBAC 的双层授权

*在 EKS 上，「谁能做什么」由两套系统共同回答：AWS IAM 管身份和 AWS 资源，Kubernetes RBAC 管集群内的动作。本文顺着一次 kubectl 请求和一次 Pod 调用 AWS API 的链路，讲清两层如何衔接、Access Entry 如何取代 aws-auth、IRSA 与 Pod Identity 怎么选，以及最小权限落地时最容易踩的坑。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| EKS | Elastic Kubernetes Service | 弹性 Kubernetes 服务 |
| IAM | Identity and Access Management | 身份与访问管理 |
| RBAC | Role-Based Access Control | 基于角色的访问控制 |
| ABAC | Attribute-Based Access Control | 基于属性的访问控制 |
| IRSA | IAM Roles for Service Accounts | 服务账号的 IAM 角色 |
| OIDC | OpenID Connect | 开放身份连接协议 |
| STS | Security Token Service | 安全令牌服务 |
| SA | ServiceAccount | Kubernetes 服务账号 |
| ARN | Amazon Resource Name | 亚马逊资源名称 |
| IMDS | Instance Metadata Service | EC2 实例元数据服务 |
| JWT | JSON Web Token | JSON 网络令牌 |
| IaC | Infrastructure as Code | 基础设施即代码 |
| SSO | Single Sign-On | 单点登录 |

---

## 1. 问题：一个集群，两套权限

在自建 Kubernetes 里，权限问题基本只有一层：用户证书或 Token 认证后，RBAC 决定能做什么。到了 EKS，情况变成了两层：

- **AWS IAM** 决定谁能调用 EKS 的 AWS API（`eks:CreateCluster`、`eks:DescribeCluster`、`eks:CreateAccessEntry`……），以及集群里的 Pod 能访问哪些 AWS 资源（S3、DynamoDB、SQS……）。
- **Kubernetes RBAC** 决定一个已认证的身份在集群内能对哪些资源执行哪些动作（`get pods`、`create deployments`、`read secrets`……）。

两层不是互相替代，而是**串联**：人类用户先用 IAM 身份证明「我是谁」，再由 RBAC 判断「我能干什么」；Pod 则反过来，先在集群内以 ServiceAccount 存在，再通过 IRSA 或 Pod Identity 换成 IAM 身份去访问 AWS。

```mermaid
flowchart LR
    subgraph human["人类用户 / CI 访问集群"]
        U["IAM 用户 / 角色<br/>（SSO、CI 角色）"] --> A1["IAM 认证<br/>get-token"]
        A1 --> M1["Access Entry<br/>或 aws-auth 映射"]
        M1 --> R1["Kubernetes RBAC<br/>授权"]
    end
    subgraph workload["Pod 访问 AWS"]
        P["Pod + ServiceAccount"] --> M2["IRSA 或<br/>Pod Identity"]
        M2 --> A2["STS 临时凭证"]
        A2 --> R2["IAM 策略<br/>授权"]
    end
```

这张图是全文的骨架：**左边是从 IAM 进入 Kubernetes，右边是从 Kubernetes 走向 IAM**。下面分别展开。

## 2. 人类用户访问集群：一次 kubectl 请求的旅程

### 2.1 认证：IAM 身份如何变成 Kubernetes 用户

`~/.kube/config` 里的 EKS 条目通常长这样：

```yaml
users:
- name: dev@my-cluster
  user:
    exec:
      apiVersion: client.authentication.k8s.io/v1beta1
      command: aws
      args: ["eks", "get-token", "--cluster-name", "my-cluster", "--region", "ap-southeast-2"]
```

每次 kubectl 发请求前，都会执行 `aws eks get-token`。这个命令**不调用任何 EKS API**，它只是在本地用当前 IAM 凭证预签名一个 `sts:GetCallerIdentity` 请求，把预签名 URL 做 base64url 编码，加上 `k8s-aws-v1.` 前缀作为 Bearer Token。预签名 URL 里带着集群名（`x-k8s-aws-id` 头），有效期约 15 分钟。

API Server 收到 Token 后，交给 EKS 托管的认证 webhook：webhook 替你把这个预签名请求发给 STS，STS 返回调用者的 ARN——这样集群就知道了「这是 `arn:aws:iam::111122223333:role/DevRole` 发来的请求」，而全程没有任何长期密钥离开你的机器。

```mermaid
sequenceDiagram
    participant K as kubectl
    participant CLI as aws eks get-token
    participant API as EKS API Server
    participant WH as IAM 认证 webhook
    participant STS as AWS STS

    K->>CLI: 执行 exec 插件
    CLI->>CLI: 预签名<br/>GetCallerIdentity
    CLI-->>K: k8s-aws-v1.<token>
    K->>API: 请求 + Bearer token
    API->>WH: TokenReview
    WH->>STS: 转发预签名请求
    STS-->>WH: 调用者 ARN
    WH->>WH: 查映射表<br/>Access Entry / aws-auth
    WH-->>API: username + groups
    API->>API: RBAC 授权
```

注意认证阶段的产物只是一个 **Kubernetes 用户名和一组 group**。IAM ARN 本身对 RBAC 毫无意义，必须有一张「ARN → 用户名/组」的映射表。这张表在 EKS 上有两种实现。

### 2.2 映射表的旧实现：aws-auth ConfigMap

早期 EKS 只有 `kube-system/aws-auth` 这个 ConfigMap：

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: aws-auth
  namespace: kube-system
data:
  mapRoles: |
    - rolearn: arn:aws:iam::111122223333:role/eks-node-role
      username: system:node:{{EC2PrivateDNSName}}
      groups:
        - system:bootstrappers
        - system:nodes
    - rolearn: arn:aws:iam::111122223333:role/DevRole
      username: dev:{{SessionName}}
      groups:
        - team-orders-dev
```

它能用，但问题不少：

- **它是集群内的对象**，用 Kubernetes 权限管理 AWS 身份映射，两套权限体系搅在一起。谁有 `kube-system` 下 ConfigMap 的写权限，谁就能把任意 IAM 角色提升为集群管理员。
- **写坏了会锁死集群。** YAML 缩进错一格，节点角色映射失效，节点全部 NotReady；管理员映射失效，就只剩集群创建者能进来。
- **集群创建者是隐形管理员。** 创建集群的 IAM 身份自动拥有 `system:masters`，却不出现在 aws-auth 里，审计时根本看不见。
- `rolearn` **不支持带路径的角色 ARN**，SSO 生成的 `aws-reserved/sso.amazonaws.com/...` 角色必须手动去掉路径才能匹配，非常容易出错。

### 2.3 映射表的新实现：Access Entry API

Access Entry 把映射搬到了 **EKS API** 上，用 IAM 来管理「谁能进集群」：

```bash
# 1. 为 IAM 角色创建访问条目
aws eks create-access-entry \
  --cluster-name my-cluster \
  --principal-arn arn:aws:iam::111122223333:role/DevRole \
  --kubernetes-groups team-orders-dev

# 2.（可选）直接关联 AWS 预置的访问策略，并限定到命名空间
aws eks associate-access-policy \
  --cluster-name my-cluster \
  --principal-arn arn:aws:iam::111122223333:role/DevRole \
  --policy-arn arn:aws:eks::aws:cluster-access-policy/AmazonEKSEditPolicy \
  --access-scope type=namespace,namespaces=orders
```

一个 Access Entry 可以通过两种方式获得集群内权限，二者可以并存：

| 方式 | 做法 | 适合 |
|---|---|---|
| **Access Policy** | 关联 AWS 预置策略：`AmazonEKSClusterAdminPolicy`、`AmazonEKSAdminPolicy`、`AmazonEKSEditPolicy`、`AmazonEKSViewPolicy` 等，作用域可以是 `cluster` 或指定 `namespace` | 常见角色，开箱即用，不需要写 RBAC 对象 |
| **Kubernetes groups** | 给条目挂上组名，集群内再用 `RoleBinding` / `ClusterRoleBinding` 把组绑到自定义 Role | 需要精确到资源和动作的细粒度权限 |

它解决了 aws-auth 的几乎所有痛点：

- 映射由 `eks:CreateAccessEntry` 等 IAM 动作控制，**管理集群准入的权限从 Kubernetes 里剥离出来**，可以用 SCP、权限边界去约束。
- 每个条目是独立的 API 对象，不存在「一处写错全军覆没」。
- 集群创建者的管理员权限变成一个**可见、可删除**的 Access Entry（创建集群时可用 `bootstrapClusterCreatorAdminPermissions=false` 直接不授予）。
- 支持 Terraform / CloudFormation 原生资源，进 IaC 更自然。

### 2.4 认证模式与迁移路径

集群的 `authenticationMode` 决定 webhook 查哪张表：

| 模式 | 查询来源 |
|---|---|
| `CONFIG_MAP` | 只查 aws-auth（旧集群默认） |
| `API_AND_CONFIG_MAP` | 两者都查，**Access Entry 优先** |
| `API` | 只查 Access Entry |

迁移只能**单向**进行：`CONFIG_MAP` → `API_AND_CONFIG_MAP` → `API`，切过去就不能回退。稳妥的做法是：

1. 切到 `API_AND_CONFIG_MAP`；
2. 把 aws-auth 里的每条映射逐一创建为 Access Entry（节点角色用 `EC2_LINUX` 等类型的条目，EKS 托管节点组会自动创建）；
3. 用 `kubectl auth whoami` 和 `kubectl auth can-i` 验证每类身份的权限没有变化；
4. 确认 aws-auth 不再被依赖后切到 `API`。

### 2.5 授权：RBAC 本身

认证给出用户名和组之后，就完全是标准的 Kubernetes RBAC 了。下面是一个只读订单命名空间、但能看 Pod 日志的开发者角色：

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: orders-dev
  namespace: orders
rules:
- apiGroups: ["", "apps"]
  resources: ["pods", "services", "deployments", "replicasets", "configmaps"]
  verbs: ["get", "list", "watch"]
- apiGroups: [""]
  resources: ["pods/log"]
  verbs: ["get"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: orders-dev
  namespace: orders
subjects:
- kind: Group
  name: team-orders-dev          # 与 Access Entry 的 kubernetes-groups 对应
  apiGroup: rbac.authorization.k8s.io
roleRef:
  kind: Role
  name: orders-dev
  apiGroup: rbac.authorization.k8s.io
```

RBAC 的四个对象记住一句话即可：**Role / ClusterRole 定义「能做什么」，RoleBinding / ClusterRoleBinding 定义「谁能做」**；Role 只在一个命名空间内生效，ClusterRole 可以跨命名空间或作用于节点、PV 这类集群级资源。一个常见技巧是用 RoleBinding 去绑定 ClusterRole——权限模板只写一份，生效范围仍被限制在 RoleBinding 所在的命名空间。

## 3. Pod 访问 AWS：从 ServiceAccount 换到 IAM 角色

反方向的问题是：订单服务的 Pod 要读 S3、写 DynamoDB，凭证从哪来？

### 3.1 反模式：节点角色

最省事的做法是把 S3 权限加到节点的 IAM 角色上。Pod 里的 SDK 找不到其他凭证时，会去 IMDS（`169.254.169.254`）拿节点角色的凭证。后果是：**这个节点上的每一个 Pod 都拥有了同样的 AWS 权限**，一个被攻破的边缘组件就能读你的核心数据桶。

防御要两步同时做：

- 节点角色只保留节点必需的权限（加入集群、拉 ECR 镜像、CNI 所需权限）；
- 用 IMDSv2 并把 **hop limit 设为 1**，使非 `hostNetwork` 的 Pod 无法访问 IMDS（多一跳网络命名空间，响应就到不了 Pod）。这比在节点上手写 iptables 规则更可靠。

### 3.2 IRSA：OIDC 联合

IRSA 的思路是让 Kubernetes 自己当身份提供方：

1. 每个 EKS 集群有一个 OIDC issuer，把它注册为 IAM 的 OIDC 身份提供方；
2. 给 ServiceAccount 打注解 `eks.amazonaws.com/role-arn: arn:aws:iam::111122223333:role/orders-s3-reader`；
3. EKS 的 mutating webhook 在 Pod 创建时注入一个投射的 SA Token（JWT）以及环境变量 `AWS_ROLE_ARN`、`AWS_WEB_IDENTITY_TOKEN_FILE`；
4. Pod 里的 AWS SDK 读到这两个变量，调用 `sts:AssumeRoleWithWebIdentity`，用 JWT 换取临时凭证。

关键在 IAM 角色的**信任策略**，它必须把 JWT 的 `sub` 锁到具体的命名空间和 SA：

```json
{
  "Effect": "Allow",
  "Principal": { "Federated": "arn:aws:iam::111122223333:oidc-provider/oidc.eks.ap-southeast-2.amazonaws.com/id/EXAMPLE" },
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {
    "StringEquals": {
      "oidc.eks.ap-southeast-2.amazonaws.com/id/EXAMPLE:sub": "system:serviceaccount:orders:orders-api",
      "oidc.eks.ap-southeast-2.amazonaws.com/id/EXAMPLE:aud": "sts.amazonaws.com"
    }
  }
}
```

漏掉 `sub` 条件，等于允许该集群里**任何** SA 扮演这个角色。

### 3.3 Pod Identity：更省心的新方案

IRSA 的痛点在于：每个集群一个 OIDC 提供方，每个角色的信任策略都要写死集群的 issuer URL，集群一多、跨账号一多，信任策略就变成维护负担。EKS Pod Identity 把这部分收回到 EKS：

```bash
# 角色信任策略统一信任 EKS 服务主体，与集群无关
#   "Principal": { "Service": "pods.eks.amazonaws.com" },
#   "Action": ["sts:AssumeRole", "sts:TagSession"]

aws eks create-pod-identity-association \
  --cluster-name my-cluster \
  --namespace orders \
  --service-account orders-api \
  --role-arn arn:aws:iam::111122223333:role/orders-s3-reader
```

集群里需要安装 `eks-pod-identity-agent` 插件（以 DaemonSet 运行），Pod 通过链路本地地址上的 agent 获取凭证。两者对比：

| 维度 | IRSA | Pod Identity |
|---|---|---|
| 绑定关系存在哪 | SA 注解 + 角色信任策略 | EKS API 上的 association |
| 信任策略 | 每个集群的 OIDC issuer 都要写进去 | 统一信任 `pods.eks.amazonaws.com`，一个角色可复用于多个集群 |
| 需要的组件 | OIDC 提供方 | `eks-pod-identity-agent` 插件 |
| 会话标签 | 无 | 自动带上集群名、命名空间、SA 名等标签，可用于 ABAC |
| 适用范围 | EKS、自建 K8s、Fargate 等更广 | EKS 上的 EC2 节点（运行环境限制以官方文档为准） |

新集群优先 Pod Identity；需要兼容非 EKS 环境或已有大量 IRSA 存量时继续用 IRSA，两者可以在同一集群共存。

### 3.4 关于 ABAC

EKS 的控制面是托管的，不开放 `--authorization-mode` 配置，Kubernetes 原生的 ABAC 授权器用不上。在 EKS 语境下谈 ABAC，实际落点在 **AWS 侧**：Pod Identity 给会话自动附加标签，IAM 策略可以写 `aws:PrincipalTag/kubernetes-namespace` 之类的条件，让「orders 命名空间的 Pod 只能访问带 `team=orders` 标签的资源」这种规则用一份策略覆盖所有服务，而不是为每个服务单写一个角色。

## 4. 最小权限：容易踩的坑

RBAC 写成最小权限，不等于真的最小——有些权限看起来无害，实际上可以间接提权：

| 看似普通的权限 | 实际风险 |
|---|---|
| 命名空间内 `create pods` | 可以创建挂载该命名空间**任意 SA** 的 Pod，从而继承那个 SA 的全部 RBAC 权限和 AWS 角色 |
| `list secrets` | `list` 会返回 Secret 的完整内容，不只是名字 |
| `pods/exec`、`pods/attach` | 进入任意容器，读取其中的环境变量、Token 和挂载的凭证 |
| `escalate`、`bind` 动词 | 可以给自己授予比当前更大的权限 |
| `impersonate` | 冒充其他用户或组，包括管理员组 |
| 任何指向 `system:masters` 的映射 | 该组绕过 RBAC 授权，无法被任何 Role 收窄 |

对应的实践清单：

- **人用组，不用个人。** Access Entry 映射到 SSO 角色，RBAC 绑定到组；人员变动只改 IdP 的组成员，不碰集群。
- **优先命名空间级。** 能用 Role + RoleBinding 就不用 ClusterRoleBinding；`cluster-admin` 只留给极少数平台管理员和应急角色。
- **每个工作负载一个专用 SA。** 不用 `default` SA；不需要访问 API Server 的 Pod 设置 `automountServiceAccountToken: false`。
- **避免通配符。** `resources: ["*"]`、`verbs: ["*"]` 在审计时一律视为红灯。
- **一切进 IaC。** Access Entry、Pod Identity association、IAM 角色和 RBAC 清单都放进 Terraform / Git，变更走评审。
- **开审计日志。** 在 EKS 控制面日志里打开 `audit` 和 `authenticator`，送到 CloudWatch Logs；`authenticator` 日志能看到每个 IAM ARN 被映射成了哪个用户和组。
- **用工具做策略校验。** Kyverno、OPA Gatekeeper 可以拒绝通配符 Role 或指向 `cluster-admin` 的绑定；IAM Access Analyzer 检查 AWS 侧的过宽策略。

## 5. 排查工具

```bash
# 我现在被识别成谁？（映射后的用户名和组）
kubectl auth whoami

# 我能不能做某件事
kubectl auth can-i delete deployments -n orders

# 以别人的身份检查（需要 impersonate 权限）
kubectl auth can-i get secrets -n orders --as=dev:alice --as-group=team-orders-dev

# 列出某个 SA 的全部权限
kubectl auth can-i --list -n orders --as=system:serviceaccount:orders:orders-api

# AWS 侧：这个角色有哪些 Access Entry 和关联策略
aws eks list-access-entries --cluster-name my-cluster
aws eks list-associated-access-policies --cluster-name my-cluster \
  --principal-arn arn:aws:iam::111122223333:role/DevRole

# Pod 实际拿到的 AWS 身份
kubectl exec -n orders deploy/orders-api -- aws sts get-caller-identity
```

排查时先分清是哪一层拒绝：kubectl 返回 `Unauthorized`（401）说明**认证/映射**失败——IAM 身份没有对应的 Access Entry 或 aws-auth 条目；返回 `Forbidden`（403）说明认证成功但 **RBAC** 不允许；Pod 里的 SDK 报 `AccessDenied` 则是 **IAM** 层的问题，先用 `get-caller-identity` 确认 Pod 拿到的是预期角色，而不是节点角色。

## 6. 小结

| 问题 | 答案 |
|---|---|
| 谁能创建、删除、配置集群 | AWS IAM（`eks:*` 动作） |
| IAM 身份怎样进入集群 | `get-token` 预签名 STS 请求 → webhook 识别 ARN → Access Entry（或 aws-auth）映射为用户名和组 |
| 进来后能做什么 | Access Policy 或 Kubernetes RBAC |
| Pod 怎样访问 AWS | Pod Identity（新集群首选）或 IRSA，绝不依赖节点角色 |
| 映射表用哪个 | Access Entry；aws-auth 只作为迁移过渡 |
| 401 / 403 / AccessDenied | 分别对应映射层 / RBAC 层 / IAM 层 |

一句话概括：**IAM 回答「你是谁、能碰哪些 AWS 资源」，RBAC 回答「在集群里能做什么」，Access Entry 和 Pod Identity 是两者之间的两座桥**。把这两座桥都放进 EKS API 和 IaC 管理，EKS 的权限体系就从一张容易写坏的 ConfigMap，变成了可审计、可评审的配置。

*Access Entry 的认证模式与迁移方向、预置访问策略名称、Pod Identity 的信任主体与适用范围会随 EKS 版本演进，落地前请对照 Amazon EKS 用户指南中的 Grant IAM users access to Kubernetes with EKS access entries 与 Learn how EKS Pod Identity grants pods access to AWS services 两章确认。*
