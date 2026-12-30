"""Disposable six-node Linux dataplane lab. Run only on a fresh CI runner."""
import json
import os
from pathlib import Path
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


def addr(side):
    return LAN[side] + ".10"


def other(side):
    return "y" if side == "x" else "x"


def vip(side):
    return "10.84.0.250" if side == "x" else "10.84.0.251"


class Lab:
    def __init__(self, root, version, results):
        self.root = root
        self.version = version
        self.results = results
        self.names = {}
        self.services = {}
        self.log = OUT / f"v{version}"
        self.log.mkdir(exist_ok=True)

    def ns(self, node, *args, **kw):
        return run("ip", "netns", "exec", self.names[node], *args, **kw)

    def record(self, name, **data):
        row = {"version": self.version, "check": name, **data}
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
        for node in GWS:
            d = self.root / node
            self.service(node, "bird", "bird", "-d", "-c", d / "bird.conf",
                         "-s", d / "bird.ctl", "-P", d / "bird.pid")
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

    def converged(self):
        self.check_services()
        for node in GWS:
            if self.master(node) != node.endswith("1"):
                return False
            up = [row for row in self.sessions(node).splitlines() if "Up" in row.split()]
            if len(up) != 2 or addr(other(node[0])) not in self.route(node):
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
        self.ns(side, "ping", "-I", "eth0", "-q", "-c", "3", "-i", "0.2",
                "-W", "1", addr(other(side)))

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

    def exercise(self):
        self.build()
        wait_for("four BIRD/VRRP nodes", self.converged, 25)
        for node in GWS:
            self.apply_role(node)
        self.record("four BFD links and two VRRP pairs", routes={g:self.route(g) for g in GWS})
        self.ping("x")
        self.ping("y")
        self.record("initial bidirectional delivery")
        before = self.verify_handoff()
        start = time.monotonic()
        # Drop only outer GRE for the main pair. VRRP remains reachable.
        for node, peer in (("x1", "y1"), ("y1", "x1")):
            self.ns(node, "iptables", "-I", "INPUT", "1", "-s", OUTER[peer], "-p", "gre", "-j", "DROP")

        def alternate():
            self.check_services()
            return all(f"dev gre{peer}" in self.route(node) and
                       any("gre" + peer[0] + "1" in row and "Down" in row.split()
                           for row in self.sessions(node).splitlines())
                       for node, peer in (("x1", "y2"), ("y1", "x2")))

        wait_for("X1-Y1 down and both alternate routes", alternate)
        elapsed = round(time.monotonic() - start, 3)
        self.ping("x")
        self.ping("y")
        after = self.verify_handoff()
        if not all(after[n] > before[n] for n in before):
            raise AssertionError(f"intra TX did not grow on both sides: {before} -> {after}")
        if not all(self.master(n) == n.endswith("1") for n in GWS):
            raise AssertionError("unexpected VRRP change")
        self.record("single tunnel loss and triangular forwarding",
                    detection_and_route_observed_s=elapsed, intra_before=before, intra_after=after)
        for node, peer in (("x1", "y1"), ("y1", "x1")):
            self.ns(node, "iptables", "-D", "INPUT", "-s", OUTER[peer], "-p", "gre", "-j", "DROP")
        wait_for("four links restored", self.converged)
        self.ping("x")
        self.record("links restored")

    def diagnostics(self):
        for node in GWS:
            if node not in self.names:
                continue
            for cmd in (("ip", "-br", "addr"), ("ip", "rule"),
                        ("ip", "route", "show", "table", "all"), ("iptables", "-nvxL"),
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
    if os.geteuid() or os.environ.get("GATEWAY_LAB") != "disposable":
        raise SystemExit("Requires root in a disposable test VM with GATEWAY_LAB=disposable")
    OUT.mkdir(exist_ok=True)
    results = []
    failed = False
    for version in (2, 3):
        with tempfile.TemporaryDirectory(prefix="gwlab-") as tmp:
            lab = Lab(Path(tmp), version, results)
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
        for row in results:
            print(f"- VRRPv{row['version']} — {row['check']}", file=out)
        print("\nTest adapter runs the real network scripts without systemd. "
              "No production failover SLA verdict.", file=out)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
