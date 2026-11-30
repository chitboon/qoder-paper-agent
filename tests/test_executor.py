"""Failure-path tests for the execution layer (AC-14).

Each test exists because the platform does something surprising and the
consequence of handling it wrong is a position we did not choose. The broker here
is `tests/fake_broker.py`, which replays measured behaviour — it cannot tell us
whether the measurement was right, only whether our code is.
"""

import datetime as dt
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import broker, executor, gate, identity, ledger, tz   # noqa: E402
from fake_broker import FEE_USD, FakeBroker, make_executor       # noqa: E402

POL = None  # set in setUpModule


def setUpModule():
    from agent import policy as policy_mod
    global POL
    POL = policy_mod.load_policy()


def leg(**kw):
    base = dict(symbol="US.IWM", side=1, qty=9, limit_price=268.50, atr_pct=1.9,
                price=268.29, setup="SetupA")
    base.update(kw)
    return gate.Leg(**base)


class CloseBatch(unittest.TestCase):
    put = "US.NVDA261218P130000"
    call = "US.GOOGL261218C285000"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = dt.datetime(2026, 11, 27, 22, 32, tzinfo=tz.SGT)
        self.deadline = self.now + dt.timedelta(seconds=10)
        self.t = broker.EnvelopeTransport(POL, directory=tmp.name, now=self.now)
        log = ledger.IntentLog(os.path.join(tmp.name, "intents.jsonl"),
                               os.path.join(tmp.name, "terminal.json"))
        self.ex = executor.Executor(self.t, POL, log=log, now=self.now)
        positions = [{"symbol": self.put, "qty": 11, "qty_avbl": 11},
                     {"symbol": self.call, "qty": 1, "qty_avbl": 1}]
        self.reads(positions)
        self.legs = [leg(symbol=symbol, side=2, qty=qty, limit_price=4.2,
                         is_exit=True, setup="close")
                     for symbol, qty in ((self.put, 11), (self.call, 1))]
        for path in ("agent.ledger._now_sgt", "agent.broker._now"):
            clock = patch(path, side_effect=lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)

    def reads(self, positions, orders=()):
        acc = POL["account"]
        args = {"acc_id": acc["acc_id"], "market": acc["market_id"]}
        for tool, rows in ((broker.POSITIONS_TOOL, positions), (broker.ORDERS_TOOL, orders)):
            self.t.record(self.t.key(tool, args, None), tool, {"rows": list(rows)})

    def test_distinct_closes_queue_without_refresh_or_fill_wait(self):
        placements = self.ex.queue_long_close_batch(self.legs, "friday", self.deadline)
        self.assertEqual([p.state for p in placements], ["AWAITING_AGENT", "AWAITING_AGENT"])
        pending = self.t.pending()
        self.assertEqual([p["tool"] for p in pending], [broker.ORDER_TOOL] * 2)
        self.assertEqual([p["args"]["qty"] for p in pending], ["11", "1"])
        self.assertTrue(all("CLOSE" in p["args"]["text"].upper() for p in pending))
        self.assertEqual(len(self.ex.log.all_intents()), 2)
        with self.assertRaisesRegex(gate.GateError, "outstanding paper writes"):
            self.ex.queue_long_close_batch(self.legs, "friday", self.deadline)

    def test_working_or_unavailable_contracts_are_skipped_without_cancel(self):
        self.reads([{"symbol": self.put, "qty": 11, "qty_avbl": 11},
                    {"symbol": self.call, "qty": -1, "qty_avbl": 1}],
                   [{"code": self.put, "order_status": 2}])
        self.assertEqual(self.ex.queue_long_close_batch(self.legs, "friday", self.deadline), [])
        self.assertEqual(self.t.pending(), [])
        self.assertEqual(self.ex.log.all_intents(), [])

    def test_an_uncertain_order_or_a_repriced_same_batch_never_resends(self):
        for leg, plan, state in zip(self.legs, ("older", "friday"), ("UNKNOWN_RESULT", "REJECTED")):
            payload = self.ex.payload_for(leg, plan, ledger.STRATEGIC)
            iid = self.ex.log.write_intent(payload, plan, ledger.STRATEGIC)
            self.ex.log.mark_terminal(iid, state, {})
            leg.limit_price = 4.3
        self.assertEqual(self.ex.queue_long_close_batch(self.legs, "friday", self.deadline), [])
        self.assertEqual(self.t.pending(), [])

    def test_expired_batch_never_queues(self):
        self.now = self.deadline
        with self.assertRaisesRegex(gate.GateError, "expired"):
            self.ex.queue_long_close_batch(self.legs, "friday", self.deadline)
        self.assertEqual(self.t.pending(), [])

    def test_buy_and_duplicate_symbols_refuse_the_whole_batch(self):
        for legs in (self.legs[:1] * 2,
                     [self.legs[0], leg(symbol=self.call, side=1, qty=1, setup="close", is_exit=True)]):
            with self.assertRaisesRegex(gate.GateError, "sell-to-close"):
                self.ex.queue_long_close_batch(legs, "friday", self.deadline)
        self.assertEqual(self.t.pending(), [])


class Refusals(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)

    def test_market_order_is_refused_before_it_reaches_the_broker(self):
        """T-2 measured ret_code -5. Sending it anyway spends an exception run and
        leaves the exit unfilled, which is worse than a local 'no'."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, {
                "acc_id": POL["account"]["acc_id"], "market": 100, "symbol": "US.IWM",
                "order_type": 3, "order_side": 1, "qty": "9", "price": "268.50",
                "text": "STRATEGIC x"}, POL)
        self.assertIn("T-2", str(ctx.exception))
        self.assertEqual(self.fake.calls, [], "nothing may reach the broker")

    def test_a_different_account_is_refused_even_if_the_gate_let_it_through(self):
        args = self.ex.args_for("US.IWM", 1, 9, 268.50, "STRATEGIC live-test")
        args["acc_id"] = "999999999999999999"          # the LIVE account
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, POL)
        self.assertIn("G-1", str(ctx.exception))
        self.assertEqual(self.fake.calls, [])

    def test_wrong_market_is_refused(self):
        args = self.ex.args_for("US.IWM", 1, 9, 268.50, "STRATEGIC m")
        args["market"] = 1
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, POL)
        self.assertIn("G-2", str(ctx.exception))

    def test_out_of_universe_symbol_is_refused(self):
        args = self.ex.args_for("US.PEPE", 1, 9, 268.50, "STRATEGIC oob")
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, POL)
        self.assertIn("universe", str(ctx.exception))

    def test_unmarked_order_text_is_refused(self):
        """G-32: the note is the only place plumbing is distinguishable from a
        trade, because the account itself records nothing about intent."""
        args = self.ex.args_for("US.IWM", 1, 9, 268.50, "test order")
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, POL)
        self.assertIn("G-32", str(ctx.exception))

    def test_an_unsized_leg_is_an_error_not_a_default(self):
        with self.assertRaises(gate.GateError):
            self.ex.place(leg(qty=0), "p")

    def test_broker_rejection_becomes_an_exception_not_a_silent_order(self):
        """Every measured failure arrived as HTTP 200 with a bad ret_code."""
        self.fake.orders_raw.append({"order_id": "1", "code": "US.IWM",
                                     "order_side": 1, "qty": 9, "price": 1.0,
                                     "order_status": 2})
        with self.assertRaises(broker.RefusedByBroker):
            broker.check_ok(self.fake._fail(-5, "order_type not support"))

    def test_extended_hours_fill_is_refused(self):
        args = self.ex.args_for("US.IWM", 1, 9, 268.50, "STRATEGIC pre")
        args["order_trade_time_type"] = 2                # pre/post allowed
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, POL)
        self.assertIn("order_trade_time_type", str(ctx.exception))


class OptionLegs(unittest.TestCase):
    """The 2026-11-19 universe amendment removed `options` from the exclusions, so
    the instrument is now reachable. These tests exist because the guard is the last
    line that has to be able to tell a hedge from a naked obligation, and the account
    will accept both (measured: max_cash_buy_qty_round_lot 757, max_sell_short_qty 51
    on one NVDA strike)."""

    P130 = "US.NVDA261218P130000"       # $1.31 at 22:50 SGT: 1 contract = $131

    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)

    def opt(self, symbol=None, side=1, qty=1, price=1.31, text="STRATEGIC put leg"):
        args = self.ex.args_for(symbol or self.P130, side, qty, price, text)
        broker.guard_request(broker.ORDER_TOOL, args, POL)
        return args

    def test_a_long_put_in_the_universe_is_accepted(self):
        self.opt()

    def test_the_equity_path_is_unchanged_by_the_option_regex(self):
        """Routing must not widen what an equity may be: 15 characters is still the
        ceiling, and a near-miss contract code is not a typo-able ticker."""
        self.ex.args_for("US.NVDA", 1, 9, 151.00, "STRATEGIC eq")
        for bad in ("US.NVDA2612", "US.NVDA261218PX100"):
            with self.assertRaises(broker.RequestRefused):
                broker.guard_request(broker.ORDER_TOOL,
                                     self.ex.args_for(bad, 1, 1, 1.31,
                                                      "STRATEGIC x"), POL)

    def test_option_on_an_out_of_universe_underlying_is_refused(self):
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.PEPE261218P130000")
        self.assertIn("underlying", str(ctx.exception))

    def test_a_bought_call_is_admitted_and_a_written_one_is_not(self):
        """`contract_type: [PUT, CALL]` (2026-11-20, for a GOOGL call) admits the long
        side. The short side stays a put path because the cap that binds a short is the
        cash to take delivery at the strike, and a sold call has no such number."""
        self.opt(symbol="US.NVDA261218C130000")
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.NVDA261218C130000", side=2, price=1.89,
                     text="STRATEGIC SHORT call")
        self.assertIn("short CALL is refused", str(ctx.exception))

    def test_a_call_priced_past_the_premium_budget_is_refused(self):
        """The whole loss on a bought call is what it cost, so the budget is the risk
        number. The budget is 2,500 since 2026-11-20 00:30 and was 500 before that,
        which is exactly why the amendment was made: 1 x GOOGL Dec-18 290C at 12.03 is
        $1,203, an ATM lot that the old number put out of reach on every name above
        roughly $5. What still does not fit is $26.00 = $2,600."""
        self.opt(symbol="US.GOOGL261218C310000", price=4.17)
        self.opt(symbol="US.GOOGL261218C290000", price=12.03)
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.GOOGL261218C290000", price=26.00)
        self.assertIn("max_premium_per_order_usd", str(ctx.exception))

    def test_writing_a_put_beyond_the_collateral_cap_is_refused(self):
        """The cap that matters for a short is the obligation, not the premium: 1 x
        $350P obligates $35,000 against `short_max_collateral_usd` 30,000, whatever it
        is sold for. Sized off the premium, the same leg is $189 of nothing."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.NVDA261218P350000", side=2, price=1.89,
                     text="STRATEGIC SHORT put")
        self.assertIn("obligates 35000", str(ctx.exception))

    def test_writing_more_than_the_contract_cap_is_refused(self):
        """2 x $130P = $26,000, inside the collateral cap and still refused: two
        contracts is two obligations, and the per-order bound is what keeps a slip of
        the keyboard from doubling the exposure the run cannot survive."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(side=2, qty=2, price=1.89, text="STRATEGIC SHORT put")
        self.assertIn("short_contracts_per_order", str(ctx.exception))

    def test_an_admissible_cash_secured_put_passes(self):
        """1 x $130P = $13,000 = 13% of the NAV at freeze. This is the shape the
        2026-11-20 amendment was written to allow, so a test has to show it is
        reachable rather than inferring it from the refusals around it."""
        self.opt(side=2, price=1.89, text="STRATEGIC SHORT put")

    def test_a_bare_sell_is_refused_for_not_declaring_itself(self):
        """CLOSE and SHORT are the only two words that make a sell legible. A SELL with
        neither is the shape a mistake takes — an exit ladder that lost its note, a
        hand-typed order — and the guard cannot tell which obligation it is."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(side=2, price=1.89, text="STRATEGIC put leg")
        self.assertIn("says neither CLOSE nor SHORT", str(ctx.exception))

    def test_long_only_direction_still_refuses_a_short_open(self):
        """Reverting the one policy word has to revert the permission, so the decision
        stays where the operator left it and not in this file."""
        import copy
        pol = copy.deepcopy(POL)
        pol["options"]["direction"] = "long_only"
        args = self.ex.args_for(self.P130, 2, 1, 1.89, "STRATEGIC SHORT put")
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, pol)
        self.assertIn("long_only", str(ctx.exception))

    def test_closing_a_long_never_costs_a_budget_check(self):
        """The premium cap is a spend rule. 20 puts bought at 1.31 and closed at 2.71
        are $5,420 of premium passing hands — over twice the $2,500 that may be spent
        on one order. Refusing that exit would strand the position on the way down, so
        the cap would convert a hedge into an obligation. Sized to breach the cap after
        2026-11-20: at the old 500 this same qty=2 leg already did it."""
        self.opt(side=2, qty=20, price=2.71, text="STRATEGIC CLOSE put leg")

    def test_closing_a_long_put_is_allowed(self):
        self.opt(side=2, text="STRATEGIC CLOSE put leg")

    def test_premium_over_the_per_order_cap_is_refused(self):
        """The cap is a cash formula, so pin it at the number the operator raised it to
        on 2026-11-20 00:30: 19 x 130P at 1.31 = $2,489 is inside it, 20 x = $2,620 is
        not. Under the old 500 the boundary was 3 x / 4 x, which is the difference
        between one contract and an untradeable ATM lot."""
        self.opt(qty=19)
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(qty=20)
        self.assertIn("max_premium_per_order_usd", str(ctx.exception))

    def test_expiry_past_the_window_is_refused(self):
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.NVDA271218P130000", price=1.31)
        self.assertIn("G-14", str(ctx.exception))

    def test_a_weekly_bought_today_is_refused(self):
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.opt(symbol="US.NVDA261120P130000", price=1.31)
        self.assertIn("min_days_to_expiry", str(ctx.exception))

    def test_the_amendment_is_what_permits_any_of_this(self):
        """Re-add the exclusion and the first option order must die, so the policy
        file and not a code edit remains the place where the decision lives."""
        import copy
        pol = copy.deepcopy(POL)
        pol["universe"]["exclusions"] = list(pol["universe"]["exclusions"]) + ["options"]
        args = self.ex.args_for(self.P130, 1, 1, 1.31, "STRATEGIC x")
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, args, pol)
        self.assertIn("universe.exclusions", str(ctx.exception))


    def test_a_flatten_of_a_put_still_reaches_the_broker(self):
        """AC-8 is the one command that must work at any hour, and this instrument
        breaks it two ways: the note has no CLOSE, so the guard refuses the sell as
        naked writing; and the equity ladder prices a limit 0.15% into a book that is
        percent-wide, so the order rests and flatten reports a leg it never closed."""
        self.fake.positions_raw.append({"code": self.P130, "qty": 1, "qty_avbl": 1,
                                        "nominal_price": 1.31, "cur_price": 1.31})
        out = self.ex.flatten("hand test")
        sent = [c["args"] for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]
        self.assertEqual(len(sent), 1, out["stalled"])
        self.assertEqual(sent[0]["symbol"], self.P130)
        self.assertEqual(int(sent[0]["order_side"]), broker.SIDE_SELL)
        self.assertIn("CLOSE", sent[0]["text"].upper())
        self.assertAlmostEqual(float(sent[0]["price"]), 1.31 * 0.95, delta=0.01,
                               msg="option exit must use options.exit_offset_pct")
        self.assertLess(float(sent[0]["price"]), 1.31 * 0.996,
                        msg="the equity rung-1 bound would sit inside the touch")

    def test_the_equity_ladder_is_untouched(self):
        """The guard and the widen rule only apply to contracts. If this drifted, the
        stop book would start selling every equity 5% through its trigger."""
        self.assertAlmostEqual(self.ex.rung_price(268.29, 2, 1.9, 1),
                               268.29 * (1 - max(0.0015, 0.25 * 0.019)), places=4)


class Placement(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, self.dir = make_executor(POL)

    def test_submit_records_the_intent_before_the_send(self):
        pl = self.ex.place(leg(), "plan-7")
        self.assertEqual(pl.state, "SENT")
        rows = ledger._read(ledger.INTENTS_FILE)
        self.assertEqual([r["event"] for r in rows], ["intent", "terminal"],
                         "the intent must be on disk before the reply is recorded")
        self.assertEqual(rows[0]["plan_id"], "plan-7")
        self.assertEqual(rows[0]["payload"]["symbol"], "US.IWM")

    def test_a_submit_the_reply_we_never_saw_is_never_re_sent(self):
        """D4: the timeout path. A naive retry buys twice; the write-ahead line is
        the only evidence, so it must exist before the call."""
        self.fake.drop_next_reply = True
        pl = self.ex.place(leg(), "plan-8")
        self.assertIn("unknown result", pl.note)
        intents = ledger._read(ledger.INTENTS_FILE)
        self.assertTrue([i for i in intents if i["event"] == "intent"])
        term = self.ex.log.already_terminal(intents[-1]["intent_id"])
        self.assertIsNotNone(term, "unknown outcome must be memoised")
        self.ex, fake2, _ = make_executor(POL, tmpdir=self.dir)
        pl = self.ex.place(leg(), "plan-8")
        self.assertEqual(pl.state, "ALREADY_TERMINAL")
        self.assertEqual(len([c for c in fake2.calls if c["tool"] == broker.ORDER_TOOL]), 0)

    def test_an_identical_live_order_is_not_duplicated(self):
        """No client order id exists, so the join is symbol+side+qty+price. After a
        crash the journal may be empty while the broker still holds the order."""
        self.ex.place(leg(), "plan-9")
        # A different journal (the crash-wiped-journal case) on the same broker:
        # memoisation cannot help, so the broker's own book is the only dedupe.
        fresh, _fake2, _ = make_executor(POL)
        fresh.t = self.ex.t
        pl = fresh.place(leg(), "plan-9")
        self.assertEqual(pl.state, "ALREADY_LIVE")
        self.assertEqual(pl.order_id, "1000")

    def test_the_fill_costs_the_fee_even_though_no_record_shows_it(self):
        """G-30: NAV drops by exactly the fee once the fill lands."""
        self.ex.place(leg(), "plan")
        before = self.ex.state().nav
        self.fake.advance(20)
        after = self.ex.state().nav
        self.assertAlmostEqual(before - after, FEE_USD, places=2)
        self.assertEqual(self.fake.fills[-1].get("fee"), None,
                         "the fake must keep the fee out of the fill record")

    def test_a_resting_buy_makes_the_state_non_quiescent(self):
        self.ex.place(leg(), "plan")
        st = self.ex.state()
        self.assertFalse(st.quiescent)
        self.assertIsNone(st.free_bp, "G-20 must not evaluate on an inexpressible number")
        self.ex.advance(20)
        self.fake.advance(20)
        self.assertTrue(self.ex.state().quiescent)

    def test_partial_fill_leaves_the_remainder_visible(self):
        """T-3 is UNMEASURED on the real endpoint, so both branches are tested here
        and the remainder case gets a note rather than a clean FILLED."""
        self.fake.partial_fill_qty = 4
        self.ex.place(leg(qty=9), "plan")
        self.fake.advance(20)
        o = self.fake.orders_raw[-1]
        self.assertEqual(o["order_status"], 4, "4 is the code F6 left ambiguous")
        self.assertTrue(identity.order_is_live(o),
                        "an ambiguous status must read as live, never as done")
        self.assertEqual(o["filled_qty"], 4)
        st = self.ex.state()
        self.assertEqual(st.gross, round(4 * 268.50, 2))

    def test_a_reply_without_an_order_id_is_not_a_placement(self):
        class NoId(FakeBroker):
            def _order(self, args):
                return {"ret_code": 0}
        ex, fake, d = make_executor(POL)
        ex.t = NoId(POL)
        pl = ex.place(leg(), "plan-x")
        self.assertEqual(pl.state, "REJECTED")
        self.assertIn("no order_id", pl.note.lower())
        self.assertEqual(ex.log.already_terminal(pl.intent_id)["state"], "UNKNOWN_RESULT")


class RejectedIntentRetry(unittest.TestCase):
    """The 2026-11-20 ANT stop (issue #29).

    The first arm of the stop was refused because its note did not say CLOSE, and
    FR-4's latch then refused the identical intent on every later pass. The stop
    was never working: ANT's low on 2026-11-24 was 75.61 against a 78.50 trigger.
    A refusal is proof nothing reached the broker, so re-sending is safe — what
    has to be bounded is how many times.
    """

    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)
        self.bad = leg(symbol="US.ANT", side=broker.SIDE_SELL, qty=100,
                       limit_price=78.50, setup="arm")

    def test_a_refused_leg_is_still_owed_a_submission(self):
        pl = self.ex.place(self.bad, "monitor")
        self.assertEqual(pl.state, "REJECTED")
        self.assertIn("does not say CLOSE", pl.note)
        self.assertFalse(self.ex.has_intent(self.bad, "monitor"),
                         "a refusal must not read as 'already done'")
        pl = self.ex.place(self.bad, "monitor")
        self.assertEqual(pl.state, "REJECTED", "the retry reaches the guard again")
        self.assertEqual([c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL],
                         [], "the guard refuses locally: nothing may reach the broker")

    def test_the_retry_is_bounded_and_then_the_intent_is_dead(self):
        states = [self.ex.place(self.bad, "monitor").state
                  for _ in range(executor.MAX_REJECT_RETRIES + 1)]
        self.assertEqual(states[:-1], ["REJECTED"] * executor.MAX_REJECT_RETRIES)
        self.assertEqual(states[-1], "ALREADY_TERMINAL")
        self.assertTrue(self.ex.has_intent(self.bad, "monitor"))

    def test_the_fixed_arm_note_is_accepted(self):
        """The whole point: the note the guard reads must be the note the arm
        sends. `setup="arm close"` is what monitor._arm now builds."""
        good = leg(symbol="US.ANT", side=broker.SIDE_SELL, qty=100,
                   limit_price=78.50, setup="arm close")
        self.fake.seed_position("US.ANT", 100, 88.0)
        pl = self.ex.place(good, "monitor")
        self.assertEqual(pl.state, "SENT", pl.note)
        sent = [c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]
        self.assertEqual(len(sent), 1)
        self.assertIn("CLOSE", sent[0]["args"]["text"].upper())


class ExitLadder(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)
        self.fake.seed_position("US.IWM", 9, 268.29)
        self.ex._now = self.fake.now

    def test_rung_prices_widen_and_the_ladder_reach_is_the_real_loss_bound(self):
        """The protection price applies to leg 1 only (that is its name). Cap every
        rung with it and rungs 2-3 collapse onto rung 1: the ladder would look like
        three attempts while being one, and the actual worst fill would be
        trigger - 0.5% rather than the 2.85% the escalation offsets add up to."""
        trig, atr = 268.29, 1.9
        p1, p2, p3 = (self.ex.rung_price(trig, 2, atr, r) for r in (1, 2, 3))
        self.assertLess(p2, p1, "a sell rung must be more marketable")
        self.assertLess(p3, p2)
        bound = trig * (1 - POL["stop_execution"]["leg_1_protection_price_pct"] / 100.0)
        self.assertGreaterEqual(p1, bound - 1e-9)
        self.assertLess(p3, bound, "rung 3 must be able to go through the leg-1 bound")
        reach_pct = 100.0 * (trig - p3) / trig
        self.assertGreater(reach_pct, 2.5, reach_pct)
        self.assertEqual(3, POL["stop_execution"]["escalation_max_rungs"])

    def test_a_high_vol_name_widens_further_than_the_floor(self):
        quiet = self.ex.rung_price(100.0, 2, 0.5, 1)
        jumpy = self.ex.rung_price(100.0, 2, 8.0, 1)
        self.assertLess(jumpy, quiet)

    def test_the_first_rung_sells_every_available_share(self):
        pl = self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 1, "plan-e")
        self.assertEqual(pl.state, "SENT")
        self.assertEqual(pl.qty, 9)

    def test_rung_two_never_stacks_on_rung_one(self):
        """T-9: the resting sell owns the position (qty_avbl 0). Placing rung 2
        without cancelling yields a rejected order and a stop that looks armed
        while nothing is working."""
        self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 1, "plan-e")
        self.assertEqual(self.fake.positions_raw[0]["qty_avbl"], 0)
        pl = self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 2, "plan-e")
        self.assertEqual(pl.state, "AWAITING_AGENT")
        self.assertIn("locked", pl.note)
        # only rung 1 exists at the broker, plus the cancel we asked for
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"] == broker.ORDER_TOOL]), 1)
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"] == broker.CANCEL_TOOL]), 1)

    def test_after_the_cancel_lands_the_next_rung_is_placed(self):
        self.fake.auto_fill = False
        self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 1, "plan-e")
        pl = self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 2, "plan-e")
        self.assertEqual(pl.state, "AWAITING_AGENT")
        self.fake.advance(30)                    # the cancel has now landed
        self.assertEqual(self.fake.positions_raw[0]["qty_avbl"], 9)
        pl = self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 2, "plan-e")
        self.assertEqual(pl.state, "SENT")
        self.assertLess(pl.price, 266.0)

    def test_a_rung_that_fills_during_the_cancel_leaves_no_ghost_order(self):
        """The race the cancel-first rule creates: the fill and the cancel are both
        in flight. The safe outcome is that we notice the position is gone and do
        not place rung 2 at all — not that we sell shares we no longer own."""
        self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 1, "plan-e")
        self.fake.advance(30)
        self.assertEqual(self.fake.positions_raw, [], "rung 1 filled")
        pl = self.ex.step_exit("US.IWM", 2, 266.0, 1.9, 2, "plan-e")
        self.assertEqual(pl.state, "REJECTED")
        self.assertIn("no position", pl.note)

    def test_rung_ceiling_is_the_policy_number(self):
        self.assertTrue(self.ex.ladder_exhausted(POL["stop_execution"]["escalation_max_rungs"]))
        self.assertFalse(self.ex.ladder_exhausted(1))

    def test_stepping_an_exit_with_no_position_is_a_rejection_not_a_zero_share_order(self):
        pl = self.ex.step_exit("US.NVDA", 2, 100.0, 2.0, 1, "plan-e")
        self.assertEqual(pl.state, "REJECTED")
        self.assertIn("no position", pl.note)


class Flatten(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)
        self.fake.seed_position("US.IWM", 9, 268.29)
        self.fake.seed_position("US.SPY", 5, 480.0)
        self.ex._now = self.fake.now

    def test_requested_is_journaled_before_any_order(self):
        out = self.ex.flatten("breaker: daily loss")
        self.assertEqual(out["state"], ledger.FLATTEN_REQUESTED)
        self.assertEqual(len(out["placements"]), 2)

    def test_flat_is_only_ever_confirmed_from_position_and_cash(self):
        self.ex.flatten("breaker")
        self.assertFalse(self.ex.confirm_flat()[0], "orders have not filled yet")
        self.fake.advance(40)
        ok, note = self.ex.confirm_flat()
        self.assertTrue(ok, note)
        self.assertEqual(ledger.flatten_state(), ledger.FLAT_CONFIRMED)

    def test_a_locked_position_stalls_the_flatten_instead_of_reporting_flat(self):
        """The realistic bad night: one exit rests, so its sibling is not
        available, and a flatten that looked complete would disarm the alarm."""
        self.ex.place(leg(symbol="US.IWM", side=2, qty=9, limit_price=270.0,
                          is_exit=True, setup="exit"), "plan")
        out = self.ex.flatten("breaker")
        self.assertIn("US.IWM", " ".join(out["stalled"]))
        self.assertFalse(out["flat"])

    def test_flatten_is_idempotent_across_restarts(self):
        """A crash mid-flatten must resume flattening, never assume flat."""
        first = self.ex.flatten("watchdog")
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"] == broker.ORDER_TOOL]), 2)
        ex2, fake2, _ = make_executor(POL)
        ex2.t = self.ex.t
        ledger.set_flatten_state(ledger.FLATTEN_REQUESTED, {"reason": "restart"})
        second = ex2.flatten("watchdog")
        self.assertEqual(ledger.flatten_state(), ledger.FLATTEN_REQUESTED)
        self.assertTrue(len(second["placements"]) <= len(first["placements"]))

    def test_flatten_price_uses_the_policy_floor_when_no_atr_is_supplied(self):
        """No volatility number may be invented in code (FR-3): with no ATR the
        offset comes from leg_1_offset's own floor."""
        out = self.ex.flatten("breaker")
        pl = out["placements"][0]
        floor = 0.0015            # leg_1_offset "max(0.15%, 0.25 * ATR%)" at ATR 0
        self.assertAlmostEqual(pl["price"] / self.fake.last_price[pl["symbol"]],
                               1 - floor, places=5)


class Envelope(unittest.TestCase):
    """The agent-mediated transport: no reply must mean stop, not proceed."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="env-")
        self.t = broker.EnvelopeTransport(POL, directory=self.dir)
        self.args = {"acc_id": POL["account"]["acc_id"], "market": 100,
                     "symbol": "US.IWM", "order_type": 1, "order_side": 1,
                     "qty": "9", "price": "268.50", "order_trade_time_type": 1,
                     "text": "STRATEGIC plan-1"}

    def test_a_read_with_no_reply_raises_rather_than_returning_nothing(self):
        with self.assertRaises(broker.AwaitingExecution):
            self.t.call(broker.CASH_TOOL, {"acc_id": POL["account"]["acc_id"]})

    def test_a_write_is_queued_once_and_the_request_is_audit_visible(self):
        with self.assertRaises(broker.AwaitingExecution) as ctx:
            self.t.call(broker.ORDER_TOOL, self.args, "iid-1")
        pend = self.t.pending()
        self.assertEqual(len(pend), 1)
        self.assertEqual(pend[0]["req_id"], ctx.exception.req_id)
        self.assertEqual(pend[0]["args"]["symbol"], "US.IWM")

    def test_a_reply_is_consumed_so_it_cannot_authorise_a_second_submit(self):
        with self.assertRaises(broker.AwaitingExecution) as ctx:
            self.t.call(broker.ORDER_TOOL, self.args, "iid-1")
        self.t.record(ctx.exception.req_id, broker.ORDER_TOOL,
                      {"ret_code": 0, "order_id": "5001"})
        reply = self.t.call(broker.ORDER_TOOL, self.args, "iid-1")
        self.assertEqual(reply["order_id"], "5001")
        with self.assertRaises(broker.AwaitingExecution):
            self.t.call(broker.ORDER_TOOL, self.args, "iid-1")

    def test_a_read_reply_is_reusable_but_a_write_reply_is_not(self):
        """The sentinel polls every few minutes and the agent executes the outbox
        once per run, so a read must be served from the last reply. A write must
        not: re-serving one order confirmation would let the executor believe a
        second submission succeeded."""
        k = self._enqueue_read()
        self.t.record(k, broker.CASH_TOOL, {"ret_code": 0, "data": {"balance": "1"}})
        for _ in range(3):
            self.assertEqual(self.t.cash()["balance"], "1")
        self.assertEqual(len(self.t.pending()), 0, "a served read must not re-queue")
        with self.assertRaises(broker.AwaitingExecution) as ctx:
            self.t.call(broker.ORDER_TOOL, self.args, "iid-w")
        self.t.record(ctx.exception.req_id, broker.ORDER_TOOL,
                      {"ret_code": 0, "order_id": "7"})
        self.assertEqual(self.t.call(broker.ORDER_TOOL, self.args, "iid-w")["order_id"], "7")
        with self.assertRaises(broker.AwaitingExecution):
            self.t.call(broker.ORDER_TOOL, self.args, "iid-w")

    def _enqueue_read(self):
        try:
            self.t.call(broker.CASH_TOOL, {"acc_id": POL["account"]["acc_id"]})
            raise AssertionError("expected AwaitingExecution")
        except broker.AwaitingExecution as exc:
            return exc.req_id

    def test_guard_runs_inside_the_transport_too(self):
        bad = dict(self.args, acc_id="999")
        with self.assertRaises(broker.RequestRefused):
            self.t.call(broker.ORDER_TOOL, bad, "iid-2")
        self.assertEqual(self.t.pending(), [], "a refused request must not be queued")

    def test_a_reply_for_the_wrong_tool_is_refused(self):
        k = self._enqueue_read()
        self.t.record(k, broker.ORDER_TOOL, {"ret_code": 0, "order_id": "1"})
        with self.assertRaises(broker.BrokerError):
            self.t.call(broker.CASH_TOOL, {"acc_id": POL["account"]["acc_id"]})

    def test_account_rows_are_sanitised_on_the_way_in(self):
        """The probe moved to sim_trade_account_list because the authorisation
        payload carries card numbers. The strip stays anyway: a caller must not be
        able to receive a card number or an account title even if the endpoint
        changes back, and G-1's title check happens inside the boundary."""
        try:
            k = self._enqueue_accounts({})
        except broker.AwaitingExecution as exc:
            k = exc.req_id
        self.t.record(k, broker.ACCOUNTS_TOOL, {"ret_code": 0, "data": {"accounts": [
            {"account_id": "5824836", "account_title": "US Margin Account [Paper Trading]",
             "account_type": 1, "market_id": 100, "card_no": "6229-8888-0000-1234"},
            {"account_id": POL["account"]["acc_id"],
             "account_title": "Moomoo x Qoder AI Paper Trading Agent Challenge",
             "account_type": 2, "market_id": 100}]}})
        reply = self.t.call(broker.ACCOUNTS_TOOL, {})
        text = str(reply)
        self.assertNotIn("6229", text)
        self.assertNotIn("Challenge", text)
        self.assertIn(POL["account"]["acc_id"], text)
        self.assertEqual([100], reply["rows"][1]["enable_market"])

    def test_the_account_probe_takes_no_arguments(self):
        """Measured: sim_trade_account_list has an empty schema, and sending an
        acc_id would make the probe ask about one account instead of proving our
        account is on the sim list at all."""
        with self.assertRaises(broker.RequestRefused):
            self.t.call(broker.ACCOUNTS_TOOL,
                        {"acc_id": POL["account"]["acc_id"]})

    def test_the_card_number_endpoint_is_refused_by_tool_name(self):
        """§15.8: the identity probe moved off `account_authorized_trd_accs`, and it
        is refused by name as well, so neither a stale outbox line nor a steered
        runner can put an account card number into journal/ by answering it."""
        with self.assertRaises(broker.RequestRefused):
            self.t.call("account_authorized_trd_accs",
                        {"acc_id": POL["account"]["acc_id"], "record_market_value": 2})

    def test_an_account_on_the_wrong_market_is_not_the_challenge_account(self):
        """G-2: the challenge account answers as market_id 100. A policy pointed at
        a generic paper account must fail here, not on the first order."""
        try:
            k = self._enqueue_accounts({})
        except broker.AwaitingExecution as exc:
            k = exc.req_id
        self.t.record(k, broker.ACCOUNTS_TOOL, {"ret_code": 0, "data": {"accounts": [
            {"account_id": POL["account"]["acc_id"],
             "account_title": "Moomoo x Qoder AI Paper Trading Agent Challenge",
             "account_type": 2, "market_id": 1}]}})
        with self.assertRaises(identity.IdentityError):
            self.t.call(broker.ACCOUNTS_TOOL, {})

    def _enqueue_accounts(self, args):
        try:
            self.t.call(broker.ACCOUNTS_TOOL, args)
        except broker.AwaitingExecution as exc:
            return exc.req_id
        raise AssertionError("expected AwaitingExecution")


class OffsetParsing(unittest.TestCase):
    def test_floor_and_atr_terms_both_reachable(self):
        self.assertAlmostEqual(executor._parse_offset("max(0.15%, 0.25 * ATR%)", 0.2),
                               0.0015, places=6)
        self.assertAlmostEqual(executor._parse_offset("max(0.15%, 0.25 * ATR%)", 4.0),
                               0.0100, places=6)

    def test_an_unparseable_expression_is_a_halt_not_a_default(self):
        with self.assertRaises(gate.GateError):
            executor._parse_offset("0.15%", 2.0)
        with self.assertRaises(gate.GateError):
            executor._parse_offset("max(0.15%, 0.25 * ATR%)", -1)

    def test_money_is_normalised_to_the_brokers_own_format(self):
        """The intent hash is built from the price string, so 268.5 and 268.50 must
        not become two different intents for one order."""
        self.assertEqual(executor.money(268.5), executor.money(268.50))
        self.assertEqual(executor.money("268.499"), "268.50")


class WireSymbols(unittest.TestCase):
    """The account strips the market prefix off the symbols it returns.

    Measured on the leg placed 2026-11-19 23:20 SGT: submitted
    `US.NVDA261218P130000`, and `sim_trade_history_order_list` answered
    `symbol: "NVDA261218P130000"` with `stock_name: "NVDA PUT"`. Every read site
    compared that row against the string we had sent using `==`. The fake echoed its
    input, so the whole suite stayed green while the executor could not see its own
    resting order, and the monitor could not see a position it existed to defend.
    """

    P130 = "US.NVDA261218P130000"

    def setUp(self):
        self.ex, self.fake, _ = make_executor(POL)
        self.fake.seed_position(self.P130, 3, 1.42)

    def test_rows_really_do_arrive_bare_in_this_harness(self):
        """If this ever passes trivially the fixture stopped imitating the account."""
        self.assertEqual(self.fake.positions()[0]["code"], "NVDA261218P130000")

    def test_a_position_is_found_although_its_row_arrives_bare(self):
        self.assertEqual(self.ex.position_qty(self.P130), (3.0, 3.0))

    def test_flatten_hands_the_guard_a_code_the_guard_accepts(self):
        """The production shape of this is the leg actually held tonight. A flattener
        that read the bare row and resubmitted it would be refused by its own guard,
        and would log an open position as a finished flatten."""
        out = self.ex.flatten("breaker")
        sells = [c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]
        self.assertEqual(len(sells), 1, out)
        self.assertEqual(sells[0]["args"]["symbol"], self.P130)
        self.assertIn("CLOSE", str(sells[0]["args"]["text"]).upper())

    def test_cancel_first_sees_a_resting_exit_that_arrives_bare(self):
        self.fake.auto_fill = False
        self.ex.step_exit(self.P130, 2, 1.30, 5.0, 1, "plan-o")
        self.assertEqual(0, len([c for c in self.fake.calls
                                 if c["tool"] == broker.CANCEL_TOOL]))
        self.ex.step_exit(self.P130, 2, 1.30, 5.0, 2, "plan-o")
        self.assertEqual(1, len([c for c in self.fake.calls
                                 if c["tool"] == broker.CANCEL_TOOL]),
                         "an invisible resting order is a second exit stacked on it")


if __name__ == "__main__":
    unittest.main(verbosity=2)
