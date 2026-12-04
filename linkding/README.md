# Linkding

Self-hosted bookmark manager, running via Docker Compose.

- **Container:** `linkding`
- **Port:** `9090` on the host — reach it at `http://<host-ip>:9090` (no reverse proxy at the
  moment; one returns with the planned Kubernetes migration)
- **Data:** `./data`, a bind mount holding the SQLite database and uploads

## How to run

```bash
cp .env.example .env      # set the initial superuser credentials
docker network create homelab || true
docker compose up -d
```

## Caveats

- **`data/` is the entire application state** and is gitignored. Backing up Linkding means copying
  that directory — there is nothing else to save.
- It is a bind mount rather than a named volume on purpose: named volumes live under
  `/var/lib/docker`, which on this host is its own LVM volume (`vg0-var`) shared with every image
  and build cache.
  Bind-mounting to `/home` keeps the data off it.
- The superuser variables in `.env` only take effect on **first** start, when the database is
  created. Changing them later does nothing — use the Linkding UI to change the password.
