# Homepage: the start page

**In one sentence:** `https://home.internal` is the shortcut screen for the house: one tile per
service with a green/red dot showing whether its pods are running, plus node CPU/RAM in the top
bar, and a second tab with the GitHub repos. Built on [Homepage](https://gethomepage.dev/).

| | |
|---|---|
| Address | **`https://home.internal`** (HTTPRoute on the Traefik Gateway; no MetalLB IP) |
| Config | `config/*.yaml` → a generated ConfigMap. **Git is the source of truth** |
| Cluster access | ServiceAccount `homepage` with a read-only ClusterRole (pods, nodes, namespaces, routes, metrics) |
| Credentials | A read-only GitHub token in the optional Secret `homepage/homepage-secrets` (Repos tab) |

```bash
kubectl apply --server-side -k infra/homepage/
```

## Adding a tile

Edit `config/services.yaml` and re-apply. The ConfigMap's name carries a content hash, so the pod
rolls by itself. (Each file is a `subPath` mount, and a subPath mount never sees a ConfigMap edit
on its own. Without the hash, the change would silently not show up.)

A tile with a pod-status dot needs `namespace`, `app` **and** `podSelector`: our pods carry a plain
`app=` label, while Homepage's default selector is `app.kubernetes.io/name=<app>`, which matches
nothing here and shows the tile as "not found".

## The Repos tab

`https://home.internal/#repos` has one tile per GitHub repo: last push and the latest Actions run,
refreshed every 5 minutes. The title opens the repo; clicking **CI** opens its Actions page (`config/custom.js`, since a Homepage tile has only one link).

**Reading it at a glance** (`config/custom.js` tags the tiles, `config/custom.css` paints them):

| Last push | Tile |
|---|---|
| under 24 h | green edge and tint |
| under 7 days | teal edge, light tint |
| under 31 days | plain |
| older | faded until you hover |

The tab is one column per group. On each card the CI result is a symbol: ✓ success, ✕ failure,
⊘ cancelled, – no result.

**Icons:** a repo that belongs to a service on the Services tab uses that tile's `icon:` unchanged.
A repo with no service gets `mdi-<name>-<its group's #colour>` (names from
[Material Design Icons](https://pictogrammers.com/library/mdi/)). Group headings are coloured in
`custom.css`; a renamed group needs its new name there. The Games group (`#f87171`) holds the two games.

- **Hide a repo:** comment out its tile in `config/services.yaml` and re-apply.
- **Add a repo:** copy any tile except `homelab-infra` (that one defines the shared settings and must
  stay first), change the name in all four places and pick an icon.
- **This file is public**, so a private repo listed here has a public *name*.

The numbers come from GitHub's API with a fine-grained token: **read-only** Actions, Issues and Pull
requests, for all repositories, and no Contents, so it can't read code. The pod makes the calls and the
browser never sees the token. When it expires the numbers turn into errors and the links keep
working. To store or renew it:

```bash
read -rsp 'Token: ' T && printf %s "$T" | kubectl -n homepage create secret generic homepage-secrets --from-file=HOMEPAGE_VAR_GITHUB_TOKEN=/dev/stdin --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f - && kubectl -n homepage rollout restart deploy/homepage; unset T
```

This replaces the whole Secret, so include any other `HOMEPAGE_VAR_*` keys if you have added some.

## Widgets on the Services tab (deliberately none)

A *widget* is a row of live numbers under a tile. The Services tab has none: a tile with a widget is
taller than one without, and the mixed heights made the grid look ragged. (On the Repos tab every
tile has the same rows, so they line up.) The top bar's cluster CPU/RAM is a different kind (an info
widget) and stays.

To add one back: put a `widget:` block on the tile with the app's **in-cluster** Service URL
(`http://prometheus.monitoring:9090`), not its `*.internal` name — shorter path, and the pod
doesn't need to trust the home CA. A widget that logs in reads `{{HOMEPAGE_VAR_X}}` from the
optional Secret `homepage/homepage-secrets`, created by hand (leading space keeps it out of bash
history), then `kubectl -n homepage rollout restart deploy/homepage`, since env is read at start:

```bash
 kubectl -n homepage create secret generic homepage-secrets \
  --from-literal=HOMEPAGE_VAR_ADGUARD_USER=admin \
  --from-literal=HOMEPAGE_VAR_ADGUARD_PASSWORD='<adguard-password>'
```

Skip Grafana's widget: its stats API (`/api/admin/stats`) only answers a Grafana admin.

## Caveats

- **`HOMEPAGE_ALLOWED_HOSTS`** lists the names Homepage will answer to (`home.internal` plus the
  pod's own IP for the probes). Reaching it by any other name gives a host-validation error in the
  log. Add the name there, not `*`.
- **The config directory is read-only.** Homepage tries to create any missing starter file at
  boot, which is why the blank `docker.yaml`, `proxmox.yaml`, `custom.css` and `custom.js` exist (Homepage
  ships a settings file per optional integration and insists on all of them, used or not). Logs go to an
  `emptyDir` at `/app/config/logs`.
- **(If widgets return) use in-cluster Service names** (`prometheus.monitoring:9090`, …), not the `*.internal`
  names: shorter path, and the pod doesn't need to trust the home CA.
- The image is pinned by digest. To upgrade, look up the new release's digest and change both the
  digest and the version comment in `k8s/homepage.yaml`.
