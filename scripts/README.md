# Host scripts

| Script | Runs from | What |
|---|---|---|
| `docker-cleanup.sh` | `docker-cleanup.timer`, Sun 04:00, as `mali` | Scoped Docker prune (unused images and build cache older than 7 days, stopped containers). Logs to `docker-cleanup.log`. |
| `k8s-backup.sh` + `sqlite-backup.py` | `k8s-backup.timer`, daily 03:30, as root | Nightly backup of the cluster's data into a local restic repository. Logs to the journal. |

## k8s-backup: the nightly backup

### What's in a snapshot

| Part | How it's taken | Why that way |
|---|---|---|
| spotify Postgres | `pg_dumpall` inside `postgres-0` | Copying a live data directory gives a broken copy; a dump is consistent |
| App PVCs (linkding, bgl, Grafana, Alertmanager, spotify token cache and exports) | copied; every SQLite file replaced by an online-backup copy (`sqlite-backup.py`) | `cp` of a live SQLite file can catch it mid-write, and in WAL mode the newest changes live in `-wal`, not the main file (bgl's `bot.db` was 3 weeks behind its WAL on 2026-12-07) |
| etcd snapshot | `etcdctl snapshot save` in the etcd static pod | Every cluster object: Deployments, PV bindings, Secrets |
| Secrets as YAML | `kubectl get secrets -A -o yaml` | The hand-made ones aren't in git; readable without restoring etcd |
| `/etc` | files | kubeadm config, `/etc/kubernetes/pki`, CRI-O, fstab, crypttab, systemd units |
| `~/homelab` | files | Every `.env`, `discord_url`, `config.json`: the Secret sources |

**Not included:** Prometheus and Loki (history only, ~2.4 G, rebuilds itself), and the **GHMS worlds**
(58 G, too big for a local repository on `/home`). Those wait for the off-box target.

The SQLite helper runs **as the database file's owner** (`setpriv`), so an `-shm` file SQLite
touches keeps the app's uid. Root passes the helper on stdin, because that uid can't read
`/home/mali`. Every copy passes `PRAGMA integrity_check` before it is saved.

### Where things are

| What | Where |
|---|---|
| Repository | `~/homelab/backups/restic` (encrypted, owned `root:mali`, group-readable so it can be copied as `mali`) |
| Password | `/etc/homelab-backup/restic-password` (root, 600). **Also keep a copy off-box** (a password manager). Without it the repository is unreadable, and a dead disk takes this copy with it. |
| Retention | 7 daily + 4 weekly snapshots, pruned after each run, then `restic check` |
| Alerts | The script writes `homelab_backup_*` metrics to `/var/lib/node_exporter/textfile/`, published by node-exporter's textfile collector. `HomelabBackupFailed` fires on a failed run; `HomelabBackupStale` fires on no success in 26 h, which also catches a timer that never ran. |

**This is a local repository on the same NVMe.** It protects against deleted or corrupted data and
a botched change, **not** against the disk dying. Until an off-box target exists, copy it to the
PC now and then (it's encrypted, so the copy is safe to keep anywhere):

```bash
# from the PC
scp -r mali@192.168.1.15:homelab/backups/restic <backup folder on the PC>
```

### Install (once)

```bash
sudo apt install restic
sudo install -d -m 700 /etc/homelab-backup
sudo sh -c 'umask 077; head -c 32 /dev/urandom | base64 > /etc/homelab-backup/restic-password'
sudo restic init --repo ~/homelab/backups/restic --password-file /etc/homelab-backup/restic-password
sudo chgrp -R mali ~/homelab/backups/restic
sudo find ~/homelab/backups/restic -type d -exec chmod g+rxs {} +   # setgid: new files keep group mali
sudo cp scripts/systemd/k8s-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now k8s-backup.timer
```

### Day to day

```bash
systemctl list-timers k8s-backup.timer       # last and next run
journalctl -u k8s-backup -n 50               # the last run's output (sudo, or be in group adm)
sudo systemctl start k8s-backup              # run one now; waits until it finishes
alias rr='sudo restic -r ~/homelab/backups/restic --password-file /etc/homelab-backup/restic-password'
rr snapshots                                 # list them
```

### Restore

Always restore into a scratch directory first, never over live data:

```bash
rr restore latest --target /tmp/r --include /var/lib/homelab-backup/staging
# everything is under /tmp/r/var/lib/homelab-backup/staging/{postgres,pvc,etcd,k8s}
```

**SQLite app (linkding, bgl, Grafana).** Scale the app to 0, replace the files in its PVC directory,
fix the owner, scale back up:

```bash
kubectl -n linkding scale deploy/linkding --replicas=0
D=$(ls -d /var/lib/k8s-data/*_linkding_linkding-data)
sudo rm -f "$D"/db.sqlite3-wal "$D"/db.sqlite3-shm    # a stale WAL would be replayed over the restored file
sudo cp /tmp/r/var/lib/homelab-backup/staging/pvc/linkding_linkding-data/db.sqlite3 "$D"/
sudo chown 33:33 "$D"/db.sqlite3                      # the owner the app runs as: check ls -ln first
kubectl -n linkding scale deploy/linkding --replicas=1
```

**spotify Postgres.** Into a fresh, empty database (a new PVC). One "role already exists" error is expected:

```bash
kubectl -n spotify-archiver exec -i postgres-0 -c postgres -- \
  sh -c 'psql -U "$POSTGRES_USER" -d postgres' < /tmp/r/.../postgres/spotify-archiver.sql
```

**One Secret.** Take it from `k8s/secrets.yaml`, strip `resourceVersion`, `uid` and
`creationTimestamp`, then `kubectl apply -f`.

**The whole cluster (rebuilt host).** Restore `/etc/kubernetes` from the `/etc` snapshot (it holds
the PKI, so certificates and kubeconfigs stay valid), then restore etcd from the snapshot **before**
`kubeadm init` starts it:

```bash
sudo etcdutl snapshot restore snapshot.db --data-dir /var/lib/etcd
```

Then `kubeadm init --ignore-preflight-errors=DirAvailable--var-lib-etcd` with the config from
`infra/k8s/`, and copy the PVC directories back into `/var/lib/k8s-data/` under the names the
restored PVs expect (`kubectl get pv -o custom-columns=PATH:.spec.hostPath.path`).

**Tested 2026-12-07:** restored snapshot 1. Every SQLite copy passed `integrity_check` with live
row counts (bgl 82 including its WAL-only rows). The Postgres dump loaded into a throwaway
`postgres` container and all 10 tables matched live counts exactly. The etcd snapshot reported 855
keys. Repeat the restore test now and then; a backup nobody has restored is a hope, not a backup.
