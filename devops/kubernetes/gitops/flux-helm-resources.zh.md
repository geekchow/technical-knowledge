# Flux 管理 Helm 的三个资源：HelmRepository、HelmChart 与 HelmRelease 如何协作

*用 Flux 部署 Helm Chart 时，集群里并没有人在执行 helm install。取而代之的是两个控制器、三种自定义资源和一条制品（Artifact）传递链：一个负责把 Chart 拿到手，一个负责把 Chart 装上去。看清这条链，排障和写清单都会简单很多。*

## 缩写对照表

| 缩写 | 英文全称 | 中文 |
|---|---|---|
| CRD | Custom Resource Definition | 自定义资源定义 |
| CLI | Command-Line Interface | 命令行工具 |
| SDK | Software Development Kit | 软件开发工具包 |
| OCI | Open Container Initiative | 开放容器倡议（此处指 OCI 镜像仓库格式） |
| HTTP | Hypertext Transfer Protocol | 超文本传输协议 |
| SemVer | Semantic Versioning | 语义化版本 |
| CI | Continuous Integration | 持续集成 |
| API | Application Programming Interface | 应用程序编程接口 |
| TLS | Transport Layer Security | 传输层安全协议 |
| GA | General Availability | 正式发布（稳定版） |

---

## 1. 为什么 GitOps 下不能直接跑 helm install

传统流程里，CI（Continuous Integration，持续集成）流水线拿着集群凭证执行 `helm upgrade --install`。这有三个问题：

1. **集群凭证外泄到流水线**，任何能改流水线的人都能改生产；
2. **状态只在执行那一刻对齐**，之后有人 `kubectl edit` 改了资源，没人知道；
3. **“装了什么版本、用了什么 values”散落在流水线日志里**，不是一份可审阅的声明。

GitOps 把方向反过来：**期望状态写在 Git 里，集群内的控制器主动拉取并持续对齐。** Flux 对 Helm 的支持就是把 `helm install` 这个动作拆成几个可以独立声明、独立调和（reconcile）的资源。

## 2. 全景：两个控制器，三种资源

Flux 由一组各司其职的控制器组成，每个控制器调和自己的 CRD（Custom Resource Definition，自定义资源定义）。和 Helm 相关的是两个：

| 控制器 | 负责的 CRD | 职责 |
|---|---|---|
| source-controller | `HelmRepository`、`HelmChart`（以及 `GitRepository`、`OCIRepository`、`Bucket`） | **获取**：从外部拉取内容，打包成制品，放在集群内可下载 |
| helm-controller | `HelmRelease` | **安装**：取得 Chart 制品，渲染 values，用 Helm SDK（Software Development Kit，软件开发工具包）执行安装 / 升级 / 回滚 |

两者之间不直接调用，而是通过 **Kubernetes 对象的 `status` 字段和一个集群内 HTTP（Hypertext Transfer Protocol，超文本传输协议）文件服务**松耦合：

```mermaid
flowchart LR
    subgraph Ext["外部"]
        REPO["Chart 仓库<br/>index.yaml + *.tgz"]
    end
    subgraph SC["source-controller"]
        HR["HelmRepository<br/>拉取 index.yaml"]
        HC["HelmChart<br/>拉取指定版本 tgz"]
        ST[("制品存储<br/>集群内 HTTP 服务")]
    end
    subgraph HCC["helm-controller"]
        REL["HelmRelease<br/>渲染 values 并安装"]
    end
    K8S["集群中的工作负载<br/>+ Helm release Secret"]

    REPO -->|"定期拉取"| HR
    HR -->|"status.artifact"| ST
    HC -->|"引用"| HR
    HC -->|"status.artifact"| ST
    REL -->|"自动生成"| HC
    ST -->|"下载 Chart 制品"| REL
    REL -->|"install / upgrade"| K8S
```

记住这张图里的一个关键事实：**`HelmChart` 通常不是你手写的，而是 `HelmRelease` 自动生成的。** 很多人困惑“到底要不要写 HelmChart”，答案就在这里。

## 3. HelmRepository：把仓库索引变成制品

```yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: HelmRepository
metadata:
  name: podinfo
  namespace: flux-system
spec:
  url: https://stefanprodan.github.io/podinfo
  interval: 1h          # 多久重新拉取一次 index.yaml
  timeout: 60s
  # secretRef:          # 私有仓库的用户名 / 密码或 TLS 证书
  #   name: podinfo-auth
```

source-controller 调和它的过程是：

1. 按 `interval` 下载仓库的 `index.yaml`（仓库里所有 Chart 及版本的清单）；
2. 计算内容摘要，作为这份索引的 **revision**；
3. 把索引存进自己的制品存储，并把下载地址写进 `status.artifact`。

```zsh
kubectl -n flux-system get helmrepository podinfo -o jsonpath='{.status.artifact}' | jq
# {
#   "digest": "sha256:…",
#   "revision": "sha256:…",
#   "url": "http://source-controller.flux-system.svc.cluster.local./helmrepository/flux-system/podinfo/index-….yaml",
#   …
# }
```

也就是说，**HelmRepository 只回答“这个仓库里有哪些 Chart、哪些版本”**，它本身不下载任何 Chart 包。`interval` 决定了“仓库发布新版本后，集群最晚多久能看到它”。

### 3.1 OCI 仓库是个例外

Helm Chart 也可以存在 OCI（Open Container Initiative，开放容器倡议）镜像仓库里（如 ECR、GHCR、Harbor）。OCI 仓库没有 `index.yaml`，所以 `type: oci` 的 HelmRepository **不产生制品**，只保存地址和凭证，由 HelmChart 直接去拉具体版本。对新的 OCI 场景，Flux 更推荐用 `OCIRepository` 配合 HelmRelease 的 `chartRef`（见第 5.3 节），链路更短。

## 4. HelmChart：把“某个版本的 Chart”变成制品

```yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: HelmChart
metadata:
  name: podinfo
  namespace: flux-system
spec:
  chart: podinfo
  version: "6.7.x"        # SemVer 范围，不只是固定版本
  sourceRef:
    kind: HelmRepository  # 也可以是 GitRepository 或 Bucket
    name: podinfo
  interval: 10m           # 多久重新检查一次是否有匹配的新版本
  reconcileStrategy: ChartVersion
```

source-controller 调和 HelmChart 时：

1. 读取 `sourceRef` 指向的源。若是 HelmRepository，就从它的索引制品里，按 `version` 这个 SemVer（Semantic Versioning，语义化版本）约束挑出**满足条件的最高版本**；
2. 下载对应的 `.tgz`，存入制品存储，`status.artifact.revision` 记为 Chart 版本号（例如 `6.7.1`）；
3. 若 `sourceRef` 是 GitRepository 或 Bucket，则从源码目录里把 Chart 打包成 `.tgz`。

两个细节决定了“什么时候会触发升级”：

- **`version: "6.7.x"` 意味着自动跟进补丁版本。** 仓库发布 `6.7.2` 后，HelmChart 的 revision 变化，进而触发 HelmRelease 升级。想完全锁定，就写死 `6.7.1`。
- **`reconcileStrategy`** 决定 Git 源里的 Chart 何时算“新”：默认 `ChartVersion` 只在 `Chart.yaml` 的 `version` 字段变化时才产生新制品；改成 `Revision` 后，Git 每个新提交都会产生新制品——适合 Chart 与应用代码放在同一仓库、开发者常常忘记改 Chart 版本号的情况。

## 5. HelmRelease：把 Chart 装进集群

### 5.1 最常见写法：内嵌 Chart 模板

```yaml
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: podinfo
  namespace: apps
spec:
  interval: 30m              # 多久做一次全量调和（含漂移检查）
  releaseName: podinfo
  targetNamespace: apps
  chart:
    spec:                    # 这是一个 HelmChart 的模板
      chart: podinfo
      version: "6.7.x"
      sourceRef:
        kind: HelmRepository # 只能是 HelmRepository / GitRepository / Bucket
        name: podinfo
        namespace: flux-system
      interval: 10m
  values:
    replicaCount: 2
    ingress:
      enabled: true
  valuesFrom:
  - kind: ConfigMap
    name: podinfo-values
    valuesKey: values.yaml
  - kind: Secret
    name: podinfo-secrets
    valuesKey: values.yaml
  install:
    remediation:
      retries: 3
  upgrade:
    remediation:
      retries: 3
      strategy: rollback     # 升级失败重试耗尽后回滚到上一个版本
  driftDetection:
    mode: enabled            # 发现集群资源被手工改动就纠正
```

`spec.chart.spec` 看起来像是在“引用一个 Chart”，实际上它是 **HelmChart 对象的模板**。helm-controller 看到它后，会在 `sourceRef` 所在的命名空间里**创建并持有一个 HelmChart**，名字是 `<HelmRelease 命名空间>-<HelmRelease 名字>`：

```zsh
kubectl -n flux-system get helmchart
# NAME           CHART     VERSION   SOURCE KIND      SOURCE NAME   READY
# apps-podinfo   podinfo   6.7.x     HelmRepository   podinfo       True
```

这就是第 2 节那条“自动生成”的箭头。所以在绝大多数场景里，**你只需要写 HelmRepository 和 HelmRelease 两个资源**。

### 5.2 一次调和做了什么

```mermaid
sequenceDiagram
    participant HC as helm-controller
    participant API as Kubernetes API
    participant SC as source-controller
    participant K as 集群工作负载

    HC->>API: 确保 HelmChart apps-podinfo<br/>存在且与模板一致
    SC->>API: 调和 HelmChart<br/>写入 status.artifact
    HC->>API: 读取 HelmChart.status.artifact
    HC->>SC: HTTP 下载 Chart tgz<br/>并校验摘要
    HC->>API: 读取 valuesFrom 引用的<br/>ConfigMap / Secret
    HC->>HC: 合并 values<br/>计算期望状态
    HC->>API: 读取 Helm release Secret<br/>判断需要的动作
    alt 首次安装或有变更
        HC->>K: helm install / upgrade
    else 无变化但启用了漂移检测
        HC->>K: 对比实际资源<br/>有差异则纠正
    end
    HC->>API: 更新 HelmRelease.status<br/>与 Ready 条件
```

几个容易被忽略的事实：

- **Helm 的状态存储方式不变。** helm-controller 内嵌的是 Helm SDK，release 仍然存成目标命名空间里 `sh.helm.release.v1.<name>.v<N>` 形式的 Secret。所以 `helm list -n apps`、`helm history podinfo -n apps` 依然能看到 Flux 装的 release——但**不要用 Helm CLI（Command-Line Interface，命令行工具）手工升级它**，下一次调和就会被改回 Git 里的声明。
- **values 的合并顺序是：`valuesFrom` 按列表顺序合并，最后再合并内联的 `values`。** 因此内联 values 优先级最高。敏感值放在 Secret 里经 `valuesFrom` 注入，可以避免明文进入 Git（Secret 本身再配合 SOPS 或 Sealed Secrets 加密）。
- **三个 `interval` 各管各的：** HelmRepository 的 interval 管“多快发现仓库变化”，HelmChart 的 interval 管“多快发现匹配的新版本”，HelmRelease 的 interval 管“多久全量对齐一次集群状态”。源的变化会**即时**触发 HelmRelease 调和，不必等它自己的 interval。
- **失败处理是声明式的。** `install.remediation.retries` 与 `upgrade.remediation.retries` 控制重试次数，`upgrade.remediation.strategy` 可选 `rollback`（回滚到上一版本）或 `uninstall`。这相当于把 `helm upgrade --atomic` 的意图写进了资源。

### 5.3 另一种写法：chartRef 引用现成的 Chart 源

HelmRelease v2 还支持用 `spec.chartRef` 直接引用一个已存在的 `OCIRepository` 或 `HelmChart`，不再由 helm-controller 生成模板：

```yaml
apiVersion: source.toolkit.fluxcd.io/v1beta2
kind: OCIRepository
metadata:
  name: podinfo
  namespace: flux-system
spec:
  interval: 10m
  url: oci://ghcr.io/stefanprodan/charts/podinfo
  ref:
    semver: "6.7.x"
  layerSelector:
    mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
    operation: copy
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: podinfo
  namespace: apps
spec:
  interval: 30m
  chartRef:
    kind: OCIRepository     # 也可以是 kind: HelmChart
    name: podinfo
    namespace: flux-system
```

（`OCIRepository` 在较新的 Flux 版本中已升级到 `source.toolkit.fluxcd.io/v1`，请按集群里实际安装的 CRD 版本书写，可用 `kubectl api-resources | grep ocirepositories` 确认。）

**手写 HelmChart 只在这种情况下才有意义**：你希望多个 HelmRelease 共用同一个 Chart 源，或者想把“取 Chart”和“装 Chart”交给不同团队分别管理。

## 6. 常见写法错误

网上流传的不少示例基于早已废弃的 API（Application Programming Interface，应用程序编程接口）版本，而且有一个反复出现的错误：

```yaml
# ❌ 错误：chart.spec.sourceRef 不能指向 HelmChart
spec:
  chart:
    spec:
      chart: my-app-chart
      sourceRef:
        kind: HelmChart
        name: my-app-chart
```

`chart.spec` 本身就是 HelmChart 的模板，它的 `sourceRef` 指的是 **HelmChart 的源**，只接受 `HelmRepository`、`GitRepository`、`Bucket`。想引用一个现成的 HelmChart，应改用 `spec.chartRef`（第 5.3 节）。

另外，API 版本也要更新：

| 资源 | 旧版本（已废弃） | 当前版本 |
|---|---|---|
| HelmRepository | `source.toolkit.fluxcd.io/v1beta1`、`v1beta2` | `source.toolkit.fluxcd.io/v1` |
| HelmChart | `source.toolkit.fluxcd.io/v1beta1`、`v1beta2` | `source.toolkit.fluxcd.io/v1` |
| HelmRelease | `helm.toolkit.fluxcd.io/v2beta1`、`v2beta2` | `helm.toolkit.fluxcd.io/v2` |

这三个 GA（General Availability，正式发布）版本随 Flux v2.3 发布。升级 Flux 后应尽快改写 Git 里的清单，把旧版本替换掉，避免在将来的 Flux 版本中因 API 移除而无法调和。

## 7. 这些 YAML 自己是怎么进入集群的

HelmRepository 和 HelmRelease 也是写在 Git 里的，它们由 Flux 的另一条链——`GitRepository` + `Kustomization`（kustomize-controller）——应用到集群：

```mermaid
flowchart TD
    G["Git 仓库<br/>clusters/prod/apps/podinfo.yaml"] --> GR["GitRepository<br/>source-controller 拉取"]
    GR --> KS["Kustomization<br/>kustomize-controller 应用"]
    KS --> HRP["HelmRepository"]
    KS --> REL["HelmRelease"]
    REL --> HC["HelmChart<br/>自动生成"]
    HRP --> HC
    HC --> APP["podinfo Deployment<br/>Service / Ingress"]
```

一个典型的目录结构：

```text
clusters/prod/
├── flux-system/            # flux bootstrap 生成
├── sources/
│   └── podinfo-repo.yaml   # HelmRepository
└── apps/
    ├── podinfo.yaml        # HelmRelease
    └── podinfo-values.yaml # ConfigMap（valuesFrom 引用）
```

发布一个新版本，在 GitOps 下变成了一次普通的代码评审：改 `version` 或 `values`，提交 Pull Request，合并后由控制器完成其余的事。

当一个 Release 依赖另一个（例如应用依赖先装好 cert-manager 的 CRD），可以用 `spec.dependsOn` 声明顺序，helm-controller 会等被依赖的 HelmRelease 就绪后再处理。

## 8. 排障：沿着制品链往上查

HelmRelease 不 Ready 时，按制品链**从下往上**逐层确认，比直接看 Pod 日志有效得多：

```zsh
# 1. 总览：三种资源各自的 Ready 状态
flux get sources helm -A      # HelmRepository
flux get sources chart -A     # HelmChart
flux get helmreleases -A

# 2. 看最近的事件与失败原因
flux events --for HelmRelease/podinfo -n apps
kubectl -n apps describe helmrelease podinfo

# 3. 立即触发一次调和，连同上游源一起刷新
flux reconcile helmrelease podinfo -n apps --with-source

# 4. 临时暂停（例如手工排障期间不希望被改回）
flux suspend helmrelease podinfo -n apps
flux resume helmrelease podinfo -n apps
```

常见症状与定位：

| 症状 | 出问题的层 | 典型原因 |
|---|---|---|
| HelmRepository `Ready=False`，提示 fetch 失败 | 源 | URL 写错、私有仓库凭证缺失、集群出网受限、TLS（Transport Layer Security，传输层安全协议）证书不受信任 |
| HelmChart 提示 `no chart version found` | 源 | `version` 约束没有匹配的版本，或仓库里 Chart 名拼错 |
| HelmRelease 卡在 `dependency not ready` | 编排 | `dependsOn` 的 Release 未就绪 |
| HelmRelease `install retries exhausted` | 安装 | Chart 渲染失败、values 类型错误、资源冲突（同名资源已被其他工具创建） |
| 仓库已发布新版本，集群迟迟不升级 | 源 | HelmRepository / HelmChart 的 `interval` 太长，或 `version` 锁死了具体版本 |
| 手工改的配置过一会儿被改回 | 正常行为 | 漂移检测或下一次升级按 Git 声明纠正；应改 Git 而不是改集群 |

## 9. 结论

- Flux 把 `helm install` 拆成**获取**与**安装**两个阶段：source-controller 通过 **HelmRepository**（仓库索引）和 **HelmChart**（具体版本的 Chart 包）产出制品，helm-controller 通过 **HelmRelease** 消费制品、渲染 values、执行安装与升级。
- 三者通过 `status.artifact` 和集群内的制品 HTTP 服务松耦合，每一层都有自己的 `interval`，上游变化会即时触发下游调和。
- **HelmChart 通常由 HelmRelease 的 `chart.spec` 模板自动生成**，日常只需编写 HelmRepository 与 HelmRelease；需要共享 Chart 源或使用 OCI 仓库时，再用 `chartRef` 引用现成的 `HelmChart` 或 `OCIRepository`。
- `chart.spec.sourceRef` 不能指向 HelmChart，旧的 `v1beta*` / `v2beta*` API 应迁移到 `source.toolkit.fluxcd.io/v1` 与 `helm.toolkit.fluxcd.io/v2`。
- 排障时沿制品链从源到 Release 逐层查看 Ready 状态，大多数问题在前两层就能定位。
