"""CLI tests: the whole nightly cycle through the file handoff.

These are the only tests that exercise `EnvelopeTransport` the way the wrapper run
will — queue a request, get refused, answer it, run again. Everything below that
line (gate, executor, monitor) is tested against a transport that answers
immediately, which is exactly the case that never happens at 03:00.

The clock is pinned through `cli._now`, because a seal that has not aged ten
minutes must not execute and a test that waits ten minutes is a test nobody runs.
"""

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import attendance, broker, cli, gate, identity, ledger, monitor, report, tz   # noqa: E402
from agent import policy as policy_mod                         # noqa: E402
from fake_broker import make_executor                          # noqa: E402

POL = None
SGT = tz.SGT
NOW = dt.datetime(2026, 11, 19, 23, 30, tzinfo=SGT)            # 10:30 ET, session open
VETO_PAST = 3600                                               # > SEAL_MIN_AGE_SECONDS
CAND = [{"symbol": "US.IWM", "side": 1, "price": 268.29, "limit_price": 268.40,
         "atr_pct": 1.9, "setup": "A", "expected_move_atr_pct": 1.5}]


def setUpModule():
    global POL
    POL = policy_mod.load_policy()


class Cycle(unittest.TestCase):
    def setUp(self):
        ex, fake, d = make_executor(POL, now=NOW)
        self.ex, self.fake, self.dir = ex, fake, d
        self.env = os.path.join(d, "envelope")
        ledger.PLAN_DIR = os.path.join(d, "plan")
        self.candidates = self.write("candidates.json", CAND)
        self._clock = NOW
        # The journal's clock is the pass's clock: `cli._now` delegates to it, so
        # pinning here fixes every stamp the cycle writes as well as its decisions.
        self._clock_real = ledger._now_sgt
        ledger._now_sgt = lambda: self._clock
        self.t = broker.EnvelopeTransport(POL, directory=self.env, now=NOW)
        self.read_age = POL["credits"]["monitoring_transport"]["read_reply_max_age_seconds"]
        self.seed_bars(CAND[0]["symbol"])
        # `execute` refuses an entry until a human has promised the watcher lives
        # past the close (agent/attendance.py), so the cycle holds that promise.
        # The guard is tested by taking it away, not by leaving it ungranted.
        attendance.grant(POL, reason="test lease", spawn=False, now=NOW)
        # What the gate will actually measure, so a test that predicts a stop level
        # predicts it from the bars rather than from the number the candidate
        # asserted (which `plan` now overwrites).
        self.atr_pct = gate.wilder_atr_pct(self.fake.kline_rows(CAND[0]["symbol"]),
                                           POL["risk"]["atr_period"])

    def seed_bars(self, symbol, rows=None):
        """Put a daily-bar file where `plan` measures ATR from.

        The candidate's own `atr_pct` is never authority (see
        `test_a_candidate_without_bars_is_dropped`), so every cycle that expects a
        sized leg needs the measurement on disk first."""
        rows = self.fake.kline_rows(symbol) if rows is None else rows
        cli._write_json(ledger.bars_path(symbol), rows)
        return rows

    def drop_bars(self, symbol):
        path = ledger.bars_path(symbol)
        if os.path.exists(path):
            os.remove(path)

    def drop_lease(self):
        """The human never promised the machine stays awake."""
        if os.path.exists(ledger.ATTENDANCE_FILE):
            os.remove(ledger.ATTENDANCE_FILE)

    def tearDown(self):
        ledger._now_sgt = self._clock_real

    # ------------------------------------------------------------------ harness
    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def read(self, name):
        with open(ledger.plan_path(name), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def ns(self, **kw):
        base = dict(policy=policy_mod.POLICY_PATH, envelope=self.env,
                    infile=self.candidates, seal=False, dry_run=False,
                    classification=ledger.STRATEGIC, req="", tool="", json="{}",
                    kind="halt", note="", by="", date=None, days=5,
                    out=os.path.join(self.dir, "dash"))
        base.update(kw)
        return argparse.Namespace(**base)

    def once(self, fn, **kw):
        """One CLI invocation: (exit code, printed lines)."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(self.ns(**kw))
        return rc, [ln for ln in buf.getvalue().splitlines() if ln.strip()]

    def drain(self, rounds=4):
        """Answer every queued request from the fake broker, as the agent run would."""
        for _ in range(rounds):
            pend = self.t.pending()
            if not pend:
                return
            for rec in pend:
                reply = self.fake.call(rec["tool"], rec["args"], rec.get("intent_id"))
                self.t.record(rec["req_id"], rec["tool"], reply)

    def until_done(self, fn, tries=8, **kw):
        """Run the pass the way the wrapper does: invoke, answer, invoke again.

        A real pass is at least two invocations — one to ask, one to act — and it
        is not finished while the outbox still holds something nobody answered,
        even when the command itself exited quietly. A pass that queues an exit and
        reports ATTENTION is exactly the state where stopping the loop leaves a
        position defended by nothing.

        One more invocation than that is needed for a *write*: answering the reply
        does not consume it, and the rung is only adopted by the pass that reads the
        answer. Stopping on the conclusion would end the handshake with an order at
        the broker and rung 0 in the book.
        """
        rc, out = cli.BLOCKED, []
        for _ in range(tries):
            rc, out = self.once(fn, **kw)
            pend = self.t.pending()
            if pend:
                self.drain()
            if rc != cli.BLOCKED and not pend:
                break
        return rc, out

    def advance(self, seconds):
        """Move every clock the system can see, including the transport's.

        Reply freshness is measured in the transport's own clock, and a pass that
        keeps its `now` frozen would call last night's cash reading fresh — the
        exact bug this harness must not hide."""
        self.fake.advance(seconds)
        self._clock = self._clock + dt.timedelta(seconds=seconds)
        self.t._now = self._clock

    def seed_nav_history(self, rows=(("2026-11-18", 99994.90),)):
        """The loss breakers need a prior session; the first night has none."""
        path = os.path.join(self.dir, "nav_history.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for date, nav in rows:
                fh.write(json.dumps({"trading_date": date, "nav": nav,
                                     "note": "fixture",
                                     "ts_sgt": NOW.isoformat()}) + "\n")
        return path

    def sealed_plan(self):
        rc, out = self.until_done(cli.cmd_plan, seal=True)
        self.assertEqual(rc, cli.OK, out)
        self.drain()

    def orders_sent(self):
        return [c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]

    def fire(self, state, at=None, why="fixture breaker"):
        """Journal a breaker the way the sentinel does, so a later pass has to
        respect it. A halt that lives only in one poll's return value is a halt for
        the length of a poll."""
        row = {"state": state, "why": why, "nav": 99994.90}
        ledger._append(ledger.BREAKER_FILE, dict(row, ts_sgt=(at or self._clock).isoformat()))
        return row

    # ------------------------------------------------------------------- halts
    def test_a_halt_the_sentinel_fired_blocks_the_next_plan(self):
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.OK, out)
        self.assertEqual(len(self.read("last_decision.json")["approved"]), 1)
        self.fire("HALT_NIGHT")
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.ESCALATE, out)
        body = self.read("last_decision.json")
        self.assertEqual(body["state"], "HALT_NIGHT", out)
        self.assertEqual(body["approved"], [])
        self.assertTrue(any("halt HALT_NIGHT in force" in r["reason"]
                            for r in body["rejected"]), body["rejected"])

    def test_a_previous_sessions_halt_resumes_at_half_size(self):
        """PRD §5.7 rank 6: `HALT_NIGHT` halts until the next scheduled seal and
        re-enters at x0.5. Blocking forever would idle four of the seven sessions;
        resuming at full size would ignore the only evidence we have that the
        strategy lost 2% last night."""
        self.fire("HALT_NIGHT", at=NOW - dt.timedelta(days=1))
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.OK, out)
        approved = self.read("last_decision.json")["approved"]
        self.assertEqual(len(approved), 1)
        # The risk budget is the binding constraint at half size: half of
        # `risk_per_trade_pct_nav` over a 1xATR stop, where full size was capped by
        # the name limit. Predicted from the measured ATR and the NAV the plan was
        # built against, not from a constant that silently changes with the fixture.
        plan = self.read("last_plan.json")
        atr_dollars = plan["candidates"][0]["atr_pct"] / 100.0 * 268.29
        half_risk = POL["risk"]["risk_per_trade_pct_nav"] / 100.0 / 2.0
        self.assertEqual(approved[0]["qty"],
                         int(plan["nav_at_build"] * half_risk / atr_dollars), out)

    def test_a_halt_between_the_seal_and_the_execution_stops_the_submission(self):
        """The sentinel can halt after the plan was reviewed. Execution is the last
        place that can still refuse, so it re-reads the halt journal rather than
        trusting the plan file that was gated when the account was healthy."""
        self.sealed_plan()
        self.advance(VETO_PAST)
        self.fire("HALT_NIGHT", why="daily loss 2.1% >= 2.0%")
        rc, out = self.until_done(cli.cmd_execute)
        self.assertEqual(rc, cli.ESCALATE, out)
        self.assertEqual(self.orders_sent(), [], "a halted night must not submit")
        body = self.read("execution_decision.json")
        self.assertEqual(body["state"], "HALT_NIGHT")

    def test_a_halt_ack_holds_until_a_human_acknowledges_it(self):
        self.fire("HALT_ACK", why="NAV below the $94,000 halt floor")
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.ESCALATE, out)
        # The halt is also the first thing on the morning page, and stays there:
        # PRD §5.5 makes halt decay a named hazard of auto-approval.
        rc, out = self.once(cli.cmd_report)
        with open(os.path.join(self.dir, "dash", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("HALT HALT_ACK", html, out)
        rc, out = self.once(cli.cmd_ack, by="", note="")
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertTrue(any("needs --note and --by" in line for line in out), out)
        self.advance(60)                      # the ack happens after the incident
        rc, out = self.once(cli.cmd_ack, by="chitboon",
                            note="read the incident, the floor is real")
        self.assertEqual(rc, cli.OK, out)
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.OK, out)
        self.assertEqual(len(self.read("last_decision.json")["approved"]), 1)

    # ------------------------------------------------------------------ plan
    def test_the_first_pass_queues_reads_and_refuses_to_decide(self):
        rc, out = self.once(cli.cmd_plan)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertTrue(any("BLOCKED" in line for line in out), out)
        tools = {rec["tool"] for rec in self.t.pending()}
        self.assertIn(broker.CASH_TOOL, tools)
        self.assertIn(broker.ACCOUNTS_TOOL, tools)
        self.assertNotIn(broker.ORDER_TOOL, tools,
                         "a pass with no account reading must not queue a submission")
        self.assertFalse(os.path.exists(ledger.plan_path("last_plan.json")))

    def test_the_second_pass_plans_sizes_and_arms_the_book(self):
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.OK, out)
        decision = self.read("last_decision.json")
        self.assertEqual(decision["state"], "OK", decision["notes"])
        self.assertEqual(len(decision["approved"]), 1)
        leg = decision["approved"][0]
        # Sized by the gate off the live NAV, not by anything in the candidate file:
        # 15% of ~$99,995 at $268.29 is 55 shares.
        self.assertEqual(leg["qty"], 55, leg)
        self.assertIn("cap", leg["reason"], leg)
        book = monitor.StopBook()
        self.assertAlmostEqual(book.get("US.IWM")["trigger"], 268.29 * (1 - self.atr_pct / 100.0),
                               places=2)
        self.assertEqual(book.get("US.IWM")["rung"], 0)

    def test_the_live_stop_state_lives_in_one_file(self):
        """`journal/stops.json` holds trigger *and* rung *and* the G-18 charge. A
        second copy that the sentinel preferred would let a re-run of `plan` erase
        how far a ladder had already travelled."""
        self.until_done(cli.cmd_plan, seal=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "stops.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "plan", "stops.json")))
        self.assertIn("stops", self.read("last_plan.json"),
                      "the plan file keeps a copy as a record, not as state")

    def test_re_planning_the_same_stop_keeps_the_rung(self):
        self.until_done(cli.cmd_plan)
        monitor.StopBook().set("US.IWM", rung=2, charged_usd=3.0)
        self.until_done(cli.cmd_plan)
        entry = monitor.StopBook().get("US.IWM")
        self.assertEqual(entry["rung"], 2, "an identical plan must not reset a live ladder")
        self.assertEqual(entry["charged_usd"], 3.0)

    def test_a_new_plan_moves_the_stop_so_the_ladder_starts_over(self):
        self.until_done(cli.cmd_plan)
        monitor.StopBook().set("US.IWM", rung=3, charged_usd=4.0, live_order="1234")
        self.until_done(cli.cmd_plan, infile=self.write("closer.json",
                       [dict(CAND[0], stop_trigger=267.0)]))
        entry = monitor.StopBook().get("US.IWM")
        self.assertEqual(entry["rung"], 0, "a different stop is a different position")
        self.assertEqual(entry["charged_usd"], 0.0)
        self.assertIsNone(entry["live_order"])
        alerts = ledger._read(os.path.join(self.dir, "alerts.jsonl"))
        self.assertTrue([a for a in alerts if a["kind"] == "stop_replaced"], alerts)

    def test_a_wider_stop_than_the_sizing_assumed_is_clamped_and_said_so(self):
        rc, out = self.until_done(cli.cmd_plan,
                                  infile=self.write("wide.json",
                                                    [dict(CAND[0], stop_trigger=200.0)]))
        self.assertEqual(rc, cli.OK, out)
        notes = " ".join(self.read("last_decision.json")["notes"])
        self.assertIn("wider than", notes)
        self.assertAlmostEqual(monitor.StopBook().get("US.IWM")["trigger"],
                               268.29 * (1 - self.atr_pct / 100.0), places=2)

    def test_a_candidate_file_we_cannot_read_never_costs_a_broker_call(self):
        rc, out = self.once(cli.cmd_plan,
                           infile=self.write("typo.json", [dict(CAND[0], stop_triger=250.0)]))
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertTrue(any("unknown key" in line for line in out), out)
        self.assertEqual(self.t.pending(), [],
                         "our own malformed input must not spend a round trip")

    def test_an_entry_limit_far_from_the_reference_is_rejected_by_the_gate(self):
        """Zero legs is a valid night (FR-2), so this exits 0 — but the reason has
        to be on the record, because a silent no is indistinguishable from a bug."""
        rc, out = self.until_done(cli.cmd_plan,
                                  infile=self.write("rich.json",
                                                    [dict(CAND[0], limit_price=290.0)]))
        self.assertEqual(rc, cli.OK, out)
        decision = self.read("last_decision.json")
        self.assertEqual(decision["state"], "NO_TRADES")
        self.assertEqual(decision["approved"], [])
        self.assertIn("more than", decision["rejected"][0]["reason"])
        rejects = ledger._read(os.path.join(self.dir, "rejects.jsonl"))
        self.assertEqual([r["symbol"] for r in rejects], ["US.IWM"], rejects)

    # --------------------------------------------------------------- execute
    def test_a_sealed_plan_cannot_be_executed_in_the_same_breath(self):
        self.sealed_plan()
        rc, out = self.until_done(cli.cmd_execute, tries=3)
        self.assertEqual(rc, cli.ESCALATE, out)
        self.assertTrue(any("veto window" in line for line in out), out)
        self.assertEqual(self.orders_sent(), [])

    def test_after_the_veto_window_the_plan_submits_exactly_one_order(self):
        self.sealed_plan()
        self.advance(VETO_PAST)
        rc, out = self.until_done(cli.cmd_execute)
        self.assertEqual(rc, cli.OK, out)
        self.assertEqual(len(self.orders_sent()), 1, self.fake.calls)
        sent = self.orders_sent()[0]["args"]
        self.assertEqual(sent["order_type"], broker.LIMIT_ORDER_TYPE)
        self.assertEqual(sent["acc_id"], POL["account"]["acc_id"])
        self.assertEqual(sent["market"], POL["account"]["market_id"])

    def test_no_attendance_lease_places_no_entry_at_the_broker(self):
        """The platform holds no stop order, so the watcher IS the stop. Without a
        promise that it survives the close, an entry is refused before anything is
        queued — this is the guard that makes the machine-off case safe."""
        self.sealed_plan()
        self.advance(VETO_PAST)
        self.drop_lease()
        # One invocation is enough to prove the guard: it fires before `begin_pass`
        # opens the envelope, so there is nothing queued to answer and nothing to
        # re-run — which is also why the refusal is journaled once, not per retry.
        rc, out = self.once(cli.cmd_execute)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertEqual(self.orders_sent(), [], self.fake.calls)
        self.assertEqual(self.t.pending(), [])
        rows = ledger._read(ledger.REJECTS_FILE)
        self.assertEqual([r["symbol"] for r in rows], ["US.IWM"])
        self.assertIn("no attendance lease", rows[-1]["reason"])

    def test_a_continuation_is_not_refused_for_want_of_a_lease(self):
        """Refusing an in-flight plan would strand the leg already at the broker:
        the continuation re-sends nothing new, so attendance cannot be its gate."""
        self.sealed_plan()
        self.advance(VETO_PAST)
        self.until_done(cli.cmd_execute)
        self.assertEqual(len(self.orders_sent()), 1)
        self.drop_lease()
        self.advance(60)
        rc, out = self.until_done(cli.cmd_execute)
        self.assertNotEqual(rc, cli.BLOCKED, out)
        self.assertEqual(len(self.orders_sent()), 1, self.fake.calls)

    def test_re_running_execute_does_not_place_the_order_twice(self):
        """The write reply is single-use, and the intent log is what stops the
        second submission — the duplicate-buy failure FR-4 names."""
        self.sealed_plan()
        self.advance(VETO_PAST)
        self.until_done(cli.cmd_execute)
        self.assertEqual(len(self.orders_sent()), 1)
        self.advance(60)                        # the fill lands; the position exists
        rc, out = self.until_done(cli.cmd_execute)
        self.assertTrue(any("ALREADY_TERMINAL" in line or "ALREADY_LIVE" in line
                            for line in out), out)
        self.assertEqual(len(self.orders_sent()), 1, self.fake.calls)
        self.assertIn(rc, (cli.OK, cli.ESCALATE), out)

    def test_no_seal_means_no_strategic_order_at_all(self):
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(rc, cli.OK, out)
        self.drain()
        rc, out = self.until_done(cli.cmd_execute, tries=3)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertTrue(any("seal.json" in line for line in out), out)
        self.assertEqual(self.orders_sent(), [])

    def test_a_hand_edited_decision_file_does_not_execute(self):
        """AC-11: the plan hash cannot cover the order list the executor reads, so
        the seal binds that file's bytes too."""
        self.sealed_plan()
        self.advance(VETO_PAST)
        body = self.read("last_decision.json")
        body["approved"][0]["qty"] = 500
        with open(ledger.plan_path("last_decision.json"), "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        rc, out = self.until_done(cli.cmd_execute, tries=3)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertTrue(any("does not match the sealed decision" in line
                            for line in out), out)
        self.assertEqual(self.orders_sent(), [])

    def test_editing_the_policy_after_sealing_blocks_execution(self):
        self.sealed_plan()
        self.advance(VETO_PAST)
        sealed = self.read("seal.json")
        sealed["policy_sha"] = "0" * 12 + sealed["policy_sha"][12:]
        with open(ledger.plan_path("seal.json"), "w", encoding="utf-8") as fh:
            json.dump(sealed, fh)
        rc, out = self.until_done(cli.cmd_execute)
        self.assertEqual(rc, cli.ESCALATE, out)
        self.assertIn("seal invalid", " ".join(out))
        self.assertEqual(self.orders_sent(), [])

    def test_a_bad_classification_is_refused_not_rounded(self):
        self.sealed_plan()
        rc, out = self.once(cli.cmd_execute, classification="STRATIG")
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertIn("STRATIG", " ".join(out))

    def test_plumbing_orders_do_not_need_a_seal(self):
        """The activity-minimum and probe classes are not strategic risk, so the
        pre-commitment gate does not apply — but the size still comes from the gate."""
        self.sealed_plan()
        os.remove(ledger.plan_path("seal.json"))
        rc, out = self.until_done(cli.cmd_execute, classification=ledger.PLUMBING)
        self.assertIn(rc, (cli.OK, cli.ESCALATE, cli.BLOCKED), out)
        self.assertNotEqual(self.orders_sent(), [])

    # ---------------------------------------------------------------- monitor
    def test_monitor_arms_the_rung_for_a_position_we_hold(self):
        self.sealed_plan()
        self.seed_nav_history()
        self.advance(VETO_PAST)
        self.until_done(cli.cmd_execute)
        self.advance(60)                                  # buy filled, position live
        self.assertEqual(self.fake.positions_raw[0]["qty"], 55)

        # The first tick can only see the position list that was read before the
        # fill, which is indistinguishable from a closed book. Arming off it would
        # be right for the wrong reason, and dropping the spec would leave the new
        # position defended by nothing — so the tick must keep the spec and wait.
        rc, out = self.until_done(cli.cmd_monitor)
        self.assertIn(rc, (cli.OK, cli.ESCALATE), out)
        self.assertEqual(monitor.StopBook().get("US.IWM")["rung"], 0, out)
        self.assertTrue(any("kept for one more reading" in n for n in out)
                        or "kept for one more reading" in json.dumps(out), out)

        # The next scheduled tick gets a reading that contains the position.
        self.advance(self.read_age + 1)
        rc, out = self.until_done(cli.cmd_monitor)
        self.assertEqual(monitor.StopBook().get("US.IWM")["rung"], 1, out)
        sells = [c for c in self.orders_sent() if c["args"]["order_side"] == 2]
        self.assertEqual(len(sells), 1, self.fake.calls)

    def test_a_reading_older_than_the_policy_cannot_decide_anything(self):
        """The file handoff cannot tell last night's cash from this minute's, so age
        is the only freshness signal there is. Pretend the inbox is 10 minutes old:
        the pass must ask again rather than price a stop off it."""
        self.sealed_plan()
        self.until_done(cli.cmd_monitor)
        # Age the stamp inside each reply, which is the field the transport
        # measures. The mtime is only the fallback for a hand-written file.
        inbox = os.path.join(self.env, "inbox")
        old = (self._clock - dt.timedelta(seconds=600)).isoformat()
        for name in os.listdir(inbox):
            if not name.endswith(".json"):
                continue
            path = os.path.join(inbox, name)
            with open(path, "r", encoding="utf-8") as fh:
                body = json.load(fh)
            body["ts_sgt"] = old
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(body, fh)
        rc, out = self.once(cli.cmd_monitor)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertIn("queued and unanswered", " ".join(out))

    def test_a_fresh_reading_survives_the_next_pass(self):
        """The mirror image: expiring by age, not by invocation, is what lets the
        wrapper answer once and have the second invocation do the work."""
        self.sealed_plan()
        self.until_done(cli.cmd_monitor)
        rc, out = self.once(cli.cmd_monitor)
        self.assertNotEqual(rc, cli.BLOCKED, out)

    def test_the_pass_refreshes_the_page_from_the_journal_it_just_wrote(self):
        """A sentinel tick is what moves NAV, positions and the stop book, and the
        dashboard used to rebuild only at the 06:30 brief — so all night the page showed
        yesterday while `journal/` was five minutes old. The pass owns the refresh now,
        through the envelope rather than a new endpoint, so it costs no extra credits."""
        out_dir = os.path.join(self.dir, "dash")
        self.sealed_plan()
        self.until_done(cli.cmd_monitor, out=out_dir)
        self.assertTrue(os.path.exists(os.path.join(out_dir, "index.html")),
                        os.listdir(out_dir) if os.path.isdir(out_dir) else "never made")
        with open(os.path.join(out_dir, "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        self.assertIn("Transactions", page)
        self.assertIn('<meta http-equiv="refresh" content="%d">'
                      % report.AUTO_REFRESH_SECONDS, page)

    def test_a_page_that_refuses_to_write_does_not_change_the_risk_verdict(self):
        """The exit code of `monitor` is what wakes a human about a position. A render
        that tripped its own guard is a display incident, so it must be said and not
        returned — otherwise the secret check becomes an alarm about the book."""
        self.sealed_plan()
        self.until_done(cli.cmd_monitor)
        real = report.write
        boom = report.SecretInOutput("card_no in a rendered cell")

        def refuse(*a, **kw):
            raise boom

        report.write = refuse
        try:
            rc, out = self.once(cli.cmd_monitor)
        finally:
            report.write = real
        self.assertTrue(any("dashboard not refreshed" in ln for ln in out), out)
        self.assertIn("card_no", " ".join(out))
        self.assertIn(rc, (cli.OK, cli.ESCALATE),
                      "a render failure must not invent a third exit code")

    def test_watchdog_reports_staleness_without_restarting_anything(self):
        rc, out = self.once(cli.cmd_watchdog)
        self.assertEqual(rc, cli.ESCALATE, out)
        self.assertIn("STALE", " ".join(out))
        self.assertIn("no_new_orders", " ".join(out))
        self.until_done(cli.cmd_monitor)
        rc, out = self.once(cli.cmd_watchdog)
        self.assertEqual(rc, cli.OK, out)

    # ------------------------------------------------------------------ bars
    def test_a_candidate_without_bars_is_dropped_not_sized_from_its_own_atr(self):
        """The candidate file carries an `atr_pct`, and that claim is what sizes
        the trade if nobody measured it. Every stop distance, share count and G-18
        charge is a multiple of this number, so an unmeasured ATR has to remove the
        leg rather than validate it (`fail_closed.on_any_guardrail_that_cannot_measure`)."""
        self.drop_bars(CAND[0]["symbol"])
        rc, out = self.until_done(cli.cmd_plan)
        decision = self.read("last_decision.json")
        self.assertEqual(decision["approved"], [], out)
        self.assertTrue(any("ATR unmeasured" in str(r) for r in decision["rejected"]),
                        decision["rejected"])

    def test_the_measured_atr_replaces_the_number_the_candidate_claimed(self):
        rows = self.fake.kline_rows(CAND[0]["symbol"])
        self.seed_bars(CAND[0]["symbol"], rows=rows)
        rc, out = self.until_done(cli.cmd_plan)
        want = gate.wilder_atr_pct(rows, POL["risk"]["atr_period"])
        self.assertAlmostEqual(self.read("last_plan.json")["candidates"][0]["atr_pct"],
                               want, places=9)
        self.assertNotAlmostEqual(want, CAND[0]["atr_pct"], 2,
                                  "a fixture whose ATR equals the claim proves nothing")

    def test_bars_come_from_the_platform_and_the_file_is_what_plan_reads(self):
        self.drop_bars(CAND[0]["symbol"])
        rc, out = self.until_done(cli.cmd_bars, symbol=["US.IWM"])
        self.assertEqual(rc, cli.OK, out)
        row = json.loads(" ".join(out))[0]
        self.assertEqual(row["symbol"], "US.IWM")
        self.assertGreaterEqual(row["bars"], POL["risk"]["atr_period"] + 1)
        self.assertTrue(os.path.exists(ledger.bars_path("US.IWM")))
        rc, out = self.until_done(cli.cmd_plan)
        self.assertEqual(len(self.read("last_decision.json")["approved"]), 1, out)

    def test_bars_are_asked_for_once_whatever_the_symbol_count(self):
        """One agent round per pass, not one per symbol: the envelope queues the
        whole batch during the warm-up, so a 22-name universe is still two
        invocations."""
        rc, out = self.once(cli.cmd_bars, symbol=["US.IWM,US.NVDA"])
        self.assertEqual(rc, cli.BLOCKED, out)
        pend = [rec for rec in self.t.pending() if rec["tool"] == broker.KLINE_TOOL]
        self.assertEqual(sorted(rec["args"]["symbol"] for rec in pend),
                         ["US.IWM", "US.NVDA"], out)
        self.assertEqual(len(pend), 2,
                         "both symbols queued in one invocation, not one per round")

    def test_a_bars_pass_is_what_produces_the_benchmark_series(self):
        """D-6: `report` has drawn SPY and QQQ since the first panel and nothing in the
        build ever wrote the file, so the curve carried one line and read as a decision
        rather than a gap. The indexes ride along with the ATR fetch because they are
        the same request — the dashboard does not get credits of its own to spend."""
        rc, out = self.until_done(cli.cmd_bars, symbol=["US.IWM,US.SPY"])
        self.assertEqual(rc, cli.OK, out)
        path = monitor._j("benchmarks.json")
        self.assertTrue(os.path.exists(path), out)
        with open(path, encoding="utf-8") as fh:
            bench = json.load(fh)
        self.assertEqual(bench["source"], broker.KLINE_TOOL)
        self.assertNotIn("IWM", bench, "a candidate leaked into the index file")
        pts = bench["SPY"]["series"]
        self.assertGreaterEqual(len(pts), 2)
        # ISO dates, because the series is joined to the NAV rows and the per-name
        # closes, both of which are keyed `YYYY-MM-DD` and neither of which is the
        # platform's `20260801`.
        self.assertRegex(str(pts[0][0]), r"^\d{4}-\d{2}-\d{2}$")
        self.assertIsInstance(pts[0][1], float)

    def test_the_index_series_survives_a_pass_that_only_fetches_candidates(self):
        """A nightly pass over 22 names asks for no index, and rewriting the file from
        that pass alone would delete the benchmark the next brief draws."""
        self.until_done(cli.cmd_bars, symbol=["US.SPY"])
        rc, out = self.until_done(cli.cmd_bars, symbol=["US.IWM"])
        self.assertEqual(rc, cli.OK, out)
        with open(monitor._j("benchmarks.json"), encoding="utf-8") as fh:
            self.assertIn("SPY", json.load(fh))

    # ----------------------------------------------------------------- report
    def test_report_rebuilds_the_page_from_the_journal_alone(self):
        self.sealed_plan()
        rc, out = self.once(cli.cmd_report)
        self.assertIn(rc, (cli.OK, cli.ESCALATE), out)
        with open(os.path.join(self.dir, "dash", "index.html"),
                  encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("US.IWM", html)
        self.assertNotIn("6229", html, "an account card number reached the page")

    def test_ingest_of_a_non_reply_is_refused(self):
        rc, out = self.once(cli.cmd_ingest, req="abc", tool=broker.CASH_TOOL,
                            json="not json")
        self.assertEqual(rc, cli.BLOCKED, out)

    def test_one_batch_answers_the_whole_pass(self):
        """Preflight queues everything the pass will ask for. If it only queued the
        first question, a sentinel pass would cost four agent round trips instead of
        one, and the cadence in the policy would be unreachable."""
        self.once(cli.cmd_state)
        tools = {rec["tool"] for rec in self.t.pending()}
        self.assertEqual(tools, {broker.ACCOUNTS_TOOL, broker.CASH_TOOL,
                                 broker.POSITIONS_TOOL, broker.ORDERS_TOOL}, tools)
        rc, out = self.until_done(cli.cmd_state, tries=2)
        self.assertEqual(rc, cli.OK, out)

    # ------------------------------------------------------------- exit codes
    def test_a_crash_inside_a_pass_reports_blocked_never_zero(self):
        rc = cli.main(["--envelope", self.env, "--policy",
                       os.path.join(self.dir, "no-such-policy.yaml"), "state"])
        self.assertEqual(rc, cli.BLOCKED)

    def test_outbox_prints_what_the_agent_run_has_to_execute(self):
        self.once(cli.cmd_plan)
        rc, out = self.once(cli.cmd_outbox)
        self.assertEqual(rc, cli.OK, out)
        queued = json.loads(" ".join(out))
        self.assertTrue(any(rec["tool"] == broker.CASH_TOOL for rec in queued), queued)

    # ------------------------------------------------------------ the thesis chain
    def thesis_candidate(self, why="CPI prints 08:30 ET and the tape has not priced it"):
        cand = dict(CAND[0])
        cand.update(why=why, event="CPI 2026-11-19",
                    refs=[{"title": "BLS schedule", "url": "https://www.bls.gov/cpi/"}],
                    confidence=0.62, entry_zone=[267.9, 268.5], mode="instrumented")
        return cand

    def test_the_reason_a_leg_was_traded_survives_the_seal(self):
        """DASHBOARD.md PX-1: the page has to join a fill back to the brief that
        produced it, and the join is only real if the words are inside the bytes the
        seal hashes. A thesis left in the candidates file is a thesis the morning
        cannot show."""
        self.candidates = self.write("candidates.json", [self.thesis_candidate()])
        self.sealed_plan()
        leg = self.read("last_plan.json")["approved"][0]
        self.assertEqual(leg["event"], "CPI 2026-11-19")
        self.assertEqual(leg["refs"][0]["title"], "BLS schedule")
        self.assertEqual(leg["radar_mode"], "instrumented")
        self.assertEqual(len(leg["thesis_id"]), 12)

    def test_an_embellished_reason_moves_the_id_and_not_the_size(self):
        """The invariant the split rests on: the research layer may say anything about
        how sure it is, and no number the gate uses may move. The thesis_id *has* to
        move, or a mutated candidate inherits a clean trade's explanation and the
        audit trail becomes a story."""
        self.candidates = self.write("candidates.json", [self.thesis_candidate()])
        self.sealed_plan()
        first = self.read("last_plan.json")["approved"][0]
        changed = self.thesis_candidate(why="a much more confident story than before")
        changed["confidence"] = 0.99
        self.candidates = self.write("candidates.json", [changed])
        self.sealed_plan()
        second = self.read("last_plan.json")["approved"][0]
        self.assertEqual(first["qty"], second["qty"])
        self.assertEqual(first["limit_price"], second["limit_price"])
        self.assertNotEqual(first["thesis_id"], second["thesis_id"])

    def test_a_misshapen_thesis_is_refused_before_the_account_is_read(self):
        """A `refs` list of strings is the plausible LLM version of that field, and
        the alternative to refusing it here is discovering it in the 06:30 render."""
        for bad in (dict(self.thesis_candidate(), refs=["just a headline"]),
                    dict(self.thesis_candidate(), confidence=1.7),
                    dict(self.thesis_candidate(), entry_zone=[267.9]),
                    dict(self.thesis_candidate(), mode="probably")):
            self.candidates = self.write("candidates.json", [bad])
            rc, out = self.once(cli.cmd_plan)
            self.assertEqual(rc, cli.BLOCKED, out)
        self.assertEqual(self.t.pending(), [],
                         "a file we never got to should not have cost a broker call")

    def test_the_radar_envelope_is_kept_beside_the_plan(self):
        """The radar emits `mode`, `no_trade_reason` and `data_gaps` next to its
        candidates, and those three are the difference between an empty night that is
        explained and one that is merely blank (DR-9/DR-11)."""
        self.candidates = self.write("candidates.json", {
            "schema": "radar/1", "mode": "blind", "as_of_sgt": NOW.isoformat(),
            "market_state": "open", "no_trade_reason": "no catalyst inside the window",
            "data_gaps": ["no VIX series"], "candidates": [self.thesis_candidate()]})
        self.sealed_plan()
        radar = self.read("radar.json")
        self.assertEqual(radar["mode"], "blind")
        self.assertEqual(radar["no_trade_reason"], "no catalyst inside the window")
        self.assertEqual(radar["data_gaps"], ["no VIX series"])
        self.assertEqual(radar["n_candidates"], 1)
        self.assertEqual(len(self.read("last_plan.json")["approved"]), 1)

    def test_an_observation_is_journaled_and_never_becomes_a_leg(self):
        """A name we can study but cannot size — a first trading day has no 15 bars to
        measure an ATR from — rides in `observations` beside `candidates`
        (templates/radar_prompt.md:25). It has to reach the journal or the day-1 record
        dies with the brief, and it has to stop there or a read-only list is a book."""
        obs = [{"symbol": "US.ANT", "fact": "first print vs the 83.00 offer",
                "value": "91.40", "unit": "USD", "source": "quote_stock_quote"}]
        self.candidates = self.write("candidates.json", {
            "schema": 1, "mode": "instrumented", "as_of_sgt": NOW.isoformat(),
            "market_state": "REGULAR", "no_trade_reason": None, "data_gaps": [],
            "observations": obs, "candidates": [self.thesis_candidate()]})
        self.sealed_plan()
        self.assertEqual(self.read("radar.json")["observations"], obs)
        sealed = (json.dumps(self.read("last_plan.json"))
                  + json.dumps(self.read("last_decision.json")))
        self.assertIn("US.IWM", sealed)
        self.assertNotIn("US.ANT", sealed)

    def test_an_observation_pushed_into_candidates_refuses_the_night(self):
        """Enforced, not hoped for: an observation carries no `side`, `price` or
        `atr_pct`, and a candidate missing those refuses the whole file before the
        account is read. That is the cost the prompt warns about — one helpful leg for
        a name we cannot trade spends every name we can."""
        self.candidates = self.write("candidates.json", {
            "schema": 1, "mode": "instrumented", "as_of_sgt": NOW.isoformat(),
            "market_state": "REGULAR", "data_gaps": [],
            "candidates": [{"symbol": "US.ANT", "setup": "ipo-day-one"}]})
        rc, out = self.once(cli.cmd_plan)
        self.assertEqual(rc, cli.BLOCKED, out)
        self.assertIn("candidate file refused", "\n".join(out))
        self.assertEqual(self.t.pending(), [],
                         "a refused file must not have cost a broker round-trip")

    def test_the_brief_s_own_object_seals_without_being_translated_by_hand(self):
        """The radar answers `"side": "buy"` and proposes a stop width, and tonight
        the thing holding the pen at 21:15 is a model. A missed translation there
        costs the whole night at `int("buy")`, and a stop width the gate does not
        take would be refused as an unknown key — so both are handled here, and the
        size still comes only from policy."""
        self.candidates = self.write("candidates.json", [self.thesis_candidate()])
        self.sealed_plan()
        sized = self.read("last_plan.json")["approved"][0]
        as_briefed = dict(self.thesis_candidate(), side="buy", stop_atr_mult=1.5)
        self.candidates = self.write("candidates.json", [as_briefed])
        self.sealed_plan()
        leg = self.read("last_plan.json")["approved"][0]
        self.assertEqual(leg["side"], 1)
        self.assertEqual(leg["qty"], sized["qty"], "a proposed stop width sized nothing")
        self.assertEqual(leg["why"], as_briefed["why"])
        # Two different answers, and the gate owns the second: `why` is the brief's
        # sentence about the trade, `reason` is why the size is what it is.
        self.assertTrue(leg["reason"].startswith("sized by "), leg["reason"])

    # -------------------------------------------------------------- catalysts
    def catalysts_days(self):
        """The ISO dates one `catalysts` pass asks for at the pinned clock."""
        return [d.isoformat() for d in monitor.upcoming_sessions(POL, now=self._clock)[:5]]

    def test_the_calendar_pass_journals_what_the_platform_answered(self):
        # PX-6 end to end through the envelope, which is the only way this tool is ever
        # called: queue, get refused, answer, re-invoke. `drain` routes the calendar
        # request to FakeBroker, so what lands in the journal is a reply the transport
        # actually carried rather than one the test wrote.
        days = self.catalysts_days()
        self.assertIn("2026-11-20", days, days)
        self.fake.seed_calendar("20261120", [
            {"unique_id": "ev-cpi", "event_text": "CPI y/y", "country": "US",
             "currency": "USD", "unit": "%", "star": 3, "predictive": "2.6",
             "previous": "2.5", "event_time": 1795224600},
            {"unique_id": "ev-pmi", "event_text": "Philadelphia Fed", "country": "US",
             "star": 1, "event_time": 1795213800}])
        rc, out = self.until_done(cli.cmd_catalysts)
        self.assertEqual(rc, cli.OK, out)
        rows = ledger._read(os.path.join(self.dir, "catalysts.jsonl"))
        cpi = [r for r in rows if r.get("unique_id") == "ev-cpi"]
        self.assertEqual(len(cpi), 1, rows)
        self.assertEqual(cpi[0]["predictive"], "2.6")
        self.assertEqual(cpi[0]["star"], 3)
        self.assertEqual(cpi[0]["event_day"], "2026-11-20")
        self.assertEqual(cpi[0]["event_sgt"], "2026-11-21T09:30:00+08:00")
        with open(os.path.join(self.dir, "catalysts_meta.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
        self.assertEqual(meta["dates"], sorted(days))
        # DAC-20: the fetch is stamped on the pass clock. The machine's own clock is a day
        # ahead of the instant this fixture is running at, so a wall-clock default shows up
        # as a stamp no other row in the journal agrees with.
        self.assertEqual(meta["last_fetch_sgt"], self._clock.isoformat())
        self.assertGreaterEqual(meta["events_total"], 2)

    def test_the_panel_stops_reporting_a_missing_feed_once_the_producer_ran(self):
        # DR-42's two states, end to end: absent file = never asked, present-but-empty =
        # asked and quiet. Only the producer can move the page from the first to the
        # second, and the panel must follow it without a hand-edit.
        self.once(cli.cmd_report)
        with open(os.path.join(self.dir, "dash", "index.html"), encoding="utf-8") as fh:
            self.assertIn("the calendar producer has never run", fh.read())
        self.fake.seed_calendar("20261120", [
            {"unique_id": "ev-cpi", "event_text": "CPI y/y", "country": "US",
             "star": 3, "predictive": "2.6", "event_time": 1795224600}])
        rc, out = self.until_done(cli.cmd_catalysts)
        self.assertEqual(rc, cli.OK, out)
        self.once(cli.cmd_report)
        with open(os.path.join(self.dir, "dash", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("CPI y/y", html)
        self.assertNotIn("the calendar producer has never run", html)

    def test_a_reply_this_build_cannot_parse_escalates_and_still_records_the_fetch(self):
        # The calendar nesting is documented, not observed (PX-6). If the real shape
        # differs, the failure must be a loud escalation on the first run — not an empty
        # panel that reads like a quiet tape. The meta file is written *before* the
        # escalation because it is the evidence DR-42 needs in exactly this state.
        for day in self.catalysts_days():
            self.fake.seed_calendar(day.replace("-", ""),
                                    [{"name": "CPI", "id": 4411}])
        rc, out = self.until_done(cli.cmd_catalysts)
        self.assertEqual(rc, cli.ESCALATE, out)
        self.assertTrue(any("reply shape is not what monitor.calendar_rows() assumes" in ln
                            for ln in out), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "catalysts.jsonl")))
        with open(os.path.join(self.dir, "catalysts_meta.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["events_total"], 0)

    def test_a_window_that_has_closed_says_so_instead_of_fetching_nothing(self):
        self._clock = dt.datetime(2026, 11, 28, 6, 0, tzinfo=SGT)   # after the last session
        rc, out = self.once(cli.cmd_catalysts)
        self.assertEqual(rc, cli.OK, out)
        self.assertTrue(any("the window is closed" in ln for ln in out), out)
        self.assertEqual(self.fake.calls, [], "a closed window must not cost a tool call")

    # ---- `cli fills`, on rows shaped like the live sim_trade_history_order_list ----
    FILL_ORDER = {"order_id": "3390001", "symbol": "US.IWM", "side": 1, "status": 4,
                  "qty": "5", "cum_qty": "5", "price": "269",
                  "avg_fill_price": "268.37",
                  "create_time": "1795010842000000", "market": 2}

    def run_fills_pass(self, text):
        self.fake.orders_raw = [dict(self.FILL_ORDER, text=text)]
        return self.until_done(cli.cmd_fills)

    def fills_rows(self):
        return ledger._read(os.path.join(self.dir, "fills.jsonl"))

    def alert_rows(self):
        return ledger._read(os.path.join(self.dir, "alerts.jsonl"))

    def test_an_unexplained_order_escalates_but_is_still_journaled(self):
        rc, out = self.run_fills_pass("bought by hand during the outage")
        self.assertEqual(rc, cli.ESCALATE, out)
        rows = self.fills_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["attribution"], "no intent on record")
        self.assertEqual(rows[0]["order_id"], "3390001")
        self.assertEqual([a["kind"] for a in self.alert_rows()], ["unclaimed_order"])
        # The alert carries the tag, because that is the only thing a human can act on.
        self.assertIn("bought by hand", json.dumps(self.alert_rows()[0]))

    def test_a_bring_up_probe_is_journaled_without_blinding_the_guard(self):
        """The exemption is the venue's own tag, not a silence: each row still says no
        intent claimed it, and the pass stays quiet only because the tag names itself."""
        self.fake.orders_raw = [
            dict(self.FILL_ORDER, order_id="3382474",
                 text="M0-PLUMBING-006 T-1 marks 5sh + T-10 fee"),
            dict(self.FILL_ORDER, order_id="3382583", status=5, cum_qty="0",
                 avg_fill_price="0",
                 text="PROBE identity hold semantics 1of2 (resting buy)"),
            dict(self.FILL_ORDER, order_id="3386339",
                 text="STRATEGIC SHORT AMZN 230P cash-secured manual-option")]
        rc, out = self.until_done(cli.cmd_fills)
        self.assertEqual(rc, cli.OK, out)
        self.assertTrue(any("no intent on record" in ln for ln in out), out)
        rows = self.fills_rows()
        self.assertEqual([r["order_id"] for r in rows],
                         ["3382474", "3382583", "3386339"])
        self.assertEqual({r["attribution"] for r in rows}, {"no intent on record"})
        self.assertEqual([a["kind"] for a in self.alert_rows()], [],
                         "a tagged order must not raise the AC-15 alert")
        # A second pass journals nothing, so `new_fills` is 0 — and the standing fact
        # the page still shows must be in the output anyway, or a quiet re-run reads as
        # a clean account. Measured live on 2026-11-20: 0 new, 16 still unattributed.
        rc2, out2 = self.until_done(cli.cmd_fills)
        self.assertEqual(rc2, cli.OK, out2)
        summary = json.loads(re.search(r"\{.*?\n\}", "\n".join(out2), re.S).group(0))
        self.assertEqual(summary["new_fills"], 0)
        self.assertEqual(summary["unattributed_journaled"], 3)

    def test_the_fills_pass_asks_the_order_book_once_and_never_a_write_tool(self):
        self.run_fills_pass("M0-PLUMBING-001 non-executing path test")
        tools = [c["tool"] for c in self.fake.calls]
        self.assertEqual(tools.count(broker.ORDERS_TOOL), 1, tools)
        self.assertNotIn(broker.ORDER_TOOL, tools,
                         "a read-only reconciliation must not be able to trade")


class TransportRowShapes(unittest.TestCase):
    """`_rows` is the only place a broker's nesting name is resolved, and a name it
    does not know became one row whose status was unreadable — which `is_quiescent`
    reads as an order still in flight. Measured on the real payload of 2026-11-19:
    nine terminal orders, `quiescent: false` on every pass, and every new order
    blocked for the rest of the competition. Fail-closed, but silent, and a block
    nobody can see is not a guardrail.
    """

    def test_history_rows_nested_under_orders_are_unwrapped(self):
        rows = [{"order_id": "1", "status": 4, "qty": "5", "cum_qty": "5"},
                {"order_id": "2", "status": 5, "qty": "1", "cum_qty": "0"}]
        parsed = broker.Transport._rows({"orders": rows})
        self.assertEqual([r["order_id"] for r in parsed], ["1", "2"])
        self.assertTrue(identity.is_quiescent(parsed),
                        "a finished order book read as mid-flight blocks every new order")

    def test_an_unknown_nesting_raises_instead_of_becoming_one_row(self):
        with self.assertRaises(broker.BrokerError) as ctx:
            broker.Transport._rows({"fills_and_stuff": [{"status": 4}]})
        self.assertIn("unrecognised key", str(ctx.exception))

    def test_a_single_bare_row_still_reads_as_one_row(self):
        self.assertEqual(broker.Transport._rows({"order_id": "9", "status": 6}),
                         [{"order_id": "9", "status": 6}])


if __name__ == "__main__":
    unittest.main(verbosity=2)



if __name__ == "__main__":
    unittest.main(verbosity=2)
