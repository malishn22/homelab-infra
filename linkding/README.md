# Linkding

Self-hosted bookmark manager. **Runs on Kubernetes since 2026-12-04** (`k8s/`), at
**`http://192.168.1.241:9090`**: a LAN IP of its own from MetalLB, on the same port Compose used.
Type `http://` explicitly: browsers otherwise try HTTPS on a new address and just hang. It
moves behind the Gateway with HTTPS (cert-manager, home CA) once it gets a hostname.

The Compose stack (`docker-compose.yml`, `data/`) is kept, stopped, as a rollback. `data/` is the
cold copy the PVC was seeded from. **Don't start both**: they would be two separate databases.

## Kubernetes (`k8s/`)

| File | What it is |
|---|---|
| `namespace.yaml` | Pod Security **`baseline`** enforced, `restricted` warned |
| `configmap.yaml` | `LD_*` settings. Nothing is secret: the user account lives in the database |
| `pvc.yaml` | `/etc/linkding/data`: both SQLite DBs, `secretkey.txt`, favicons, previews |
| `service.yaml` | LoadBalancer, `192.168.1.241:9090`, `externalTrafficPolicy: Local` (real client IPs in the logs) |
| `deployment.yaml` | One pod, `Recreate`, the same image digest Compose ran, probes on `/health` |

```bash
kubectl apply -k k8s/
kubectl -n linkding get pods,pvc,svc
kubectl -n linkding logs deploy/linkding | grep -v 'GET /health'
```

### Why `baseline` and six capabilities

The image starts as **root**: `bootstrap.sh` runs `chown -R www-data: data/` and supervisord runs
as root. Only then does it drop to `www-data` (uid 33), uwsgi via `uid =` and the huey worker via
supervisord's `user=`. `restricted` forbids a root start, so the namespace enforces `baseline`, and
the container drops every capability except `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETUID`,
`SETGID` and `KILL` (supervisord stopping its www-data worker). Every apply prints a `restricted`
warning; that is expected and shows the remaining gap.

### The data

`secretkey.txt` is Django's `SECRET_KEY`. If a new one is generated, every login session breaks,
so the PVC must carry the original. The startup log says `Secret key file already exists` when it
does. The PVC is a directory under `/var/lib/k8s-data` with reclaim policy `Retain`, so deleting
the PVC or namespace keeps it on disk.

**Backup / restore:** copy with the app stopped so SQLite has checkpointed its WAL:

```bash
kubectl -n linkding scale deploy/linkding --replicas=0
# back up: stream the PVC out through a pod that mounts it, e.g. the seed pod below with
#   kubectl -n linkding exec linkding-seed -- tar -cf - -C /data . > linkding-$(date +%F).tar
kubectl -n linkding scale deploy/linkding --replicas=1
```

**How it was migrated** (and how to restore a tar into an empty PVC): a temporary pod running
the linkding image with `sleep infinity`, with the PVC mounted at `/data`. Running the real image
also pre-pulled it, so the cutover itself took seconds. Then:

```bash
tar -C data -cf - . | kubectl -n linkding exec -i linkding-seed -- tar -xpf - --numeric-owner -C /data
```

The migration was rehearsed first on a hot copy at `.241` while Compose still served `.15`, and
compared row counts in both databases before the real cold copy.
