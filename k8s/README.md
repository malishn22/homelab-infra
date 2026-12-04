# Kubernetes — single-node cluster

A kubeadm cluster on the same host as the Docker Compose stacks, which keep running alongside it.
Stacks move over one at a time (order and reasoning: the migration plan kept outside this repo).
This directory holds the **cluster-wide** pieces; each app's own manifests live next to its compose
file in the apps repo (`apps/<app>/k8s/`).

| Piece | Version | Installed with |
|---|---|---|
| Kubernetes (kubeadm, kubelet, kubectl) | v1.37.3, apt-held | `kubeadm init --config kubeadm-config.yaml` |
| Container runtime | CRI-O 1.37, apt-held | apt (host), *not* Docker's containerd |
| Pod network | Flannel v0.28.11 (vxlan, `10.244.0.0/16`) | `kubectl apply -f flannel/kube-flannel.yml` |
| Storage | local-path-provisioner v0.0.37 (default StorageClass) | `kubectl apply -k local-path/` |
| LoadBalancer | MetalLB v0.16.2, L2 mode, pool `.240–.249` | `kubectl apply -f metallb/metallb-native.yaml`, then `metallb/pool.yaml` |
| Gateway | Gateway API v1.6.3 CRDs + Traefik (chart 42.4.3) at `.240` | `kubectl apply --server-side -f gateway-api/standard-install.yaml`, then Helm (see `traefik/values.yaml`) |
| Cluster metrics | kube-state-metrics (chart 9.0.1), ClusterIP `10.96.100.10` | Helm (see `kube-state-metrics/values.yaml`) |

Every manifest is a pinned upstream release saved here unmodified; local changes are patches
(`local-path/kustomization.yaml`) or Helm values, so upgrading means swapping the upstream file.

## Host prerequisites (not in this directory)

- LVs `vg0/k8s-data` (40 G → `/var/lib/k8s-data`, PersistentVolumes) and `vg0/k8s-runtime`
  (30 G → `/var/lib/containers`, CRI-O images). `nofail` in fstab, plus `RequiresMountsFor=`
  drop-ins for `crio` and `kubelet`: a broken k8s disk stops only the cluster, never the boot.
- `/etc/modules-load.d/k8s.conf` (`overlay`, `br_netfilter`) and `/etc/sysctl.d/k8s.conf`.
- Swap stays on; kubelet runs with `failSwapOn: false`, `swapBehavior: NoSwap`.

## Memory budget

The host has 27 GiB shared with Docker. `kubeadm-config.yaml` reserves 20 GiB for what kubelet
can't see (Docker, game servers, OS), so pods get ~5.7 GiB allocatable. The kernel enforces it:
`kubepods.slice` has `memory.max` ≈ 6.7 GiB. When the whole host drops below 1 GiB available,
kubelet evicts pods. `KubePodEvicted`, `KubePodOOMKilled` and `KubeNodeMemoryPressure` in
`monitoring/prometheus/rules/homelab.yml` send these to Discord.

## Caveats

- **kubeadm labels control-plane nodes `node.kubernetes.io/exclude-from-external-load-balancers`,
  and MetalLB honours it.** With the label present, a Service gets an IP *assigned* but never
  *announced*: it works from the node itself (kube-proxy catches it locally) and from nowhere else.
  The tell is a missing `nodeAssigned` event on the Service. Removed with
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
- **ingress-nginx was retired in March 2026**, which is why the front door is a Gateway API
  implementation, not an Ingress controller.
