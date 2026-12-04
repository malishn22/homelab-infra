# Homelab Infra

This repository contains the infrastructure configurations for my personal homelab.

I’m using this project both as my real environment I rely on and as a playground to learn and practice DevOps concepts like **containerization**, **IAC** and **monitoring** 

> 💡 Application code (web apps, APIs, etc.) lives in the repository below.
> This repo is only for infrastructure, configs, and automation.

[![Apps Repo](https://img.shields.io/badge/Repo-homelab--apps-blue?style=for-the-badge)](https://github.com/malishn22/homelab-apps)

---

## 🔧 Tech Stack

- **Host:** Beelink SER5 MAX Mini PC (Debian based, 24/7 server)
- **Containerization:** Docker + Docker Compose
- **Reverse Proxy:** none at the moment — services are reached on their own ports; a proxy in front
  of all of them comes back with the planned Kubernetes migration
- **Monitoring:** Prometheus, Node Exporter, cAdvisor, Grafana (5 dashboards provisioned as code)
- **Alerting:** Alertmanager → Discord, rules in git (Prometheus metrics + Loki logs)
- **Logs:** Loki + Promtail (queried from Grafana)
- **CI:** three self-hosted GitHub Actions runners — see `ci/README.md`
- **Bookmark Manager:** Linkding
- **Config Management Style:** env files + versioned configs

---

## 🏗️ Repository Structure

```text
infra/
├─ linkding/                   # Linkding bookmark manager — runs on Kubernetes (linkding/k8s/)
│  ├─ .env.example             # Example env vars for Linkding
│  ├─ docker-compose.yml       # Linkding container
│  └─ README.md
│
├─ monitoring/                 # Metrics + logs + alerting stack
│  ├─ prometheus/              # Prometheus config
│  │  └─ prometheus.yml
│  ├─ loki/                    # Loki log store config
│  │  └─ loki-config.yml
│  ├─ promtail/                # Log shipper config
│  │  └─ promtail-config.yml
│  ├─ grafana/                 # Provisioned datasources + dashboards (JSON in git)
│  │  ├─ provisioning/         # Datasource + dashboard-provider YAML
│  │  └─ dashboards/           # host, containers, system-ci, ghms, spotify-archiver
│  ├─ .env.example             # Grafana admin vars
│  ├─ docker-compose.yml       # Prometheus, Grafana, Node Exporter, cAdvisor, Loki, Promtail
│  └─ README.md
│
├─ k8s/                        # Single-node kubeadm cluster: cluster-wide pieces
│  ├─ kubeadm-config.yaml      # Cluster + kubelet settings (swap, memory budget)
│  ├─ flannel/                 # Pod network (pinned upstream manifest)
│  ├─ local-path/              # Default StorageClass: upstream + kustomize patches
│  ├─ metallb/                 # LoadBalancer IPs on the LAN (pool + L2 config)
│  ├─ gateway-api/             # Gateway API CRDs
│  ├─ traefik/                 # Helm values: Gateway implementation, the front door
│  ├─ kube-state-metrics/      # Helm values: cluster state → Prometheus
│  └─ README.md
│
├─ scripts/                    # Host maintenance scripts
│  └─ docker-cleanup.sh        # Weekly prune (systemd timer) so /var doesn't fill from CI churn
│
├─ ci/                         # Self-hosted GitHub Actions runners
│  └─ README.md                # Inventory, systemd units, maintenance, security notes
│
├─ CLAUDE.md                   # Repo conventions and traps (for AI assistants and humans)
└─ .gitignore
```
