# The homelab, for new projects

**Agents: read this before designing anything that will run on the homelab.** Think of it as the
house rules for a new tenant. If something you need isn't here, don't guess: see
[Need more information?](#need-more-information)

Last updated 2026-12-16. Master copy: `PLATFORM.md` in
<https://github.com/malishn22/homelab-infra>. Copies go stale; check there if this one is old.

## The big picture

One mini PC at home runs everything on a **single-node Kubernetes cluster** (kubeadm, v1.37): one
machine that starts your app's containers and restarts them when they die.

- Debian 13, **amd64** (x86-64). About 22 GiB of RAM for all apps together, game servers included.
- LAN IP `192.168.1.15`. Home network only, plus Tailscale (a private VPN) for remote access.
  **Nothing is published to the public internet** by default.
- Docker is for building images only. **New apps do not use Docker Compose.**

## What your project must provide

1. **A container image for `linux/amd64`**, built by CI in the project's own repo and pushed to
   `ghcr.io/malishn22/<name>`.
2. **Config from environment variables.** Commit a `.env.example`, never a `.env`.
3. **A health endpoint** (such as `/healthz`) if it serves HTTP.
4. **Logs to stdout/stderr.** They are collected automatically.
5. **One writable data directory**, if it stores anything. The rest of the filesystem should work
   read-only.
6. **Run as a non-root user** on a port above 1024.

## What the homelab gives you

| Need | What you get | Do you have to ask for it? |
|---|---|---|
| Web address | `https://<name>.internal`, TLS from a home CA | An HTTPRoute, plus the name in homelab-infra `k8s/gateway/certificate.yaml` (and a tile in `homepage/config/services.yaml`). No DNS change |
| Disk | A PersistentVolumeClaim (a folder that survives restarts) | Declare it. The size is **not enforced**, so cap your own growth |
| Raw TCP/UDP on the LAN | A fixed IP from `192.168.1.240-.249` (MetalLB) | Yes, check `PORTS.md` first |
| Logs | Loki, searchable in Grafana, kept 7 days | Automatic |
| Metrics | Prometheus, kept 15 days | Expose `/metrics` and add a scrape job; **not automatic** |
| Alerts | Discord, via Alertmanager | Cluster-wide ones are automatic; app-specific rules need adding |
| Backups | Nightly, of every PersistentVolume and Secret | Automatic for files and SQLite. **A database server (Postgres etc.) needs a dump step added** to homelab-infra `scripts/k8s-backup.sh` |

Backups stay on the same physical disk, so they protect against mistakes, not against the disk dying.

**Calling a `.internal` address from code:** devices trust the home CA, containers don't. A pod that
needs to must mount the CA certificate. Inside the cluster, use
`http://<service>.<namespace>.svc.cluster.local:<port>` instead.

## How an app gets deployed

The source repo builds the image. A second repo,
[homelab-apps](https://github.com/malishn22/homelab-apps), says how it runs.

```text
homelab-apps/<app>/
├─ README.md
└─ k8s/
   ├─ namespace.yaml      # one namespace per app
   ├─ <app>.yaml          # PVC, Deployment, Service, HTTPRoute
   ├─ deployer.yaml       # the narrow permission CI uses to deploy
   └─ kustomization.yaml  # the list of files above
```

`remote-hub/k8s/` is a good example to copy.

- **First deploy and manifest changes:** `scripts/apply.sh <app>` in homelab-apps. Never a bare
  `kubectl apply -k`, which can roll the app back to an older image.
- **Images are pinned by digest** (`@sha256:...`, the image's fingerprint), not by `:latest`.
- **Automatic deploys:** the deploy job runs on a self-hosted GitHub runner on the box, with its own
  limited kubeconfig. It needs a runner registered for the repo.
- **Secrets** are created by hand on the box from a gitignored `.env`. List the keys you need.
- **Set memory requests and limits.** There is no spare-everything budget.

## Rules and traps

- **Public repos leak.** `homelab-infra` and `homelab-apps` are public: no passwords, tokens, Discord
  IDs, personal emails or anything identifying.
- **Self-hosted runners only on private repos.** On a public one, a stranger's pull request could run
  code on the box.
- **One machine.** A reboot or node problem takes every app down. Restart cleanly, and don't design
  for high availability.
- **SQLite means one pod:** `replicas: 1` and `strategy: Recreate`, so two pods never share the file.
  Same for anything holding a single login, such as a bot token.
- **Discord is DNS-blocked by the ISP.** A pod that talks to it needs `dnsPolicy: None` with
  nameservers `8.8.8.8` and `8.8.4.4`, and then can't resolve in-cluster names.
- **No NetworkPolicy:** any pod can reach any other. Protect sensitive endpoints with authentication.
- **Ports and IPs are claimed in `PORTS.md`** (in the homelab folder on the box, not in either repo).
- **Game servers are not apps.** GHMS (`https://ghms.internal`) creates them; never write a manifest
  or compose file for one.

## Need more information?

1. Read the public repos: [homelab-infra](https://github.com/malishn22/homelab-infra) (cluster,
   monitoring, CI, backups) and [homelab-apps](https://github.com/malishn22/homelab-apps) (manifests
   and per-app notes).
2. Still unsure, or you need something from the box (a port, a name, a secret, a runner)? **Ask the
   owner.** Paste this filled in, and they can hand it to an agent working on the box:

```text
Homelab request
App name:
What it does:
Image:              ghcr.io/malishn22/...
Address:            <name>.internal / LAN port / none
Data to keep:       none / files / SQLite / Postgres
Secrets (names only):
Memory needed:
Talks to:           internet, Discord, other apps...
Questions:
```
