# From One Server to Kubernetes: The Networking Concepts Every DevOps Engineer Needs

> **Source video**: [Networking Concepts Every DevOps Engineer Must Know](https://www.youtube.com/watch?v=w0SQGCt-6Ro) (YouTube · TechWorld with Nana) → Bilibili [BV1pBn26xE3Q](https://www.bilibili.com/video/BV1pBn26xE3Q)
> **What this article does**: the video follows a made-up e-commerce site, ShopEasy, from one physical server to VMs, the cloud, containers and Kubernetes, with lots of house-and-apartment analogies. This article keeps that storyline and the analogy tables, corrects one oversimplification (which part of an IP address is the network), and adds troubleshooting commands for each layer. The sponsor segment (Tailscale) is omitted.
> **Related**: [forward vs reverse proxy](./forward_reverse_proxy.md), [Nginx as a reverse proxy](./nginx-as-a-reverse-proxy.en.md)
> **中文版**：[从一台物理机到 Kubernetes](./networking-evolution-servers-to-kubernetes.zh.md)

---

## Abbreviations

| Abbreviation | Full name |
|---|---|
| DNS | Domain Name System |
| NAT | Network Address Translation |
| VM | Virtual Machine |
| VPC | Virtual Private Cloud |
| CIDR | Classless Inter-Domain Routing |
| CNI | Container Network Interface |
| veth | Virtual Ethernet (device pair) |

---

## 1. The short version

The video's closing summary is the part worth memorizing: **the tools changed from bare metal to Kubernetes, but networking still comes down to four questions.**

| Question | Server / VM | Cloud (AWS) | Docker | Kubernetes |
|---|---|---|---|---|
| **Address**: everything needs one | IP, interface (eth0), ports | VPC, subnets, private IPs | Container IPs on a bridge | One IP per Pod (assigned via CNI) |
| **Rules**: which traffic is allowed | Firewall | Security groups | Port mapping (only mapped ports are exposed) | NetworkPolicy |
| **Names**: names resolve to addresses | DNS | Route 53 etc. | Docker's embedded DNS (container names) | Cluster DNS (Service names) |
| **Routes**: which way traffic goes | Routers, default gateway | Route tables, NAT gateway | Bridge, overlay networks | kube-proxy, Ingress |

Each layer of abstraction adds capability and complexity. Knowing the four questions tells you which layer to look at when something breaks.

```mermaid
flowchart LR
    P["One physical server<br/>one public IP"] --> V["Virtualization<br/>many VMs per machine"]
    V --> C["Cloud<br/>VPC + subnets"]
    C --> D["Containers<br/>one package per service"]
    D --> K["Kubernetes<br/>automated orchestration"]
```

---

## 2. One physical server: IP, DNS, interfaces and ports

ShopEasy started with the web app, the database and everything else on one machine in a data center, with one public IP.

- **An IP address** is a street address: every device needs a unique one so data can be delivered to it. IPv4 has four numbers from 0 to 255, e.g. `203.0.113.10`.
- **A network** is a group of devices that can talk directly, like houses in one neighborhood.
- **A router (default gateway)** forwards traffic between networks. A device sends anything outside its own network to its router, which forwards it hop by hop based on the network part of the address, like mail through sorting offices.
- **DNS** is the internet's address book: it resolves `shopeasy.com` to an IP, so users still arrive if the server's IP changes.
- **A network interface** is the front door: `eth0` is the main one for outside traffic; others include `eth1`, `wlan0` (Wi-Fi) and `lo` (loopback, localhost).
- **Ports** are rooms: web on 80/443, MySQL on 3306, PostgreSQL on 5432. The **operating system** is the house manager that reads the port on each package and hands it to the right program.

> **A correction**: the video says the first three numbers identify the network and the last one the device. That is only true with a `/24` mask (255.255.255.0). The length of the network part is set by the **CIDR prefix**: in `10.0.0.0/16` the first two numbers are the network, in `10.0.0.0/24` the first three, and `10.0.0.0/28` holds only 16 addresses. This matters a lot once you carve up VPCs and subnets; see [CIDR allocation](../../cloud/aws/cidr-allocation/) in this repo.

**The four problems with one server:**

| Problem | Analogy | Consequence |
|---|---|---|
| Single point of failure | The house burns down and there is no other | One crash takes the business offline |
| Can't scale | Holiday crowds, one door | Slowdowns or outages at peak |
| Wasted resources | Rent is due even when nobody visits | Hardware idle most of the time |
| Maintenance downtime | Renovation means closing the house | Every upgrade pauses the service |

---

## 3. Virtualization: turning the house into apartments

A **virtual machine** is a complete computer created in software on a physical server, with its own virtual CPU, memory, disk, network interface and operating system, fully isolated from the others. The **hypervisor** sits between the hardware and the VMs, shares out the resources and runs the virtual network.

What you gain: isolation (one VM crashing doesn't affect others), better utilization, and **portability**. A VM's whole state can be saved as a snapshot and restored on another machine if the hardware dies.

What changes in networking:

- Each VM's virtual interface gets a **private IP** in the building's internal hallway, e.g. web server `10.0.0.5`, database `10.0.0.6`, cache `10.0.0.7`. These are invisible from the internet, and VMs talk to each other over them.
- Each virtual interface has a **firewall** that checks traffic against rules (source, destination port, whether it's allowed).
- When a VM talks to the outside world, **NAT** translates its private address to the server's public one.

---

## 4. The cloud: renting a floor in a skyscraper

Running your own hardware needs dedicated network and server admins, and it gets expensive. So ShopEasy moved to the cloud, which is like renting space in a professionally managed skyscraper: scale up or down, and the landlord handles maintenance, networking and security.

| Cloud concept | Analogy | What it does |
|---|---|---|
| VPC | Your own private wing of the building | A network isolated from other tenants |
| Public subnet | A storefront facing the street | For web servers the internet must reach |
| Private subnet | Offices deep inside | For databases and internal-only services |
| Security group | A guard at every door with a guest list | Fine-grained firewall rules |
| Route table | The building directory | Decides where traffic goes |
| NAT gateway | A trusted concierge who fetches things without revealing your office | Lets private subnets reach out (e.g. for updates) while nothing gets in |

---

## 5. Containers: a toolbox for every workstation

A monolith is one big factory where any change pauses the whole thing. **Microservices** split it into small workshops (payments, shipping, inventory). If each workshop still depends on the building's equipment, moving or copying it is painful. **A container** is a portable toolbox with every tool and blueprint inside, ready to open on any machine.

Containers are lighter than VMs because they **share the host's (or VM's) kernel** and only isolate the application layer, with no OS to boot. Images are measured in megabytes; VMs in gigabytes.

Three Docker networking concepts:

| Concept | Analogy | Notes |
|---|---|---|
| Bridge network | An office hallway with desk phones | Containers on one host talk over internal IPs; embedded DNS resolves container names (`api`, `redis`) |
| Overlay network | Encrypted passages between buildings | Containers on different hosts can talk |
| Port mapping | The lobby receptionist transferring calls | `docker run -p 80:8080`: requests to host port 80 go to the container's port 8080 |

> **A caveat the video skips**: Docker's default `bridge` network does **not** resolve container names. Name-based DNS only works on user-defined networks (`docker network create`) or the networks Compose creates. This trips people up often.

---

## 6. Kubernetes: the city planner

Once there are dozens or hundreds of containers, deciding where each goes, watching for failures and restarting them by hand stops working. Kubernetes is the city planner: it knows every container's state, places new ones on the best node, replaces failed ones and scales with demand.

```mermaid
flowchart TB
    U["External users"] --> I["Ingress<br/>(route by host / path,<br/>TLS termination)"]
    I --> S1["Service: frontend<br/>(stable IP + DNS name)"]
    I --> S2["Service: api"]
    S2 --> P1["Pod"]
    S2 --> P2["Pod"]
    P1 -- "NetworkPolicy:<br/>only api may reach 5432" --> DB["Service: db"]
    P2 --> DB
```

| Concept | Analogy | Key points |
|---|---|---|
| Pod | A room in the office | Smallest unit; may hold several tightly coupled containers; **one IP per Pod** |
| CNI | The contractor who wires each new room | When a Pod is scheduled, the CNI plugin creates a veth interface, assigns an IP and sets routes. Pods behave as if on one flat LAN, with no port mapping or NAT between them |
| Service | A department's fixed hotline | Pods restart and move, and their IPs change; a Service gives a stable address, and kube-proxy load-balances to healthy Pods |
| Cluster DNS | The company phone book | The front end just calls `backend-service` |
| Ingress | The main entrance with a receptionist | One managed entry point that routes by host name or path and handles secure connections; the Ingress Controller does the work |
| NetworkPolicy | Door locks and badges | **By default every Pod can reach every other** (all doors unlocked); policies restrict ingress and egress by labels and namespaces, e.g. only Pods labeled api-server may reach the database on 5432 |

> **Another caveat**: NetworkPolicy only takes effect if the CNI plugin enforces it (e.g. Calico, Cilium). Some plugins, early Flannel for instance, don't, and the policies silently do nothing.

---

## 7. Troubleshooting commands by layer

The video covers concepts; here is a quick "what to check first" table:

| Layer | What you want to know | Command |
|---|---|---|
| Host | Interfaces and IPs | `ip addr`, `ip route` |
| Host | Which process listens on which port | `ss -tlnp` |
| DNS | Where a name resolves | `dig shopeasy.com`, `nslookup` |
| Connectivity | Which hop fails | `traceroute` / `mtr`, `curl -v` |
| Cloud | Whether security groups and routes allow it | Console, or `aws ec2 describe-security-groups`, `describe-route-tables` |
| Docker | Which network a container is on, and its IP | `docker network ls`, `docker network inspect <network>`, `docker port <container>` |
| Kubernetes | Whether a Service has healthy Pods behind it | `kubectl get svc,endpoints`, `kubectl describe svc <name>` |
| Kubernetes | Whether cluster DNS works | `kubectl run -it --rm dbg --image=busybox -- nslookup backend-service` |
| Kubernetes | Whether a policy blocks traffic | `kubectl get networkpolicy -A`, `kubectl describe networkpolicy <name>` |
| Kubernetes | External entry | `kubectl get ingress`, Ingress Controller logs |

The troubleshooting order follows the four questions from section 1: **is the address right, do the rules allow it, does the name resolve, is there a route.**

---

## Closing

This video works as a map of networking concepts. It doesn't go deep into protocols, but it shows clearly how the same question gets a new name at each stage: bare metal, VMs, cloud, containers, Kubernetes. Two things worth filling in next: CIDR subnet planning, and how your chosen CNI plugin actually works.

---

*References*

- *Kubernetes documentation: Services, Ingress, Network Policies, Cluster Networking*
- *Docker documentation: Networking overview (bridge, overlay, user-defined networks)*
- *AWS documentation: VPC, subnets, security groups, NAT gateways*
- *Related in this repo: [forward vs reverse proxy](./forward_reverse_proxy.md), [Nginx as a reverse proxy](./nginx-as-a-reverse-proxy.en.md)*
