"""The credit ledger: spend is measured, the balance is human-entered, and a
harvest run twice must not count a session twice."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import cli, credits, monitor, policy as policy_mod, report, tz   # noqa: E402

POL = None
HARVEST = {"items": [
    {"id": "sess_a", "created_at": "2026-11-24T12:30:02.272576Z",
     "title": "paper-nightly-radar", "agent": {"name": "qoder-paper-radar"},
     "usage": {"total_credits": 10.18}},
    {"id": "sess_b", "created_at": "2026-11-25T12:30:02.285248Z",
     "title": "paper-nightly-radar", "agent": {"name": "qoder-paper-radar"},
     "usage": {"total_credits": 8.67}},
    {"id": "sess_c", "created_at": "2026-11-25T13:00:00Z",
     "title": "probe", "usage": {"total_credits": 0}},
]}


def setUpModule():
    global POL
    POL = policy_mod.load_policy()


class Book(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qoder-credits-")
        self.led = os.path.join(self.dir, "credits.jsonl")
        self.head = os.path.join(self.dir, "credits.json")

    def test_the_legacy_head_rows_are_counted_once_and_the_jsonl_wins_a_tie(self):
        # The two rows measured before the ledger existed live in credits.json.
        # If the same session later arrives from a harvest, it is one session.
        with open(self.head, "w", encoding="utf-8") as fh:
            json.dump({"starting_balance": None, "spent": [
                {"session_id": "sess_a", "credits": 9.0, "kind": "cloud-agent-radar",
                 "ts_sgt": "2026-11-24T20:30:02+08:00"}]}, fh)
        credits.append([{"session_id": "sess_a", "credits": 10.18,
                         "kind": "cloud-agent-radar",
                         "ts_sgt": "2026-11-24T20:30:02+08:00"}], self.led)
        b = credits.book(self.led, self.head)
        self.assertEqual(b["sessions"], 1)
        self.assertEqual(b["total_spent"], 10.18)     # the append-only record, not the head

    def test_a_second_harvest_adds_nothing(self):
        added, _, _ = credits.append(
            [{"session_id": "sess_a", "credits": 10.18, "kind": "radar"}] * 1, self.led)
        self.assertEqual(added, 1)
        added2, skipped2, why = credits.append(
            [{"session_id": "sess_a", "credits": 10.18, "kind": "radar"}], self.led)
        self.assertEqual((added2, skipped2), (0, 1))
        self.assertIn("already counted", why[0])

    def test_a_row_without_a_session_or_a_positive_cost_is_refused(self):
        added, skipped, why = credits.append([
            {"credits": 3.0},                       # no id -> cannot dedupe
            {"session_id": "sess_z", "credits": 0},  # free runs are not ledger rows
            {"session_id": "sess_y", "credits": "abc"}], self.led)
        self.assertEqual((added, skipped), (0, 3))
        self.assertEqual(len(why), 3)

    def test_remaining_is_b0_minus_spent_and_burn_is_the_median_radar_night(self):
        credits.append([
            {"session_id": "s1", "credits": 8.0, "kind": "cloud-agent-radar"},
            {"session_id": "s2", "credits": 10.0, "kind": "cloud-agent-radar"},
            {"session_id": "s3", "credits": 12.0, "kind": "cloud-agent-radar"},
            {"session_id": "s4", "credits": 0.62, "kind": "cloud-agent-probe"}],
            self.led)
        credits.set_balance(1500, "2026-11-25", "read in the Qoder app", self.head)
        b = credits.book(self.led, self.head)
        self.assertEqual(b["total_spent"], 30.62)
        self.assertEqual(b["remaining"], 1469.38)
        self.assertEqual(b["projected_nightly_burn"], 10.0)
        self.assertEqual(b["projected_remaining"], 1459.38)
        self.assertEqual(b["radar_runs"], 3)
        self.assertEqual(b["radar_last"], 12.0)
        self.assertEqual(b["by_kind"][0]["kind"], "cloud-agent-radar")

    def test_no_b0_means_no_remaining_is_printed_at_all(self):
        credits.append([{"session_id": "s1", "credits": 4.0, "kind": "radar"}], self.led)
        b = credits.book(self.led, self.head)
        self.assertIsNone(b["remaining"])
        self.assertIsNone(b["projected_remaining"])
        self.assertEqual(b["total_spent"], 4.0)

    def test_set_balance_refuses_a_non_positive_number(self):
        with self.assertRaises(ValueError):
            credits.set_balance(0, "2026-11-25")
        with self.assertRaises(ValueError):
            credits.set_balance(-5, "2026-11-25")


class ThroughTheCli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qoder-credits-cli-")
        self.led = os.path.join(self.dir, "credits.jsonl")
        self.head = os.path.join(self.dir, "credits.json")
        self._j = monitor._j
        self._paths = (credits.LEDGER_FILE, credits.HEAD_FILE)
        monitor._j = lambda name: os.path.join(self.dir, name)
        credits.LEDGER_FILE = self.led
        credits.HEAD_FILE = self.head

    def tearDown(self):
        monitor._j = self._j
        credits.LEDGER_FILE, credits.HEAD_FILE = self._paths

    def run_cli(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(argv)
        return rc, buf.getvalue()

    def test_ingest_converts_utc_to_sgt_and_dedupes_on_a_second_run(self):
        path = os.path.join(self.dir, "harvest.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(HARVEST, fh)
        rc, out = self.run_cli(["credits", "ingest", "--file", path])
        self.assertEqual(rc, 0, out)
        self.assertIn("2 added, 1 skipped", out)      # the zero-cost probe is not a row
        rows = credits.rows(self.led, self.head)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["ts_sgt"].startswith("2026-11-24T20:30:02"))
        self.assertEqual(rows[0]["ts_sgt"][-6:], "+08:00")
        rc, out = self.run_cli(["credits", "ingest", "--file", path])
        self.assertEqual(rc, 0, out)
        self.assertIn("0 added", out)
        self.assertEqual(len(credits.rows(self.led, self.head)), 2)

    def test_status_then_set_b0_turns_the_balance_on(self):
        credits.append([{"session_id": "s1", "credits": 7.25, "kind": "radar"}], self.led)
        rc, out = self.run_cli(["credits", "status"])
        self.assertEqual(rc, 0)
        b = json.loads(out)
        self.assertEqual(b["total_spent"], 7.25)
        self.assertIsNone(b["remaining"])
        rc, out = self.run_cli(["credits", "set-b0", "--value", "1500",
                                "--asof", "2026-11-25", "--note", "app reading"])
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cli(["credits", "status"])
        b = json.loads(out)
        self.assertEqual(b["starting_balance"], 1500.0)
        self.assertEqual(b["remaining"], 1492.75)
        self.assertEqual(b["starting_balance_asof"], "2026-11-25")


class OnThePage(unittest.TestCase):
    """The page prints the spent figure with no balance on disk, and the guardrail
    stops saying "not calibrated" once B0 is entered."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qoder-credits-page-")
        self._j = monitor._j
        self._paths = (credits.LEDGER_FILE, credits.HEAD_FILE)
        monitor._j = lambda name: os.path.join(self.dir, name)
        credits.LEDGER_FILE = os.path.join(self.dir, "credits.jsonl")
        credits.HEAD_FILE = os.path.join(self.dir, "credits.json")
        self.led = credits.LEDGER_FILE
        credits.append([
            {"session_id": "s1", "credits": 7.25, "kind": "cloud-agent-radar",
             "ts_sgt": "2026-11-19T20:30:00+08:00"},
            {"session_id": "s2", "credits": 12.81, "kind": "cloud-agent-radar",
             "ts_sgt": "2026-11-20T20:30:00+08:00"}], self.led)

    def tearDown(self):
        monitor._j = self._j
        credits.LEDGER_FILE, credits.HEAD_FILE = self._paths

    def test_spend_is_printed_even_without_a_balance(self):
        data = report.collect(POL)
        html = report.render(data, POL)
        self.assertIn("20.06 credits spent", html)
        self.assertIn("not calibrated", html)
        self.assertIn("Spent</b> above is measured", html)
        self.assertNotIn("remaining <b>", html)

    def test_a_human_balance_turns_the_remaining_figure_on(self):
        credits.set_balance(1500, "2026-11-25", "app reading")
        data = report.collect(POL)
        html = report.render(data, POL)
        self.assertIn("remaining <b>1479.94</b>", html)
        self.assertIn("1469.91", html)      # 1499.94 - a median night of 10.03
        self.assertIn("reserve locked", html)


if __name__ == "__main__":
    unittest.main()
