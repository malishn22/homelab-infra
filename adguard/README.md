# AdGuard Home: the LAN's phone book (DNS)

**In one sentence:** when a device asks "where is `grafana.internal`?", AdGuard answers "at the
front door, `192.168.1.240`". For every other name it asks Google/Cloudflare over an encrypted
connection (DNS-over-HTTPS), so the ISP can neither read nor block lookups (Discord works LAN-wide).

| | |
|---|---|
| DNS address | **`192.168.1.244`** port 53 (UDP + TCP), MetalLB |
| Web page | **`https://dns.internal`**, user `admin` (password in your password manager) |
| The one rule | `*.internal → 192.168.1.240` (the Traefik Gateway). A new app needs **no** DNS change, only an HTTPRoute and its name in `infra/k8s/gateway/certificate.yaml` |
| Upstream | `https://dns.google/dns-query`, `https://cloudflare-dns.com/dns-query` |
| Ad blocking | The default *AdGuard DNS filter* is on. Turn it off in the web page (Filters) if a site breaks |

Runs on Kubernetes (`k8s/adguard.yaml`, kustomization at this directory's root):

```bash
kubectl apply --server-side -k infra/adguard/
```

## The honest catch, and the escape hatch

Once the router hands this address to every device, **if AdGuard is down, the whole house loses
names, and so the internet**. Guard rails:

- **The server itself never uses it.** The host's `/etc/resolv.conf` (router + 8.8.8.8) and the
  cluster's CoreDNS don't depend on AdGuard, so the box can always boot and repair it.
- **Alert:** `LanDnsDown` reaches Discord after 2 minutes without a ready pod.
- **Escape hatch (about 1 minute):** in the router's LAN/DHCP settings, set DNS back to automatic (or
  `192.168.1.1`). Devices pick it up when they renew their lease; toggling Wi-Fi forces it.
- **Rolled out canary-first:** two devices set by hand for a day or two, then the router.

## Config: who owns `AdGuardHome.yaml`

AdGuard **rewrites its own config file** whenever you change something in its web page. So
`AdGuardHome.seed.yaml` is only a starter: the initContainer copies it into the PVC **only if no
config exists yet**, filling in the admin password hash. After that the PVC copy is the live one,
and editing the seed does nothing until the PVC is wiped. The nightly backup (`scripts/k8s-backup.sh`)
includes the PVC.

The seed came from AdGuard v1.0.1's own setup wizard (schema 35). Its header lists every change
from the defaults. Two matter for understanding it:

- **Port 5353 inside, 53 outside.** Ports below 1024 normally need root. The Service maps 53 → 5353,
  like a receptionist forwarding the main line to an extension, so AdGuard runs unprivileged.
- **Rate limit per device (/32), 100/s.** The default counts the whole `/24` (the entire LAN) as
  one client at 20/s, which would throttle everybody at once on a busy evening.

### Admin password

Stored only as a bcrypt hash (one-way) in Secret `adguard-admin`. It is used on the **first
start only**. To change it later, use the web page, or replace the `users:` hash in the PVC's config.

```bash
read -rsp 'AdGuard admin password: ' P && echo && H=$(printf '%s' "$P" | docker run -i --rm \
  --log-driver none httpd:2.4-alpine htpasswd -niB admin | cut -d: -f2 | tr -d '\r\n') && \
  kubectl -n adguard create secret generic adguard-admin --from-literal=password-hash="$H"; unset P H
```

## Traps

- **A device can skip AdGuard even with the right DNS setting.** Symptom: `NXDOMAIN` /
  `ERR_NAME_NOT_RESOLVED` for `*.internal` while `nslookup grafana.internal 192.168.1.244` works.
  Found in the 2026-12-07 canary:
  - **A local DNS tool on Windows** (dnscrypt-proxy from SplitWire-Turkey). `nslookup` shows
    `Server: 127.0.0.1`. The ISP only blocks Discord by DNS, so AdGuard replaces it: uninstall it.
  - **Android Private DNS set to a provider hostname** (dns.google and similar) sends every lookup
    there. *Automatic* or *Off* works: Automatic tries encrypted DNS to `.244`, then falls back to plain.
  - **Chrome "Use secure DNS" set to a named provider** does the same inside the browser.
  - These devices still browse fine; they just don't see `.internal` names. AdGuard's **Query Log**
    shows whether a device's IP is asking at all.
- **`Operation not permitted` at start:** the image's binary carries the file capability
  `cap_net_bind_service=eip`. With `capabilities.drop: [ALL]` the kernel refuses to even execute
  it. The fix is `add: [NET_BIND_SERVICE]` (allowed by `restricted` Pod Security), even though on
  :5353 it is never used.
- **`externalTrafficPolicy: Local`** keeps the real client address, so the query log shows which
  device asked. The price: `.244` is announced only once the pod is Ready (about a minute after a restart).
- **Ping never answers on a MetalLB address.** Test with `dig @192.168.1.244 grafana.internal`.
- **Don't use `.local`** for names: Apple devices and printers use it for mDNS.

## Check it

```bash
dig +short @192.168.1.244 grafana.internal     # 192.168.1.240
dig +short @192.168.1.244 discord.com          # a real Cloudflare address
dig +short @192.168.1.1   discord.com          # the ISP's block page address, for comparison
```
