"""Prometheus exporter: how good is the network line to each Minecraft player?

For every Minecraft server pod on this node it asks the kernel for the TCP statistics of each
player's connection (what `ss -ti` prints). Run by the DaemonSet in ../k8s/host-agents.yaml.

How it sees into another pod:
  - hostPID lets it find the server's java process in /proc.
  - A socket belongs to the network namespace it was created in, for good. So a short-lived thread
    enters the pod's namespace, opens one netlink socket there and ends; that socket keeps
    answering for that pod, and this process never leaves its own namespace.
  - /proc/<pid>/root is the server's filesystem, which is where its log is read. The log's
    "logged in" line ties a player's name to an IP and port, and those to a connection.

Players are labelled by name, never by IP. A connection that never logged in (port scanners, server
list pings) gets no series. Standard library only.
"""
import glob
import gzip
import http.server
import ipaddress
import os
import re
import socket
import struct
import threading

PORT = 9750
NETLINK_SOCK_DIAG = 4
SOCK_DIAG_BY_FAMILY = 20
NLM_F_REQUEST_DUMP = 0x301
NLMSG_ERROR, NLMSG_DONE = 2, 3
INET_DIAG_INFO = 2
TCP_ESTABLISHED = 1

# Anchored on the logger name, so a chat message can't imitate it.
LOGIN = re.compile(r"^\[[^\]]+\] \[[^\]]+\] \[[^\]]*PlayerList/?\]: "
                   r"(\w{1,16})\[/(\S+)\] logged in with entity id ")

METRICS = [  # name, type, help, key in parse_tcp_info's result
    ("mc_player_rtt_seconds", "gauge", "Smoothed round-trip time to the player.", "rtt"),
    ("mc_player_unsent_bytes", "gauge",
     "Data queued in the kernel that the line has not taken yet.", "unsent"),
    ("mc_player_sent_bytes_total", "counter",
     "Bytes sent on this connection, re-sent ones included.", "sent"),
    ("mc_player_retrans_bytes_total", "counter",
     "Bytes sent again because they were lost.", "retrans"),
]


def parse_address(text):
    """'1.2.3.4:5' or '[2001:db8::1]:5' -> (ip, port). IPv4-mapped IPv6 becomes plain IPv4."""
    host, port = text.rsplit(":", 1)
    ip = ipaddress.ip_address(host.strip("[]").split("%")[0])
    return getattr(ip, "ipv4_mapped", None) or ip, int(port)


def parse_login(line):
    match = LOGIN.match(line)
    if not match:
        return None
    try:
        return match[1], parse_address(match[2])
    except ValueError:
        return None


def parse_tcp_info(info):
    """Fields of the kernel's struct tcp_info (include/uapi/linux/tcp.h); offsets are stable ABI."""
    return {
        "rtt": struct.unpack_from("=I", info, 68)[0] / 1e6,
        "unsent": struct.unpack_from("=I", info, 144)[0],
        "sent": struct.unpack_from("=Q", info, 200)[0],
        "retrans": struct.unpack_from("=Q", info, 208)[0],
    }


def established(sock):
    """{(peer ip, peer port): stats} for every established TCP connection in sock's namespace."""
    found = {}
    for family in (socket.AF_INET, socket.AF_INET6):
        request = struct.pack("=BBBxI48x", family, socket.IPPROTO_TCP,
                              1 << (INET_DIAG_INFO - 1), 1 << TCP_ESTABLISHED)
        header = struct.pack("=IHHII", 16 + len(request), SOCK_DIAG_BY_FAMILY,
                             NLM_F_REQUEST_DUMP, 1, 0)
        sock.send(header + request)
        done = False
        while not done:
            data = sock.recv(1 << 18)
            while len(data) >= 16:
                length, kind = struct.unpack_from("=IH", data)
                if kind == NLMSG_DONE:
                    done = True
                    break
                if kind == NLMSG_ERROR:
                    raise OSError(-struct.unpack_from("=i", data, 16)[0], "sock_diag failed")
                peer, stats = parse_diag(data[16:length])
                if stats:
                    found[peer] = stats
                data = data[(length + 3) & ~3:]
    return found


def parse_diag(msg):
    """One struct inet_diag_msg (72 bytes) followed by its attributes."""
    port = struct.unpack_from("!H", msg, 6)[0]
    raw = msg[24:28] if msg[0] == socket.AF_INET else msg[24:40]
    ip = ipaddress.ip_address(raw)
    peer = getattr(ip, "ipv4_mapped", None) or ip, port
    at = 72
    while at + 4 <= len(msg):
        length, kind = struct.unpack_from("=HH", msg, at)
        if length < 4:
            break
        if kind == INET_DIAG_INFO and length - 4 >= 216:
            return peer, parse_tcp_info(msg[at + 4:at + length])
        at += (length + 3) & ~3
    return peer, None


def socket_in_namespace(pid):
    """A netlink socket that lives in pid's network namespace (see the module docstring)."""
    result = []

    def work():
        try:
            fd = os.open(f"/proc/{pid}/ns/net", os.O_RDONLY)
            try:
                os.setns(fd, os.CLONE_NEWNET)  # this thread only
            finally:
                os.close(fd)
            sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_SOCK_DIAG)
            sock.settimeout(2)
            result.append(sock)
        except OSError as error:
            result.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    if isinstance(result[0], OSError):
        raise result[0]
    return result[0]


class Server:
    """One running Minecraft server: its socket, its log, and who is on which connection."""

    def __init__(self, pid):
        with open(f"/proc/{pid}/root/etc/hostname") as f:
            self.instance_id = f.read().strip().removeprefix("mc-")  # as in ghms_instance_info
        self.logs = f"/proc/{pid}/root/data/logs"
        self.players = {}  # name -> (ip, port) of the latest login
        self.partial = ""  # the end of the log, if a line was only half written
        # The log rolls over at midnight. A player who joined before that is in a rotated file.
        rotated = sorted(glob.glob(f"{self.logs}/20*.log.gz"), key=os.path.getmtime)
        for path in rotated[-2:]:
            try:
                with gzip.open(path, "rt", errors="replace") as f:
                    self.learn(f)
            except (EOFError, gzip.BadGzipFile):
                pass  # cut short by a crash
        self.log = self.open_log()
        self.read_new_lines()
        self.sock = socket_in_namespace(pid)

    def open_log(self):
        return open(f"{self.logs}/latest.log", errors="replace")

    def learn(self, lines):
        for line in lines:
            login = parse_login(line)
            if login:
                self.players[login[0]] = login[1]

    def read_new_lines(self):
        *lines, self.partial = (self.partial + self.log.read()).split("\n")
        self.learn(lines)

    def follow_log(self):
        self.read_new_lines()
        try:
            now = os.stat(f"{self.logs}/latest.log")
        except FileNotFoundError:
            return  # mid-rollover; look again next time
        if now.st_ino != os.fstat(self.log.fileno()).st_ino or now.st_size < self.log.tell():
            self.log.close()
            self.log, self.partial = self.open_log(), ""
            self.read_new_lines()

    def collect(self):
        # Connections first: a login is logged after its connection exists, so any name read
        # below belongs to a connection that is already in the snapshot.
        connections = established(self.sock)
        self.follow_log()
        return {name: connections[peer] for name, peer in self.players.items()
                if peer in connections}

    def close(self):
        self.sock.close()
        self.log.close()


def minecraft_pids():
    """{(network namespace, pid): pid} of java processes in pods that have a Minecraft log."""
    found = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/comm") as f:
                if f.read().strip() != "java":
                    continue
            with open(f"/proc/{entry}/cgroup") as f:
                if "kubepods" not in f.read():
                    continue
            os.stat(f"/proc/{entry}/root/data/logs/latest.log")
            found[os.stat(f"/proc/{entry}/ns/net").st_ino] = int(entry)
        except (FileNotFoundError, ProcessLookupError):
            continue  # exited while we looked, or not a Minecraft server
    return {(netns, pid): pid for netns, pid in found.items()}


class Collector:
    def __init__(self):
        self.servers = {}
        self.lock = threading.Lock()

    def scrape(self):
        with self.lock:
            running = minecraft_pids()
            for key in set(self.servers) - set(running):
                self.servers.pop(key).close()
            for key, pid in running.items():
                if key not in self.servers:
                    try:
                        self.servers[key] = Server(pid)
                    except (FileNotFoundError, ProcessLookupError):
                        continue
            stats = {}
            for key, server in list(self.servers.items()):
                try:
                    stats[server.instance_id] = server.collect()
                except Exception:
                    # Start clean next time: a half-read answer would garble the next one.
                    self.servers.pop(key).close()
                    raise
            return render(stats)


def render(servers):
    out = ["# HELP mc_net_exporter_servers Minecraft servers being watched.",
           "# TYPE mc_net_exporter_servers gauge",
           f"mc_net_exporter_servers {len(servers)}"]
    for metric, kind, text, key in METRICS:
        out += [f"# HELP {metric} {text}", f"# TYPE {metric} {kind}"]
        for instance_id, players in sorted(servers.items()):
            for player, stats in sorted(players.items()):
                out.append(f'{metric}{{instance_id="{instance_id}",player="{player}"}} {stats[key]}')
    return "\n".join(out) + "\n"


class Handler(http.server.BaseHTTPRequestHandler):
    collector = Collector()
    timeout = 10

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, "ok\n")
        if self.path != "/metrics":
            return self.reply(404, "see /metrics\n")
        try:
            self.reply(200, self.collector.scrape())
        except Exception as error:  # fail the scrape: up=0 and TargetDown, not silent zeros
            print(f"scrape failed: {error!r}", flush=True)
            self.reply(500, "scrape failed, see the pod's log\n")

    def reply(self, status, body):
        body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # one line per scrape is noise


if __name__ == "__main__":
    print(f"listening on :{PORT}", flush=True)
    http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
