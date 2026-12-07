#!/usr/bin/env bash
# Nightly backup of the Kubernetes cluster's state into a local, encrypted restic repository.
# Runs as root from k8s-backup.timer. See scripts/README.md for restore steps.
#
# What goes in, and how each part is made consistent:
#   - spotify Postgres: pg_dumpall inside postgres-0 (a dump, never a copy of a live data dir)
#   - app PVCs: copied, with every SQLite file replaced by an online-backup copy (sqlite-backup.py)
#   - etcd snapshot: the whole cluster's objects (Deployments, PVC bindings, Secrets...)
#   - Secrets as YAML: the hand-made ones are not in git (readable, the repo is encrypted)
#   - /etc (kubeadm config, PKI, CRI-O, fstab, crypttab, systemd units) and ~/homelab (.env files)
# Left out: Prometheus and Loki (history only, 2.4 G), and GHMS worlds (58 G, too big for /home).
#
# Result goes to node-exporter's textfile collector; alerts HomelabBackupFailed/Stale read it.
set -euo pipefail
umask 077

REPO=/home/mali/homelab/backups/restic
PASSWORD_FILE=/etc/homelab-backup/restic-password
STAGING=/var/lib/homelab-backup/staging
PVC_ROOT=/var/lib/k8s-data
TEXTFILE_DIR=/var/lib/node_exporter/textfile
HERE=$(dirname "$(readlink -f "$0")")

export KUBECONFIG=/etc/kubernetes/admin.conf
export RESTIC_REPOSITORY=$REPO RESTIC_PASSWORD_FILE=$PASSWORD_FILE

# PVCs not worth backing up (history that rebuilds itself) or handled by a dump instead.
SKIP_CLAIMS='_monitoring_prometheus-data$|_monitoring_loki-data$|_spotify-archiver_data-postgres-0$'

log() { echo "[$(date '+%F %T')] $*"; }

# --- metrics for node-exporter's textfile collector --------------------------------------------
# Written to a temp file and renamed, so node-exporter never reads a half-written file.
write_metrics() {
  local ok=$1 now prev_success repo_bytes tmp
  now=$(date +%s)
  prev_success=$(awk '/^homelab_backup_last_success_timestamp_seconds /{print $2}' \
    "$TEXTFILE_DIR/homelab_backup.prom" 2>/dev/null || true)
  if [[ $ok == 1 ]]; then prev_success=$now; fi
  repo_bytes=$(du -sb "$REPO" 2>/dev/null | cut -f1 || echo 0)
  # Both levels 755: umask 077 would make the parent root-only, and node-exporter runs as nobody.
  mkdir -p "$TEXTFILE_DIR" && chmod 755 "${TEXTFILE_DIR%/*}" "$TEXTFILE_DIR"
  tmp=$(mktemp "$TEXTFILE_DIR/.homelab_backup.XXXXXX")
  cat > "$tmp" <<EOF
# HELP homelab_backup_last_run_success 1 if the last nightly backup succeeded, 0 if it failed.
# TYPE homelab_backup_last_run_success gauge
homelab_backup_last_run_success $ok
# HELP homelab_backup_last_run_timestamp_seconds When the last nightly backup finished.
# TYPE homelab_backup_last_run_timestamp_seconds gauge
homelab_backup_last_run_timestamp_seconds $now
# HELP homelab_backup_last_success_timestamp_seconds When a nightly backup last succeeded.
# TYPE homelab_backup_last_success_timestamp_seconds gauge
homelab_backup_last_success_timestamp_seconds ${prev_success:-0}
# HELP homelab_backup_repo_bytes Size of the local restic repository.
# TYPE homelab_backup_repo_bytes gauge
homelab_backup_repo_bytes ${repo_bytes:-0}
EOF
  chmod 644 "$tmp" && mv "$tmp" "$TEXTFILE_DIR/homelab_backup.prom"
}

finish() {
  local rc=$?
  rm -rf "$STAGING"            # plaintext dumps and Secrets: never leave them lying around
  write_metrics "$([[ $rc == 0 ]] && echo 1 || echo 0)"
  if [[ $rc == 0 ]]; then log "backup OK"; else log "backup FAILED (exit $rc)"; fi
}
trap finish EXIT

rm -rf "$STAGING" && mkdir -p "$STAGING"/{postgres,pvc,etcd,k8s}

# --- 1. Postgres -----------------------------------------------------------------------------
log "pg_dumpall spotify-archiver/postgres-0"
kubectl -n spotify-archiver exec postgres-0 -c postgres -- \
  sh -c 'pg_dumpall -U "$POSTGRES_USER"' > "$STAGING/postgres/spotify-archiver.sql"
grep -q 'PostgreSQL database cluster dump complete' "$STAGING/postgres/spotify-archiver.sql"

# --- 2. App PVCs, with consistent SQLite copies ----------------------------------------------
for src in "$PVC_ROOT"/pvc-*; do
  name=${src##*/}
  [[ $name =~ $SKIP_CLAIMS ]] && continue
  dst="$STAGING/pvc/${name#pvc-*_}"            # <namespace>_<claim>, stable across PV recreation
  log "copy PVC $dst"
  cp -a "$src/." "$dst/"
  # Replace every SQLite database (found by its 16-byte header, whatever its name).
  while IFS= read -r -d '' f; do
    [[ $(head -c 15 "$f" | tr -d '\0') == 'SQLite format 3' ]] || continue   # tr: binary files
    rel=${f#"$src"/}
    log "  sqlite online backup: $rel"
    # Root opens the helper and passes it on stdin: the app's uid can't read /home/mali, and an
    # already-open file descriptor survives the uid switch (permissions are checked at open()).
    setpriv --reuid="$(stat -c %u "$f")" --regid="$(stat -c %g "$f")" --clear-groups \
      python3 -I - "$f" < "$HERE/sqlite-backup.py" > "$dst/$rel"
    rm -f "$dst/$rel"-wal "$dst/$rel"-shm "$dst/$rel"-journal
  done < <(find "$src" -type f ! -name '*-wal' ! -name '*-shm' ! -name '*-journal' -size +0 -print0)
done

# --- 3. etcd snapshot --------------------------------------------------------------------------
# etcdctl runs inside the etcd static pod; /var/lib/etcd is a hostPath, so the file lands on the host.
etcd_pod=$(kubectl -n kube-system get pod -l component=etcd -o name | head -1)
log "etcd snapshot via $etcd_pod"
kubectl -n kube-system exec "$etcd_pod" -- etcdctl --endpoints=https://127.0.0.1:2379 \
  --cacert=/etc/kubernetes/pki/etcd/ca.crt \
  --cert=/etc/kubernetes/pki/etcd/healthcheck-client.crt \
  --key=/etc/kubernetes/pki/etcd/healthcheck-client.key \
  snapshot save /var/lib/etcd/homelab-backup.db >/dev/null
kubectl -n kube-system exec "$etcd_pod" -- etcdutl snapshot status /var/lib/etcd/homelab-backup.db -w table
mv /var/lib/etcd/homelab-backup.db "$STAGING/etcd/snapshot.db"

# --- 4. Secrets, readable without restoring etcd -----------------------------------------------
kubectl get secrets -A -o yaml > "$STAGING/k8s/secrets.yaml"

# --- 5. restic ---------------------------------------------------------------------------------
log "restic backup"
restic backup --tag nightly --one-file-system \
  "$STAGING" /etc /home/mali/homelab \
  --exclude /home/mali/homelab/apps/ghms/backend/data \
  --exclude "$REPO"
log "restic forget/prune (keep 7 daily, 4 weekly)"
restic forget --tag nightly --keep-daily 7 --keep-weekly 4 --prune
restic check
