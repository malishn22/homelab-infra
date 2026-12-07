# Kubernetes — single-node cluster

A kubeadm cluster on the same host as the Docker Compose stacks, which keep running alongside it.
Stacks move over one at a time (order and reasoning: the migration plan kept outside this repo).
This directory holds the **cluster-wide** pieces; each app's own manifests live in a `k8s/` directory
next to its stack (`monitoring/k8s/` here, `apps/<app>/k8s/` in the apps repo).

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
