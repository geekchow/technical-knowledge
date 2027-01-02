# DevOps

CI/CD, Jenkins, Kubernetes, DNS, Linux, shell, observability.

[← Back to index](../README.md)

**CI/CD**

- [Continuous Integration & Continuous Delivery](cicd/CICD.md)

**DNS**

- [Using AWS Route 53 as Your Domain's Authoritative DNS Server](dns/aws-route53-ns.md)
- [How does DNS work ?](dns/dig-dns.md)
- [DNS Record Types Explained](dns/dns-record-types.md)
- [How DNS Works: Key Components Explained](dns/dns-work-mechanism.md)

**Jenkins**

- [Groovy- Difference between List, ArrayList and Object Array](jenkins/groovy-list.md)
- [How to build a jenkins plugin?](jenkins/How-to-build-a-jenkins-plugin.md)
- [How to debug jenkins plugins on fly?](jenkins/How-to-debug-jenkins-plugin.md)
- [How to release a Jenkins Plugin to Jenkins-CI artifactory?](jenkins/How-to-release-a-jenkins-plugin.md)
- [how to operation jenkins via api](jenkins/jenkins-api.md)
- [Jenkins 2 Pipeline definition (Configuration as Code)](jenkins/Jenkins-pipeline.md)
- [Building and Using a Jenkins Shared Library](jenkins/jenkins-shared-library.en.md)
- [Jenkins Tips](jenkins/jenkins-tips.md)
- [Make Jenkins pipeline in `configuration as infrastructure` way with job-dsl-plugin](jenkins/job-dsl-plugin-usage.md)
- [pipeline code snippet](jenkins/pipeline-code-snippet.md)
- [how make template pipeline](jenkins/template-pipeline.md)

**Jenkins › Docker**

- [Run jenkins master on docker](jenkins/docker/start-from-docker.md)

**Kubernetes › Autoscaling**

- [KEDA 与 HPA：从扩缩容控制循环到事件驱动的缩容到零](kubernetes/autoscaling/keda-vs-hpa.zh.md)

**Kubernetes › CKDA**

- [Pod and Config](kubernetes/ckda/Config-for-Pod.md)
- [Crash course for kubernetes](kubernetes/ckda/crash-course-for-kubernetes.md)
- [Kubernetes Custom Resource Definitions (CRD)](kubernetes/ckda/CRD.md)
- [Cron](kubernetes/ckda/cron.md)
- [Kubernetes Debugging Best Practices](kubernetes/ckda/debug.md)
- [Kubernetes Deployment — Deep Dive](kubernetes/ckda/Deployment.md)
- [Step 1: Add this env var](kubernetes/ckda/Docker.md)
- [Kubernetes Egress](kubernetes/ckda/Egress.md)
- [CKAD Exam Sample — Helm Topic](kubernetes/ckda/helm.md)
- [how nodeport works](kubernetes/ckda/how-nodeport-works.md)
- [Ingress](kubernetes/ckda/ingress.md)
- [Kubernetes Jobs & CronJobs: From Concepts to Examples](kubernetes/ckda/Job.md)
- [Why Kubernetes Commands Use `sh -c](kubernetes/ckda/k8s_command_explanation.md)
- [🧭 Kubernetes kubectl Cheat Sheet](kubernetes/ckda/kubectl-cheatsheet.md)
- [🧪 CKAD Mock Exam — Intermediate Level](kubernetes/ckda/mock-exam.md)
- [Kubernetes Pod — Deep Dive](kubernetes/ckda/Pod.md)
- [Kubernetes Resource Management — Deep Dive](kubernetes/ckda/ResourceLimit-Quota.md)
- [Sealed Secret](kubernetes/ckda/Sealed-Secret.md)
- [Kubernetes Security: Deep Dive](kubernetes/ckda/Security.md)
- [Kubernetes Service Types](kubernetes/ckda/Service.md)
- [Storage](kubernetes/ckda/Storage.md)
- [VI tips for K8S yaml edtion](kubernetes/ckda/vi-tips-for-yaml.md)

**Kubernetes › Experience**

- [ssl protocol conflict](kubernetes/experience/ssl-protocol-conflict.md)

**Kubernetes › GitOps**

- [Flux 管理 Helm 的三个资源：HelmRepository、HelmChart 与 HelmRelease 如何协作](kubernetes/gitops/flux-helm-resources.zh.md)

**Kubernetes › Ingress**

- [EKS 两层入口：用一个 ALB 汇聚流量到 ingress-nginx](kubernetes/ingress/alb-to-ingress-nginx-fan-in.zh.md)

**Kubernetes › Release Strategies**

- [Kubernetes 蓝绿部署：一次 Service 选择器切换背后的流量机制](kubernetes/release-strategies/blue-green-deployment.zh.md)
- [Kubernetes 金丝雀发布：从副本比例到按权重路由的流量切分机制](kubernetes/release-strategies/canary-deployment.zh.md)

**Linux**

- [Understanding GID in Linux](linux/Linux-GID.md)
- [Understanding Linux Groups](linux/linux_groups.md)
- [Linux Permission System](linux/linux_permissions.md)
- [Screen 会话管理](linux/Screen-会话管理.md)

**Networking**

- [Nginx 做反向代理：角色、实现，以及那些会咬人的默认值](networking/nginx-as-a-reverse-proxy.zh.md) · [Nginx as a Reverse Proxy](networking/nginx-as-a-reverse-proxy.en.md)
- [从一台物理机到 Kubernetes：DevOps 必懂的网络概念演进](networking/networking-evolution-servers-to-kubernetes.zh.md) · [From One Server to Kubernetes: The Networking Concepts Every DevOps Engineer Needs](networking/networking-evolution-servers-to-kubernetes.en.md)
- [forward reverse proxy](networking/forward_reverse_proxy.md)

**Nexus**

- [Sonatype Nexus Repository Manager](nexus/sonatype-nexus-respository-manager-introduction.md)

**Observability**

- [Instrumenting a Java Spring Boot Application on AWS EKS Fargate with Splunk Observability Cloud](observability/splunk-o11y-eks-fargate-java-architecture.md)
- [OpenTelemetry 原理：一条 Trace 如何从 SDK 穿过 Collector 到达后端](observability/opentelemetry-mechanics.zh.md)

**Practices**

- [AgileAlliance](practices/AgileAlliance.md)
- [Git Branching Strategies: Common Models, Trade-offs, and Choosing One for Correlated API Releases](practices/branching-strategy.md)
- [Multiple Mac mini share memory](practices/Multiple-Mac-mini-share-memory.md)

**Shell**

- [Zsh Subshell Variable Expansion](shell/2026-04-05-AI-Insight-Zsh-Subshell-Variable-Expansion.md)
- [Bash](shell/bash.md)
- [Difference Between `bash` and `sh` --- And Why Lightweight Images Include Only `sh](shell/bash_vs_sh_explained.md)
- [find](shell/find.md)
- [grep](shell/grep.md)
- [network tools](shell/network-tools.md)
- [Permission of file in Bash](shell/permission.md)
- [tree — 列目录并排除指定子目录](shell/tree.md)
- [TTY, PTY, and Non-TTY Shell Sessions](shell/tty-pty-and-non-tty-sessions.md)
- [zsh](shell/zsh.md)

**General**

- [DevOps](README.md)
