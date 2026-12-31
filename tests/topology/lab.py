"""Disposable six-node Linux dataplane lab. Run only on a fresh CI runner."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
import time
import traceback

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
OUT = REPO / "reports"
GWS = ("x1", "x2", "y1", "y2")
OUTER = {node: f"10.84.0.{i}" for i, node in enumerate(GWS, 1)}
LAN = {"x": "192.0.2", "y": "198.51.100"}
# The topology and metrics in src/config.conf, with lab-only addresses.
LINKS = [("x1", "y1", 1, 100), ("x2", "y2", 2, 300),
         ("x1", "y2", 3, 200), ("x2", "y1", 4, 200)]


def run(*args, check=True):
    proc = sp.run(args, capture_output=True, text=True, timeout=10)
    if check and proc.returncode:
        raise RuntimeError(f"{args} exited {proc.returncode}: {proc.stderr} {proc.stdout}")
    return proc.stdout.strip()


def wait_for(label, predicate, seconds=15):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(f"Timeout waiting for {label}")


def addr(side, host=10):
    return f"{LAN[side]}.{host}"


def other(side):
    return "y" if side == "x" else "x"


def vip(side):
    return "10.84.0.250" if side == "x" else "10.84.0.251"


class Lab:
    def __init__(self, root, version, scenario, results):
        self.root = root
        self.version = version
        self.scenario = scenario
        self.results = results
        self.names = {}
        self.services = {}
        self.log = OUT / f"v{version}-{scenario}"
        self.log.mkdir(exist_ok=True)

    def ns(self, node, *args, **kw):
        return run("ip", "netns", "exec", self.names[node], *args, **kw)

    def record(self, name, **data):
        row = {"version": self.version, "scenario": self.scenario, "check": name, **data}
        self.results.append(row)
        print(json.dumps(row), flush=True)

    def service(self, node, name, *args):
        with (self.log / f"{node}-{name}.log").open("w") as log:
            self.services[node, name] = sp.Popen(
                ["ip", "netns", "exec", self.names[node], *args],
                stdout=log, stderr=sp.STDOUT,
            )

    def check_services(self):
        for key, proc in self.services.items():
            if proc.poll() is not None:
                raise RuntimeError(f"{key} stopped with exit {proc.returncode}")

    def block(self, x, y, enabled):
        # Drop GRE only, in both directions. Management and VRRP stay up.
        for node, peer in ((x, y), (y, x)):
            # src/net owns filter/INPUT and removes all existing GRE rules there.
            action = ["-I", "PREROUTING", "1"] if enabled else ["-D", "PREROUTING"]
            self.ns(node, "iptables", "-t", "raw", *action, "-s", OUTER[peer],
                    "-p", "gre", "-j", "DROP")

    def build(self):
        # Keep the underlay and both LAN bridges out of the runner's namespace.
        for node in ("fabric", *GWS, "x", "y"):
            name = f"lab{os.getpid()}-{node}"
            run("ip", "netns", "add", name)
            self.names[node] = name
            self.ns(node, "ip", "link", "set", "lo", "up")
        for bridge in ("wan", "lanx", "lany"):
            self.ns("fabric", "ip", "link", "add", bridge, "type", "bridge")
            self.ns("fabric", "ip", "link", "set", bridge, "up")
        for node in (*GWS, "x", "y"):
            side = node[0]
            if node in GWS:
                self.connect(node, "eth0", "wan", OUTER[node])
                self.connect(node, "eth1", "lan" + side, LAN[side] + "." + node[1])
            else:
                self.connect(node, "eth0", "lan" + side, addr(side))
                self.ns(node, "ip", "route", "add", addr(other(side)) + "/32", "dev", "eth0")
        for node in GWS:
            self.prepare(node)
        # Make link establishment order explicit instead of relying on scheduler timing.
        if self.scenario.startswith("policy-"):
            pass
        elif self.scenario != "alternate-first":
            self.block("x1", "y2", True)
            self.block("x2", "y1", True)
        else:
            self.block("x1", "y1", True)
        for node in GWS:
            d = self.root / node
            self.service(node, "bird", "bird", "-d", "-c", d / "bird.conf",
                         "-s", d / "bird.ctl", "-P", d / "bird.pid")
        self.start_election()

    def start_election(self):
        for node in GWS:
            d = self.root / node
            self.service(node, "keepalived", "keepalived", "-n", "-l", "-P",
                         "-f", d / "keepalived.conf", "-p", d / "main.pid",
                         "-r", d / "vrrp.pid")

    def connect(self, node, interface, bridge, address):
        port = node + interface
        self.ns("fabric", "ip", "link", "add", port, "type", "veth",
                "peer", "name", interface, "netns", self.names[node])
        self.ns("fabric", "ip", "link", "set", port, "master", bridge, "up")
        self.ns(node, "ip", "addr", "add", address + "/24", "dev", interface)
        self.ns(node, "ip", "link", "set", interface, "up")

    def prepare(self, node):
        side, number = node
        peer = side + ("2" if number == "1" else "1")
        role = "MASTER" if number == "1" else "BACKUP"
        d = self.root / node
        d.mkdir()
        entries = []
        for x, y, i, metric in LINKS:
            if node not in (x, y):
                continue
            remote, local_id, peer_id = (y, 1, 2) if node == x else (x, 2, 1)
            entries.append(f"{OUTER[remote]}:169.254.{i}.{local_id}:169.254.{i}.{peer_id}:{metric}:{remote}")
        (d / "config.conf").write_text((SRC / "config.conf").read_text() + "\n" +
            f"LOCAL_MGMT_IP={OUTER[node]}\nBUSINESS_CIDR={LAN[side]}.0/24\n"
            f"REMOTE_GWS=({' '.join(entries)})\n")
        (d / "ha.conf").write_text(f"HA_ROLE={role}\nHA_PEER_MGMT_IP={OUTER[peer]}\n")
        (d / "remote_ips.conf").write_text(addr(other(side)) + "\n")
        # Relocate fixed paths in disposable copies. Never invoke the host's systemd.
        def relocate(text):
            for path in ("/etc/cross-cloud-gw", "/etc/bird", "/var/log/cross-cloud-gw",
                         "/run/gre-health"):
                text = text.replace(path, str(d))
            return text

        for file in ("utils", "net", "tunnel", "bird.conf.template"):
            (d / file).write_text(relocate((SRC / file).read_text()))
        self.ns(node, "bash", d / "tunnel", "setup")
        for dev in ("gre-intra", *(f"gre{s.split(':')[-1]}" for s in entries)):
            self.ns(node, "ip", "link", "show", dev)

        # Execute only the real route/config generator, never its daemon restart.
        source = (SRC / "bird").read_text()
        body = source[source.index("setup() {") + len("setup() {"):source.index("# 优先平滑重载")]
        if "systemctl" in body or "routes.conf" not in body:
            raise RuntimeError("Review the changed BIRD generator before running")
        setup = f'set -e\nsource "{d}/utils"\nsetup() {{\n{relocate(body)}\n}}\nsetup\n'
        (d / "generate").write_text(setup)
        self.ns(node, "bash", d / "generate")
        self.ns(node, "bird", "-p", "-c", d / "bird.conf")
        if self.scenario.startswith("policy-"):
            return
        # Use a lab-only VIP for role observation. The adapter below applies
        # src/net after election; no production systemd notifications are tested.
        interval = "1" if self.version == 2 else "0.5"
        (d / "keepalived.conf").write_text(f"""
global_defs {{
    router_id lab_{node}
}}
vrrp_instance VI_GRE {{
    state {role}
    interface eth0
    version {self.version}
    priority {200 if number == "1" else 150}
    virtual_router_id {81 if side == "x" else 82}
    advert_int {interval}
    unicast_src_ip {OUTER[node]}
    unicast_peer {{
        {OUTER[peer]}
    }}
    virtual_ipaddress {{
        {vip(side)}/32 dev eth0
    }}
}}
""")
        self.ns(node, "keepalived", "-t", "-f", d / "keepalived.conf")

    def master(self, node):
        return vip(node[0]) + "/32" in self.ns(node, "ip", "-o", "-4", "addr", "show", "dev", "eth0")

    def sessions(self, node):
        ctl = self.root / node / "bird.ctl"
        if not ctl.exists():
            return ""
        return self.ns(node, "birdc", "-s", ctl, "show", "bfd", "sessions")

    def route(self, node):
        return self.ns(node, "ip", "route", "show", "table", "100", check=False)

    def decision(self, node, host=10):
        # Ask the FIB for a forwarded packet, including the production iif and source.
        target = addr(other(node[0]), host)
        lookup = self.ns(node, "ip", "-j", "route", "get", target, "from", addr(node[0], host),
                         "iif", "eth1", check=False)
        return json.loads(lookup)[0].get("dev") if lookup else None

    def bird_routes(self, host=10):
        return {g: self.ns(g, "birdc", "-s", self.root / g / "bird.ctl", "show",
                           "route", "for", addr(other(g[0]), host), "all") for g in ("x1", "y1")}

    def add_client_pair(self):
        # Keep .10 installed. Add .11 only once all four links have come up.
        for side in ("x", "y"):
            self.ns(side, "ip", "addr", "add", addr(side, 11) + "/32", "dev", "eth0")
            self.ns(side, "ip", "route", "add", addr(other(side), 11) + "/32", "dev", "eth0")
        # Use the real reload decision. Adapt systemd to the current VIP owner
        # and use per-namespace BIRD sockets instead of the host service.
        source = (SRC / "cross-cloud-gw").read_text()
        commands = source[source.index("runtime_role() {"):source.index('case "${1:-}" in')]
        adapter = r"""
            d=$1
            active=$2
            source "$d/utils"
            systemctl() {
                [[ $1 == kill ]] && return 0
                [[ $1 == is-active && ${!#} == "$active" ]]
            }
            bird_lab() {
                bash "$d/generate" && bird -p -c "$d/bird.conf" &&
                    birdc -s "$d/bird.ctl" configure
            }
            net_lab() { bash "$d/net" "$@"; }
            BIRD=bird_lab
            NET=net_lab
        """
        for node in ("x2", "y2", "x1", "y1"):
            d = self.root / node
            with (d / "remote_ips.conf").open("a") as stream:
                print(addr(other(node[0]), 11), file=stream)
            role = "master" if self.master(node) else "backup"
            prior = self.ns(node, "ip", "rule")
            self.ns(node, "bash", "-c", adapter + commands + "\ncmd_reload_ips\n",
                    "reload", d, f"cross-cloud-gw-{role}.service")
            if role == "backup":
                if (self.ns(node, "sysctl", "-n", "net.ipv4.conf.eth1.proxy_arp") != "0"
                        or self.ns(node, "ip", "neigh", "show", "proxy", "dev", "eth1")
                        or self.ns(node, "ip", "rule") != prior
                        or "gre-intra" not in self.ns(node, "ip", "route", "show", "table", "200")):
                    raise AssertionError(f"standby {node} changed forwarding on IP reload")
                self.record("standby reload preserved handoff and disabled proxy ARP", node=node)
        wait_for("both addresses on four live links", lambda: self.converged() and all(
            addr(other(n[0]), 11) in self.route(n) for n in GWS))
        self.compare_clients("before loss")

    def compare_clients(self, phase):
        failed = []
        for host in (10, 11):
            selected = {g: self.decision(g, host) for g in ("x1", "y1")}
            ping = {s: self.ns(s, "ping", "-q", "-c", "3", "-i", "0.2", "-W", "1",
                               "-I", addr(s, host), addr(other(s), host), check=False)
                    for s in ("x", "y")}
            received = {s: "3 received" in output for s, output in ping.items()}
            self.record(f"pair .{host} {phase}", selected=selected, all_received=received,
                        bird=self.bird_routes(host), ping=ping)
            if not all(received.values()):
                failed.append(host)
        self.verify_handoff()
        if failed:
            raise AssertionError(f"client pairs with packet loss {phase}: {failed}")

    def bfd_states(self, node):
        return {row[1]: row[2] for line in self.sessions(node).splitlines()
                if len(row := line.split()) >= 3 and row[1].startswith("gre") and row[1] != "gre-intra"}

    def converged(self, blocked=()):
        self.check_services()
        for node in GWS:
            if self.master(node) != node.endswith("1"):
                return False
            states = self.bfd_states(node)
            expected = {"gre" + (y if x == node else x): "Down" if (x, y) in blocked else "Up"
                        for x, y, _, _ in LINKS if node in (x, y)}
            if states != expected or addr(other(node[0])) not in self.route(node):
                return False
        return True

    def apply_role(self, node):
        active = self.master(node)
        self.ns(node, "bash", self.root / node / "net", "apply" if active else "standby")
        if not active:
            rules = self.ns(node, "ip", "rule")
            if rules.count("2005:") != 2 or "gre-intra" not in self.ns(node, "ip", "route", "show", "table", "200"):
                raise AssertionError(f"{node}: missing handoff or fence")
            # Emulate a cloud dropping unencapsulated standby delivery and count attempts.
            self.ns(node, "iptables", "-I", "FORWARD", "1", "-i", "gre+", "-o", "eth1",
                    "-p", "icmp", "-j", "DROP")

    def ping(self, side):
        output = self.ns(side, "ping", "-I", "eth0", "-q", "-c", "3", "-i", "0.2",
                         "-W", "1", addr(other(side)))
        if " 0% packet loss" not in output:
            raise AssertionError(output)

    def verify_handoff(self):
        counts = {}
        for node in ("x2", "y2"):
            stats = json.loads(self.ns(node, "ip", "-j", "-s", "link", "show", "gre-intra"))[0]
            counts[node] = stats["stats64"]["tx"]["packets"]
            counters = self.ns(node, "iptables", "-nvxL", "FORWARD", "--line-numbers")
            drop = next(row for row in counters.splitlines() if "DROP" in row and "eth1" in row)
            if int(drop.split()[1]) != 0:
                raise AssertionError(f"{node} attempted direct delivery")
        return counts

    def isolate_master(self):
        # Timestamp packets on the client itself, even while net apply is running.
        mac = json.loads(self.ns("x2", "ip", "-j", "link", "show", "eth1"))[0]["address"]
        trace = self.log / "x-trace.log"
        self.service("x", "trace", "tcpdump", "-n", "-l", "-tt", "-e", "-i", "eth0",
                     "-Q", "in", "arp or (icmp and icmp[0] == 0)")
        wait_for("client capture ready", lambda: "listening on" in trace.read_text(), 4)
        self.service("x", "flow", "ping", "-n", "-D", "-i", "0.05", "-I", "eth0", addr("y"))
        wait_for("client replies before isolation", lambda: "echo reply" in trace.read_text(), 4)

        def observed(kind):
            for line in trace.read_text().splitlines():
                parts = line.split()
                if len(parts) < 3 or parts[1] != mac or kind not in line:
                    continue
                if kind == "ARP" and line.count(addr("y")) < 2:
                    continue
                elapsed = float(parts[0]) - epoch
                if elapsed >= 0:
                    return round(elapsed, 3)
            return None

        # Disconnect X1 at both switch ports. Do not stop Keepalived gracefully:
        # a priority-zero advertisement would shorten the backup's timeout.
        epoch = time.time()
        start = time.monotonic()
        self.ns("fabric", "ip", "link", "set", "x1eth0", "down")
        self.ns("fabric", "ip", "link", "set", "x1eth1", "down")
        wait_for("X2 elected", lambda: self.master("x2"), seconds=8)
        elected = time.monotonic()
        if addr("y") not in self.route("x2"):
            raise AssertionError("no route at takeover")
        # Cloud filter is attached to the standby role only.
        self.ns("x2", "iptables", "-D", "FORWARD", "-i", "gre+", "-o", "eth1",
                "-p", "icmp", "-j", "DROP")
        self.apply_role("x2")
        ready = time.monotonic()
        wait_for("first reply from X2", lambda: observed("echo reply") is not None, 5)
        self.ping("y")
        garp = observed("ARP")
        reply = observed("echo reply")
        self.record("X1 isolated, X2 elected, mock clients reachable",
                    election_seen_s=round(elected - start, 3),
                    net_apply_finished_s=round(ready - start, 3),
                    first_garp_seen_s=garp, first_reply_seen_s=reply)
        if garp is None:
            raise AssertionError("no X2 GARP for the synthetic destination on the client")
        if reply > 5:
            raise AssertionError("client recovery exceeded five seconds in the lab")

    def check_routes(self, direct):
        for node, target in (("x1", "grey"), ("y1", "grex")):
            wanted = target + ("1" if direct else "2")
            for host in ((10, 11) if self.scenario == "late-prefix" else (10,)):
                dest = addr(other(node[0]), host)
                rows = [r for r in self.route(node).splitlines()
                        if r.split()[0].split("/")[0] == dest]
                if len(rows) != 1 or self.decision(node, host) != wanted:
                    raise AssertionError(f"{node} {dest} expected one route via {wanted}: {rows}")

    def replies(self, side):
        text = (self.log / f"{side}-continuous.log").read_text()
        return [(float(ts), int(seq)) for ts, seq in
                re.findall(r"^\[(\d+\.\d+)\] \d+ bytes from .*?icmp_seq=(\d+) ", text, re.M)]

    def cut_direct(self, trial):
        # Sample both clients continuously. A reply already in flight when the
        # DROP rules are inserted must never count as recovery.
        self.check_routes(direct=True)
        before = self.verify_handoff()
        for side in ("x", "y"):
            wait_for(f"{side} steady probes", lambda: len(self.replies(side)) >= 5 and
                     time.time() - self.replies(side)[-1][0] < 0.1, 4)
        epoch = time.time()
        start = time.monotonic()
        self.block("x1", "y1", True)
        injected = time.time()
        bfd, fib = {}, {}
        while time.monotonic() - start < 8:
            for node, dev in (("x1", "grey"), ("y1", "grex")):
                if node not in bfd and self.bfd_states(node) == {dev+"1": "Down", dev+"2": "Up"}:
                    bfd[node] = time.monotonic() - start
                if node not in fib and self.decision(node) == dev + "2":
                    fib[node] = time.monotonic() - start
            if len(bfd) == len(fib) == 2:
                break
            time.sleep(0.01)
        self.record("FIB after loss", trial=trial, selected={g: self.decision(g) for g in ("x1", "y1")},
                    bird=self.bird_routes(), routes={g: self.route(g) for g in ("x1", "y1")},
                    bfd_s=bfd, fib_s=fib)
        if len(bfd) != 2 or len(fib) != 2:
            raise AssertionError("BFD or kernel failover missing after 8 seconds")
        self.check_routes(direct=False)
        if not self.converged((("x1", "y1"),)):
            raise AssertionError("unexpected role or BFD session change")
        first, lost = {}, {}
        for side in ("x", "y"):
            # Confirm sustained replies, but date recovery at the first one.
            def steady():
                rx = [seq for ts, seq in self.replies(side) if ts > injected]
                return len(rx) >= 5 and rx[-1] - rx[-5] == 4

            wait_for(f"{side} replies over alternate", steady, 6)
            packets = self.replies(side)
            prev = [p for p in packets if p[0] <= injected][-1]
            restored = [p for p in packets if p[0] > injected]
            first[side] = round(restored[0][0] - epoch, 4)
            lost[side] = restored[0][1] - prev[1] - 1
            if restored[-1][1] - restored[0][1] + 1 != len(restored):
                raise AssertionError(f"{side}: gaps after first reply")
        after = self.verify_handoff()
        if not all(after[g] > before[g] for g in before):
            raise AssertionError("alternate did not traverse both gre-intra links")
        self.record("GRE recovery", trial=trial, bfd_both_s=round(max(bfd.values()), 4),
                    fib_both_s=round(max(fib.values()), 4), clients_s=first,
                    recovery_s=max(first.values()), lost=lost,
                    injection_s=round(injected - epoch, 4))
        if max(first.values()) > 5:
            raise AssertionError("both clients must recover within five seconds")

    def restore_direct(self):
        self.block("x1", "y1", False)
        wait_for("four links restored", self.converged)
        wait_for("both direct routes restored", lambda: self.decision("x1") == "grey1"
                 and self.decision("y1") == "grex1")
        self.check_routes(direct=True)

    def exercise(self):
        self.build()
        direct = self.scenario != "alternate-first"
        blocked = (("x1", "y2"), ("x2", "y1")) if direct else (("x1", "y1"),)
        wait_for("initial BFD/VRRP", lambda: self.converged(blocked), 20)
        for node in GWS:
            self.apply_role(node)
        wait_for("initial bidirectional reachability", lambda: all(
            "1 received" in self.ns(side, "ping", "-c", "1", "-W", "1",
                                    addr(other(side)), check=False)
            for side in ("x", "y")), seconds=6)
        if direct:
            self.ping("x")
            self.ping("y")
            self.record("direct path working before alternatives join")
            self.block("x1", "y2", False)
            self.block("x2", "y1", False)
            wait_for("all four BFD links", self.converged)
            if self.scenario == "late-prefix":
                self.add_client_pair()
            self.ping("x")
            self.ping("y")
            self.record("four links up", routes={g: self.route(g) for g in GWS},
                        bird=self.bird_routes(),
                        selected={g: self.decision(g) for g in ("x1", "y1")})
            for side in ("x", "y"):
                self.service(side, "continuous", "stdbuf", "-oL", "ping", "-n", "-D",
                             "-i", "0.02", "-I", addr(side), addr(other(side)))
            repeats = 10 if self.scenario == "direct-first" else 1
            for trial in range(1, repeats + 1):
                if trial > 1:
                    self.restore_direct()
                    # Vary the cut relative to the 300 ms BFD transmit period.
                    time.sleep(0.4 + (trial * 0.079) % 0.3)
                self.cut_direct(trial)
            if self.scenario == "late-prefix":
                self.compare_clients("after loss")
        before = self.verify_handoff()
        self.ping("x")
        self.ping("y")
        after = self.verify_handoff()
        if not all(after[n] > before[n] for n in before):
            raise AssertionError(f"intra TX did not grow on both sides: {before} -> {after}")
        if not all(self.master(n) == n.endswith("1") for n in GWS):
            raise AssertionError("unexpected VRRP change")
        self.record("bidirectional handoff, no direct standby delivery",
                    intra_before=before, intra_after=after)
        self.restore_direct()
        self.ping("x")
        self.record("links restored")
        if not direct:
            self.isolate_master()

    def diagnostics(self):
        for node in GWS:
            if node not in self.names:
                continue
            for cmd in (("ip", "-br", "addr"), ("ip", "rule"), ("ip", "neigh"),
                        ("ip", "route", "show", "table", "all"), ("iptables", "-nvxL"),
                        ("iptables", "-t", "raw", "-nvxL"),
                        ("birdc", "-s", self.root / node / "bird.ctl", "show", "bfd", "sessions")):
                print(node, self.ns(node, *cmd, check=False))

    def cleanup(self):
        for proc in self.services.values():
            if proc.poll() is None:
                proc.terminate()
        for proc in self.services.values():
            try:
                proc.wait(timeout=3)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()
        for name in reversed(list(self.names.values())):
            run("ip", "netns", "del", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("alternate-first", "direct-first", "late-prefix",
                                            "policy-manual", "policy-delayed", "policy-immediate"))
    args = parser.parse_args()
    if os.geteuid() or os.environ.get("GATEWAY_LAB") != "disposable":
        raise SystemExit("Requires root in a disposable test VM with GATEWAY_LAB=disposable")
    OUT.mkdir(exist_ok=True)
    results = []
    failed = False
    lab_type = Lab
    if args.scenario.startswith("policy-"):
        from policy import PolicyLab
        lab_type = PolicyLab
    for version in (2, 3):
        # Keepalived executes its private notification scripts. Some runners
        # mount /run noexec or make /opt writable by a non-root account.
        # Use a private root-owned tree with Keepalived script security enabled.
        with tempfile.TemporaryDirectory(prefix="gwlab-", dir="/root") as tmp:
            lab = lab_type(Path(tmp), version, args.scenario, results)
            try:
                lab.exercise()
            except Exception as exc:
                failed = True
                traceback.print_exc()
                lab.record("FAILED", error=str(exc))
                lab.diagnostics()
                for path in sorted(lab.log.glob("*.log")):
                    print(path.name, path.read_text(errors="replace")[-1200:])
            finally:
                lab.cleanup()
    (OUT / "events.json").write_text(json.dumps(results, indent=2))
    with (OUT / "summary.md").open("w") as out:
        print("### Isolated Linux lab\n", file=out)
        for version in (2, 3):
            samples = sorted(r["recovery_s"] for r in results if r["version"] == version
                             and r["check"] == "GRE recovery")
            if samples:
                print(f"VRRPv{version} client recovery (seconds), n={len(samples)}, "
                      f"min={samples[0]}, p95={samples[math.ceil(.95 * len(samples))-1]}, "
                      f"max={samples[-1]}\n", file=out)
        for row in results:
            details = " ".join(f"{k}={v}" for k, v in row.items()
                               if k.endswith("_s") or k in ("selected", "intra_after", "all_received"))
            print(f"- VRRPv{row['version']} / {row['scenario']} — {row['check']} {details}", file=out)
        print("\nTest adapter runs the real network scripts without systemd. "
              "No production failover SLA verdict.", file=out)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
