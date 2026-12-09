# Crash course for kubernetes 

[K8s in 1 hour video](https://github.com/geekchow/Kubernetes-playground/blob/master/README.md)

## Architecture at a glance

![Kubernetes Explained for Busy Engineers](./kubernetes-explained-for-busy-engineers.png)

*Image source: ByteByteGo, "Kubernetes Explained for Busy Engineers".*

The picture has two paths:

- **How the app gets created and kept running (left).** An engineer, CI (Continuous Integration) or a GitOps tool writes a Deployment spec, the desired state (for example `checkout:v2`, 4 replicas), and applies it to the **API Server**. The API server is the only entry point to the cluster and stores the state in **etcd**. The **Controller Manager** keeps the actual state matching the desired state by creating or removing Pods. The **Scheduler** assigns each pending Pod to a node. On every worker node, the **kubelet** starts the Pods through the **container runtime**, and **kube-proxy** programs the node's Service routing.
- **How users reach the app (right).** A browser sends a request to an **Ingress / Gateway**, the external HTTP(S) entry point. That routes it to a **Service**, a stable endpoint that selects Pods by label (`app=checkout`) and sends traffic only to Pods that are ready, wherever they run.

The two paths meet at the Pod labels. Controllers create Pods carrying the label, and the Service finds them through it. That's why a Pod that is running but not yet ready gets no traffic. See [Service](./Service.md), [Deployment](./Deployment.md) and [Ingress](./ingress.md) for each piece.

## Playground setup on AWS 

[MinkKube Payground](https://github.com/geekchow/playground-ekad.git)

## Training Materials

[Slides content](https://github.com/geekchow/ckad-slides.git)

[Exercise](https://github.com/geekchow/ckad.git)