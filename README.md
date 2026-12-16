# Homelab Infra

The infrastructure behind my homelab: a single-node Kubernetes cluster (kubeadm) on a mini PC
at home, running 24/7.

It's the environment I actually rely on, and the place I learn and practise DevOps: Kubernetes,
infrastructure as code, monitoring and alerting.

> **Apps live in the companion repo.** This one is the platform they run on: cluster, networking,
> monitoring, CI and backups.

[![Apps Repo](https://img.shields.io/badge/Repo-homelab--apps-blue?style=for-the-badge)](https://github.com/malishn22/homelab-apps)

---

## 🔧 Tech stack

| Layer | What |
|---|---|
| **Host** | Debian 13 on bare metal, LUKS + LVM, TPM2 auto-unlock |
| **Cluster** | kubeadm v1.37, CRI-O, Flannel, local-path storage |
| **Networking** | MetalLB (LAN IPs), Traefik as the Gateway API front door, AdGuard Home as LAN DNS, Tailscale for remote access |
| **TLS** | cert-manager with a home CA; every app gets `https://<name>.internal` |
| **Monitoring** | Prometheus, Grafana (dashboards as code), kube-state-metrics, metrics-server, node-exporter |
| **Logs** | Loki + Grafana Alloy |
| **Alerting** | Alertmanager → Discord; Prometheus and Loki rules in git |
| **CI** | Three self-hosted GitHub Actions runners building images to GHCR |
| **Backups** | Scripted cluster-state and SQLite backups on systemd timers |

## ⚙️ How it fits together

- **One front door.** AdGuard answers every `*.internal` name with the Gateway's IP; Traefik routes
  by hostname and serves a certificate from the home CA. Adding an app is one HTTPRoute.
- **Everything is declared in git.** Upstream manifests are pinned, Helm charts have values files,
  and Grafana dashboards and alert rules are provisioned from this repo.
- **Secrets never enter git.** They're created by hand on the host from gitignored files, and
  every component ships an example.
- **Alerts are tested, not trusted.** Delivery is checked end to end with a synthetic alert.

## 🗂️ Repository structure

```text
infra/
├─ k8s/          # the cluster: kubeadm config, CNI, storage, MetalLB, Gateway, cert-manager, metrics
├─ monitoring/   # Prometheus, Grafana, Loki, Alloy, Alertmanager (k8s/ manifests + rules + dashboards)
├─ adguard/      # LAN DNS
├─ rustdesk/     # remote control server
├─ tailscale/    # remote access from anywhere (host-level, not in the cluster)
├─ homepage/     # start page at home.internal
├─ ci/           # self-hosted runners
└─ scripts/      # host maintenance and backups, with their systemd units
```

## 📚 Docs

Building a new project for this homelab? Start with [`PLATFORM.md`](PLATFORM.md).

Each directory has its own `README.md` with the details: [`k8s/`](k8s/README.md),
[`monitoring/`](monitoring/README.md), [`adguard/`](adguard/README.md), [`rustdesk/`](rustdesk/README.md), [`tailscale/`](tailscale/README.md), [`homepage/`](homepage/README.md), [`ci/`](ci/README.md),
[`scripts/`](scripts/README.md).
