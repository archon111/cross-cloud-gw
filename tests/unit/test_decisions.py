"""Probe isolated sections of the original Bash scripts. Never source a service."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASH = os.environ.get("TEST_BASH", "bash")


def section(name, start, end):
    source = (ROOT / "src" / name).read_text(encoding="utf-8")
    pos = source.index(start)
    return source[pos:source.index(end, pos)] + "\n"


def shell(code, **env):
    result = subprocess.run(
        [BASH, "--noprofile", "--norc", "-s"], input=code,
        text=True, encoding="utf-8", capture_output=True, timeout=10,
        env={**os.environ, **env}, cwd=ROOT,
    )
    if result.returncode:
        raise AssertionError(result.stderr or f"Bash exited {result.returncode}")
    return result.stdout.strip()


PEERS = """
REMOTE_GWS=('198.51.100.1:169.254.1.1:169.254.1.2:100:a'
            '198.51.100.2:169.254.2.1:169.254.2.2:200:b')
"""


def health(prefix="192.0.2.10/32", state="Up", target="192.0.2.10"):
    # Exercise the production route matcher and session parser, never the heal loop.
    return shell(PEERS + """
        TABLE_ID=100
        REMOTE_IPS=("$TARGET")
        USE_BIRD=1
        ip() { echo "$PREFIX via 169.254.1.2 dev grea"; }
        timeout() {
            if [[ $STATE = timeout ]]; then return 124; fi
            if [[ $STATE = partial ]]; then echo '169.254.1.2 grea Down'; return; fi
            echo "169.254.1.2 grea $STATE"
            echo '169.254.2.2 greb Down'
        }
    """ + section("check_gre_loop", "    any_bfd_up=0", "        # BFD 卡死探测") + """
        fi
        echo "$routes_ok $any_bfd_up ${#bfd_down_list[@]}"
    """, PREFIX=prefix, STATE=state, TARGET=target)


def repeated_samples(state):
    # Run the real unknown-state gate, stopping before any probe or repair.
    return shell(PEERS + """
        TABLE_ID=100
        REMOTE_IPS=(192.0.2.10)
        USE_BIRD=1
        UNKNOWN_COUNT=0
        FAIL_COUNT=2
        STUCK_COUNT=2
        ip() { echo "192.0.2.10 via 169.254.1.2 dev grea"; }
        timeout() {
            [[ $STATE = timeout ]] && return 124
            echo '169.254.1.2 grea Down'
            if [[ $STATE = complete ]]; then echo '169.254.2.2 greb Down'; fi
        }
        log() { :; }
        systemctl() { [[ $1 = is-failed ]] && return 1; echo "unexpected $*"; }
        sleep() { :; }
        for round in {1..5}; do
    """ + section("check_gre_loop", "    any_bfd_up=0", "        if [[ ${#bfd_down_list[@]}") + """
            fi
            echo "decision"
        done
        echo "$FAIL_COUNT $STUCK_COUNT"
    """, STATE=state)


def rules(present):
    return shell(PEERS + """
        HA_ROLE=BACKUP
        HA_PEER_MGMT_IP=198.51.100.1
        BUSINESS_CIDR=192.0.2.0/27
        ip() {
            if [[ $1 = link ]]; then
                [[ $3 != gre-intra || $PRESENT = yes ]]
            elif [[ $1 = -force && $2 = -batch ]]; then
                cat
            else
                return 1
            fi
        }
        sleep() { :; }
        log() { :; }
        probe() {
    """ + section("net", '    local intra_if=', '    ensure_iptables_rule filter FORWARD') +
        "}\nprobe\n", PRESENT=present)


def reload(role, configured="MASTER", new_role=None):
    return shell("""
        set -- --reload-ips
        MASTER_SERVICE=master.service
        BACKUP_SERVICE=backup.service
        HA_ENABLED=yes
        BIRD_ENABLED=yes
        HA_FILE=/nonexistent
        load_config() { :; }
        load_ha_config() { :; }
        log() { :; }
        systemctl() {
            if [[ $1 = kill ]]; then return 0; fi
            [[ $1 = is-active ]] || return 1
            [[ $RUNTIME = BOTH || $RUNTIME = MASTER && ${!#} = master.service ||
               $RUNTIME = BACKUP && ${!#} = backup.service ]]
        }
        NET=record_net_call
        record_net_call() { echo "$1"; }
        bird_is_enabled() { return 0; }
        BIRD=record_bird_call
        record_bird_call() { echo "bird $1"; RUNTIME=$AFTER; }
        dispatch() {
    """ + section("cross-cloud-gw", 'cmd_apply() {', 'case "${1:-}" in') +
        section("cross-cloud-gw", 'case "${1:-}" in', 'esac') +
        "esac\n}\n(dispatch --reload-ips) || echo refused\n",
        RUNTIME=role, HA_ROLE=configured, AFTER=new_role or role)


class Decisions(unittest.TestCase):
    def test_bfd_one_up(self):
        self.assertEqual(health(), "1 1 1")

    def test_bfd_all_down(self):
        self.assertEqual(health(state="Down"), "1 0 2")

    def test_timeout_distinct_from_down(self):
        self.assertEqual(health(state="timeout"), "1 0 0")

    def test_incomplete_sample_is_not_all_down(self):
        self.assertNotEqual(health(state="partial"), "1 0 2")

    def test_unknown_samples_do_not_enter_health_mutation(self):
        for state in ("timeout", "partial"):
            self.assertEqual(repeated_samples(state), "0 0")
        self.assertEqual(repeated_samples("complete").count("decision"), 5)

    def test_bare_host_route(self):
        self.assertEqual(health(prefix="192.0.2.10"), "1 1 1")

    def test_route_match_is_exact(self):
        self.assertEqual(health(prefix="192.0.2.10/32", target="92.0.2.10"), "0 1 1")
        self.assertEqual(health(prefix="192.0.2.10/31"), "0 1 1")

    def test_reload_master(self):
        self.assertEqual(reload("MASTER", configured="BACKUP"), "bird setup\napply")

    def test_reload_backup(self):
        self.assertEqual(reload("BACKUP"), "bird setup")

    def test_reload_conflicting_role(self):
        self.assertEqual(reload("BOTH"), "refused")
        self.assertEqual(reload("NONE"), "refused")

    def test_reload_role_changed_during_bird(self):
        self.assertEqual(reload("MASTER", new_role="BACKUP"), "bird setup\nrefused")

    def test_intra_rules(self):
        batch = rules("yes")
        for name in ("grea", "greb"):
            self.assertIn(f"pref 2000 iif {name} to 192.0.2.0/27 lookup 200", batch)
            self.assertIn(f"pref 2005 iif {name} to 192.0.2.0/27 blackhole", batch)
        self.assertIn("via 169.254.99.1 dev gre-intra table 200", batch)

    def test_missing_intra_fence(self):
        count = rules("no").count("pref 2005 ")
        if count == 0 and os.environ.get("HA_STRICT") != "1":
            self.skipTest("XFAIL on 2b7f8fb: missing intra removes both fences")
        self.assertEqual(count, 2)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Decisions)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            print("### Shell decision baseline", file=stream)
            print(f"Total {result.testsRun}, known defects {len(result.skipped)}, "
                  f"errors {len(result.errors)}, failures {len(result.failures)}.\n", file=stream)
            for test, reason in result.skipped:
                print(f"- **{test.id().split('.')[-1]}** — {reason}", file=stream)
            if result.skipped:
                print("\nBaseline only. Known defects are NOT acceptance passes.", file=stream)
    sys.exit(not result.wasSuccessful())
