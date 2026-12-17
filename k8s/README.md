# Kubernetes — single-node cluster

A kubeadm cluster that runs every service on the host since 2026-12-07 (the stacks moved over one
at a time from Docker Compose, starting 2026-12-04). Docker stays installed only for the CI
runners' image builds. This directory holds the **cluster-wide** pieces; each app's own manifests
live in a `k8s/` directory next to it (`monitoring/k8s/`, `homepage/` here, `apps/<app>/k8s/` in
the apps repo).

| Piece | Version | Installed with |
|---|---|---|
| Kubernetes (kubeadm, kubelet, kubectl) | v1.37.3, apt-held | `kubeadm init --config kubeadm-config.yaml` |
| Container runtime | CRI-O 1.37, apt-held | apt (host), *not* Docker's containerd |
| Pod network | Flannel v0.28.11 (vxlan, `10.244.0.0/16`) | `kubectl apply -f flannel/kube-flannel.yml` |
| Storage | local-path-provisioner v0.0.37 (default StorageClass) | `kubectl apply -k local-path/` |
| LoadBalancer | MetalLB v0.16.2, L2 mode, pool `.240–.249` | `kubectl apply -f metallb/metallb-native.yaml`, then `metallb/pool.yaml` |
| Gateway | Gateway API v1.6.3 CRDs + Traefik (chart 42.4.3) at `.240` | `kubectl apply --server-side -f gateway-api/standard-install.yaml`, then Helm (see `traefik/values.yaml`) |
| Certificates | cert-manager v1.21.3 + ClusterIssuer `homelab-ca` (the home CA) | Helm (see `cert-manager/values.yaml`), then `cert-manager/cluster-issuer.yaml` |
| Cluster metrics | kube-state-metrics (chart 9.0.1), ClusterIP `10.96.100.10` | Helm (see `kube-state-metrics/values.yaml`) |

Every manifest is a pinned upstream release saved here unmodified; local changes are patches
(`local-path/kustomization.yaml`) or Helm values, so upgrading means swapping the upstream file.

## Design decisions

| Decision | Pick | Why |
|---|---|---|
| Distribution | **kubeadm**, not k3s | Less abstracted, so more instructive: the parts k3s bundles are assembled by hand |
| Version | **v1.37**, apt repo pinned to `v1.37`, packages held | A minor upgrade is a deliberate `kubeadm upgrade`, never a side effect of `apt upgrade` |
| Topology | **single node** | One box, no hypervisor. Multi-node / HA control plane is out of scope |
| Node name | **`debian`**, set as `nodeRegistration.name` | It is baked into certs, etcd and every local PV at `init`; setting it explicitly frees the OS hostname to change |
| Container runtime | **CRI-O**, its own daemon, not Docker's containerd | Docker uses the containerd image store, so sharing it would put k8s images on `/var` with Docker's and let a Docker upgrade change the node's runtime. Separate runtime, separate failure domain |
| Swap | **on**; kubelet `failSwapOn: false`, `swapBehavior: NoSwap` | Pods never swap (predictable memory); the host keeps its safety net |
| CNI | **Flannel** | Simplest thing that works. It does not enforce NetworkPolicy; that needs Calico or Cilium |
| Storage | **local-path-provisioner** on its own LV | A PVC is a host directory, fine on one node; its own LV keeps PVs from filling `/var` |
| LoadBalancer | **MetalLB**, L2 mode | No cloud load balancer on a home LAN; gives Services real LAN addresses |
| Front door | **Gateway API + Traefik**, cert-manager with a home CA, AdGuard Home answering `*.internal` | ingress-nginx was retired in March 2026. One address (`.240`) serves every web UI by name over HTTPS |
| Game servers | **pods with `hostPort`** on the node's own address, created by GHMS | MetalLB only shares an IP between `externalTrafficPolicy: Local` Services that select the *same* pods, so one IP per server set was impossible. hostPort keeps the router forwards and the players' real IPs (DNAT without SNAT). Detail: `apps/docs/ghms.md` in the apps repo |
| Manifests | plain manifests + kustomize; Helm only as a consumer | To learn what kube-prometheus-stack and friends automate before adopting them |

## Host prerequisites (not in this directory)

- LVs `vg0/k8s-data` (40 G → `/var/lib/k8s-data`, PersistentVolumes) and `vg0/k8s-runtime`
  (30 G → `/var/lib/containers`, CRI-O images). `nofail` in fstab, plus `RequiresMountsFor=`
  drop-ins for `crio` and `kubelet`: a broken k8s disk stops only the cluster, never the boot.
- `/etc/modules-load.d/k8s.conf` (`overlay`, `br_netfilter`) and `/etc/sysctl.d/k8s.conf`.
- `/etc/modules-load.d/bbr.conf` (`tcp_bbr`) and `/etc/sysctl.d/90-tcp-bbr.conf`
  (`net.ipv4.tcp_congestion_control = bbr`): `cubic` slows down on every lost packet, which can
  starve game-server players on a lossy internet path. A pod copies the host's value when its
  network namespace is created, so pods that were already running keep the old one until recreated.
- Swap stays on; kubelet runs with `failSwapOn: false`, `swapBehavior: NoSwap`.

## Memory budget

The host has ~27 GiB. `kubeadm-config.yaml` reserves 3 GiB for what kubelet can't see (the OS,
Docker's CI builds, the runners), 0.5 GiB for kubelet and CRI-O, and keeps 1 GiB as the eviction
line, so pods get ~22.7 GiB allocatable, game servers included. The reservation was 20 GiB until
2026-12-07, while the game servers still ran on Docker outside kubelet's view. A game server's
memory request equals its limit, so a server that doesn't fit stays Pending instead of letting the
OOM killer pick a victim later. When the whole host drops below 1 GiB available, kubelet evicts
pods. `KubePodEvicted`, `KubePodOOMKilled` and `KubeNodeMemoryPressure` in
`monitoring/prometheus/rules/homelab.yml` send these to Discord.

## Caveats

- **kubeadm labels control-plane nodes `node.kubernetes.io/exclude-from-external-load-balancers`,
  and MetalLB honours it.** With the label present, a Service gets an IP *assigned* but never
  *announced*: it works from the node itself (kube-proxy catches it locally) and from nowhere else.
  The tell is a missing `nodeAssigned` event on the Service. With `externalTrafficPolicy: Local`
  that event, and the announcement, also wait until the Service has a **ready** pod, so a new
  Service is unreachable from the LAN for its first minute. Ping never works against a MetalLB IP:
  kube-proxy only forwards the Service's TCP/UDP ports, and nothing answers ICMP. Removed with
  `kubectl label node debian node.kubernetes.io/exclude-from-external-load-balancers-`.
  A `kubeadm upgrade` may put it back, so check after every upgrade.
- **The MetalLB pool must sit outside the router's DHCP range** (router: `.20–.199`).
- **Test a LoadBalancer from another device, never only from the node.** The node reaches its own
  Service IPs without ARP or the FORWARD chain, so a node-local test proves almost nothing.
- **local-path's size request is not enforced.** A PVC asking for 1 Gi is a plain directory and can
  grow until the 40 G LV is full.
- **Reclaim policy is `Retain`** (upstream default is `Delete`). Deleting a PVC or a namespace
  leaves the data in `/var/lib/k8s-data/<pv-dir>`; deleting it is a deliberate manual step.
- **Docker containers can reach ClusterIPs**, because their packets pass the host's nat PREROUTING
  chain, where kube-proxy's rules live. That is how the Docker Prometheus scrapes kube-state-metrics
  without exposing it on the LAN. It only works on this host.
- **The LAN IP is deliberately not in `kubeadm-config.yaml`.** kubeadm derives it from the
  default-route interface. The MetalLB pool and Traefik's pinned IP are private RFC 1918 addresses.
- **cert-manager v1.21 is tested on Kubernetes 1.33–1.36, and this cluster is 1.37.** It uses only
  long-stable APIs and issued its test certificate fine. Move to 1.22 once it is GA.
- **The CA's private key is a Secret, not a file in this repo.** `homelab-ca` in the `cert-manager`
  namespace is created by hand from the off-repo backup (command in `cert-manager/cluster-issuer.yaml`).
  Anyone who can read Secrets there can sign certificates the home devices trust: treat it like the
  key file itself.
- **Browsers upgrade typed `http://` to `https://`** for addresses they haven't seen, which looks
  exactly like a dead service. linkding (since removed) at `.241:9090` hung in a browser while `curl` got 200, and its
  access log showed no browser request at all. Type `http://` explicitly until the service has a
  name and HTTPS behind the Gateway.
- **ingress-nginx was retired in March 2026**, which is why the front door is a Gateway API
  implementation, not an Ingress controller.

## When something goes wrong

| Symptom | Usual cause |
|---|---|
| Node `NotReady` | CNI not running, or swap on without `failSwapOn: false` |
| Pods can't reach each other or Services | `br_netfilter` not loaded, the sysctls unset, or Docker's `FORWARD DROP` policy |
| CRI-O or kubelet won't start after a reboot | Its LV didn't mount: `findmnt /var/lib/containers /var/lib/k8s-data`, `systemctl status var-lib-containers.mount` |
| A LoadBalancer IP answers on the node but not from the LAN | The `exclude-from-external-load-balancers` label is back (see Caveats) |
| A bot answers every command twice | Two copies connected: a Compose rollback still running, or `RollingUpdate` instead of `Recreate` |
| A pod can't reach Discord (TLS error, pod looks healthy) | Its `dnsConfig` override is missing; the ISP's resolver returns a block page for `discord.com` |
| A game server stays Pending | `Insufficient memory` (stop another server) or "didn't have free ports" (another pod holds the hostPort); GHMS shows both |

## Renewing the home CA

"Homelab Local CA" (Secret `cert-manager/homelab-ca`) expires **2028-03-14**. The alert
`HomeCAExpiringSoon` fires 60 days before. Every `.internal` certificate is signed by it, and
cert-manager never signs past the CA's own expiry, so all of them stop working on that day.

1. Make the new CA on the box, from the off-repo key backup (`ca.key`, also kept off-box). Ten
   years, and limited to `.internal` names, so a leaked key can't impersonate real websites:
   ```bash
   openssl req -x509 -new -key ca.key -sha256 -days 3650 -subj "/CN=Homelab Local CA" \
     -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
     -addext "nameConstraints=critical,permitted;DNS:.internal" -out ca-new.crt
   ```
   (A fresh key, `openssl genrsa -out ca.key 4096`, is fine too: the devices are re-trusted either way.)
2. Replace the Secret. The old copy goes away, so back up both files off-box first:
   ```bash
   kubectl -n cert-manager create secret tls homelab-ca --cert=ca-new.crt --key=ca.key \
     --dry-run=client -o yaml | kubectl apply -f -
   ```
3. Re-issue the certificates: `kubectl -n traefik delete secret internal-tls`. cert-manager signs a
   new one within seconds (`kubectl -n traefik get certificate`).
4. Re-trust `ca-new.crt` on every device that has the old one, and restart the browsers.
5. Put the new expiry date into `HomeCAExpiringSoon` (`monitoring/prometheus/rules/homelab.yml`).
