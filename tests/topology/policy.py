"""Exercise generated Keepalived configs and gateway scripts without host systemd."""
import shutil
import signal
import time

from lab import GWS, LINKS, SRC, Lab, addr, other, wait_for


class PolicyLab(Lab):
    def prepare(self, node):
        super().prepare(node)
        d = self.root / node
        mode = self.scenario.split("-", 1)[1]
        with (d / "ha.conf").open("a") as stream:
            stream.write(f"HA_PRIORITY={200 if node.endswith('1') else 150}\n"
                         f"HA_VRRP_ID={81 if node.startswith('x') else 82}\n"
                         f"HA_VRRP_VERSION={self.version}\nHA_AUTH_PASS=gwtest\n"
                         f"HA_FAILBACK_MODE={mode}\nHA_FAILBACK_DELAY_SEC=3\n")
        for sub in ("bin", "lib"):
            (d / sub).mkdir()

        def install(path, content):
            for old in ("/etc/cross-cloud-gw", "/etc/bird", "/var/log/cross-cloud-gw",
                        "/etc/keepalived", "/run/gre-health", "/opt/cross-cloud-gw", "/run/bird"):
                content = content.replace(old, str(d))
            (d / path).write_text(content)
            (d / path).chmod(0o755)

        for file in ("utils", "ha", "ha-policy", "net", "tunnel"):
            install("lib/" + file, (SRC / file).read_text())
        for file in ("cross-cloud-gw", "check_gre_loop", "cross-cloud-gw-ha-switch"):
            install("bin/" + file, (SRC / file).read_text())
        install("keepalived.template", (SRC / "keepalived.template").read_text())
        with (d / "lib/utils").open("a") as stream:
            stream.write(f'\nexport PATH="{d}/bin:$PATH"\n')
        install("bin/birdc", f'#!/bin/bash\nexec {shutil.which("birdc")} -s {d}/bird.ctl "$@"\n')
        for name in ("pkill", "lib/bird"):
            install(name if "/" in name else "bin/" + name, '#!/bin/bash\nexit 1\n')
        # Emulate only oneshot dispatch and service status. Role notifications,
        # health sampling, ARP, routing and forwarding use the project scripts.
        install("bin/systemctl", """#!/bin/bash
d=$(dirname "$0")/..
case $1 in
    is-active)
        case ${!#} in
            bird) exit 0 ;;
            *master.service) grep -qx master "$d/role" ;;
            *) exit 1 ;;
        esac ;;
    stop) exit 0 ;;
    start)
        export GW_ROLE_NOTIFICATION=yes
        echo "$(date +%s.%N) $2" >> "$d/events"
        case $2 in
            *master.service) exec "$d/bin/cross-cloud-gw" --apply ;;
            *backup.service) exec "$d/bin/cross-cloud-gw" --standby ;;
            *) exit 1 ;;
        esac ;;
    *) exit 1 ;;
esac
""")
        self.ns(node, d / "lib/ha", "setup")
        config = (d / "keepalived.conf").read_text()
        if ("auth_type PASS" in config) != (self.version == 2):
            raise AssertionError("wrong authentication mode")

    def start_election(self):
        for g in GWS:
            self.service(g, "health", self.root / g / "bin/check_gre_loop")
        wait_for("four ready peers", lambda: all("ready=1 intra=1" in self.file(g, "decision")
                                                for g in GWS), 20)
        for g in ("x1", "y1", "x2", "y2"):
            if g == "x2":
                time.sleep(0.7)
            d = self.root / g
            self.service(g, "keepalived", "keepalived", "-n", "-l", "-P",
                         "-f", d / "keepalived.conf", "-p", d / "main.pid", "-r", d / "vrrp.pid")

    def file(self, node, name):
        p = self.root / node / name
        return p.read_text().strip() if p.exists() else ""

    def master(self, node):
        return self.file(node, "role") == "master"

    def owner(self, primary):
        peer = primary[0] + ("2" if primary[1] == "1" else "1")
        return (self.master(primary) and not self.master(peer)
                and self.ns(primary, "sysctl", "-n", "net.ipv4.conf.eth1.proxy_arp") == "1"
                and self.ns(peer, "sysctl", "-n", "net.ipv4.conf.eth1.proxy_arp") == "0"
                and addr(other(primary[0])) in self.ns(primary, "ip", "neigh", "show", "proxy", "dev", "eth1")
                and not self.ns(peer, "ip", "neigh", "show", "proxy", "dev", "eth1"))

    def hold(self, owner, seconds):
        # Also inspect the event history so a short unexpected takeover fails.
        def promotions():
            return [self.file(g, "events").count("master.service") for g in ("x1", "x2")]
        before = promotions()
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check_services()
            if not self.owner(owner):
                raise AssertionError(f"lost ownership or proxy ARP on {owner}")
            time.sleep(0.15)
        if before != promotions():
            raise AssertionError("unexpected master notification")

    def standby_fence(self):
        d = self.root / "x2"
        self.ns("x2", "ip", "link", "del", "gre-intra")
        def standby():
            self.ns("x2", "bash", "-c", 'source "$1/lib/utils"; load_config; cleanup_policy_rules; '
                    '"$1/lib/net" standby; test $? -eq "$2"', "test", d,
                    "0" if self.ns("x2", "ip", "link", "show", "gre-intra", check=False) else "2")
        standby()
        rules = self.ns("x2", "ip", "rule")
        if rules.count("2005:") != 2 or rules.count("blackhole") != 2:
            raise AssertionError(rules)
        # A forwarded packet with a local destination must fail instead of
        # falling through to the connected LAN route.
        for incoming in ("grey1", "grey2"):
            self.ns("x2", "bash", "-c", '! ip route get "$1" from "$2" iif "$3"',
                    "probe", addr("x"), addr("y"), incoming)
        self.ns("x2", d / "lib/tunnel", "intranet-setup")
        standby()
        wait_for("intra repaired", lambda: "intra=1" in self.file("x2", "decision"))
        self.record("missing gre-intra fenced both forwarded paths")

    def stable_reply(self, after):
        # The proxy can become visible before the first GARP arrives at
        # the client. Count the entire gap, including that interval.
        def recovered():
            rows = [(t, seq) for t, seq in self.replies("x") if t > after]
            return len(rows) >= 6 and rows[-1][1] - rows[-6][1] == 5
        wait_for("six consecutive replies", recovered, 6)
        rows = [(t, seq) for t, seq in self.replies("x") if t > after]
        for i in range(len(rows) - 5):
            if rows[i + 5][1] - rows[i][1] == 5:
                return rows[i][0]
        raise AssertionError("no stable replies")

    def stale_and_total_loss(self):
        watcher = self.services["x2", "health"]
        watcher.send_signal(signal.SIGSTOP)
        try:
            wait_for("stale standby excluded", lambda: self.file("x2", "role") == "fault", 6)
            self.hold("x1", 1)
        finally:
            watcher.send_signal(signal.SIGCONT)
        wait_for("fresh standby eligible again", lambda: self.file("x2", "role") == "backup", 7)
        self.record("stale standby blocked and requalified after fresh sample")
        for x, y, _, _ in LINKS:
            self.block(x, y, True)
        wait_for("simultaneous loss", lambda: all("paths=0/" in self.file(g, "decision") for g in GWS))
        self.hold("x1", 4.5)
        if not self.owner("y1"):
            raise AssertionError("Y1 lost proxy ownership during all-link loss")
        for x, y, _, _ in LINKS:
            self.block(x, y, False)
        wait_for("all restored", lambda: all("paths=2/2 ready=1" in self.file(g, "decision")
                                             for g in GWS))
        self.ping("x")
        self.ping("y")
        self.record("simultaneous loss of all four paths retained both owners")

    def exercise(self):
        self.build()
        wait_for("initial proxy owners", lambda: self.owner("x1") and self.owner("y1"), 18)
        self.hold("x1", 2.5)
        self.ping("x")
        self.ping("y")
        mode = self.scenario.split("-", 1)[1]
        if mode == "manual":
            self.standby_fence()
        if mode == "immediate":
            self.stale_and_total_loss()
        for _ in range(3):
            for y in ("y1", "y2"):
                self.block("x1", y, True)
            time.sleep(0.25)
            for y in ("y1", "y2"):
                self.block("x1", y, False)
            self.hold("x1", 0.6)
        self.record("three 250ms dual-path flaps, role retained")
        if mode == "manual":
            self.block("x2", "y2", True)
            wait_for("one backup path", lambda: "paths=1/2" in self.file("x2", "decision"))
        self.service("x", "continuous", "stdbuf", "-oL", "ping", "-n", "-D",
                     "-i", "0.02", "-I", addr("x"), addr("y"))
        wait_for("steady probes", lambda: len(self.replies("x")) >= 5)
        start = time.time()
        for y in ("y1", "y2"):
            self.block("x1", y, True)
        injected = time.time()
        wait_for("confirmed dual loss", lambda: "priority=100" in self.file("x1", "decision"), 7)
        confirmed = time.time()
        wait_for("new X2 owner", lambda: self.owner("x2"), 9)
        first = self.stable_reply(injected)
        wait_for("X2 incumbent", lambda: "role=master" in self.file("x2", "decision"))
        self.ping("y")
        self.record("dual failure takeover", confirmed_s=round(confirmed-start, 3),
                    recovery_s=round(first-start, 3), state=self.file("x2", "decision"))
        if mode == "manual":
            if "REDUNDANCY_LOST role=master" not in self.file("x2", "decision"):
                raise AssertionError("single path takeover alert missing")
            self.block("x2", "y1", True)
            wait_for("all links down", lambda: all("paths=0/" in self.file(g, "decision") for g in GWS))
            self.hold("x2", 4.5)
            if not self.owner("y1"):
                raise AssertionError("Y1 changed during total loss")
            self.record("four paths down, X2 and Y1 retained roles and ARP")
            self.block("x2", "y1", False)
            self.block("x2", "y2", False)
            wait_for("X2 recovered", lambda: "priority=180" in self.file("x2", "decision"))
        self.block("x1", "x2", True)
        self.block("x1", "y1", False)
        wait_for("one path on X1", lambda: "paths=1/2" in self.file("x1", "decision"))
        self.hold("x2", 4)
        self.block("x1", "y2", False)
        wait_for("two paths, no intra", lambda: "paths=2/2 ready=1 intra=0" in self.file("x1", "decision"))
        self.hold("x2", 4.5)
        self.record("failback held without intra")
        self.block("x1", "x2", False)
        wait_for("intra restored", lambda: "intra=1" in self.file("x1", "decision"))
        if mode == "manual":
            self.hold("x2", 5)
            self.record("manual failback held")
            second = time.time()
            for y in ("y1", "y2"):
                self.block("x2", y, True)
            second_injected = time.time()
            wait_for("emergency return during manual mode", lambda: self.owner("x1"), 9)
            reverse = self.stable_reply(second_injected) - second
            self.record("emergency takeover independent of manual mode", recovery_s=round(reverse, 3))
            if reverse > 5:
                raise AssertionError(f"reverse dual path recovery took {reverse:.3f}s")
        else:
            if mode == "delayed":
                self.hold("x2", 0.9)
                self.block("x1", "x2", True)
                wait_for("intra flap", lambda: "intra=0" in self.file("x1", "decision"))
                self.hold("x2", 2)
                self.block("x1", "x2", False)
                wait_for("intra stable again", lambda: "intra=1" in self.file("x1", "decision"))
            restored = time.monotonic()
            wait_for("failback eligible", lambda: "priority=220" in self.file("x1", "decision"), 7)
            eligible = time.monotonic() - restored
            if mode == "delayed" and eligible < 2.8:
                raise AssertionError("delay did not reset on flap")
            wait_for("X1 failback", lambda: self.owner("x1"), 9)
            self.stable_reply(time.time())
            self.record("automatic failback", eligible_s=round(eligible, 3),
                        failback_s=round(time.monotonic()-restored, 3))
        self.ping("x")
        self.ping("y")
        if first - start > 5:
            raise AssertionError(f"dual path recovery took {first - start:.3f}s")

    def diagnostics(self):
        for g in GWS:
            for name in ("role", "decision", "events", "priority", "health.log"):
                print(g, name, self.file(g, name)[-900:])
        super().diagnostics()
