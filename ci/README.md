# CI — self-hosted GitHub Actions runners

Seven GitHub Actions self-hosted runners run on this host, one per repository. They build and push
the `ghcr.io/malishn22/*` images that the `homelab-apps` stacks then pull.

This directory documents them. The runner installations themselves live outside the repo (they
contain credentials and a few hundred MB of vendored binaries each) and are not tracked here.

## Inventory

| Directory | Repository | systemd unit |
|---|---|---|
| `~/runners/ghms-dev` | `malishn22/ghms-dev` | `actions.runner.malishn22-ghms-dev.mali-debian.service` |
| `~/runners/spotify-archiver` | `malishn22/spotify-archiver` | `actions.runner.malishn22-spotify-archiver.mali-debian.service` |
| `~/runners/spotify-archiver-web` | `malishn22/spotify-archiver-web` | `actions.runner.malishn22-spotify-archiver-web.mali-debian.service` |
| `~/runners/discord-bot` | `malishn22/discord-bot` | `actions.runner.malishn22-discord-bot.mali-debian.service` |
| `~/runners/bgl-discord-bot` | `malishn22/bgl-discord-bot` | `actions.runner.malishn22-bgl-discord-bot.mali-debian.service` |
| `~/runners/remote-hub` | `malishn22/remote-hub` | `actions.runner.malishn22-remote-hub.mali-debian.service` |
| `~/runners/kaori-server` | `malishn22/kaori-server` | `actions.runner.malishn22-kaori-server.mali-debian.service` |

The two bot runners (added 2026-12-09) exist for the **deploy** job only: GitHub-hosted runners
can't reach the cluster, so the job that runs `kubectl set image` has to run here. Each deploy
logs in with its own scoped kubeconfig (`~/.kube/<app>-deployer.conf`), never the admin one;
see `apps/discord-bot/README.md` and `apps/bgl-discord-bot/README.md`, "Deploys".

The `remote-hub` and `kaori-server` runners (added 2026-12-16) are also for deploys only. See
`apps/remote-hub/README.md` and `apps/kaori/README.md`.

Only attach a runner to a **private** repo. On a public one, a stranger's pull request can end up
running code on this host.

All seven are **repository-level** runners (not organisation-level), all registered under the
`malishn22` account, and all share the runner name `mali-debian` — the name is only unique within
a repository, so the collision is harmless.

They run as **system** systemd units (not `--user`) executing `<runnerdir>/runsvc.sh` as user
`mali`, with `KillMode=process` so an in-flight job is not killed when the unit stops. Unit files
are in `/etc/systemd/system/`.

Labels are **not** stored on disk. These are v2-flow runners, so GitHub keeps labels server-side
and the local `.runner` file has no `labels` key. Workflows target them with the default
`runs-on: self-hosted`.

### (Re)installing a runner

They were re-created on 2026-12-04 after the bare-metal reinstall, one directory per repo (a
fourth, for `calimali-backend`, was deregistered the same day when calimali was retired)
under `~/runners/`. The unit name derives from repo + runner name, not the directory, so it is
stable across layouts. To add or rebuild one:

```bash
mkdir -p ~/runners/<repo> && tar -xzf actions-runner-linux-x64-<ver>.tar.gz -C ~/runners/<repo>
cd ~/runners/<repo>
./config.sh --url https://github.com/malishn22/<repo> --token <TOKEN> --name mali-debian --unattended --replace
sudo ./svc.sh install mali && sudo ./svc.sh start
```

The token comes from repo → Settings → Actions → Runners → *New self-hosted runner* and expires
after ~1 h. The runner's .NET runtime needs `libicu76` (and `liblttng-ust1t64`), which a minimal
Debian install lacks — `config.sh` fails with a libicu error without them. Verify the SHA-256 of
the tarball against the release notes. **Don't delete a runner on GitHub after registering it:**
the name `mali-debian` is shared, and removing "the old one" there can delete the new
registration — the service then logs `registration has been deleted from the server` and stops.

## Operating

```bash
# State of all seven
for u in ghms-dev spotify-archiver spotify-archiver-web discord-bot bgl-discord-bot remote-hub kaori-server; do
  printf '%-22s %s\n' "$u" "$(systemctl is-active actions.runner.malishn22-$u.mali-debian.service)"
done

# Restart one
sudo systemctl restart actions.runner.malishn22-ghms-dev.mali-debian.service

# Live logs (the runner's own listener, not the job) — needs sudo: mali is not in systemd-journal
sudo journalctl -u actions.runner.malishn22-ghms-dev.mali-debian.service -f

# Without sudo: is each listener connected?
for r in ~/runners/*; do printf '%-22s ' "${r##*/}"; grep -ho 'Listening for Jobs' $(ls -t $r/_diag/Runner_*.log | head -1) | tail -1; done
```

Per-job logs are not in the journal — they are files under each runner's `_diag/`:
`Runner_*.log` for the listener, `Worker_*.log` for individual jobs. The most recent `Worker_*`
timestamp is a good proxy for when that repo last ran CI.

**Nothing rotates `_diag`.** Each runner accumulates ~40 MB of 8.1 MB capped log files. Trim by age
when it bothers you; no service depends on them.

## Resource cost

Each runner directory starts at ~680 MB and grows to ~2.3 GB as self-updates pile up; each idle
listener holds ~800–950 MB resident — roughly 4.5 GB of RAM for five runners doing nothing. The
disk is on `/home` (112 G LV), so growth is untidy rather than urgent.

The pressure that matters more is `/var` (46.6 G LV holding `/var/lib/docker`). CI is a
contributor — every push builds and pulls `:latest` images, and the old layers accumulate. That is
what `../scripts/docker-cleanup.sh` exists to bound.

### Reclaiming space

The runner self-updates but never cleans up after itself. Per directory:

```bash
cd ~/runners/<repo>            # repeat for each runner directory
readlink bin                   # note the CURRENT version, e.g. bin.2.339.0
ls -d bin.* externals.*        # any OTHER version listed is superseded

rm -rf bin.<old> externals.<old>   # only versions readlink did NOT point at, ~670 MB each
rm -rf _work/_update               # self-update staging, ~673 MB
```

That takes a grown directory from ~2.3 GB back to roughly 700 MB. `_work/<repo>/` is the actual job
checkout and must stay — though for most of them it is empty, since those repos check out
fresh per run.

### Removing a runner

Never `rm -rf` a runner directory. GitHub keeps the registration server-side, leaving a ghost
runner that jobs can queue against forever. Deregister properly:

```bash
sudo ./svc.sh uninstall     # remove the systemd unit
./config.sh remove          # deregister from GitHub (needs a repo-scoped token)
```

All seven repositories are active. A runner whose `_work` checkout looks stale means "no recent
push to that repo", not "abandoned" — do not treat quiet as dead.

## The weekly prune

A systemd timer, `docker-cleanup.timer` (Sun 04:00, `Persistent=true`), starts the oneshot
`docker-cleanup.service`, which runs as `User=mali`:

```
ExecStart=/bin/sh -c '/home/mali/homelab/infra/scripts/docker-cleanup.sh >> /home/mali/homelab/infra/scripts/docker-cleanup.log 2>&1'
```

It prunes images and build cache older than 168h plus stopped containers, printing `df -h /var`
before and after. `systemctl list-timers docker-cleanup.timer` shows the last and next run, and
`Persistent=true` means a run missed while the box was off happens at the next boot. (This used to
be documented as a crontab entry that, it turned out, never existed — so before 2026-12-04 the
prune had never run automatically.)

The log is the way to tell "the prune ran and `/var` is still high" (the prune is no longer
sufficient) from "the prune never ran". Deleting it breaks nothing — the script recreates it via
`>>`.

To keep it bounded, `/etc/logrotate.d/docker-cleanup` (absolute path: logrotate runs as root and
does **not** expand `~`):

```
/home/mali/homelab/infra/scripts/docker-cleanup.log {
    monthly
    rotate 6
    missingok
    notifempty
    copytruncate
}
```

## Security notes

- `.credentials` and `.credentials_rsaparams` in each runner directory hold the registration
  keypair. Never read, copy, or commit them.
- Each `.path` file bakes in the `PATH` captured at `config.sh` time. The first three were registered from
  a VS Code remote terminal, so they include versioned `~/.vscode-server/cli/servers/Stable-<hash>/…`
  directories that go stale on the next VS Code update. Harmless, but the runner's `PATH` is not
  the login shell's; a workflow that depends on a tool installed later may not find it. Fix by
  writing a plain `PATH` into `.path` and restarting the unit. The two bot runners were
  registered with `PATH=/home/mali/.local/bin:/usr/local/bin:/usr/bin:/bin` exported first, which
  is the way to do it.
- Self-hosted runners execute workflow code directly on this host with the `mali` user's
  privileges, including Docker socket access. That is acceptable for private repositories only —
  never enable one of these for a public repo accepting outside pull requests.
