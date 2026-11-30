"""STRATEGY_LOCK.md — the lock's arithmetic, pinned against the policy.

The lock is a markdown document a human executes at 22:30 SGT, which is exactly
the kind of number nobody re-checks. These tests read Amendment A's tables and
prove three things a re-read of the prose cannot: every new leg is one lot on a
Dec-18 contract with a $2,400 cap, the seven legs sum inside the $8,400 budget,
and that budget plus the held premium stays inside `options.max_open_premium_usd`.
They do not prove the prices — prices come from the 22:35 quote or the leg is
skipped (R6).
"""

import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCK = os.path.join(REPO, "STRATEGY_LOCK.md")

BUY_TOTAL = 8400.0
PER_LEG = 2400.0
HELD_AFTER_SELLS = 3357.0      # GOOGL C285 695 + NVDA P130 2,662 at cost
CONVICTION = ["NVDA", "BE", "QQQ", "META", "TSLA", "GOOGL", "AMZN"]


def _text():
    with open(LOCK) as fh:
        return fh.read()


def _amendment():
    return _text().split("## 6. Amendment A", 1)[1]


def _rows(start_leg, end_leg):
    rows = []
    for line in _amendment().splitlines():
        m = re.match(r"\|\s*(\d+)\s*\|", line)
        if m and start_leg <= int(m.group(1)) <= end_leg:
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


class TheLockedBuyLegs(unittest.TestCase):

    def test_seven_legs_one_lot_each_capped_at_the_amended_limit(self):
        rows = _rows(18, 24)
        self.assertEqual(len(rows), 7)
        for leg, name, _action, code, qty, cap in rows:
            self.assertEqual(qty, "1", "leg %s is not one lot" % leg)
            self.assertIn("2,400", cap, "leg %s cap drifted" % leg)
            self.assertRegex(code, r"^US\.[A-Z]+261218[CP]\d+$",
                             "leg %s is not a Dec-18 contract code" % leg)
            self.assertTrue(code.startswith("US.%s261218" % name),
                            "leg %s code does not belong to %s" % (leg, name))

    def test_the_cap_is_the_policy_ceiling_not_a_bigger_number(self):
        from agent import policy as policy_mod
        pol = policy_mod.load_policy()
        self.assertLessEqual(PER_LEG, float(pol["options"]["max_premium_per_order_usd"]))

    def test_conviction_order_is_the_one_written_down(self):
        self.assertEqual([r[1] for r in _rows(18, 24)], CONVICTION)

    def test_every_holding_gets_exactly_one_new_leg(self):
        # "execute call or put buy trades for all the holdings": all seven names, once
        # each. NVDA's second leg is the held P130 (leg 11), not a duplicate order.
        names = [r[1] for r in _rows(18, 24)]
        self.assertEqual(names, CONVICTION)
        self.assertIn("| 11 | NVDA | HOLD — R2 | US.NVDA261218P130000 | 11 |",
                      _text().split("## 6. Amendment A", 1)[0])

    def test_rehearsal_total_is_inside_the_budget(self):
        total = 0.0
        for line in _amendment().splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 3 and cells[1].replace(".", "").isdigit():
                total += float(cells[2].replace(",", ""))
        self.assertAlmostEqual(total, 8130.0, places=2)
        self.assertLessEqual(total, BUY_TOTAL)

    def test_budget_plus_the_held_book_stays_under_the_open_cap(self):
        from agent import policy as policy_mod
        pol = policy_mod.load_policy()
        self.assertLessEqual(BUY_TOTAL + HELD_AFTER_SELLS,
                             float(pol["options"]["max_open_premium_usd"]))

    def test_the_original_lock_is_still_there_and_still_caps_at_1200(self):
        # An amendment supersedes; it does not erase. If §3 lost its own numbers the
        # document would be a rewrite in place, which §6 is not allowed to be.
        body = _text().split("## 6. Amendment A", 1)[0]
        self.assertIn("premium ≤ **$1,200**", body)
        self.assertIn("≤ $4,800 new premium in total", body)


class ScreenAgreement(unittest.TestCase):
    def setUp(self):
        from agent import cli, tz
        self.cli = cli
        self.now = dt.datetime(2026, 11, 25, 23, 0, tzinfo=tz.SGT)
        self.symbol = "US.NVDA261218C150000"
        self.row = {"code": self.symbol, "bid_price": 7.9, "ask_price": 8.1,
                    "bid_volume": "16", "ask_volume": "78", "open_interest": "1000"}

    def pair(self, gap=60, age=0, first=None, second=None, entering=False):
        a = {"ts_sgt": (self.now - dt.timedelta(seconds=gap + age)).isoformat(),
             "rows": [dict(self.row, **(first or {}))]}
        b = {"ts_sgt": (self.now - dt.timedelta(seconds=age)).isoformat(),
             "rows": [dict(self.row, **(second or {}))]}
        return self.cli._screen_pair(a, b, self.symbol, entering, self.now, 120, 1000)

    def test_exact_bid_ask_agreement_passes_without_oi_for_exits(self):
        bid, ask = self.pair(first={"open_interest": None}, second={"open_interest": None})
        self.assertEqual(str(bid), "7.9")
        self.assertEqual(str(ask), "8.1")

    def test_either_side_may_change_and_the_second_quote_is_used(self):
        from decimal import Decimal
        for field in ("bid_price", "ask_price"):
            second = dict(self.row, **{field: self.row[field] + 0.001})
            with self.subTest(field=field):
                self.assertEqual(self.pair(second=second),
                                 (Decimal(str(second["bid_price"])),
                                  Decimal(str(second["ask_price"]))))
        self.assertEqual(self.pair(second={"bid_price": 30, "ask_price": 31}),
                         (Decimal("30"), Decimal("31")))

    def test_timing_bounds_and_expiry_are_enforced(self):
        self.pair(gap=60, age=120)
        self.pair(gap=120)
        for gap, age in ((59, 0), (121, 0), (60, 121), (60, -1)):
            with self.subTest(gap=gap, age=age), self.assertRaises(ValueError):
                self.pair(gap=gap, age=age)

    def test_missing_zero_nan_infinite_and_crossed_quotes_refuse(self):
        for value in (None, 0, -1, "NaN", "Infinity", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.pair(first={"bid_price": value})
        with self.assertRaisesRegex(ValueError, "crossed"):
            self.pair(first={"bid_price": 9})

    def test_both_reads_need_displayed_size_and_entries_need_oi(self):
        for field in ("bid_volume", "ask_volume"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.pair(second={field: 0})
        for oi in (None, 999):
            with self.subTest(oi=oi), self.assertRaises(ValueError):
                self.pair(first={"open_interest": oi}, entering=True)
        self.pair(entering=True)

    def test_missing_and_duplicate_contracts_refuse(self):
        first = {"ts_sgt": (self.now - dt.timedelta(seconds=60)).isoformat(), "rows": []}
        second = {"ts_sgt": self.now.isoformat(), "rows": [self.row]}
        for rows in ([], [dict(self.row, code="US.TSLA261218C385000")], [self.row, self.row]):
            first["rows"] = rows
            with self.subTest(rows=len(rows)), self.assertRaisesRegex(ValueError, "missing or duplicated"):
                self.cli._screen_pair(first, second, self.symbol, False, self.now, 120, 1000)


class ScreenRepricingCli(unittest.TestCase):
    def setUp(self):
        from agent import cli, tz
        self.cli = cli
        self.now = dt.datetime(2026, 11, 25, 23, 0, tzinfo=tz.SGT)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.lock = os.path.join(self.tmp, "lock.md")
        with open(self.lock, "w", encoding="utf-8") as fh:
            fh.write(_text().split(cli.FRIDAY_AMENDMENT, 1)[0])
        self.journal = os.path.join(self.tmp, "strategy.jsonl")
        self.stack.enter_context(patch("agent.cli.monitor._j", side_effect=lambda name:
                                      os.path.join(self.tmp, name)))
        self.stack.enter_context(patch("agent.ledger._now_sgt", side_effect=lambda: self.now))
        self.halts = []
        self.acks = [{"kind": "HALT", "ts_sgt": (self.now - dt.timedelta(seconds=1)).isoformat()}]
        self.stack.enter_context(patch("agent.ledger.breaker_rows", side_effect=lambda: self.halts))
        self.stack.enter_context(patch("agent.ledger.acks", side_effect=lambda: self.acks))
        self.transport = self.stack.enter_context(patch("agent.cli.broker.EnvelopeTransport"))
        self.record_ack = self.stack.enter_context(patch("agent.ledger.record_ack"))
        self.addCleanup(self.transport.assert_not_called)
        self.addCleanup(self.record_ack.assert_not_called)
        self.legs = cli._strategy_legs(_text())
        self.rows = [{"code": leg["symbol"], "bid_price": 10, "ask_price": 10.25,
                      "bid_volume": 10, "ask_volume": 10, "open_interest": 1000}
                     for leg in self.legs]

    def run_cli(self, action, raw=None):
        argv = ["strategy", action, "--file", self.lock, "--note", "operator: screen agreement"]
        if raw is not None:
            argv += ["--json", raw if isinstance(raw, str) else json.dumps(raw)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.cli.main(argv)
        return rc, buf.getvalue()

    def read(self, rows=None):
        return self.run_cli("screen-read", {"ret_code": 0,
                            "data": {"option_list": self.rows if rows is None else rows}})

    def seed_pair(self):
        self.assertEqual(self.run_cli("amend")[0], 0)
        self.now += dt.timedelta(seconds=1)
        self.assertEqual(self.read()[0], 0)
        self.now += dt.timedelta(seconds=60)
        self.assertEqual(self.read()[0], 0)

    def records(self):
        with open(self.journal) as fh:
            return [json.loads(line) for line in fh]

    def test_amendment_is_append_only_idempotent_and_preserves_text_and_hashes(self):
        self.assertEqual(self.run_cli("amend")[0], 0)
        self.assertEqual(self.run_cli("amend")[0], 0)
        rows = self.records()
        self.assertEqual(len(rows), 1)
        self.assertIn("not a real-time entitlement", rows[0]["text"])
        self.assertEqual(rows[0]["document_sha"], self.cli._sha_file(self.lock))
        self.assertEqual(len(rows[0]["policy_sha"]), 64)

    def test_all_fifteen_prices_are_journaled_without_any_order_or_ack(self):
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(len(result["priced"]), 15)
        self.assertEqual(result["size_scale"], 1.0)
        self.assertTrue(result["price_only"])
        self.assertEqual(result["upstream_freshness"], "unverified")
        self.assertEqual([r["limit_price"] for r in result["priced"][:8]], [10.0] * 8)
        self.assertEqual([r["limit_price"] for r in result["priced"][8:]], [10.25] * 7)
        self.assertEqual(result["new_premium_usd"], 7175.0)
        self.assertEqual(self.records()[-1]["event"], "screen_reprice")

    def friday_lock(self):
        with open(self.lock, "w", encoding="utf-8") as fh:
            fh.write(_text())
        self.now = self.now.replace(day=27, hour=22, minute=30)
        self.rows.append(dict(self.rows[0], code="US.NVDA261218P130000"))

    def test_friday_prices_only_the_six_calls_and_nvda_put(self):
        self.friday_lock()
        self.assertEqual(self.run_cli("amend")[0], 0)
        self.now += dt.timedelta(seconds=1)
        self.assertEqual(self.read()[0], 0)
        self.now += dt.timedelta(seconds=60)
        self.rows[-1].update(bid_price=5.75, ask_price=5.90, open_interest=None)
        self.assertEqual(self.read()[0], 0)
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(result["valid_until_sgt"], (self.now + dt.timedelta(seconds=120)).isoformat())
        self.assertEqual([r["leg"] for r in result["priced"]], [4, 5, 6, 7, 8, 9, 25])
        self.assertTrue(all(r["side"] == "sell" for r in result["priced"]))
        put = result["priced"][-1]
        self.assertEqual((put["qty"], put["limit_price"], put["premium_usd"]), (11, 5.75, 6325.0))
        self.assertEqual(result["new_premium_usd"], 0)
        self.assertEqual(self.records()[0]["section"], self.cli.FRIDAY_AMENDMENT)

    def test_friday_does_not_round_a_sell_limit(self):
        self.friday_lock()
        self.rows[-1].update(bid_price=5.755)
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(len(result["priced"]), 6)
        self.assertEqual(result["skipped"][0]["symbol"], "US.NVDA261218P130000")
        self.assertIn("cent precision", result["skipped"][0]["reason"])

    def test_friday_pair_rejects_a_preopen_read(self):
        self.friday_lock()
        self.now -= dt.timedelta(seconds=30)
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2, out)
        self.assertIn("both screen reads must be during", out)

    def test_friday_pair_expires_at_the_half_day_close(self):
        self.friday_lock()
        self.now += dt.timedelta(hours=3, minutes=28, seconds=58)
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        close = self.now + dt.timedelta(seconds=1)
        self.assertEqual(json.loads(out)["valid_until_sgt"], close.isoformat())
        self.now = close
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2, out)
        self.assertIn("regular US session is not open", out)

    def test_friday_amendment_never_prices_for_another_session(self):
        self.friday_lock()
        self.now = self.now.replace(day=26)
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2, out)
        self.assertIn("only to the Nov 27 US session", out)

    def test_an_active_halt_is_journaled_and_blocks_the_entire_reprice(self):
        self.run_cli("amend")
        self.halts.append({"state": "HALT_ACK", "ts_sgt": self.now.isoformat()})
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2)
        self.assertIn("halt still in force", out)
        self.assertEqual(self.records()[-1]["priced"], [])

    def test_nonblocking_resumption_keeps_half_size_and_allows_price_only(self):
        self.halts.append({"state": "HALT_NIGHT",
                           "ts_sgt": self.now.replace(day=24).isoformat()})
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(len(result["priced"]), 15)
        self.assertEqual(result["size_scale"], 0.5)
        self.assertTrue(result["price_only"])
        halt = self.cli.gate.halt_active(self.cli.policy_mod.load_policy(), self.now)
        self.assertEqual(halt["state"], "HALT_NIGHT_RESUMING")
        self.assertFalse(halt["blocks"])
        self.assertEqual(halt["size_scale"], 0.5)

    def test_a_new_blocking_halt_still_refuses_during_resumption(self):
        self.halts.append({"state": "HALT_NIGHT",
                           "ts_sgt": self.now.replace(day=24).isoformat()})
        self.seed_pair()
        self.halts.append({"state": "HALT_ACK", "ts_sgt": self.now.isoformat()})
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2)
        self.assertIn("halt still in force: HALT_ACK", out)
        self.assertEqual(json.loads(out)["priced"], [])

    def test_non_halt_ack_cannot_satisfy_the_human_halt_condition(self):
        self.seed_pair()
        self.halts.append({"state": "HALT_ACK", "ts_sgt": self.acks[0]["ts_sgt"]})
        self.acks.append({"kind": "other", "ts_sgt": self.now.isoformat()})
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2)
        self.assertIn("older than the halt", out)

    def test_reads_before_ack_or_amendment_are_not_reused(self):
        self.seed_pair()
        self.acks.append({"kind": "HALT", "ts_sgt": self.now.isoformat()})
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2)
        self.assertIn("must follow the ack and amendment", out)

    def test_failed_or_malformed_read_invalidates_the_latest_pair(self):
        for raw in ({"ret_code": -9}, "not-json", [], {"ret_code": 0, "data": {"option_list": [None]}}):
            with self.subTest(raw=raw):
                self.seed_pair()
                self.now += dt.timedelta(seconds=1)
                self.assertEqual(self.run_cli("screen-read", raw)[0], 2)
                self.assertEqual(self.records()[-1]["state"], "FAILED")
                rc, out = self.run_cli("reprice")
                self.assertEqual(rc, 2)
                self.assertIn("successful screen reads missing", out)

    def test_screen_read_discards_supplied_clock_and_unrelated_fields(self):
        self.read([dict(self.rows[0], ts_sgt="1999-01-01", account_card="DO-NOT-PERSIST")])
        rec = self.records()[0]
        self.assertEqual(rec["ts_sgt"], self.now.isoformat())
        self.assertNotIn("account_card", json.dumps(rec))
        self.assertNotIn("1999", json.dumps(rec))

    def test_caps_and_running_budget_skip_without_resizing(self):
        for row in self.rows[8:]:
            row.update(bid_price=19, ask_price=20)
        self.rows[8].update(bid_price=24, ask_price=25)
        self.seed_pair()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(result["new_premium_usd"], 8000.0)
        self.assertEqual(len(result["skipped"]), 3)
        self.assertIn("A1", result["skipped"][0]["reason"])
        self.assertIn("A4", result["skipped"][-1]["reason"])
        self.assertTrue(all(r["qty"] == 1 for r in result["priced"]))

    def test_changed_contract_uses_second_price_under_amendment_c(self):
        self.seed_pair()
        self.rows[0]["bid_price"] = 9.99
        self.read()
        self.now += dt.timedelta(seconds=60)
        self.rows[0]["bid_price"] = 9.98
        self.read()
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertEqual(len(result["priced"]), 15)
        self.assertEqual(result["priced"][0]["leg"], 2)
        self.assertEqual(result["priced"][0]["limit_price"], 9.98)
        self.assertEqual(result["skipped"], [])
        self.assertIn("Amendment C", self.records()[0]["section"])

    def test_original_equality_rule_is_preserved_but_superseded(self):
        text = _text()
        before, current = text.split(self.cli.SCREEN_AMENDMENT, 1)
        self.assertIn("both prices must be identical", before)
        self.assertIn("Prices may change", current)
        self.assertIn("no new buys are authorised", current)

    def test_document_drift_and_cutoff_block(self):
        self.seed_pair()
        with open(self.lock, "a") as fh:
            fh.write("\nchanged\n")
        self.assertIn("changed since journaling", self.run_cli("reprice")[1])
        self.run_cli("amend")
        self.now = self.now.replace(day=26, hour=2, minute=0)
        rc, out = self.run_cli("reprice")
        self.assertEqual(rc, 2)
        self.assertIn("cutoff", out)


if __name__ == "__main__":
    unittest.main()
