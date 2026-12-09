# Tailscale: reaching the homelab from anywhere

**In one sentence:** my own devices (PC, phone) get a private, encrypted tunnel home from any
network, so `https://*.internal`, the game servers and SSH work the same as on the LAN. Nothing is
opened to the public internet.

Think of it as a members-only club. Every device logs in with my account and becomes a member, and
the Tailscale admin page is the club office where I approve things. The tunnel itself is
**WireGuard**, end-to-end encrypted. Tailscale only introduces the devices to each other and
never sees what goes through.

| | |
|---|---|
| Runs on | the **host** (apt package `tailscale`, systemd unit `tailscaled`), not in the cluster |
| Role | **subnet router**: forwards tailnet traffic to the homelab's LAN addresses |
| Advertised routes | `192.168.1.15/32` (host + game server hostPorts), `192.168.1.240/29` + `192.168.1.248/31` (the MetalLB pool `.240–.249`) |
| DNS for clients | Split DNS in the admin page: domain `internal` → nameserver `192.168.1.244` (AdGuard) |
| Host's own DNS | **untouched** (`--accept-dns=false`) |
| Key expiry | disabled for the host |

## Why it's wired this way

- **No port forwarding, works behind CGNAT.** The ISP may share one public IP between many homes,
  so nothing at home can be reached from outside. Tailscale connects outwards and punches through
  NAT. If UDP is blocked it relays over HTTPS (443).
- **On the host, not in Kubernetes.** The way in has to work when the cluster is broken, which is
  exactly when I need it. This is the same reason the host doesn't use AdGuard.
- **Narrow routes, not `192.168.1.0/24`.** Most other home networks also use `192.168.1.x`. Two
  identical `/24`s on one laptop would fight over the same addresses. `/32` and `/29` are more
  specific, so they win the routing decision for the homelab's addresses and leave the visited
  LAN alone. A new MetalLB address outside `.240–.249` needs a new route here.
- **`--accept-dns=false` on the host.** Without it, Tailscale rewrites `/etc/resolv.conf` and
  the host would start depending on AdGuard (via split DNS). Clients still get split DNS.
- **SNAT left on (the default).** Incoming tailnet traffic leaves the host with the source address
  `192.168.1.15`, so replies come back without a route on the router. Side effect: AdGuard's
  query log shows remote lookups as `.15`.
- **Key expiry disabled on the host.** Device keys expire after about 180 days by default. A
  headless server would silently drop off the tailnet while I'm away.

## Setup (what was done, to repeat after a reinstall)

```bash
curl -fsSL https://pkgs.tailscale.com/stable/debian/trixie.noarmor.gpg \
  | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/debian/trixie.tailscale-keyring.list \
  | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update && sudo apt-get install -y tailscale
sudo tailscale up --advertise-routes=192.168.1.15/32,192.168.1.240/29,192.168.1.248/31 --accept-dns=false
```

Then in the admin page (`login.tailscale.com/admin`):

1. Machines → the host → ⋯ → **Edit route settings** → tick all three → Save. Advertising only
   *offers* the routes. Approval is a second step, so a device can't take over traffic just by
   announcing addresses.
2. Same row → ⋯ → **Disable key expiry**.
3. DNS → Nameservers → Add nameserver → Custom → `192.168.1.244`, **Restrict to domain** `internal`.
4. A reinstall gives the host a **new identity**. Remove the old, offline entry for this machine.

Each client device also has to trust the home CA (`homelab-ca`), the same as on the LAN.

## Day to day

- **Add a device:** install the Tailscale app and log in with the same account. Phones and Windows
  accept subnet routes by default. On a Linux client, run `tailscale up --accept-routes`.
- **Remove a device:** admin page → Machines → ⋯ → Remove.
- **Check:** `tailscale status` lists devices. `tailscale netcheck` shows whether connections are
  direct or relayed. `tailscale status --json` → `Self.PrimaryRoutes` shows the routes are approved
  and active.
- **Escape hatch:** `sudo tailscale down` cuts remote access at once, and the LAN is unaffected.

## Traps

- **Opened the wrong machine's route settings and saw "does not expose any routes":** that was
  the pre-reinstall entry. The routes live on the current host entry.
- **`*.internal` doesn't resolve remotely while the IP works:** same causes as on the LAN (Android
  Private DNS set to a provider hostname, Chrome "secure DNS" with a named provider, a local
  dnscrypt-proxy). See `../adguard/README.md`.
- **Funnel** (Tailscale publishing a service to the public internet) is allowed by the tailnet
  policy from an old experiment but is **not used**: `tailscale funnel status` → `No serve config`.
  Never enable it on this host.
- Tailscale adds its own firewall chains next to kube-proxy's and Flannel's. No conflict was seen
  (pod CIDR `10.244.0.0/16`, Service CIDR `10.96.0.0/12`, tailnet `100.64.0.0/10` don't
  overlap), but it's the first suspect if forwarding breaks after an upgrade.

## Verified (2026-12-09)

On a phone on mobile data with Wi-Fi off, `https://grafana.internal` loaded with a trusted
certificate, with no change to the router.
