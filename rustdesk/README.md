# RustDesk server: the switchboard for remote control

**In one sentence:** my devices find and control each other with the [RustDesk](https://rustdesk.com)
app, through this server instead of RustDesk's public ones. LAN and Tailscale only.

| Part | Job | Port on `192.168.1.241` |
|---|---|---|
| `hbbs` | The phone book: devices register, and look each other up by ID | 21115/tcp, 21116/tcp+udp |
| `hbbr` | The relay: carries the session when two devices can't connect directly | 21117/tcp |

Devices are set up by the hub (`https://remote.internal`, `homelab-apps/remote-hub/`), not by hand.

## Why it's wired this way

- **An IP, not a name.** AdGuard sends every `*.internal` name to Traefik, which doesn't carry these
  ports. The IP also works when AdGuard is down, and is inside Tailscale's advertised routes.
- **`externalTrafficPolicy: Local`.** `hbbs` introduces devices by the address it sees. With the
  default policy every device would show up with the same cluster-internal address.
- **`-k _` on both programs.** Only devices that have our public key get in. `hbbr` doesn't check it
  by default.
- **The key is a Secret, not a file on the PVC.** Each program creates its own key if it finds none,
  so on a first start they could end up with different ones.
- **Alert:** `RemoteAccessDown` reaches Discord after 5 minutes without a ready pod here, in the hub or
  in the waker.
- **Left out:** 21114 (Pro only) and 21118-21119 (web client).

## The key: back it up

The Secret `rustdesk-key` is the server's identity. If it's lost, every device has to be set up again.
The nightly backup includes it (all Secrets, `../scripts/README.md`), but that repository is on this
box's own disk. For a copy off the box, in a password manager, run this on another computer, then paste:

```powershell
ssh mali@192.168.1.15 "kubectl -n rustdesk get secret rustdesk-key -o jsonpath={.data.id_ed25519} | base64 -d" | Set-Clipboard
```

That one line is enough: its second half is the public key. Restore:

```bash
read -rsp 'Saved key: ' K && echo && kubectl -n rustdesk create secret generic rustdesk-key \
  --from-literal=id_ed25519="$K" \
  --from-literal=id_ed25519.pub="$(printf %s "$K" | base64 -d | tail -c 32 | base64)"; unset K
kubectl -n rustdesk rollout restart deploy/rustdesk
```

The PVC holds only the list of registered IDs. Devices register again by themselves if it's lost.

## Day to day

```bash
kubectl apply --server-side -f infra/rustdesk/k8s/rustdesk.yaml
kubectl -n rustdesk logs deploy/rustdesk -c hbbs     # "invalid key" = a device with the wrong key
```

After an apply or restart, wait a few seconds: the address switches to the new pod a moment after it
is ready.
