"""Stateful election policy. Time is monotonic, in milliseconds."""
import unittest

from test_decisions import shell


def sequence(rows, mode='delayed', identity='MASTER'):
    # t, actual role, BFD up count (-1 unknown), forwarding ready, intra
    result = shell("""
        HA_ROLE=$IDENTITY
        HA_FAILBACK_MODE=$MODE
        HA_PRIORITY=150
        HA_FAILBACK_DELAY_SEC=2
        HA_DOWN_HOLD_MS=600
        if [[ ! -f src/ha-policy ]]; then echo unavailable; exit; fi
        source src/ha-policy
        while read -r t role up ready intra; do
            ha_decide "$t" "$role" "$up" "$ready" "$intra"
            echo "$target"
        done <<'END'
    """ + "\n".join(rows) + "\nEND\n", IDENTITY=identity, MODE=mode)
    return result.splitlines()


class Election(unittest.TestCase):
    def test_healthy_incumbent_beats_standby(self):
        self.assertEqual(sequence(["0 master 1 1 0", "100 backup 1 1 0"]), ["180", "150"])

    def test_only_continuous_confirmed_dual_loss_yields(self):
        self.assertEqual(sequence([
            "0 master 0 0 1", "400 master -1 0 1", "500 master 0 0 1",
            "1000 master 0 0 1", "1100 master 0 0 1", "1200 master 1 1 1"
        ]), ["180", "180", "180", "180", "100", "180"])

    def test_ineligible_backup_cannot_take_over_or_preempt(self):
        self.assertEqual(sequence(["0 backup 0 0 1", "100 fault -1 0 1",
                                   "200 backup 1 0 1", "300 backup 1 1 0"]),
                         ["blocked", "blocked", "blocked", "150"])

    def test_manual_still_allows_emergency_takeover(self):
        self.assertEqual(sequence(["0 backup 2 1 1", "100 backup 1 1 0"], "manual"),
                         ["150", "150"])

    def test_immediate_still_requires_intra(self):
        self.assertEqual(sequence(["0 backup 2 1 0", "100 backup 2 1 1"], "immediate"),
                         ["150", "220"])
        self.assertEqual(sequence(["0 backup 2 1 1"], "immediate", "BACKUP"), ["150"])

    def test_hold_restarts_after_flap_or_unknown(self):
        self.assertEqual(sequence([
            "0 backup 2 1 1", "800 backup 2 1 0", "1600 backup 2 1 1",
            "2400 backup -1 0 1", "2500 backup 2 1 1", "3400 backup 2 1 1",
            "4300 backup 2 1 1", "4500 backup 2 1 1"
        ]), ["150", "150", "150", "blocked", "150", "150", "150", "220"])

    def test_sampling_gap_does_not_count_toward_delay(self):
        self.assertEqual(sequence(["0 backup 2 1 1", "5000 backup 2 1 1"]),
                         ["150", "150"])
