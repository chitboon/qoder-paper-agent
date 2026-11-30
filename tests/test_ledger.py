"""Ledger tests: no-double-submit, fee-visible-in-cash accounting, reconciliation."""

import json
import os
import shutil
import tempfile
import unittest

from agent import ledger


class IntentMemoisation(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.log = ledger.IntentLog(path=os.path.join(self.dir, "intents.jsonl"),
                                    terminal_path=os.path.join(self.dir, "intent_terminal.json"))
        self.payload = {"symbol": "US.IWM", "side": 1, "qty": "5", "price": "268.50"}

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_id_is_stable_across_processes(self):
        a = ledger.intent_id(self.payload)
        b = ledger.intent_id(dict(reversed(list(self.payload.items()))))
        self.assertEqual(a, b, "intent id must not depend on key order")

    def test_terminal_intent_cannot_be_re_issued(self):
        iid = self.log.write_intent(self.payload, plan_id="p1")
        self.log.mark_terminal(iid, "FILLED", {"order_id": "3382590"})
        with self.assertRaises(ledger.DuplicateOrderError):
            ledger.guard_duplicate(self.log, iid)

    def test_unknown_result_also_blocks_resubmit(self):
        """A timeout is the exact case where a retry would double the position."""
        iid = self.log.write_intent(self.payload, plan_id="p1")
        self.log.mark_terminal(iid, "UNKNOWN_RESULT", {})
        with self.assertRaises(ledger.DuplicateOrderError):
            ledger.guard_duplicate(self.log, iid)

    def test_fresh_intent_passes_the_guard(self):
        iid = self.log.write_intent(self.payload, plan_id="p1")
        ledger.guard_duplicate(self.log, iid)

    def test_different_price_is_a_different_intent(self):
        a = self.log.write_intent(self.payload, plan_id="p1")
        b = self.log.write_intent(dict(self.payload, price="269.00"), plan_id="p1")
        self.assertNotEqual(a, b)

    def test_terminal_write_is_atomic(self):
        iid = self.log.write_intent(self.payload, plan_id="p1")
        self.log.mark_terminal(iid, "CANCELLED", {})
        with open(self.log.terminal_path) as fh:
            table = json.load(fh)
        self.assertEqual(table[iid]["state"], "CANCELLED")
        self.assertFalse(os.path.exists(self.log.terminal_path + ".tmp"))

    def test_bad_terminal_state_rejected(self):
        iid = self.log.write_intent(self.payload, plan_id="p1")
        with self.assertRaises(ValueError):
            self.log.mark_terminal(iid, "MAYBE", {})


class CashAccounting(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "cash.jsonl")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_cancelled_unfilled_round_trip_costs_nothing(self):
        """Measured at 22:48-22:52 SGT: order 011 rested and was cancelled with no
        fill; every snapshot's NAV is identical, so there is no fee to infer."""
        ledger.snapshot_cash({"balance": "99994.9", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99994.9",
                              "max_power_long": "199989.8"}, "before", self.path)
        ledger.snapshot_cash({"balance": "99743.91", "hold": "250.99", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99994.9",
                              "max_power_long": "199737.82"}, "resting buy", self.path)
        ledger.snapshot_cash({"balance": "99994.9", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99994.9",
                              "max_power_long": "199989.8"}, "after cancel", self.path)
        flow = ledger.cash_flow(self.path)
        self.assertEqual(flow["balance_delta"], 0.0)
        self.assertEqual(flow["nav_delta"], 0.0)
        self.assertEqual(flow["inferred_fees_usd"], 0.0)

    def test_fee_is_inferred_because_no_record_carries_it(self):
        """The measured plumbing history: NAV fell 5.10 over 10 orders with no
        price P&L. Nothing in a fill record says 5.10 — only the NAV shortfall
        against explainable P&L does."""
        ledger.snapshot_cash({"balance": "100000", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "100000",
                              "max_power_long": "200000"}, "start", self.path)
        ledger.snapshot_cash({"balance": "99994.9", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99994.9",
                              "max_power_long": "199989.8"}, "after 4 fills", self.path)
        flow = ledger.cash_flow(self.path, realized_pnl_usd=0.0)
        self.assertAlmostEqual(flow["nav_delta"], -5.1, places=2)
        self.assertAlmostEqual(flow["inferred_fees_usd"], 5.1, places=2)
        self.assertAlmostEqual(flow["unexplained_usd"], 0.0, places=2)

    def test_fills_based_sum_would_have_understated_cost(self):
        """22:25-22:40 SGT round trip: sell 5 @ 268.51 vs buy @ 268.37 = +0.70 of
        price P&L, account moved -1.28. A dashboard built from fills alone would
        have printed +0.70; the fee is the entire difference."""
        ledger.snapshot_cash({"balance": "99996.19", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99996.19",
                              "max_power_long": "199992.38"}, "before", self.path)
        ledger.snapshot_cash({"balance": "99994.9", "hold": "0", "long_mv": "0",
                              "short_mv": "0", "total_asset": "99994.90",
                              "max_power_long": "199989.8"}, "after", self.path)
        flow = ledger.cash_flow(self.path, realized_pnl_usd=0.70)
        self.assertAlmostEqual(flow["nav_delta"], -1.29, places=2)
        self.assertAlmostEqual(flow["inferred_fees_usd"], 1.99, places=2)
        self.assertGreater(flow["inferred_fees_usd"], 0.0,
                           "fees must show up as unrecorded friction, not as profit")


class Classification(unittest.TestCase):
    def test_probe_marker_classifies_as_plumbing(self):
        self.assertEqual(ledger.classify(None, "PROBE identity hold semantics 1of2"),
                         ledger.PLUMBING)
        self.assertEqual(ledger.classify(None, "T-9 deadlock repro"), ledger.STRATEGIC)

    def test_explicit_class_beats_text(self):
        self.assertEqual(ledger.classify(ledger.ACTIVITY_MIN, "PROBE"), ledger.ACTIVITY_MIN)

    def test_plumbing_stays_in_account_metrics_out_of_signal_stats(self):
        fills = [
            {"text": "PROBE fees", "realized_pnl": 0.0, "fee": 0.99},
            {"text": "PROBE fill", "realized_pnl": 0.70, "fee": 1.98},
            {"text": "Setup A entry", "realized_pnl": 12.0, "fee": 1.98},
        ]
        split = ledger.split_by_class(fills)
        self.assertEqual(split[ledger.PLUMBING]["n"], 2)
        self.assertEqual(split[ledger.STRATEGIC]["n"], 1)
        account_total = sum(s["realized_usd"] for s in split.values())
        self.assertAlmostEqual(account_total, 12.70, places=2)
        self.assertAlmostEqual(split[ledger.STRATEGIC]["realized_usd"], 12.0, places=2)

    def test_unknown_class_raises(self):
        with self.assertRaises(ValueError):
            ledger.IntentLog(path="/tmp/x.jsonl").write_intent({"a": 1}, "p", classification="WAT")


class Reconciliation(unittest.TestCase):
    def test_consistent_book_reconciles(self):
        fills = [{"realized_pnl": 40.0}, {"realized_pnl": -12.0}]
        out = ledger.reconcile(account_nav_now=100_026.0, nav_start=100_000.0,
                              fills=fills, fees_usd=2.0)
        self.assertTrue(out["reconciled"], out)

    def test_unplanned_execution_shows_as_a_gap(self):
        """A fill happened that no reviewed plan contains: the account moved but
        the strategy ledger did not, so the benchmark line is not describing the
        plan the reviewer read."""
        out = ledger.reconcile(account_nav_now=100_500.0, nav_start=100_000.0,
                              fills=[], fees_usd=0.0, tol_usd=1.0)
        self.assertFalse(out["reconciled"])
        self.assertAlmostEqual(out["gap_usd"], 500.0, places=2)

    def test_fee_only_drag_reconciles_when_counted(self):
        out = ledger.reconcile(account_nav_now=99_994.9, nav_start=100_000.0,
                              fills=[], fees_usd=5.1)
        self.assertTrue(out["reconciled"], out)


class FlattenConfirmation(unittest.TestCase):
    pol = {"account": {}}

    def test_status_lag_does_not_block_confirmation(self):
        """F7 measured: order status can still read 2 while cash already shows the
        sell applied. Confirmation comes from position + cash, never from status."""
        ok, why = ledger.confirm_flat(
            positions=[], orders=[{"order_id": "1", "status": 2}],
            cash_info={"long_mv": 0.0, "short_mv": 0.0, "hold": 0.0}, policy=self.pol)
        self.assertTrue(ok, why)

    def test_open_position_blocks_confirmation(self):
        ok, why = ledger.confirm_flat(
            positions=[{"qty": "5"}], orders=[],
            cash_info={"long_mv": 1342.55, "short_mv": 0.0, "hold": 0.0}, policy=self.pol)
        self.assertFalse(ok)
        self.assertIn("still open", why)

    def test_residual_hold_blocks_confirmation(self):
        ok, why = ledger.confirm_flat(
            positions=[], orders=[{"status": 2}],
            cash_info={"long_mv": 0.0, "short_mv": 0.0, "hold": 250.99}, policy=self.pol)
        self.assertFalse(ok)
        self.assertIn("hold", why)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class FillReconciliation(unittest.TestCase):
    """PX-2, against the field names the live order list actually returns.

    Rows are transcribed from `sim_trade_history_order_list` on account 5829933
    (2026-11-20), not invented: `cum_qty` alongside `qty`, `avg_fill_price` as the
    string "0" when nothing traded, `realized_profit` absent, microseconds in
    `create_time`, and the order tag in `text`.
    """

    CLAIMED = {"order_id": "3386339", "symbol": "AMZN261218P230000", "side": 2,
               "qty": "1", "cum_qty": "1", "price": "1.4", "avg_fill_price": "1.54",
               "status": 4, "create_time": "1795106797000000", "market": 2,
               "text": "STRATEGIC SHORT AMZN 230P 12-18 cash-secured manual-option"}
    # A bring-up probe that no reviewed plan ever proposed. This is the row the old
    # code dropped on the floor.
    ORPHAN = {"order_id": "3382474", "symbol": "IWM", "side": 1,
              "qty": "5", "cum_qty": "5", "price": "269", "avg_fill_price": "268.37",
              "status": 4, "create_time": "1795010842000000", "market": 2,
              "text": "M0-PLUMBING-006 T-1 marks 5sh + T-10 fee"}
    # Resting and unfilled: `avg_fill_price` "0" must not become a $0.00 fill.
    RESTING = {"order_id": "3382583", "symbol": "IWM", "side": 1,
               "qty": "1", "cum_qty": "0", "price": "250", "avg_fill_price": "0",
               "status": 5, "create_time": "1795012588000000", "market": 2,
               "text": "PROBE identity hold semantics 1of2 (resting buy)"}

    TERMINAL = {"742dcc98d9562ab3": {"state": "SUBMITTED",
                                     "detail": {"order_id": "3386339"}}}
    INTENTS = {"742dcc98d9562ab3": {"intent_id": "742dcc98d9562ab3",
                                    "plan_id": "p-tonight", "classification": "STRATEGIC",
                                    "thesis_id": "a1b2c3", "payload": {"symbol": "US.AMZN"}}}

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "fills.jsonl")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def reconcile(self, rows, written=None):
        return ledger.reconcile_fills(rows, self.TERMINAL, intents=self.INTENTS,
                                      written=written if written is not None else set(),
                                      path=self.path)

    def test_an_unmatched_order_is_journaled_and_still_escalated(self):
        """Dropping it was the bug: 17 live orders, 1 claimable, so the panel showed
        one transaction over a full account. Both must be true at once."""
        res = self.reconcile([self.CLAIMED, self.ORPHAN])
        self.assertEqual(len(res["rows"]), 2)
        self.assertEqual([o["order_id"] for o in res["unclaimed"]], ["3382474"])

    def test_the_unmatched_row_says_so_instead_of_borrowing_an_attribution(self):
        res = self.reconcile([self.ORPHAN])
        row = res["rows"][0]
        self.assertEqual(row["intent_id"], "")
        self.assertEqual(row["plan_id"], "")
        self.assertEqual(row["thesis_id"], "")
        self.assertEqual(row["attribution"], "no intent on record")
        # The broker's tag is carried verbatim and never re-read as a classification:
        # the row above says PLUMBING in its text and must not claim that label.
        self.assertEqual(row["broker_text"], "M0-PLUMBING-006 T-1 marks 5sh + T-10 fee")
        self.assertEqual(row["classification"], "")

    def test_the_claimed_row_keeps_its_thesis_link(self):
        row = self.reconcile([self.CLAIMED])["rows"][0]
        self.assertEqual(row["intent_id"], "742dcc98d9562ab3")
        self.assertEqual(row["thesis_id"], "a1b2c3")
        self.assertEqual(row["classification"], "STRATEGIC")
        self.assertNotIn("attribution", row)

    def test_a_resting_order_is_not_a_zero_price_fill(self):
        row = self.reconcile([self.RESTING])["rows"][0]
        self.assertEqual(row["qty_filled"], 0.0)
        self.assertIsNone(row["realized_pnl_usd"], "absent must not become 0")
        self.assertIsNone(row["fee_usd"], "friction is never in a fill record (F3)")
        # The broker answers `avg_fill_price: "0"` for an order that never traded;
        # differencing that against a 250 limit would report a -100% slippage leg.
        self.assertIsNone(row["slip_pct"])
        self.assertEqual(row["broker_status"], 5)

    def test_a_filled_order_still_reports_slippage(self):
        row = self.reconcile([self.CLAIMED])["rows"][0]
        self.assertEqual(row["slip_pct"], round(100.0 * (1.54 - 1.4) / 1.4, 4))
        # Recorded raw, never used to decide anything: `identity.py` reads 4 = filled
        # off nine live rows while fake_broker models the reverse.
        self.assertEqual(row["broker_status"], 4)

    def test_rerunning_the_pass_duplicates_nothing(self):
        """Idempotency is the whole reason a half-finished pass may be re-run instead
        of hand-patched."""
        first = self.reconcile([self.CLAIMED, self.ORPHAN])
        written = ledger.written_order_ids(self.path)
        self.assertEqual(len(written), 2)
        again = self.reconcile([self.CLAIMED, self.ORPHAN], written=written)
        self.assertEqual(again["rows"], [])
        self.assertEqual(again["unclaimed"], [])
        self.assertEqual(len(ledger.fills(self.path)), len(first["rows"]))

    def test_the_option_contract_symbol_survives_the_normaliser(self):
        """`US.`-stripping must not mangle an OCC-style contract into something that
        cannot be looked up again."""
        row = self.reconcile([self.CLAIMED])["rows"][0]
        self.assertEqual(row["symbol"], "AMZN261218P230000")


if __name__ == "__main__":
    unittest.main()
