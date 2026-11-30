"""Dashboard acceptance tests — DASHBOARD.md §9, DAC-1..DAC-13 (DAC-2 lives in
test_gate.py, where the gate is).

The fixture is a journal tree, not a mocked object graph. The panels read what
PX-1..PX-4 write, so a test that handed `render()` a dict shaped by guesswork would
prove the guess and not the join. The numbers are internally consistent on purpose:
the position snapshot, the cash rows and the heartbeat have to agree with each other
or DAC-5 asserts arithmetic the page never performs.
"""

import datetime as dt
import json
import os
import re
import shutil
import tempfile
import unittest

from agent import attendance, broker, ledger, monitor, report, tz
from agent.policy import load_policy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SGT = tz.SGT
POL = load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

# 21:20 SGT: after the 21:15 seal, before the 22:30 open of the execution pass.
SEAL_TIME = dt.datetime(2026, 11, 19, 21, 20, tzinfo=SGT)
# 06:30 SGT: the morning brief, with nothing sealed yet for tonight.
BRIEF_TIME = dt.datetime(2026, 11, 19, 6, 30, tzinfo=SGT)

NVDA_THESIS = "a1b2c3d4e5f6a7b8c9d0"
UNH_THESIS = "e5f6a7b8c9d0e1f2a3b4"
MU_THESIS = "b2c3d4e5f6a7b8c9d0e1"
ORPHAN_THESIS = "d4e5f6a7b8c9d0e1f2a3"   # in a fill, in no approved leg (DAC-4)
TSLA_THESIS = "c3d4e5f6a7b8c9d0e1f2"

NAV = 100912.40
NVDA_MV, UNH_MV = 7204.80, 6820.00
CASH_BALANCE = NAV - NVDA_MV - UNH_MV    # 86,887.60 — so that Σmv + cash = NAV

JOURNAL_FILES = {
    "INTENTS_FILE": "intents.jsonl",
    "INTENT_TERMINAL_FILE": "intent_terminal.json",
    "CASH_FILE": "cash.jsonl",
    "FILLS_FILE": "fills.jsonl",
    "REJECTS_FILE": "rejects.jsonl",
    "BREAKER_FILE": "breakers.jsonl",
    "ACKS_FILE": "acks.jsonl",
    "HEARTBEAT_FILE": "heartbeat.json",
    "FLATTEN_FILE": "flatten.json",
    "PLANS_FILE": "plans.jsonl",
    "POSITION_SNAPSHOT_FILE": "positions.json",
    "POSITION_HISTORY_FILE": "position_history.jsonl",
    "ATTENDANCE_FILE": "attendance.json",
    "ATTENDANCE_LOG": "attendance.jsonl",
}

LEG_NVDA = {
    "symbol": "US.NVDA", "side": 1, "qty": 40, "price": 178.4, "limit_price": 179.1,
    "setup": "post-earnings drift", "reason": "sized by per_name_cap", "atr_pct": 3.1,
    "thesis_id": NVDA_THESIS, "sector": "Semiconductors", "is_exit": False,
    "event": "earnings 2026-11-19 after the close",
    "why": "guidance beat and the tape has not repriced the data-centre line",
    "refs": [{"title": "NVDA Q3 data-centre revenue up 62 percent y/y",
              "tool": "news_search", "when": "2026-11-19 20:41 SGT"},
             {"title": "Peer SK Hynix raises capex", "tool": "news_search",
              "when": "2026-11-19 20:44 SGT"}],
    "confidence": 0.62, "radar_mode": "instrumented", "entry_zone": [176.5, 180.0],
}
LEG_UNH = {
    "symbol": "US.UNH", "side": 1, "qty": 22, "price": 310.0, "limit_price": 311.0,
    "setup": "de-rating reversal", "reason": "sized by risk_budget", "atr_pct": 2.0,
    "thesis_id": UNH_THESIS, "sector": "Health care", "is_exit": False,
    "why": "membership churn is flat while the price de-rated",
    "refs": [], "radar_mode": "blind", "confidence": 0.4,
}
LEG_EXIT = {
    "symbol": "US.MU", "side": 2, "qty": 12, "price": 103.1, "limit_price": 102.0,
    "setup": "exit-rung 1", "reason": "armed by the stop ladder", "atr_pct": 2.4,
    "thesis_id": MU_THESIS, "sector": "Airlines", "is_exit": True, "refs": [],
}
REJ_TSLA = {
    "leg": {"symbol": "US.TSLA", "side": 1, "qty": 25, "thesis_id": TSLA_THESIS,
            "radar_mode": "blind", "why": "deliveries miss, no level worked",
            "setup": "gap fill", "refs": []},
    "reason": "G-18 stop-loss budget already committed 1.9 pct of NAV",
}


class DashboardFixture(unittest.TestCase):
    """A throwaway journal + plan tree, with every module global restored after."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="qoder-dash-")
        self.journal = os.path.join(self.d, "journal")
        self.plan = os.path.join(self.d, "plan")
        os.makedirs(os.path.join(self.journal, "bars"), exist_ok=True)
        os.makedirs(self.plan, exist_ok=True)
        self._saved = [(ledger, n, getattr(ledger, n))
                       for n in list(JOURNAL_FILES) + ["JOURNAL_DIR", "PLAN_DIR", "BARS_DIR"]]
        self._saved.append((monitor, "_j", monitor._j))
        ledger.JOURNAL_DIR = self.journal
        ledger.PLAN_DIR = self.plan
        ledger.BARS_DIR = os.path.join(self.journal, "bars")
        for attr, fname in JOURNAL_FILES.items():
            setattr(ledger, attr, os.path.join(self.journal, fname))
        # `monitor._j` resolves `ledger.JOURNAL_DIR` when called, but sibling tests
        # reassign the function itself; pin it so ordering cannot read the repo journal.
        monitor._j = lambda name: os.path.join(self.journal, name)
        self.data = self.html = self.md = None

    def tearDown(self):
        for mod, attr, val in self._saved:
            setattr(mod, attr, val)
        shutil.rmtree(self.d, ignore_errors=True)

    # -- journal helpers ----------------------------------------------------
    def jread(self, name):
        with open(os.path.join(self.journal, name), encoding="utf-8") as fh:
            return json.load(fh)

    def jwrite(self, name, obj):
        with open(os.path.join(self.journal, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def jlines(self, name, rows):
        with open(os.path.join(self.journal, name), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def planwrite(self, name, obj):
        with open(os.path.join(self.plan, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def write_plan(self, approved=(LEG_NVDA, LEG_UNH, LEG_EXIT), rejected=(REJ_TSLA,),
                   radar_mode="instrumented", no_trade_reason=None, n_candidates=4):
        self.planwrite("last_decision.json", {
            "approved": list(approved),
            "rejected": list(rejected),
            "data_gaps": ["options chain unavailable"],
            "post_gross_pct": 100.0 * (NVDA_MV + UNH_MV) / NAV,
        })
        self.planwrite("last_plan.json", {"candidates": [dict(LEG_NVDA), dict(LEG_UNH),
                                                         dict(REJ_TSLA["leg"])]})
        self.planwrite("radar.json", {
            "schema": 1, "mode": radar_mode,
            "as_of_sgt": "2026-11-19T20:52:00+08:00", "market_state": "POST",
            "no_trade_reason": no_trade_reason,
            "data_gaps": ["options chain unavailable"],
            "n_candidates": n_candidates,
            "recorded_sgt": "2026-11-19T20:53:00+08:00"})
        self.planwrite("seal.json", {"plan_sha": "f0e1d2c3b4a5968778899aab",
                                     "policy_sha": "1234567890abcdef1234",
                                     "sealed_at_sgt": "2026-11-19T21:15:04+08:00"})

    def write_journal(self):
        """Rows in the shapes PX-2/PX-3/PX-4 write, including the quirks: a fill whose
        fee is null because it never appears in a fill record, an orphan thesis, an
        unfilled ticket, and stops keyed by bare symbol against positions that are not."""
        self.jlines("fills.jsonl", [
            {"intent_id": "11112222333344445555", "order_id": "o1",
             "plan_id": "121212121212", "classification": ledger.STRATEGIC,
             "thesis_id": NVDA_THESIS, "symbol": "US.NVDA", "side": 1, "qty_asked": 40,
             "qty_filled": 40, "limit_price": 179.1, "avg_fill_price": 178.11,
             "slip_pct": -0.163, "realized_pnl_usd": None, "fee_usd": None,
             "market": 100, "broker_status": "4",
             "broker_ts_raw": "2026-11-18 08:01:44.512",
             "ts_sgt": "2026-11-19T21:20:11+08:00", "time_basis": "reconciled"},
            {"intent_id": "55556666777788889999", "order_id": "o2",
             "plan_id": "121212121212", "classification": ledger.PLUMBING,
             "thesis_id": MU_THESIS, "symbol": "US.MU", "side": 2, "qty_asked": 12,
             "qty_filled": 6, "limit_price": 102.0, "avg_fill_price": 103.1,
             "slip_pct": None, "realized_pnl_usd": 1020.0, "fee_usd": None,
             "market": 2, "broker_status": "4",
             "broker_ts_raw": "2026-11-17 07:59:01.001",
             "ts_sgt": "2026-11-18T21:04:02+08:00", "time_basis": "reconciled"},
            {"intent_id": "99990000111122223333", "order_id": "o3",
             "plan_id": "343434343434", "classification": ledger.STRATEGIC,
             "thesis_id": ORPHAN_THESIS, "symbol": "US.AAPL", "side": 1, "qty_asked": 30,
             "qty_filled": 0, "limit_price": 231.0, "avg_fill_price": None,
             "slip_pct": None, "realized_pnl_usd": None, "fee_usd": None,
             "market": 100, "broker_status": "5",
             "broker_ts_raw": "2026-11-16 08:10:00.000",
             "ts_sgt": "2026-11-17T21:11:00+08:00", "time_basis": "reconciled"},
            {"intent_id": "abcd0000111122223333", "order_id": "o4",
             "plan_id": "343434343434", "classification": ledger.STRATEGIC,
             "thesis_id": UNH_THESIS, "symbol": "US.UNH", "side": 1, "qty_asked": 22,
             "qty_filled": None, "limit_price": 311.0, "avg_fill_price": None,
             "slip_pct": None, "realized_pnl_usd": None, "fee_usd": None,
             "market": 2, "broker_status": "3",
             "broker_ts_raw": None, "ts_sgt": "2026-11-19T21:22:09+08:00",
             "time_basis": "local"},
        ])
        self.jlines("nav_history.jsonl", [
            {"trading_date": "2026-11-13", "nav": 100000.00},
            {"trading_date": "2026-11-16", "nav": 100412.00},
            {"trading_date": "2026-11-17", "nav": 100188.50},
            {"trading_date": "2026-11-18", "nav": 100806.20},
        ])
        self.jwrite("positions.json", {
            "as_of_sgt": "2026-11-19T19:05:00+08:00", "nav": NAV,
            "source": "sim_trade_position_list",
            "cash": {"balance": CASH_BALANCE, "max_power_long": 88123.0},
            "rows": [
                {"symbol": "US.NVDA", "qty": 40, "qty_avbl": 40, "cost_price": 178.11,
                 "cur_price": 180.12, "mv": NVDA_MV,
                 "weight_pct": 100.0 * NVDA_MV / NAV, "unrealized_usd": 80.40,
                 "unrealized_pct": 1.13, "unmeasured": False, "held_sessions": 1,
                 "thesis_id": NVDA_THESIS},
                {"symbol": "US.UNH", "qty": 22, "qty_avbl": 22, "cost_price": 310.00,
                 "cur_price": 310.00, "mv": UNH_MV,
                 "weight_pct": 100.0 * UNH_MV / NAV, "unrealized_usd": 0.0,
                 "unrealized_pct": 0.0, "unmeasured": False, "held_sessions": 3},
            ]})
        self.jlines("position_history.jsonl", [
            {"trading_date": "2026-11-17", "symbol": "US.NVDA", "close": 175.20,
             "mv": 7008.0, "unrealized_usd": -120.0},
            {"trading_date": "2026-11-18", "symbol": "US.NVDA", "close": 178.90,
             "mv": 7156.0, "unrealized_usd": 40.0},
            {"trading_date": "2026-11-17", "symbol": "US.UNH", "close": 305.10,
             "mv": 6712.2, "unrealized_usd": -107.8},
            {"trading_date": "2026-11-18", "symbol": "US.UNH", "close": 309.00,
             "mv": 6798.0, "unrealized_usd": -22.0},
        ])
        self.jwrite("benchmarks.json", {
            "SPY": {"series": [["2026-11-13", 100.0], ["2026-11-16", 100.9],
                               ["2026-11-17", 100.4], ["2026-11-18", 101.2]]},
            "QQQ": {"series": [["2026-11-13", 100.0], ["2026-11-16", 101.6],
                               ["2026-11-17", 100.8], ["2026-11-18", 102.1]]}})
        # `UNH` without the market prefix on purpose (DAC-9): the two files come from
        # different passes and the lookup may not care.
        self.jwrite("stops.json", {"US.NVDA": {"trigger": 170.0, "atr_pct": 3.1,
                                               "rung": 1, "side": 1},
                                   "UNH": {"trigger": 295.0, "atr_pct": 2.0, "rung": 0}})
        self.jwrite("heartbeat.json", {"nav": NAV, "state": "OK",
                                       "gross_pct": 100.0 * (NVDA_MV + UNH_MV) / NAV,
                                       "breakers": [],
                                       "ts_sgt": "2026-11-19T20:50:00+08:00"})
        self.jlines("cash.jsonl", [
            {"ts_sgt": "2026-11-13T21:00:00+08:00", "balance": 100000.0,
             "total_asset": 100000.0, "cash": 100000.0, "max_power_long": 200000.0},
            {"ts_sgt": "2026-11-19T19:00:00+08:00", "balance": CASH_BALANCE,
             "total_asset": NAV, "cash": CASH_BALANCE, "max_power_long": 88123.0},
        ])
        self.jwrite("credits.json", {"starting_balance": 2000,
                                     "spent": [{"credits": 12, "task": "radar",
                                                "ts_sgt": "2026-11-19T20:52:00+08:00"}]})
        self.jlines("alerts.jsonl", [
            {"ts_sgt": "2026-11-19T02:11:00+08:00", "kind": "stop_triggered",
             "symbol": "US.MU", "why": "rung 1 through 104.00"}])
        self.jwrite("attendance.json", {"covers_until": "2026-11-20T12:00:00+08:00",
                                        "granted_sgt": "2026-11-18T22:00:00+08:00",
                                        "why": "caffeinate held for the session"})

    def populate(self):
        self.write_plan()
        self.write_journal()

    def artefact(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def build(self, now=SEAL_TIME):
        self.data = report.collect(POL, now)
        self.html = report.render(self.data, POL)
        self.md = report.render_briefing(self.data, POL)
        return self.data


class Transactions(DashboardFixture):
    """DAC-1, DAC-3, DAC-4 — the transaction and its reason."""

    def setUp(self):
        super().setUp()
        self.populate()
        self.build()

    def test_dac1_strategic_buy_shows_price_qty_slip_and_thesis(self):
        nvda = [f for f in self.data["fills"] if f["symbol"] == "US.NVDA"][0]
        self.assertEqual(nvda["classification"], ledger.STRATEGIC)
        self.assertEqual(nvda["thesis_state"], "ok")
        p1 = report._p1(self.data, POL)
        self.assertIn("179.10", p1)          # limit
        self.assertIn("178.11", p1)          # fill
        self.assertIn("40/40", p1)           # asked / filled
        self.assertIn("-0.163%", p1)         # slip
        self.assertIn("guidance beat and the tape has not repriced", p1)
        self.assertIn("post-earnings drift", self.html)

    def test_dac3_expanded_chain_carries_refs_verbatim_and_mode(self):
        chain = report._chain(self.data["fills"][0], None, LEG_NVDA)
        self.assertIn("NVDA Q3 data-centre revenue up 62 percent y/y", chain)
        self.assertIn("Peer SK Hynix raises capex", chain)
        self.assertIn("news_search", chain)
        self.assertIn("instrumented", chain)
        self.assertIn("asked 40", chain)
        self.assertIn("sized by per_name_cap", chain)
        self.assertIn("earnings 2026-11-19 after the close", chain)
        # A blind-mode candidate says so rather than looking like a researched one.
        unh = [f for f in self.data["fills"] if f["symbol"] == "US.UNH"][0]
        unh_chain = report._chain(unh, None, LEG_UNH)
        self.assertIn("blind mode", unh_chain)
        self.assertIn("no citation", unh_chain)

    def test_dac4_orphan_thesis_renders_missing_and_is_counted(self):
        self.assertEqual(self.data["thesis_gaps"], 1)
        self.assertIn("thesis missing", self.html)
        strip = " ".join(self.data["warnings"])
        self.assertIn("no recoverable thesis", strip)
        self.assertIn("1 transaction(s)", strip)

    def test_d10_an_order_of_the_venues_own_is_not_counted_as_our_broken_chain(self):
        """The two findings stay two numbers.

        A pre-agent order used to land in `thesis_gaps` beside a genuine unresolved
        thesis, so the strip accused the seal of a trade that never passed through it —
        and the count it quoted stopped meaning the thing DR-12 is about.
        """
        rows = list(ledger.fills())
        rows.append(dict(rows[0], intent_id="", plan_id="", thesis_id="",
                         classification="", attribution="no intent on record",
                         order_id="3386339", symbol="AMZN261218P230000",
                         broker_text="STRATEGIC SHORT AMZN 230P cash-secured"))
        self.jlines("fills.jsonl", rows)
        self.build()
        self.assertEqual(self.data["thesis_gaps"], 1)
        self.assertEqual(self.data["unattributed_orders"], 1)
        strip = " ".join(self.data["warnings"])
        self.assertIn("1 transaction(s) have no recoverable thesis", strip)
        self.assertIn("1 order(s) on the venue match no intent of ours", strip)
        self.assertIn("no intent on record", self.html)
        self.assertIn("1 from no intent of ours", self.html)

    def test_dac4_approved_leg_wins_a_thesis_collision(self):
        """A rejected leg must not overwrite the approved one that shares its id:
        the fill joined to it, so the page would explain a trade with a refusal."""
        stolen = dict(REJ_TSLA["leg"])
        stolen["thesis_id"] = NVDA_THESIS
        self.write_plan(approved=(LEG_NVDA,), rejected=[{"leg": stolen,
                                                         "reason": "G-4 concentration"}])
        self.build()
        idx = report.thesis_index(self.data["decision"])
        self.assertEqual(idx[NVDA_THESIS]["symbol"], "US.NVDA")
        self.assertNotIn("_rejected", idx[NVDA_THESIS])
        self.assertIn("guidance beat and the tape has not repriced",
                      report._p1(self.data, POL))

    def test_partial_and_unconfirmed_states_are_distinct(self):
        """DAC-12's negative paths: a partial fill, an unfilled ticket and an order
        whose result is unknown are three different facts."""
        p1 = report._p1(self.data, POL)
        self.assertIn("partial", p1)
        self.assertIn("no fill", p1)
        self.assertIn("unconfirmed", p1)
        self.assertNotIn("None", p1)


class Holdings(DashboardFixture):
    """DAC-5, DAC-6, DAC-9 — the book, its risk, and the join that makes it readable."""

    def setUp(self):
        super().setUp()
        self.populate()
        self.build()

    def test_dac5_panels_reconcile_to_the_header(self):
        mv = sum(float(p["mv"]) for p in self.data["positions"])
        # AC-15's tolerance: `ledger.reconcile(..., tol_usd=1.0)`.
        self.assertLessEqual(abs(mv + CASH_BALANCE - NAV), 1.0)
        self.assertAlmostEqual(self.data["gross_pct"], 100.0 * mv / NAV, places=2)
        self.assertIn("NAV", self.html)
        self.assertIn("$100,912.40", self.html)
        self.assertIn("%.1f%%" % self.data["gross_pct"], self.html)
        # Σ cash at risk must be the arithmetic the G-18 bar is drawn against.
        risk = 40 * (180.12 - 170.0) + 22 * (310.0 - 295.0)
        # The denominator comes from the policy on disk, not from a number copied into
        # this file: G-18 was amended 2.0 -> 4.5 upstream and a hardcoded 0.02 turned a
        # legitimate risk retune into a display test failing on the dashboard's side.
        budget = POL["risk"]["stop_loss_budget_max_pct_nav"] / 100.0 * NAV
        self.assertIn("%s / %s" % (format(risk, ",.2f"),
                                   format(budget, ",.2f")), self.html)

    def test_dac6_unarmed_holding_renders_red_and_drops_the_header_badge(self):
        # The header is one sticky strip of four numbers; its health is a badge at the
        # right end, not a sixth card, so this pins the badge rather than a State KPI.
        state_ok = 'class="badge b-ok" style="margin-left:auto">OK · all armed'
        self.assertIn(state_ok, self.html)          # every name is watched
        self.assertNotIn("NO STOP ARMED", self.html)
        self.assertEqual(self.data["unarmed"], [])

        stops = self.jread("stops.json")
        del stops["UNH"]
        self.jwrite("stops.json", stops)
        self.build()
        self.assertIn("NO STOP ARMED", self.html)
        self.assertEqual(self.data["unarmed"], ["US.UNH"])
        self.assertNotIn(state_ok, self.html)
        self.assertIn('class="badge b-warn" style="margin-left:auto">', self.html)
        self.assertIn("1 unguarded", self.html)
        self.assertIn("no synthetic stop armed", " ".join(self.data["warnings"]))
        self.assertIn("**none armed**", self.md)
        self.assertIn("no synthetic stop armed", self.md)

    def test_dac9_symbol_forms_join_across_the_journal(self):
        """`US.NVDA` and `NVDA` are the same holding. A naive equality miss does not
        fail loudly — it silently drops a stop, a sector or a thesis."""
        self.assertEqual(ledger.norm_symbol("US.NVDA"), "NVDA")
        self.assertEqual(ledger.norm_symbol("nvda"), "NVDA")
        self.assertEqual(ledger.norm_symbol("US.BRK.B"), "BRK.B")
        stops = self.jread("stops.json")
        self.assertEqual(report._stop_for(stops, "US.UNH").get("trigger"), 295.0)
        self.assertEqual(report._stop_for(stops, "UNH").get("trigger"), 295.0)
        self.assertEqual(report._stop_for(stops, "US.MU"), {})
        # The UNH row is defended (stop keyed bare) and carries its sector from the plan.
        self.assertIn("Health care", self.html)
        self.assertNotIn("NO STOP ARMED", self.html)
        # The dual US encoding: the account answers with market 2 where the request
        # said 100, and a fill carrying either still has to join to its thesis.
        self.assertEqual({f["market"] for f in ledger.fills()}, {2, 100})
        by_order = {f["order_id"]: f for f in self.data["fills"]}
        self.assertEqual([by_order[o]["symbol"] for o in ("o1", "o2", "o4")],
                         ["US.NVDA", "US.MU", "US.UNH"])
        self.assertEqual(by_order["o4"]["thesis_state"], "ok")
        # o2 is a stop-ladder exit: it names the rung that fired and claims no thesis.
        self.assertEqual(by_order["o2"]["thesis_state"], "mechanical")

    def test_dac8_missing_broker_fields_render_a_dash_not_a_number(self):
        snap = self.jread("positions.json")
        unh = snap["rows"][1]
        unh.update({"cur_price": None, "mv": None, "weight_pct": None,
                    "unrealized_usd": None, "unrealized_pct": None,
                    "unmeasured": True, "qty_avbl": 9})
        self.jwrite("positions.json", snap)
        self.build()
        self.assertIn("— (no reading)", self.html)
        self.assertIn("— (unmeasured)", self.html)
        self.assertIn("unmeasured", self.html)
        self.assertIn("locked", self.html)
        for body in (self.html, self.md):
            self.assertNotIn("None", body)
            self.assertNotIn("nan", body.lower().replace("finance", ""))

    def test_a_held_name_with_no_stop_spec_is_not_counted_as_risk(self):
        """The G-18 bar must not be drawn from a sum that includes nothing: an
        unarmed row contributes no cash at risk and says so."""
        self.jwrite("stops.json", {"US.NVDA": {"trigger": 170.0, "atr_pct": 3.1,
                                               "rung": 1}})
        self.build()
        self.assertIn("Cash at risk", self.html)
        self.assertEqual(self.data["unarmed"], ["US.UNH"])


class TrendAndBriefing(DashboardFixture):
    """DAC-7, DAC-10, DAC-11, DAC-13 — the empty night, the two renderers, the scan."""

    def setUp(self):
        super().setUp()
        self.populate()
        self.build()

    def test_d6_benchmark_on_disk_silences_the_unbenchmarked_warning(self):
        """D-6 read from the other side: the warning is only worth having if it stops
        when the data arrives, or a reader learns to ignore the strip."""
        self.assertNotIn("unbenchmarked", " ".join(self.data["warnings"]))
        bench = self.jread("benchmarks.json")
        del bench["QQQ"]
        self.jwrite("benchmarks.json", bench)
        self.build()
        self.assertNotIn("unbenchmarked", " ".join(self.data["warnings"]))
        bench["SPY"]["series"] = bench["SPY"]["series"][:1]
        self.jwrite("benchmarks.json", bench)
        self.build()
        self.assertIn("unbenchmarked", " ".join(self.data["warnings"]))

    def test_dac10_briefing_and_page_agree_on_every_kpi(self):
        vals = [report._fmt_usd(self.data["nav"]),
                report._fmt_pct(self.data["daily_pct"]),
                report._fmt_pct(self.data["total_pct"]),
                "%.1f%%" % self.data["gross_pct"],
                report._friction(self.data["cash"])]
        for v in vals:
            self.assertIn(v, self.html, "missing from the page: %s" % v)
            self.assertIn(v, self.md, "missing from the briefing: %s" % v)
        self.assertEqual(self.data["thesis_gaps"], self.md.count("thesis missing"))
        self.assertIn("1988.00 of 2000", self.html)
        self.assertIn("B0 <b>2000.00</b>", self.html)
        self.assertIn("reserve locked", self.html)

    def test_dac10_the_two_renderers_read_one_collect_call(self):
        """`render_briefing` must not re-read the journal: a second read is a second
        opinion, and the two artefacts drift."""
        before = dict(self.data)
        report.render_briefing(self.data, POL)
        self.assertEqual(self.data, before)

    def test_dac11_clean_render_carries_no_account_identifier(self):
        hits = report.find_secrets(self.data, self.html, self.md,
                                   json.dumps(self.data, default=str))
        self.assertEqual(hits, [])
        out = os.path.join(self.d, "dashboard")
        paths = report.write(self.data, POL, out_dir=out)
        for key in ("html", "briefing", "json"):
            body = self.artefact(paths[key])
            self.assertNotIn("account_authorized_trd_accs", body)
        # The published artefacts carry no account-length run at all. `data.json` does
        # hold our own 20-char intent ids, which is why the scanner masks identifiers it
        # can attribute before it looks for ones it cannot (DAC-11).
        for key in ("html", "briefing"):
            body = self.artefact(paths[key])
            self.assertIsNone(re.search(r"(?<!\d)\d{16,19}(?!\d)", body),
                              "%s carries an account-length run" % key)

    def test_dac11_a_tainted_payload_blocks_the_write_entirely(self):
        """Fail closed: half a page is worse than no page, and the warning would have
        to be printed inside the artefact that leaks."""
        snap = self.jread("positions.json")
        snap["rows"][0]["card_no"] = "5829933123456789"
        self.jwrite("positions.json", snap)
        self.build()
        out = os.path.join(self.d, "dashboard")
        with self.assertRaises(report.SecretInOutput):
            report.write(self.data, POL, out_dir=out)
        self.assertFalse(os.path.exists(os.path.join(out, "index.html")))
        self.assertFalse(os.path.exists(os.path.join(out, "briefing.md")))

    def test_dac11_our_own_identifiers_are_not_flagged(self):
        """The page shows intent / plan / order ids on purpose. If the scanner cannot
        tell a 12-char hash from a card number it will block every real render."""
        real = ledger.fills()[3]["intent_id"]          # abcd0000111122223333
        self.assertEqual(len(real), 20)
        for shown in (real, real[:12], self.data["seal"]["plan_sha"],
                      self.data["seal"]["plan_sha"][:12]):
            self.assertEqual(report.find_secrets(self.data, "intent %s end" % shown),
                             [], "own identifier flagged: %s" % shown)
        self.assertNotEqual(report.find_secrets(self.data, "acct 5829933123456789"), [])

    def test_dac13_brief_without_a_sealed_plan_says_not_yet_generated(self):
        shutil.rmtree(self.plan)
        os.makedirs(self.plan)
        self.build(now=BRIEF_TIME)
        self.assertIn("not yet generated", self.html)
        self.assertIn("seals 21:15", self.html)
        self.assertNotIn("no legs approved", self.html)
        self.assertIn("no sealed plan on disk", self.md)

    def test_dac13_sealed_empty_plan_reports_the_reason_not_a_blank_table(self):
        self.write_plan(approved=(), rejected=(), no_trade_reason="nothing cleared G-19")
        self.build()
        self.assertIn("0 legs sealed", self.html)
        self.assertIn("nothing cleared G-19", self.html)
        self.assertIn("nothing cleared G-19", self.md)
        self.assertNotIn("not yet generated", self.html)

    def test_dac13_gate_refusal_without_a_reason_still_says_which_it_was(self):
        self.write_plan(approved=(), rejected=(REJ_TSLA,), no_trade_reason=None)
        self.build()
        self.assertIn("0 legs sealed", self.html)
        self.assertIn("every candidate was refused by the gate", self.html)
        self.assertIn("G-18 stop-loss budget", self.html)

    def test_dac7_an_empty_night_renders_a_complete_page(self):
        """No files at all: the page must still say what each number would mean."""
        for fname in list(JOURNAL_FILES.values()) + ["stops.json", "benchmarks.json",
                                                     "credits.json", "alerts.jsonl"]:
            path = os.path.join(self.journal, fname)
            if os.path.exists(path):
                os.remove(path)
        shutil.rmtree(self.plan)
        os.makedirs(self.plan)
        self.build(now=BRIEF_TIME)
        self.assertIn("no tickets", self.html)
        self.assertIn("flat — no position", self.html)
        self.assertIn("not calibrated", self.html)      # credits B0, G-31
        self.assertIn("unbenchmarked", " ".join(self.data["warnings"]))
        for body in (self.html, self.md):
            self.assertNotIn("None", body)
            self.assertNotIn("NaN", body)
            self.assertNotIn("<td></td>", body)
        self.assertIn("No tickets ran", self.md)


class AttendanceAndHalt(DashboardFixture):
    """The page is also the record of whether the machine kept its promise."""

    def test_a_halt_is_named_on_the_page_and_in_the_briefing(self):
        self.populate()
        self.jlines("breakers.jsonl", [
            {"state": "HALT_ACK", "why": "G-8: daily loss through -1.5%",
             "nav": 98500.0, "ts_sgt": "2026-11-19T02:40:00+08:00"}])
        self.build()
        halt = self.data["halt"]
        self.assertTrue(halt, "the entry path would be refusing tonight")
        self.assertTrue(halt["blocks"])
        self.assertIn("HALT", self.html)
        self.assertIn("G-8: daily loss through -1.5%", self.html)
        self.assertIn("new entries are blocked", self.html)
        self.assertIn("HALT_ACK", self.md)
        # A halt outranks the monitor's own last reading, which still says OK.
        self.assertEqual(self.data["state"], "OK")

    def test_no_attendance_lease_is_a_warning_not_a_silence(self):
        self.populate()
        os.remove(ledger.ATTENDANCE_FILE)
        self.build()
        self.assertFalse(self.data["attendance"]["covered"])
        self.assertIn("no attendance lease", " ".join(self.data["warnings"]))
        self.assertIn("Attendance lease", self.md)



class DailyLedger(DashboardFixture):
    """DAC-14, DAC-16 — P5, and the arithmetic it is allowed to claim."""

    def setUp(self):
        super().setUp()
        self.populate()

    def rows(self, data):
        return {r["trading_date"]: r for r in data["daily"]}

    def test_dac14_one_session_on_record_prints_no_daily_change(self):
        # DR-37: the freeze NAV is an origin, not a yesterday. A `+0.00%` here would be
        # a prior close invented by the renderer.
        self.jlines("nav_history.jsonl",
                    [{"trading_date": "2026-11-18", "nav": 100806.20,
                      "note": "flat at close",
                      "ts_sgt": "2026-11-19T05:00:00+08:00"}])
        data = self.build(now=dt.datetime(2026, 11, 18, 21, 20, tzinfo=SGT))
        r = self.rows(data)["2026-11-18"]
        self.assertTrue(r["first"])
        self.assertIsNone(r["delta_usd"])
        self.assertIsNone(r["delta_pct"])
        self.assertFalse(r["balances"])
        self.assertIn("first session on record", self.html)
        self.assertIn("first session on record", self.md)
        # The since-freeze column is the one allowed to use the freeze number.
        self.assertAlmostEqual(r["since_freeze_pct"],
                               round(100.0 * (100806.20 - POL["meta"]["account_nav_at_freeze"])
                                     / POL["meta"]["account_nav_at_freeze"], 2))

    def test_dac14_the_second_row_is_the_difference_of_exactly_two_numbers(self):
        self.jlines("nav_history.jsonl",
                    [{"trading_date": "2026-11-17", "nav": 100188.50},
                     {"trading_date": "2026-11-18", "nav": 100806.20}])
        data = self.build(now=dt.datetime(2026, 11, 18, 21, 20, tzinfo=SGT))
        r = self.rows(data)["2026-11-18"]
        self.assertAlmostEqual(r["delta_usd"], 617.70, places=2)
        # Two decimals is the precision the ledger reports at, so the row and the caption
        # cannot disagree about the same session. The assertion states that choice.
        self.assertEqual(r["delta_pct"], round(100.0 * 617.70 / 100188.50, 2))
        # The page shows that difference rather than the DR-37 placeholder: the newest row
        # is the first one on screen, so its NAV is followed by its Δ.
        self.assertIn("$100,806.20</td><td class='mono'>$617.70</td>", self.html)

    def test_dac16_a_balanced_session_reports_no_residual_and_a_fee_does(self):
        # Δ$ must equal realised + Δopen P&L or say what is left over. The fixture is
        # rebuilt so the numbers are ones this test chose, not ones the big fixture
        # happens to nearly satisfy.
        self.jlines("nav_history.jsonl",
                    [{"trading_date": "2026-11-17", "nav": 100000.00},
                     {"trading_date": "2026-11-18", "nav": 100340.00}])
        self.jlines("position_history.jsonl",
                    [{"trading_date": "2026-11-17", "symbol": "US.NVDA", "close": 175.20,
                      "mv": 7008.0, "weight_pct": 7.0, "unrealized_usd": -100.0},
                     {"trading_date": "2026-11-18", "symbol": "US.NVDA", "close": 178.90,
                      "mv": 7156.0, "weight_pct": 7.1, "unrealized_usd": 40.0}])
        self.jlines("fills.jsonl", [dict(
            ledger.fills()[0], realized_pnl_usd=200.0, fee_usd=None,
            ts_sgt="2026-11-18T22:47:00+08:00")])
        data = self.build(now=dt.datetime(2026, 11, 18, 23, 0, tzinfo=SGT))
        r = self.rows(data)["2026-11-18"]
        self.assertTrue(r["balances"], "all three terms are measured")
        self.assertEqual(r["residual_usd"], 0.0)
        # The per-row marker, not the word: the panel caption explains what a residual
        # *would* mean on every page, balanced or not.
        self.assertNotIn("unexplained in Δ$", self.html)
        # Now move the NAV by one dollar more than the P&L explains: that dollar is a
        # fee the broker put in the balance and nowhere else (G-30), and the row has to
        # own the gap rather than smooth it into either half.
        self.jlines("nav_history.jsonl",
                    [{"trading_date": "2026-11-17", "nav": 100000.00},
                     {"trading_date": "2026-11-18", "nav": 100339.00}])
        data = self.build(now=dt.datetime(2026, 11, 18, 23, 0, tzinfo=SGT))
        r = self.rows(data)["2026-11-18"]
        self.assertAlmostEqual(r["residual_usd"], -1.00, places=2)
        self.assertIn("$-1.00 unexplained in Δ$", self.html)
        self.assertIn("$-1.00 unexplained in Δ$", self.md)

    def test_a_plumbing_session_says_zero_and_why(self):
        # G-32: plumbing is excluded from signal statistics but it is real cash. `—`
        # would imply the night was unmeasured; `0.00 · plumbing` is the actual fact.
        self.jlines("fills.jsonl", [dict(
            ledger.fills()[1], realized_pnl_usd=0.0, ts_sgt="2026-11-18T22:47:00+08:00")])
        self.build()
        r = self.rows(self.data)["2026-11-18"]
        self.assertEqual(r["realized_usd"], 0.0)
        self.assertTrue(r["plumbing_only"])
        self.assertIn("realised is plumbing (G-32)", self.html)

    def test_p5_counts_the_window_from_the_policy_not_from_weekdays(self):
        self.build()
        # DR-39, relative to the render: at the 11-19 seal tonight's session (opens
        # 22:30 SGT) is still ahead, and 2026-11-26 never appears because the policy
        # lists it under `closed`. A weekday count gets both of those wrong.
        self.assertEqual(self.data["upcoming_sessions"],
                         ["2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24",
                          "2026-11-25", "2026-11-27"])
        self.assertNotIn("2026-11-26", self.data["upcoming_sessions"])
        self.assertIn("6 US session(s) left", self.html)
        self.assertIn("session(s) left before trading closes", self.md)

    def test_the_row_still_reading_is_marked_as_in_progress(self):
        # The render's own session has no close on record, so its NAV is the heartbeat's,
        # not a settlement. Printing it unlabelled would be the page claiming a number it
        # does not have.
        self.jlines("nav_history.jsonl",
                    [{"trading_date": "2026-11-17", "nav": 100188.50},
                     {"trading_date": "2026-11-16", "nav": 100412.00}])
        self.build()
        self.assertEqual(self.data["trading_date"], "2026-11-18")
        r = self.rows(self.data)["2026-11-18"]
        self.assertTrue(r["live"])
        self.assertIn("in progress", self.html)
        self.assertIn("*(in progress)*", self.md)


class SessionAttribution(DashboardFixture):
    """DAC-15 and D-9: the SGT clock and the US session are not the same bucket."""

    def setUp(self):
        super().setUp()
        self.populate()
        # One night, two stamps either side of SGT midnight. The regular session runs
        # 22:30 -> 05:00 SGT, so a `ts_sgt[:10]` group-by splits every real night in two.
        self.jlines("fills.jsonl", [
            dict(ledger.fills()[0], realized_pnl_usd=140.0, order_id="pre",
                 ts_sgt="2026-11-18T22:47:00+08:00"),
            dict(ledger.fills()[0], realized_pnl_usd=-60.0, order_id="post",
                 ts_sgt="2026-11-19T01:12:00+08:00"),
        ])

    def test_both_sides_of_midnight_are_one_session_for_the_strip(self):
        self.build()
        days = [s["date"] for s in self.data["sessions"]]
        self.assertEqual(days, ["2026-11-18"])
        self.assertEqual(self.data["sessions"][0]["orders"], 2)

    def test_and_one_session_for_the_ledger(self):
        self.build()
        r = {x["trading_date"]: x for x in self.data["daily"]}["2026-11-18"]
        self.assertEqual(r["realized_usd"], 80.0)


CATALYST_ROWS = [
    {"event_day": "2026-11-20", "source": broker.CALENDAR_TOOL,
     "unique_id": "ev-1", "event_text": "CPI y/y", "country": "US", "currency": "USD",
     "star": 3, "predictive": "2.6", "previous": "2.5", "unit": "%",
     "event_time": 1795954200, "event_sgt": "2026-11-21T02:30:00+08:00",
     "fetched_sgt": "2026-11-20T06:00:00+08:00"},
    {"event_day": "2026-11-23", "source": broker.CALENDAR_TOOL,
     "unique_id": "ev-2", "event_text": "Existing home sales", "country": "US",
     "currency": "USD", "star": 1, "previous": "4.06M",
     "event_time": 1796215800, "event_sgt": "2026-11-23T22:00:00+08:00",
     "fetched_sgt": "2026-11-20T06:00:00+08:00"},
]


class Catalysts(DashboardFixture):
    """DAC-17, DAC-18 — P6: what the platform scheduled, and what the plan asserted."""

    def setUp(self):
        super().setUp()
        self.populate()

    def test_dac17_no_feed_names_the_producer_instead_of_rendering_nothing(self):
        # DR-42: an empty table teaches the reader that nothing is scheduled.
        self.build()
        self.assertIn("python3 -m agent.cli catalysts", self.html)
        self.assertIn("No macro events on record", self.html)
        self.assertIn("The producer has never run", self.html)
        self.assertIn("not the same statement", self.html)
        self.assertIn("agent.cli catalysts", self.md)
        self.assertTrue([w for w in self.data["warnings"] if "macro" in w])

    def test_dac17_a_fetch_that_found_nothing_is_a_different_gap(self):
        self.jwrite("catalysts_meta.json",
                    {"source": broker.CALENDAR_TOOL,
                     "last_fetch_sgt": "2026-11-20T06:00:00+08:00",
                     "dates": ["2026-11-20"], "events_by_date": {"2026-11-20": 0},
                     "events_total": 0})
        self.build()
        # DR-42 needs these two apart, because only one of them is a bug in the feed.
        self.assertIn("The last fetch was 2026-11-20T06:00:00", self.html)
        self.assertNotIn("The producer has never run", self.html)
        self.assertIn("the last fetch (2026-11-20T06:00:00)",
                      " ".join(self.data["warnings"]))

    def test_dac17_events_render_with_the_platforms_own_weighting(self):
        self.jlines("catalysts.jsonl", CATALYST_ROWS)
        self.build()
        self.assertEqual([c["unique_id"] for c in self.data["catalysts"]],
                         ["ev-1", "ev-2"])
        self.assertIn("CPI y/y", self.html)
        self.assertIn("3/3", self.html)          # star, verbatim from the reply
        self.assertIn("2.6", self.html)          # consensus
        self.assertIn("Existing home sales", self.html)

    def test_dac17_an_event_with_no_consensus_still_shows(self):
        # ev-2 has no `predictive` at all: a missing field is a gap, not a zero and not
        # a reason to drop the row (DR-31).
        self.jlines("catalysts.jsonl", CATALYST_ROWS)
        self.build()
        self.assertIn("Existing home sales", self.html)
        self.assertEqual(self.data["catalysts"][1].get("predictive"), None)

    def test_p6_prints_the_reply_unit_once_and_never_borrows_it(self):
        """The three rows the platform actually returned on 2026-11-25, in both renderers.

        `predictive` arrives as "3.2%" while `unit` says "%", and Initial Jobless Claims
        arrives with an empty consensus beside a unit that belongs to the prior. Naive
        concatenation rendered "3.2% %"; naive dash-then-unit rendered "— K", which reads
        as a measurement of nothing.
        """
        self.jlines("catalysts.jsonl", [
            {"event_day": "2026-11-25", "source": broker.CALENDAR_TOOL,
             "unique_id": None, "event_text": "Core PCE Price Index (YoY)",
             "country": "United States", "currency": "United States", "unit": "%",
             "star": 3, "predictive": "3.2%", "previous": "3.1%", "announce": "",
             "event_time": 1795959000, "event_sgt": "2026-11-25T21:30:00+08:00",
             "fetched_sgt": "2026-11-20T06:00:00+08:00"},
            {"event_day": "2026-11-25", "source": broker.CALENDAR_TOOL,
             "unique_id": None, "event_text": "Initial Jobless Claims",
             "country": "United States", "currency": "United States", "unit": "K",
             "star": 3, "predictive": "", "previous": "203K", "announce": "",
             "event_time": 1795959000, "event_sgt": "2026-11-25T21:30:00+08:00",
             "fetched_sgt": "2026-11-20T06:00:00+08:00"},
        ])
        self.build()
        cells = [re.sub("<[^>]+>", "", c).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", self.html, re.S)]
        self.assertIn("3.2%", cells)
        self.assertIn("203K", cells)
        self.assertNotIn("3.2% %", cells)
        self.assertNotIn("— K", cells)
        self.assertIn("—", cells)                      # the empty consensus, unadorned
        self.assertIn("3.2%", self.md)
        self.assertNotIn("3.2% %", self.md)
        self.assertNotIn("— K", self.md)

    def test_dac18_a_holding_shows_the_plans_assertion_and_its_stamp(self):
        self.jlines("catalysts.jsonl", CATALYST_ROWS)
        self.jwrite("positions.json", dict(
            self.jread("positions.json"),
            rows=[dict(self.jread("positions.json")["rows"][0],
                       opened_sgt="2026-11-18T22:31:04+08:00",
                       opened_plan_id="121212121212")]))
        self.build()
        by_sym = {r["symbol"]: r for r in self.data["company_catalysts"]}
        self.assertEqual(by_sym["US.NVDA"]["state"], "asserted")
        self.assertIn("earnings 2026-11-19 after the close", self.html)
        self.assertIn("2026-11-18T22:31:04", self.html)
        self.assertIn("asserted below", self.html.replace("\n", " "))

    def test_dac18_a_join_failure_is_not_reported_as_an_uneventful_week(self):
        # UNH carries no thesis id on its position row; MU's is from an older plan.
        # Neither is evidence that nothing is scheduled for the name (DR-31).
        pos = self.jread("positions.json")
        pos["rows"].append({"symbol": "US.AAPL", "qty": 10, "cost_price": 231.0,
                            "cur_price": 233.0, "mv": 2330.0, "weight_pct": 2.3,
                            "unrealized_usd": 20.0, "held_sessions": 1,
                            "thesis_id": "ffffffffffffffffffff"})
        self.jwrite("positions.json", pos)
        self.build()
        by_sym = {r["symbol"]: r for r in self.data["company_catalysts"]}
        self.assertEqual(by_sym["US.AAPL"]["state"], "thesis not in the plan on disk")
        self.assertEqual(by_sym["US.UNH"]["state"], "no thesis id on this holding")
        self.assertIn("Nothing in the toolset exposes a forward earnings date", self.html)

    def test_dac18_no_platform_date_is_invented_for_a_company(self):
        # D-8: with no macro feed, every date the forward panel prints must be a date
        # some file in the journal already contains. A renderer that "helpfully"
        # projected a next-report date would be supplying a number the broker did not
        # return, in the one place a reader would act on it.
        self.build()
        seg = self.html.split("<h2>What happens next</h2>")[1].split("<h2>")[0]
        dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", seg))
        on_disk = ""
        for path in (os.path.join(self.plan, "last_decision.json"),
                     os.path.join(self.journal, "positions.json"),
                     os.path.join(self.journal, "fills.jsonl")):
            with open(path, encoding="utf-8") as fh:
                on_disk += fh.read()
        invented = sorted(d for d in dates if d not in on_disk)
        self.assertEqual(invented, [],
                         "dates the journal never held appeared in P6: %s" % invented)
        self.assertIn("forward earnings date", seg)


if __name__ == "__main__":
    unittest.main()


class RenderedDigitsAndTheRedactionGuard(unittest.TestCase):
    """A journalled timestamp must not be able to lock the dashboard (PX-5 vs F9).

    The fills rows carry the broker's epoch verbatim, `data.json` is a dump of the
    collected journal, and the guard refuses the whole page on any 12+ digit run. The
    fix renders an epoch as the time it means — so these tests hold the line that it
    still refuses anything that is not a plausible time.
    """

    def test_an_epoch_renders_as_its_time_not_as_digits(self):
        # 1795106797 seconds = 2026-11-20 02:06:37 SGT, the AMZN put's create_time.
        out = report._humanize_epochs('{"broker_ts_raw": "1795106797000000"}')
        self.assertNotIn("1795106797000000", out)
        self.assertIn("2026-11-20", out)
        self.assertEqual(re.findall(r"(?<!\d)\d{12,}(?!\d)", out), [])

    def test_float_noise_does_not_become_a_digit_run(self):
        # 2294.9999999999995 is binary representation, not a quoted premium, and it is
        # fifteen digits — enough to refuse the page over an alert about a leg that cost
        # 2,295.00.
        body = report._alert_body({"kind": "option_leg",
                                   "ts_sgt": "2026-11-20T01:19:44+08:00",
                                   "premium": 2294.9999999999995})
        self.assertIn("2295.0", body)
        self.assertEqual(re.findall(r"(?<!\d)\d{12,}(?!\d)", body), [])

    def test_an_implausible_digit_run_is_left_for_the_guard_to_refuse(self):
        """The conversion is range-limited, so it cannot launder an identifier."""
        for digits in ("123456789012",        # 12 digits, no epoch branch at all
                       "9999999999999999"):   # 16 digits, year 508 million
            self.assertEqual(report._humanize_epochs('{"x": "%s"}' % digits),
                             '{"x": "%s"}' % digits)

    def test_the_guard_still_refuses_a_page_carrying_an_account_number(self):
        data = {"fills": [{"order_id": "3386339", "broker_ts_raw": "1795106797000000"}]}
        self.assertEqual(report.find_secrets(data, report._data_artifact(data)), [],
                         "a timestamp must not be reported as a leak")
        leaked = {"fills": [{"order_id": "5829933000000", "symbol": "US.IWM"}]}
        self.assertTrue(report.find_secrets(leaked, report._data_artifact(leaked)),
                        "an identifier-shaped run must still be reported")


class WhereCell(unittest.TestCase):
    def test_one_name_when_the_platform_sends_the_same_word_twice(self):
        # Measured 2026-11-20: `country` and `currency` both came back as "United
        # States", and printing both read as two columns colliding in one cell.
        self.assertEqual(report._where({"country": "United States",
                                       "currency": "United States"}), "United States")

    def test_both_when_they_differ(self):
        self.assertEqual(report._where({"country": "US", "currency": "USD"}), "US USD")

    def test_nothing_invented_for_a_row_that_carries_neither(self):
        self.assertEqual(report._where({"country": "", "currency": None}), "")


class PageRefresh(DashboardFixture):
    def setUp(self):
        super().setUp()
        self.populate()

    def test_the_committed_page_reloads_itself(self):
        # A static file has no other way to be a live glance: the sentinel now rewrites
        # it on every tick, and the tab has to notice.
        self.build()
        self.assertIn('<meta http-equiv="refresh" content="%d">'
                      % report.AUTO_REFRESH_SECONDS, self.html)


class TwoPanesAndCounters(DashboardFixture):
    """DASHBOARD.md 7C — the book and the page's own explanation, side by side."""

    def setUp(self):
        super().setUp()
        self.populate()
        self.build()

    def test_both_panes_exist_and_the_book_opens(self):
        self.assertIn('data-pane="book"', self.html)
        self.assertIn('data-pane="diag"', self.html)
        self.assertIn('<section class="pane on" id="book">', self.html)
        self.assertIn('<section class="pane" id="diag">', self.html)

    def test_the_header_is_four_numbers_and_the_provenance_sits_in_the_footer(self):
        """Gross and State are stated by the exposure bars and the NO STOP badges, so
        repeating them as cards spent the first screen on the body's own numbers. The
        seal/plan shas moved to the footer so the strip is numbers only."""
        book = self.html.split('id="book"', 1)[1].split("</section>", 1)[0]
        strip = self.html.split('<div class="strip">', 1)[1].split("</div>\n</div>", 1)[0]
        for label in ("NAV", "Day", "Since freeze", "Drawdown"):
            self.assertIn(">%s</span>" % label, strip)
        self.assertNotIn(">Gross</span>", strip)
        self.assertNotIn("<h1>", book)
        self.assertNotIn('class="sub"', book)
        footer = self.html.split("<footer>", 1)[1]
        self.assertIn("US session", footer)
        self.assertIn("sealed", footer)
        self.assertIn(str(self.data["seal"]["plan_sha"])[:12], footer)
        # Counters are the first block after the sticky strip — no title, no KPI grid.
        self.assertLess(self.html.index('<div class="strip">'),
                        self.html.index("<h2>Counters</h2>"))
        self.assertLess(self.html.index("<h2>Counters</h2>"),
                        self.html.index("<h2>Trend"))

    def test_one_card_per_counter(self):
        # A card per holding, no more and no fewer: a dropped card is a holding the
        # reader has to notice is missing, which is the failure this view prevents.
        self.assertEqual(self.html.count('<h3 class="mono">'),
                         len(self.data["positions"]))
        cards = (self.html.count('<div class="ctr"')
                 + self.html.count('<div class="ctr ctrwarn"'))
        self.assertEqual(cards, len(self.data["positions"]))

    def test_the_diagnosis_pane_carries_the_decision_and_the_alerts(self):
        diag = self.html.split('id="diag"', 1)[1]
        for heading in ("The decision", "Decision trail", "Gate refusals", "Alerts",
                        "Stops", "Breakers", "Freshness"):
            self.assertIn("<h2>%s</h2>" % heading, diag)
        # Every alert on record, not the strip's last twelve.
        self.assertIn(self.data["alerts_all"][0]["kind"], diag)

    def test_the_intent_trail_folds_the_terminal_state_in(self):
        # The request and its outcome are two rows in intents.jsonl; a trail that
        # showed only the request would report a rejected order as REQUESTED forever.
        self.jlines("intents.jsonl", [
            {"event": "intent", "intent_id": "abc123", "state": "REQUESTED",
             "plan_id": "p1", "ts_sgt": "2026-11-20T22:36:00+08:00",
             "payload": {"symbol": "US.ANT", "order_side": 2, "qty": "100",
                         "price": "78.50", "text": "arm monitor"}},
            {"event": "terminal", "intent_id": "abc123", "state": "REJECTED",
             "ts_sgt": "2026-11-20T22:36:26+08:00"}])
        self.build()
        self.assertEqual([r["state"] for r in self.data["intents"]], ["REJECTED"])
        diag = self.html.split('id="diag"', 1)[1]
        self.assertIn("US.ANT", diag)
        self.assertIn("REJECTED", diag)

    def test_a_counter_without_bars_says_so_instead_of_drawing_a_line(self):
        # The fixture has no journal/bars, so every card must take the honest branch.
        self.assertIn("the trend is left out rather than implied", self.html)
        self.assertNotIn('class="spark"', self.html)


class UnitCell(unittest.TestCase):
    def test_the_unit_is_not_printed_twice(self):
        self.assertEqual(report._with_unit("3.2%", "%"), "3.2%")

    def test_a_unit_the_number_lacks_still_shows(self):
        self.assertEqual(report._with_unit("2.6", "%"), "2.6 %")

    def test_an_empty_consensus_does_not_borrow_a_unit(self):
        self.assertEqual(report._with_unit("", "K"), "—")
