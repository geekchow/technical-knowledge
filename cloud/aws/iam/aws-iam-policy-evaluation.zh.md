# AWS IAM 权限评估全流程：从显式 Deny 到跨账号 AssumeRole

*一个 API 请求到底要过几道关？为什么 Allow 写了还是 AccessDenied？本文从请求上下文出发，把七类策略的评估顺序、同账号与跨账号的差异，以及跨账号读 S3 的完整链路一次讲清。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| IAM | Identity and Access Management | 身份与访问管理 |
| STS | Security Token Service | 安全令牌服务 |
| SCP | Service Control Policy | 服务控制策略（组织级） |
| RCP | Resource Control Policy | 资源控制策略（组织级） |
| OU | Organizational Unit | 组织单元 |
| ARN | Amazon Resource Name | 亚马逊资源名称 |
| MFA | Multi-Factor Authentication | 多因素认证 |
| TLS | Transport Layer Security | 传输层安全协议 |
| VPC | Virtual Private Cloud | 虚拟私有云 |
| VPCE | VPC Endpoint | VPC 终端节点 |
| S3 | Simple Storage Service | 简单存储服务 |
| KMS | Key Management Service | 密钥管理服务 |
| API | Application Programming Interface | 应用程序编程接口 |
| CLI | Command Line Interface | 命令行界面 |
| SigV4 | Signature Version 4 | AWS 第 4 版签名算法 |

---

## 1. 问题：AccessDenied 为什么难查

在 AWS 上排查权限，最常见的情况是：身份策略里明明写了 `Allow`，请求还是返回 `AccessDenied`。原因在于，决定一个请求能否通过的策略**不止一份**。它可能分布在七个地方，由三类不同的人维护：

- 账号管理员维护身份策略、权限边界、资源策略；
- 组织管理员维护 SCP 和 RCP；
- 调用方自己在 AssumeRole 时临时传入会话策略。

任何一层说「不」，请求就失败。要高效排查，就得先在脑子里建立 AWS 的评估模型，而不是逐份翻 JSON。

## 2. 第一性原理：IAM 只回答两个问题

IAM 是 AWS 所有 API 调用的认证与授权系统。每个请求它只回答两件事：

1. **你是谁？**（认证）请求用 SigV4 签名，签名所用的凭证决定了主体（Principal）：root 用户、IAM 用户、角色会话，或经 SAML/OIDC 联合进来的身份。长期凭证属于 root 和 IAM 用户；角色和联合身份拿到的是 STS 签发的临时凭证（AccessKey + SecretKey + SessionToken + 过期时间）。
2. **你能不能对这个资源做这个动作？**（授权）AWS 把请求整理成一份**请求上下文**，再拿它去匹配所有相关策略。

请求上下文由四部分构成：

| 要素 | 示例 |
|---|---|
| Principal（谁） | `arn:aws:sts::222222222222:assumed-role/AnalyticsReadRole/analytics-session` |
| Action（做什么） | `s3:GetObject` |
| Resource（对谁做） | `arn:aws:s3:::b-data-prod/reports/2025/q3.csv` |
| Context（在什么条件下） | 源 IP、`aws:SourceVpce`、`aws:SecureTransport`、`aws:MultiFactorAuthPresent`、标签、时间…… |

评估的结论只有三种：

- **显式拒绝（Explicit Deny）**：某条 `Effect: Deny` 语句命中。没有任何东西能推翻它。
- **允许（Allow）**：有 `Allow` 命中，并且所有「护栏」层都没有拦。
- **隐式拒绝（Implicit Deny）**：没有任何 `Allow` 命中。这是默认状态——**AWS 的默认答案永远是「不」**。

记住这三种结论，后面所有规则都是它们的组合。

## 3. 七类策略：谁能授权，谁只能收窄

| 策略类型 | 挂在哪里 | 能授予权限吗 | 有 `Principal` 字段吗 | 典型维护者 |
|---|---|---|---|---|
| 身份策略（Identity-based） | 用户、组、角色 | ✅ 能 | ❌ 无（挂在谁身上就是谁） | 账号管理员 |
| 资源策略（Resource-based） | S3 桶、KMS 密钥、SQS 队列、Lambda 函数等 | ✅ 能 | ✅ 有 | 资源所有者 |
| 信任策略（Trust policy） | IAM 角色 | ✅ 能（只授 `sts:AssumeRole`） | ✅ 有 | 角色所有者 |
| 权限边界（Permissions boundary） | 单个用户或角色 | ❌ 只设上限 | ❌ 无 | 账号管理员 |
| 会话策略（Session policy） | AssumeRole 调用时临时传入 | ❌ 只收窄 | ❌ 无 | 调用方 |
| SCP | 组织的根、OU 或账号 | ❌ 只设上限 | ❌ 无 | 组织管理员 |
| RCP | 组织的根、OU 或账号 | ❌ 只设上限 | ✅ 有 | 组织管理员 |

另外还有一层常被忽略的**VPC 终端节点策略**：它挂在 VPCE 上，同样只能收窄，决定哪些调用可以穿过这个终端节点。

几点补充：

- **信任策略其实是一种资源策略**，资源就是角色本身。它只回答「谁可以扮演我」，不回答「扮演后能做什么」。
- **SCP 管的是主体，RCP 管的是资源。** SCP 限制成员账号里的用户和角色能做什么；RCP（2024 年底推出）限制成员账号里的资源能被谁访问。RCP 已支持 S3、STS、KMS、SQS、Secrets Manager、DynamoDB 等数十种服务，但并非全部服务，使用前要查官方的支持列表。
- **两类组织策略都有豁免。** SCP 不影响管理账号里的用户和角色，RCP 不影响管理账号里的资源；二者都不影响服务关联角色（service-linked role）。
- 能**授予**权限的只有三种：身份策略、资源策略（含信任策略）。其余全部是「天花板」——它们的 `Allow` 只表示「允许通过这一关」，自己并不授予任何东西。

一个直观的心智模型：

> **有效权限 =（授权来源的 Allow）∩ SCP ∩ RCP ∩ 权限边界 ∩ 会话策略 − 任意显式 Deny**，且所有 Condition 都必须为真。

这个公式在大多数场景成立，但有一个同账号的特例，第 4.3 节单独讲。

## 4. 评估流程：一个请求如何逐层过关

### 4.1 流程图

```mermaid
flowchart TD
    A["收到已签名的<br/>API 请求"] --> B["确定主体<br/>构建请求上下文"]
    B --> C["收集所有<br/>相关策略"]
    C --> D{"任一策略中<br/>有显式 Deny？"}
    D -->|是| X["拒绝<br/>(显式 Deny)"]
    D -->|否| E{"RCP 允许？"}
    E -->|否| X2["拒绝<br/>(隐式)"]
    E -->|是| F{"SCP 允许？"}
    F -->|否| X2
    F -->|是| G{"是否跨账号？"}
    G -->|是| K{"资源策略<br/>允许该主体？"}
    K -->|否| X2
    K -->|是| H
    G -->|否| G2{"同账号资源策略<br/>直接放行？"}
    G2 -->|是| Y["允许"]
    G2 -->|否| H{"身份策略允许？"}
    H -->|否| X2
    H -->|是| I{"权限边界允许？"}
    I -->|否| X2
    I -->|是| J{"会话策略允许？"}
    J -->|否| X2
    J -->|是| Y
```

> 「同账号资源策略直接放行」这一支有附加条件，见 4.3 节；图中把每一关的 Condition 判断都并入了该关本身。

### 4.2 逐步说明

1. **收集策略。** AWS 找出与本次请求相关的全部策略：主体的身份策略（内联 + 托管 + 所在组）、权限边界、会话策略、目标资源的资源策略、主体账号和资源账号上生效的 SCP/RCP。
2. **先找显式 Deny。** 在**所有**策略里查找命中的 `Deny` 语句。只要有一条，立即拒绝，后面的步骤都不再看。这就是「显式 Deny 总是赢」。
3. **组织护栏：RCP、SCP。** 二者都必须有 `Allow` 覆盖本次动作。默认情况下每个 OU 都挂着 AWS 托管的 `FullAWSAccess`，所以平时感觉不到这一关；一旦有人把它换成白名单式 SCP，没列出的动作就全部隐式拒绝。跨账号时要分清归属：**SCP 看主体所在账号，RCP 看资源所在账号**。
4. **授权来源：资源策略与身份策略。** 至少要有一个 `Allow` 真正授予这个动作。跨账号时两边都必须授予（第 5 节）。
5. **天花板：权限边界、会话策略。** 如果主体设置了权限边界、或本次会话传了会话策略，它们也都必须覆盖这个动作。
6. **全部通过 → 允许。** 每一关里的 Condition 都要求为真；某条 Allow 的 Condition 不满足，就等于这条 Allow 不存在。

> 严格来说，AWS 内部并不一定按这个顺序「串行执行」。顺序只是帮助理解的模型，真正的语义是：**无显式 Deny，且每一层护栏都放行，且至少一个授权来源放行。**

### 4.3 同账号的特例：资源策略可以「单独授权」

在**同一个账号内**，身份策略和资源策略是**并集**关系：任何一方 Allow 就够了。比如同账号的 Lambda 角色，即使身份策略里没有 `s3:GetObject`，只要桶策略的 `Principal` 写了这个角色，就能读。

更进一步，如果同账号资源策略的 `Principal` 写的是 **IAM 用户 ARN** 或 **角色会话 ARN**（`arn:aws:sts::…:assumed-role/…`），那么身份策略和权限边界里的**隐式拒绝**都限制不了它（写角色会话 ARN 时，连会话策略也限制不了）。如果写的是**角色 ARN**（`arn:aws:iam::…:role/…`），授权则仍受权限边界和会话策略约束。

注意，这里被绕过的只是「隐式拒绝」。显式 Deny、SCP、RCP 依然生效。

跨账号时这个特例**不存在**：两边都必须 Allow。

## 5. 跨账号：每一跳都要「两边都同意」

跨账号访问的核心规则只有一句：**请求方账号和资源方账号都必须放行。** 请求方账号用身份策略表态，资源方账号用资源策略（含信任策略）表态。

实际工作中，跨账号读 S3 有两种做法，它们「两边都同意」的位置不同：

| 模式 | 请求方 A 的放行 | 资源方 B 的放行 | 访问 S3 时的性质 |
|---|---|---|---|
| ① A 先扮演 B 的角色，再读桶 | A 主体的身份策略允许 `sts:AssumeRole` 到该角色 | B 角色的**信任策略**允许 A | 角色和桶都在 B，**同账号访问** |
| ② A 的角色直接读 B 的桶 | A 角色的身份策略允许 `s3:GetObject` | B 桶的**桶策略**允许 A 的角色 | **跨账号访问** |

很多资料把模式①说成「信任策略和桶策略都必须放行」，这是把两跳混在了一起。在模式①里，跨账号的「两边同意」发生在 **AssumeRole 这一跳**（A 的身份策略 + B 的信任策略）；扮演成功后，调用者已经是 B 账号里的角色会话，读 B 的桶属于同账号访问，桶策略**不是必需的**，只是一层额外的防护。

下面用一个完整场景把两跳拆开。

### 5.1 场景设定

- 账号 A（111111111111）里的 `DataAnalyticsCallerRole` 需要读取账号 B（222222222222）中 `b-data-prod` 桶的 `reports/` 前缀。
- 采用模式①：A 扮演 B 的 `AnalyticsReadRole`。
- 安全要求：AssumeRole 必须带 ExternalId 和 MFA；本次会话只读 `reports/2025/`；只能经指定 VPCE、只能走 TLS。

### 5.2 时序图

```mermaid
sequenceDiagram
    autonumber
    participant A as 账号A调用者
    participant STS as AWS STS
    participant Role as B账号角色<br/>AnalyticsReadRole
    participant S3 as S3 授权引擎
    participant Bkt as 桶策略<br/>b-data-prod

    Note over A,Role: 第一跳：跨账号扮演角色
    A->>STS: sts:AssumeRole<br/>ExternalId + MFA<br/>+ 会话策略
    STS->>STS: 检查A的身份策略<br/>允许 AssumeRole？
    STS->>Role: 检查信任策略<br/>主体、ExternalId、MFA
    Role-->>STS: 信任通过
    STS-->>A: 临时凭证<br/>（含会话策略）

    Note over A,Bkt: 第二跳：B 账号内读 S3
    A->>S3: s3:GetObject<br/>reports/2025/q3.csv
    S3->>S3: 显式 Deny？SCP/RCP？
    S3->>S3: 身份策略、权限边界、<br/>会话策略逐层检查
    S3->>Bkt: 桶策略：有无 Deny<br/>VPCE、TLS 条件
    alt 全部放行
        S3-->>A: 200 OK
    else 任一层拒绝
        S3-->>A: 403 AccessDenied
    end
```

### 5.3 第一跳的两份策略

**A 账号：调用者的身份策略**——A 这一侧的「同意」：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "AllowAssumeAnalyticsReadRole",
    "Effect": "Allow",
    "Action": "sts:AssumeRole",
    "Resource": "arn:aws:iam::222222222222:role/AnalyticsReadRole"
  }]
}
```

**B 账号：角色的信任策略**——B 这一侧的「同意」：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "AllowAccountAWithExternalIdAndMfa",
    "Effect": "Allow",
    "Principal": { "AWS": "arn:aws:iam::111111111111:role/DataAnalyticsCallerRole" },
    "Action": "sts:AssumeRole",
    "Condition": {
      "StringEquals": { "sts:ExternalId": "ext-analytics-2025" },
      "Bool": { "aws:MultiFactorAuthPresent": "true" }
    }
  }]
}
```

两点说明：

- **ExternalId 是防「混淆代理人」（confused deputy）的**，主要用于把角色交给第三方 SaaS 时，防止该 SaaS 被别的客户诱导来扮演你的角色。它不是密码，内部跨账号场景可以不用。
- `aws:MultiFactorAuthPresent` 只有在调用者本身是用 MFA 认证的会话、或在 AssumeRole 时传了 `--serial-number`/`--token-code` 时才为真。由程序（如 EC2 实例角色）发起的 AssumeRole 永远满足不了这个条件，加之前要想清楚调用者是人还是机器。

### 5.4 第二跳：B 账号内的四层策略

**权限边界**（挂在 `AnalyticsReadRole` 上，定上限）：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "BoundaryReadOnlyS3",
    "Effect": "Allow",
    "Action": ["s3:GetObject", "s3:ListBucket"],
    "Resource": "*"
  }]
}
```

**身份策略**（真正授权）：

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListReportsPrefix",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::b-data-prod",
      "Condition": { "StringLike": { "s3:prefix": "reports/*" } }
    },
    {
      "Sid": "GetReportsObjects",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::b-data-prod/reports/*"
    }
  ]
}
```

注意 `s3:ListBucket` 的资源是**桶 ARN**，`s3:GetObject` 的资源是**对象 ARN**（带 `/*`）。把两者写反是 S3 权限里最常见的 ARN 错误，结果就是没有 Allow 命中，隐式拒绝。

**会话策略**（AssumeRole 时临时传入，只收窄）：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::b-data-prod/reports/2025/*"
  }]
}
```

这份会话策略里**没有** `s3:ListBucket`，所以本次会话里 `aws s3 ls` 会失败，只能按已知的键 `GetObject`。这正是「会话策略只能收窄」的体现：身份策略给了 List，会话策略没给，交集里就没有。

**桶策略**（B 桶上的防护层）——用 Deny 而不是 Allow 来强制网络条件：

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyNonTls",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": ["arn:aws:s3:::b-data-prod", "arn:aws:s3:::b-data-prod/*"],
      "Condition": { "Bool": { "aws:SecureTransport": "false" } }
    },
    {
      "Sid": "DenyReportsOutsideVpce",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::b-data-prod/reports/*",
      "Condition": { "StringNotEquals": { "aws:SourceVpce": "vpce-0abc123def4567890" } }
    }
  ]
}
```

为什么用 Deny？见第 6 节误解 ①。实际落地时，还要给运维角色等管理通路留出例外（例如再加 `ArnNotLike` 条件），否则自己也会被锁在外面。

### 5.5 逐层推演

请求：`GetObject s3://b-data-prod/reports/2025/q3.csv`，经 `vpce-0abc123def4567890`，走 HTTPS。

| 关卡 | 判断 | 结果 |
|---|---|---|
| A 身份策略（第一跳） | 允许 AssumeRole 到目标角色 | ✅ |
| B 信任策略（第一跳） | 主体匹配、ExternalId 正确、有 MFA | ✅ 签发临时凭证 |
| 显式 Deny | TLS 为真、VPCE 匹配，两条 Deny 都不命中 | ✅ 无 Deny |
| SCP / RCP | 默认挂着 AWS 托管的全放行策略 | ✅ |
| 身份策略 | `GetObject` on `reports/*` | ✅ 有 Allow |
| 权限边界 | `GetObject` 在上限内 | ✅ |
| 会话策略 | `reports/2025/*` 覆盖该对象 | ✅ |
| **结论** | | **允许** |

换几个请求看看哪一关会拦下它：

| 请求 | 在哪一关失败 | 失败类型 |
|---|---|---|
| AssumeRole 时 ExternalId 写错 | 信任策略 | 隐式拒绝（AssumeRole 报 AccessDenied） |
| 机器身份调用 AssumeRole（无 MFA） | 信任策略 | 隐式拒绝 |
| 读 `reports/2024/old.csv` | 会话策略 | 隐式拒绝 |
| `aws s3 ls s3://b-data-prod/reports/` | 会话策略（未给 ListBucket） | 隐式拒绝 |
| 走 HTTP 而非 HTTPS | 桶策略 `DenyNonTls` | 显式拒绝 |
| 从公网或其他 VPCE 访问 | 桶策略 `DenyReportsOutsideVpce` | 显式拒绝 |
| 读 `logs/app.log` | 身份策略无 Allow | 隐式拒绝 |

## 6. 常见误解

### ① 「桶策略里写了带条件的 Allow，就限制住了」

不会。在 5.1 的场景里，桶和角色同在 B 账号，身份策略已经单独授权。假如桶策略写的是「`Allow`，条件 `aws:SourceVpce = vpce-xxx`」，那么从公网访问时，这条 Allow 只是不命中而已，身份策略的 Allow 照样生效，请求照样成功。

**Allow 只能「加」，不能「拦」。要强制一个条件，必须写成 `Deny` + 取反条件**（`StringNotEquals`、`aws:SecureTransport: false`）。

### ② 「Deny + NotAction」和「Allow + NotAction」差不多

完全不同：

- `Deny` + `NotAction: [A, B]`：拒绝**除 A、B 以外的一切**。这是在权限边界或 SCP 里写「只许做这几件事」的常见写法。
- `Allow` + `NotAction: [A, B]`：允许**除 A、B 以外的一切**，包括 AWS 以后新增的所有动作。它并没有拒绝 A 和 B，只是不授予它们；如果别的策略授予了，A、B 照样可用。配合 `Resource: "*"` 时，这几乎等同于管理员权限。

需要「除了」语义时，优先用 `Deny` + `NotAction`；`Allow` + `NotAction` 基本只出现在需要审慎评估的场景。

### ③ 权限边界和 SCP 都是天花板，所以可以互换

它们解决的问题不同：

| | 权限边界 | SCP |
|---|---|---|
| 作用对象 | 单个用户或角色 | 整个账号（经 OU 继承）的所有主体 |
| 谁来设 | 账号内管理员 | 组织管理账号 |
| 典型用途 | **委派管理**：允许开发者自建角色，但要求新角色必须挂某个边界（用 `iam:PermissionsBoundary` 条件强制） | **组织护栏**：禁止关 CloudTrail、限制可用区域、禁止离开组织 |
| 对 root 用户 | 不适用 | 对成员账号的 root 也生效 |
| 不生效的情况 | — | 不影响**管理账号**；不影响**服务关联角色** |

一句话：边界是给「人或角色」定的上限，SCP 是给「账号」定的上限。

### ④ 信任策略里写 `arn:aws:iam::111111111111:root` 表示只信任 A 的 root 用户

不是。`:root` 在 `Principal` 里表示**整个账号**。它的含义是「我把决定权交给 A 账号」：A 里任何一个身份策略允许 `sts:AssumeRole` 到这个角色的主体，都能扮演它。如果只想信任一个具体角色，就写该角色的 ARN（像 5.3 那样），或加 `aws:PrincipalArn` 条件。

### ⑤ `"Principal": "*"` 加个条件就安全了

`"Principal": "*"` 指**任何人**，包括匿名请求。用在桶策略的 Allow 上就是公开访问；用在信任策略上就是任何 AWS 账号都能尝试扮演。如果确实要用通配符，至少用 `aws:PrincipalOrgID` 把范围收在自己的组织内，并让 IAM Access Analyzer 检查外部访问。用在 `Deny` 上则恰恰相反——`"Principal": "*"` 的 Deny 是最稳的防护写法，因为它对谁都生效（见 5.4）。

### ⑥ 会话策略可以给角色临时加点权限

不能。会话策略的结果是「角色权限 ∩ 会话策略」，它只能让这次会话的权限更小。想多给权限，只能改角色本身的身份策略。

### ⑦ ARN 写错会报语法错误

大多不会。拼错的桶名、少写的 `/*`、写错的账号号，都只是「没有 Allow 命中」，表现为普通的隐式拒绝，不会有任何报错提示。用 IAM Access Analyzer 的策略校验可以提前发现一部分这类问题。

## 7. 验证与排查命令

```bash
# 1. 我现在是谁？——排查的第一步永远是确认主体
aws sts get-caller-identity

# 2. 跨账号扮演角色（带 ExternalId、MFA 和会话策略）
aws sts assume-role \
  --role-arn arn:aws:iam::222222222222:role/AnalyticsReadRole \
  --role-session-name analytics-session \
  --external-id ext-analytics-2025 \
  --serial-number arn:aws:iam::111111111111:mfa/alice \
  --token-code 123456 \
  --policy file://session-policy.json

# 3. 模拟某个主体的权限（可带上下文键，模拟条件）
aws iam simulate-principal-policy \
  --policy-source-arn arn:aws:iam::222222222222:role/AnalyticsReadRole \
  --action-names s3:GetObject s3:ListBucket \
  --resource-arns arn:aws:s3:::b-data-prod/reports/2025/q3.csv \
  --context-entries "ContextKeyName=aws:SecureTransport,ContextKeyValues=true,ContextKeyType=boolean"

# 4. 在落地前模拟一份还没挂上的策略
aws iam simulate-custom-policy \
  --policy-input-list file://identity-policy.json \
  --action-names s3:GetObject \
  --resource-arns arn:aws:s3:::b-data-prod/reports/2025/q3.csv

# 5. 静态校验策略语法与常见错误
aws accessanalyzer validate-policy \
  --policy-type IDENTITY_POLICY \
  --policy-document file://identity-policy.json

# 6. 在 CloudTrail 里找最近的拒绝事件（管理事件；S3 对象级事件需另开数据事件）
aws cloudtrail lookup-events \
  --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRole \
  --max-results 20
```

使用这些工具时有两点要注意：

- **模拟器不等于真实评估。** `simulate-principal-policy` 能覆盖身份策略、权限边界和 SCP（但不会指出命中了 SCP 的哪条语句），**不支持 RCP**；跨账号资源策略、会话策略等则需要额外传参或覆盖不全。模拟通过只说明「这几层没问题」，最终以真实调用为准。
- **读懂错误信息。** 如今大多数服务的 AccessDenied 消息会写明是哪类策略拦的，例如 `…because no identity-based policy allows the s3:GetObject action` 或 `…with an explicit deny in a service control policy`。先看这句话，直接就能定位到第 4 节流程图的哪一关。

## 8. 小结

| 规则 | 一句话 |
|---|---|
| 默认 | 没有 Allow 就是拒绝 |
| 显式 Deny | 任何一层的 Deny 都会让请求失败，没有例外 |
| 授权来源 | 只有身份策略和资源策略（含信任策略）能授予权限 |
| 天花板 | SCP、RCP、权限边界、会话策略只能收窄，不能授予 |
| 同账号 | 身份策略与资源策略是并集，任一方 Allow 即可 |
| 跨账号 | 请求方身份策略与资源方资源策略**都**要 Allow |
| AssumeRole | 跨账号的「两边同意」发生在扮演这一跳：调用者身份策略 + 角色信任策略 |
| 强制条件 | 用 Deny + 取反条件，带条件的 Allow 拦不住任何请求 |

把这些规则压缩成一个排查顺序：**先确认主体 → 看错误信息指向哪类策略 → 先找显式 Deny → 再找缺失的 Allow → 最后检查天花板**。绝大多数 AccessDenied 都能在这五步里定位。

*评估顺序、同账号资源策略特例、SCP/RCP 豁免范围与策略模拟器的限制，已于 2026-12-27 对照 AWS IAM 用户指南（Policy evaluation logic、Cross-account policy evaluation logic、Testing IAM policies）与 AWS Organizations 用户指南（SCP、RCP）核实；RCP 支持的服务范围会持续扩展，使用前请查阅最新文档。*
