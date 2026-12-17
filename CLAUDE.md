# homelab-infra — working notes

Infrastructure for a single Debian host: monitoring, alerting, bookmarks, CI runners. `README.md`
is the public-facing overview; this file is the set of conventions and traps that aren't obvious
from reading the tree.

This repo is portfolio-facing. Docs here are read by strangers — keep them accurate, and keep the
structure tree in `README.md` in sync when directories change.

## Conventions

- **Commits**: plain imperative, sentence case, no Conventional Commits prefixes.
  Real examples: "Add weekly Docker cleanup script", "Cap Prometheus TSDB retention to bound /var
  growth", "Remove Jellyfin stack and vhost". The body explains *why*, and specifically names
  any constraint that is invisible from the diff.
- **A stack is done** when it has all four of: `docker-compose.yml`, `.env`, `.env.example`,
  `README.md`. `apps/discord-bot/README.md` (apps repo) is the model to copy — run steps, then a caveats section that
  names the specific trap.
- Every stack joins the **external** bridge network `homelab` (`external: true`). Compose must not
  create its own, or containers stop resolving each other by name.

## No reverse proxy (since 2026-12-04)

The nginx stack, its exporter, the Edge dashboard, its alerts and `nginx-ci.yml` were removed:
none of its vhosts (`bookmark.home`, `minecraft.home`, the calimali API) were in use. Services are
reached on their own ports; a proxy in front of everything returns with the Kubernetes migration
(an Ingress). Lessons worth keeping for that, learned on the old nginx:

- nginx resolves a literal `proxy_pass` hostname **once, at config load**. An upstream that is down
  when nginx starts breaks that vhost until reload — and makes `nginx -t` fail in CI unless the name
  is stubbed (`--add-host`). A `resolver` directive plus a variable in `proxy_pass` defers lookup
  to request time and avoids both.
- A vhost that names a container directly makes nginx refuse to **start** once that container is
  gone — remove the vhost before retiring the service, never after.
- Public hostnames stay out of this public repo: render them from `templates/*.template` with the
  nginx image's envsubst, value in `.env`, rendered file gitignored.

## Monitoring

- Dashboards are **JSON in git**, and git is the source of truth. Editing in the Grafana UI without
  exporting means the next provisioning pass overwrites the change. The provider globs the whole
  `grafana/dashboards/` directory, so adding a dashboard needs no YAML change and no restart —
  Grafana re-reads the directory roughly every 10 s. Deleting the file deletes the dashboard.
- The datasource uids are `prometheus-homelab` and `loki-homelab`, hardcoded in every panel. A
  dashboard exported from the UI may carry a different uid and will render empty — check before
  committing.
- **Five dashboards**, split application vs infrastructure:
  `ghms.json`, `spotify-archiver.json` — the two applications.
  `host.json` (Host Machine), `containers.json` (Containers), `system-ci.json` (System Services &
  CI) — the same machine at three layers: the hardware, the ~18 containers, and the non-container
  load (systemd slices and the six CI runners, which are *not* containers and so are invisible to
  any cAdvisor query filtered to real containers).

### Alerting

- **Rules are YAML in git**, same contract as dashboards: `prometheus/rules/*.yml` for metric
  alerts, `loki/rules/fake/*.yml` for log alerts. Both push to one Alertmanager, which notifies
  a single Discord webhook.
- **Write alerts for someone who doesn't know the setup, reading on a phone.** Every rule needs
  `summary` (what happened, one line, becomes the title), `impact` (what it means for me) and `action`
  (steps, with commands that can be pasted); `dashboard` is an optional Grafana link. How the check
  works goes in a YAML comment, not in the message. Use `severity: info` for good-to-know alerts: no
  @mention, no "fixed" message. The layout is `alertmanager/templates/message.tmpl`.
- **Loki rules need the `fake/` tenant subdirectory.** `auth_enabled: false` means the tenant id
  is the literal `fake`. A rule file one level up is ignored with nothing logged.
- **The Discord webhook is never in a committed file.** Alertmanager does not expand env vars in
  its YAML, so `alertmanager.yml` uses `webhook_url_file`. On Kubernetes that file comes from the
  Secret `monitoring/alertmanager-discord` (keys `discord_url`, `discord.tmpl`), created by hand
  by the user. To change either: recreate the Secret, then
  `kubectl -n monitoring rollout restart deploy/alertmanager`. A Secret mounted as a volume
  does refresh in place, but only after up to a minute, and Alertmanager only re-reads on
  reload, so the restart is the reliable path. The gitignored `alertmanager/discord_url` file is
  the Compose-era copy.
- **A healthy-looking Alertmanager proves nothing about delivery.** The file is only read when a
  notification is sent. On k8s a *missing key* stops the pod starting, but a wrong URL or a
  blocked DNS name still fails only at send time. Prove it with the synthetic test (k8s version
  under Kubernetes below), never by looking at pod health.
- **Testing alerts: change the `alertname` each time.** Alertmanager dedups by label set, so
  re-sending identical labels is the same alert still firing and stays quiet until
  `repeat_interval` (12h for warning). And it logs nothing on success — only failures — so an
  empty log plus no Discord message looks identical to a broken pipeline. Read
  `alertmanager_notifications_total` / `_failed_total` instead of the log.
- **(Compose era — the k8s Secret mount handles both of these.) Two more files must exist *and be readable*, and neither is checked at startup.** Both were
  wrong after the 2026-12-04 reinstall, so every alert failed silently until a test caught it:
  `alertmanager/templates/discord.tmpl` (gitignored, copied from `.example` by the user; without it
  every send fails with `template "discord.mention" not defined`), and `alertmanager/discord_url`
  must be readable by the container's user, **UID 65534 (`nobody`)**. Keep it owner 1000, group
  65534, mode `640`. A `600` file gives `permission denied` on every send. Both live in the
  bind-mounted directory, so fixing them needs only `docker kill -s HUP alertmanager`, no restart.
- **(Compose era, before 2026-12-04) `prometheus.yml` was a single-file bind mount, so a reload was not enough.**
  On Kubernetes the configs are generated ConfigMaps with a content hash in the name: editing any
  file under `monitoring/` and re-applying rolls the pod itself.
  Editors save by writing a new file and renaming it over the old one, which changes the inode; the
  container stays pinned to the old inode and keeps reading the stale copy. `docker restart
  prometheus` re-creates the mount. Validate first with a throwaway
  `docker run --entrypoint promtool … check config`, since a bad config stops Prometheus starting.
  (The `rules/` *directory* mount doesn't have this problem.)
- **A Discord mention is `<@` + numeric id + `>`.** A username does not work; Discord resolves
  mentions by id only and renders anything else as plain text, pinging nobody. The brackets are
  applied in `alertmanager.yml`, so `templates/discord.tmpl` holds only the bare digits.
- **Discord is DNS-blocked by the ISP**, so the alertmanager pod carries `dnsPolicy: None` with
  `dnsConfig.nameservers: [8.8.8.8, 8.8.4.4]` (the Compose stack had `dns:`). Do not "tidy that
  away" — without it `discord.com` resolves to a
  block page serving a self-signed cert and every notification fails with
  `x509: certificate is not valid for any names`, while the pod still looks healthy. The
  block is DNS-only; the override is deliberately scoped to that one pod. It also means
  Alertmanager can't resolve cluster names, which it never needs to.
- **Never do a full-file Write on `monitoring/docker-compose.yml`** — the `PreToolUse` retention
  guard denies any write whose new text contains `storage.tsdb.retention`, and that string is
  already in the prometheus `command:` block. Use narrow Edits anchored elsewhere in the file.
- `prometheus.yml` is mounted as a single **file**, so `prometheus/rules/` needs its own bind
  mount. `infra/.gitignore` also blanket-ignores `monitoring/prometheus/*`, so the rules
  directory required explicit negations — without them a fresh clone comes up with no alerts.

### PromQL traps on this host — read before writing a panel

Every one of these was hit while building the infra dashboards. Full detail in
`monitoring/README.md`.

- node-exporter is scraped as job **`node`**, not `node-exporter`. cAdvisor is job `cadvisor`.
- **Host NIC traffic is `node_network_*{job="node", device="eno1"}`** since node-exporter runs
  with `hostNetwork` on k8s. Under Compose it sat on the `homelab` bridge, and `/proc/net/dev`
  is generated per *network namespace* (resolved from the reading process, not the mount), so it
  only saw its own veth. That's why older notes use cAdvisor's root cgroup
  (`container_network_*{id="/"}`). `device` also lists `cni0`, `flannel.1`, `docker0` and many
  `veth*`: never sum across devices, or pod traffic is counted twice.
- Cluster components are scraped **per pod** via `kubernetes_sd_configs role: pod` (jobs
  `traefik`, `coredns`, `cert-manager`; `instance` = pod name), because CoreDNS has two replicas
  and Traefik's Service doesn't expose its metrics port.
- **Every cAdvisor container query needs `name!=""`.** Only 20 of ~64 CPU series are containers;
  the rest are systemd slices and the root cgroup, and the root cgroup is the entire machine.
- **GHMS game servers carry no Compose labels** — GHMS creates them through the Docker socket, not
  Compose. An absent label is the empty string, so a
  `container_label_com_docker_compose_project=~".+"` filter silently drops the whole game-server
  fleet. The Stack template variable uses `allValue: ".*"` for exactly this reason.
- **Counting series is not counting containers.** After a redeploy the replaced container keeps
  reporting under its old cgroup id for ~5 min (Prometheus' lookback), so `count(...)` over-reports.
  Count distinct names, or aggregate with `max by (name, ...)`.
- **Nothing sets a CPU limit**, so `container_spec_cpu_quota` does not exist at all and
  percent-of-limit panels are impossible. `container_spec_memory_limit_bytes` is 0 except on a
  *running* GHMS game server. Usage is expressed as a percentage of the host (16 cores / 29.2 GB).
- `node_filesystem_*` reports three phantom `/etc/*` mounts (Docker's own bind mounts inside the
  exporter); `nvme0n1` and `dm-*` double-count the same I/O and must never be summed together.
- **`count(up == 0)` returns no series when everything is healthy**, which a stat panel renders as
  "No data" — precisely the ambiguity a scrape-health tile exists to remove. Use
  `min(up{job=~"..."})`, which always returns a value, or append `or vector(0)`. Every dashboard
  carries a `Scrape health` tile scoped to the jobs it actually queries, because a dead exporter
  and a quiet system produce identical empty graphs.
- Loki rejects a selector whose every matcher is empty-compatible, so a logs panel needs at least
  one `=~".+"` matcher. An empty logs panel usually means the stack is simply quiet — the
  `Lines in last 7d` tile on the Containers dashboard exists to tell those two cases apart.

## Kubernetes (since 2026-12-04)

A single-node kubeadm cluster runs next to the Compose stacks; `k8s/README.md` has versions,
install commands and its caveats. The ones that bite from *this* side of the repo:

- **The monitoring stack runs on Kubernetes since 2026-12-04** (`monitoring/kustomization.yaml` plus
  `monitoring/k8s/`). Grafana is at `192.168.1.243:3000` and Prometheus at `192.168.1.243:9091`.
  Apply with `kubectl apply --server-side -k monitoring/`: the dashboards ConfigMap is too big for
  client-side apply's annotation. The configs, rules and dashboards stay in the same files, shared.
  Only `prometheus.yml` has a k8s twin (`monitoring/k8s/prometheus-k8s.yml`); the log shipper is
  Grafana Alloy (`monitoring/alloy/config.alloy`), which replaced Promtail on 2026-12-07. The Compose
  stack is stopped and kept as a rollback.
- **Two namespaces, split by privilege:** `monitoring` (non-root apps) and `monitoring-host`
  (node-exporter, cAdvisor, Alloy: hostPath, hostNetwork, privileged). Keep host access out of `monitoring`.
- **Pods look like Docker containers to the dashboards.** The `kubelet-cadvisor` job relabels pod
  metrics to `name=<namespace>-<container>`, compose project = namespace, compose service =
  container. Alloy does the same for pod logs (`container`, `compose_project`, `compose_service`).
  Keep both mappings in sync, or panels silently lose pods.
- **Synthetic alert test, k8s version** (use a NEW alertname each time):
  `kubectl -n monitoring exec deploy/prometheus -- wget -qO- --header='Content-Type: application/json' --post-data='[{"labels":{"alertname":"TestN","severity":"warning"}}]' http://alertmanager:9093/api/v2/alerts`,
  then read `alertmanager_notifications_total{integration="webhook"}` the same way. The webhook URL
  and template are the Secret `monitoring/alertmanager-discord`. A missing key now stops the pod
  from starting, instead of failing silently at the first alert.
- **Never stream data out through `docker run`'s stdout without `--log-driver none`.** Docker logs
  stdout, and the log shipper (Alloy, Promtail then) sends it to Loki: a tar of the GHMS worlds on 2026-12-04 put 3.6 GB of binary into
  Loki (removed through Loki's delete API on 2026-12-07).
- **Pods have an explicit memory budget** (~22.7 GiB allocatable since GHMS moved; requests reviewed
  against measured peaks on 2026-12-07).
  `KubePodOOMKilled` names the right culprit, unlike `ContainerOOMKilled` on the Docker side, where
  nothing sets a limit. Prove the k8s alert path with a pod that has a 32 Mi limit and allocates
  200 MB. Done on 2026-12-04: firing + resolved both reached Discord.
- **spotify-archiver runs on Kubernetes** (apps repo, since 2026-12-04). Prometheus scrapes its
  backend as `backend.spotify-archiver:8000`; the nightly sync is a CronJob, and a failure
  fires `KubeJobFailed`.
- **GHMS game servers are pods in `ghms-servers`** (since 2026-12-07). Every one's container is
  named `server`, so the `kubelet-cadvisor` job and Alloy both set `name`/`container` to the **pod
  name** there (`mc-srv-...`, the old Docker name); keep the two rules in sync. The GHMS dashboard's
  per-server RAM/CPU joins pod → `kube_pod_labels` (`label_ghms_instance_id`, allowlisted in
  `k8s/kube-state-metrics/values.yaml`) → `ghms_instance_info` for the display name; it collapses
  `ghms_instance_info` with `max by (instance_id, name)` because its `status` label changes.
  The standalone cAdvisor job now only sees the Docker leftovers (stopped rollback stacks, CI builds).
- **Homepage** (`homepage/`, since 2026-12-08) is the start page at `https://home.internal`. Tiles
  are hand-written in `homepage/config/services.yaml`; a new app needs a tile there as well as its
  HTTPRoute and certificate name. Pod-status dots need an explicit `podSelector: app=<x>` (our
  label), or the tile shows "not found". No number-row widgets (uneven tile heights); a widget login
  would go in the optional Secret `homepage/homepage-secrets`.
- **metrics-server** (`k8s/metrics-server/`, kube-system) serves `kubectl top` and GHMS's live stats.
- **`homelab-ca` (cert-manager) holds the home CA's private key** as a Secret. It is created by hand
  and never committed.
- Nothing in `k8s/` is a secret: kubeadm generates its tokens at runtime, and the one bootstrap
  token from `init` was deleted (`kubeadm token list` is empty).

## Retention — read before touching

The Prometheus TSDB retention flags are enforced against data that **already exists**, not just
future growth, and the stricter of time/size wins. Setting either below current usage deletes the
oldest blocks on the next start. Applying this once dropped ~15 days of metrics.

Snapshot the volume and quantify the loss before lowering either. A `PreToolUse` hook blocks edits
touching those flags for exactly this reason.

## Disk

`/var` is a separate 46.6 G LVM volume (`vg0-var`) holding `/var/lib/docker`. It was 12 G and
~75 % full until mid-2026 — most of the conventions here are shaped by that earlier scarcity, and
the placement rule still applies: named volumes and images land on `/var`; bind mounts to
`/home/...` do not. That is why bind mounts like the GHMS worlds live under `/home` instead of a
named volume: their growth would otherwise fill `/var`. Kubernetes has its own two LVs:
`/var/lib/k8s-data` (40 G, the PVs) and `/var/lib/containers` (30 G, CRI-O images). The VG has
~200 G unallocated, so growing any of them is a one-line `lvextend -r`, not a reshuffle.

`scripts/docker-cleanup.sh` runs weekly via the systemd timer `docker-cleanup.timer` (Sun 04:00,
`Persistent=true`, as `User=mali`) and prunes images and build cache older than 168h plus stopped
containers. It appends to `scripts/docker-cleanup.log`, printing `df -h /var` before and after;
`systemctl list-timers docker-cleanup.timer` shows the last and next run. (Earlier docs said
cron — that entry never actually existed, so the prune had never run until the timer replaced it
on 2026-12-04.)

## Never commit

Any `.env`, TLS keys/certs, `monitoring/alertmanager/discord_url`, and
`scripts/docker-cleanup.log`. This repo is **public** — no hostnames, Discord IDs or anything
identifying, not just credentials.

## Known rough edges

- `infra/.env` exists at the repo root, referenced by no README.
- Nothing rotates the runner `_diag` logs — see `ci/README.md`.
