"""Gate tests: the dimension rule, sizing arithmetic, batch caps and breakers.

The numbers in these fixtures are the measured ones (IWM ~268-270, NAV
99,994.90, ATR% for IWM ~1.9% from 2026-11-17's 1.9% amplitude), so a change
that breaks one of them is a change to behaviour, not to a test's taste.
"""

import copy
import datetime as dt
import os
import unittest

from agent import gate, identity, policy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SGT = gate.tz.SGT

FLAT_CASH = {"balance": "99994.9", "hold": "0", "long_mv": "0", "short_mv": "0",
             "max_power_long": "199989.8", "total_asset": "99994.9", "mv": "0"}


def make_state(cash=FLAT_CASH, positions=(), orders=(), pol=None):
    return identity.build_state({k: float(v) for k, v in cash.items()},
                                list(positions), list(orders), pol or POL)


def breaker_row(state, when, why="fixture"):
    """A row in the shape the sentinel writes to journal/breakers.jsonl."""
    return {"state": state, "why": why, "nav": NAV, "ts_sgt": when.isoformat()}


POL = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))
NAV = 99994.90


# Batch-cap fixtures reason about a 20% net ceiling, a 3.5% gap-stress budget and 4
# concurrent names. They state those numbers here instead of borrowing the shipped
# policy, which moved to a 90% book on 2026-11-20: what these tests assert is how the
# gate TRIMS at a given cap, not what tonight's cap is. A test that reddens because a
# policy number moved — while the behaviour it covers did not — tests the number.
def caps_policy():
    p = copy.deepcopy(POL)
    p["exposure"].update({"net_range_pct": [-40, 20], "max_gross_pct_nav": 80,
                          "max_concurrent_positions": 4, "cash_target_pct": [80, 100]})
    p["risk"].update({"gap_stress_max_pct_nav": 3.5,
                      "stop_loss_budget_max_pct_nav": 2.0})
    return p


CAPS = caps_policy()

IN_SESSION = dt.datetime(2026, 11, 19, 0, 30, tzinfo=SGT)      # 09:30 ET Nov 18->19
LATE = dt.datetime(2026, 11, 19, 3, 0, tzinfo=SGT)             # 15:00 ET: entries closed


class DimensionRule(unittest.TestCase):
    """Round-3 item 5: the unit error that would size a leg 100x too big."""

    def test_sizing_uses_percent_and_dollars_separately(self):
        # IWM: price 268.29, ATR% 1.9 -> dollar ATR 5.097. The 0.5%-NAV risk
        # budget alone asks for 98 shares (26% of NAV); G-4's 15% name cap cuts
        # it to 55, so realised risk is 0.28% NAV, not 0.5%.
        qty = gate.size_leg(NAV, 268.29, 1.9, POL)
        self.assertEqual(qty, 55)
        self.assertEqual(gate.sizing_bound(NAV, 268.29, 1.9, POL), "per_name_cap")
        self.assertLessEqual(qty * 268.29, NAV * 0.15 + 1e-6)

    def test_risk_budget_only_binds_on_a_high_vol_name(self):
        """ATR% 4.0 at $40: risk budget = 125 shares = $5,000 (5% of NAV), inside
        the 15% cap, so the budget is what decides."""
        self.assertEqual(gate.sizing_bound(NAV, 40.0, 4.0, POL), "risk_budget")
        qty = gate.size_leg(NAV, 40.0, 4.0, POL)
        self.assertAlmostEqual(qty * 40.0 * 4.0 / 100.0, NAV * 0.005, delta=2.0)

    def test_dollar_atr_passed_as_percent_is_rejected(self):
        """5.10 is the dollar ATR here; feeding it in as `atr_pct` would size
        ~3.6 shares instead of 9 — a silent 60% under-sizing, not an error."""
        with self.assertRaises(gate.GateError):
            gate.size_leg(NAV, 268.29, 5.10 * 100, POL)   # 510 "percent"

    def test_implausible_atr_percent_rejected_by_sizing(self):
        with self.assertRaises(gate.GateError):
            gate.size_leg(NAV, 268.29, 137.0, POL)

    def test_leg_filter_rejects_mixed_units_before_sizing(self):
        leg = gate.Leg(symbol="US.IWM", side=1, qty=9, limit_price=268.50,
                       atr_pct=190.0, price=268.29, expected_move_atr_pct=1.5)
        why = gate.apply_leg_filters(leg, make_state(), POL, IN_SESSION)
        self.assertIsNotNone(why)
        self.assertIn("dimension", why)

    def test_zero_or_negative_atr_rejected(self):
        for bad in (0.0, -1.0):
            with self.assertRaises(gate.GateError):
                gate.size_leg(NAV, 268.29, bad, POL)


class WilderATR(unittest.TestCase):
    def test_atr_percent_matches_hand_computation(self):
        bars = [{"high": 101, "low": 99, "close": 100} for _ in range(14)]
        bars.append({"high": 103, "low": 97, "close": 102})
        # 14 TRs of 2.0 seed the average, then TR=max(6,3,3)=6 ->
        # ATR = (2*13 + 6)/14 = 2.2857 against a 102 close
        atr_pct = gate.wilder_atr_pct(bars, period=14)
        self.assertAlmostEqual(atr_pct, 100.0 * (32.0 / 14.0) / 102.0, places=4)

    def test_gap_between_bars_widens_true_range(self):
        bars = [{"high": 101, "low": 99, "close": 100} for _ in range(14)]
        bars.append({"high": 110, "low": 108, "close": 109})   # gap up
        atr_pct = gate.wilder_atr_pct(bars, period=14)
        self.assertGreater(atr_pct, 100.0 * 2.0 / 109.0)

    def test_too_few_bars_raises(self):
        with self.assertRaises(gate.GateError):
            gate.wilder_atr_pct([{"high": 1, "low": 1, "close": 1}] * 5, period=14)


class Sizing(unittest.TestCase):
    def test_realised_risk_never_exceeds_the_budget(self):
        qty = gate.size_leg(NAV, 268.29, 1.9, POL)
        dollars_at_risk = qty * 268.29 * 1.9 / 100.0
        self.assertLessEqual(dollars_at_risk, NAV * 0.005 + 1e-6)

    def test_per_name_cap_binds_before_the_risk_budget_on_a_low_vol_name(self):
        """$2,100 at ATR% 0.6: the risk budget wants 39 shares = $82k of NAV."""
        qty = gate.size_leg(NAV, 2100.0, 0.6, POL)
        self.assertEqual(qty, 7)
        self.assertEqual(gate.sizing_bound(NAV, 2100.0, 0.6, POL), "per_name_cap")
        self.assertLess(qty * 2100.0, NAV * 0.15)


class LegFilters(unittest.TestCase):
    def test_universe_is_frozen(self):
        st = make_state()
        leg = gate.Leg(symbol="US.DOGecoin", side=1, qty=5, limit_price=10.0,
                       atr_pct=3.0, price=10.0, expected_move_atr_pct=3.0)
        why = gate.apply_leg_filters(leg, st, POL, IN_SESSION)
        self.assertIn("frozen universe", why)

    def test_short_entry_refused_while_g28_shut(self):
        st = make_state()
        self.assertFalse(POL["autonomy"]["shorting_allowed"])
        leg = gate.Leg(symbol="US.IWM", side=2, qty=9, limit_price=268.0,
                       atr_pct=1.9, price=268.29, expected_move_atr_pct=1.5)
        why = gate.apply_leg_filters(leg, st, POL, IN_SESSION)
        self.assertIn("G-28", why)

    def test_exit_sell_is_allowed_even_with_shorting_shut(self):
        positions = [{"code": "US.IWM", "qty": "9", "qty_avbl": "9"}]
        cash = {"balance": "85234.0", "hold": "0", "long_mv": "14756.0",
                "short_mv": "0", "max_power_long": "170468.0",
                "total_asset": "99990.0", "mv": "14756.0"}
        st = make_state(cash=cash, positions=positions)
        leg = gate.Leg(symbol="US.IWM", side=2, qty=9, limit_price=268.0,
                       atr_pct=1.9, price=268.29, is_exit=True)
        self.assertIsNone(gate.apply_leg_filters(leg, st, POL, IN_SESSION))

    def test_limit_without_price_refused(self):
        """T-2 measured: this broker has no market orders, so an exit with no
        price is not a fallback, it is a rejected request."""
        st = make_state()
        leg = gate.Leg(symbol="US.IWM", side=1, qty=9, limit_price=0.0,
                       atr_pct=1.9, price=268.29, expected_move_atr_pct=1.5)
        why = gate.apply_leg_filters(leg, st, POL, IN_SESSION)
        self.assertIn("market orders do not exist", why)

    def test_fee_floor_rejects_a_micro_position(self):
        """G-29: a fixed $1 fee is 40% of a $500 notional, and 10x the whole
        expected edge. The position is not small, it is negative EV."""
        st = make_state()
        leg = gate.Leg(symbol="US.IWM", side=1, qty=2, limit_price=268.50,
                       atr_pct=1.9, price=268.29, expected_move_atr_pct=1.5)
        why = gate.apply_leg_filters(leg, st, POL, IN_SESSION)
        self.assertIn("fee-floor", why)

    def test_edge_must_be_ten_times_round_trip_cost(self):
        st = make_state()
        qty = gate.size_leg(NAV, 268.29, 1.9, POL)
        leg = gate.Leg(symbol="US.IWM", side=1, qty=qty, limit_price=268.50,
                       atr_pct=1.9, price=268.29, expected_move_atr_pct=0.05,
                       rung_forecast=3)
        why = gate.apply_leg_filters(leg, st, POL, IN_SESSION)
        self.assertIn("expected edge", why)

    def test_no_new_entries_after_two_am_sgt(self):
        st = make_state()
        leg = gate.Leg(symbol="US.IWM", side=1, qty=9, limit_price=268.50,
                       atr_pct=1.9, price=268.29, expected_move_atr_pct=1.5)
        why = gate.apply_leg_filters(leg, st, POL, LATE)
        self.assertIn("no new entries after", why)

    def test_exits_are_still_allowed_after_the_entry_deadline(self):
        """A rule that blocked exits at 02:00 would strand us in a position with
        its stop disarmed for six hours."""
        positions = [{"code": "US.IWM", "qty": "9", "qty_avbl": "9"}]
        cash = {"balance": "85234.0", "hold": "0", "long_mv": "14756.0",
                "short_mv": "0", "max_power_long": "170468.0",
                "total_asset": "99990.0", "mv": "14756.0"}
        st = make_state(cash=cash, positions=positions)
        leg = gate.Leg(symbol="US.IWM", side=2, qty=9, limit_price=268.0,
                       atr_pct=1.9, price=268.29, is_exit=True)
        self.assertIsNone(gate.apply_leg_filters(leg, st, POL, LATE))


class BatchCaps(unittest.TestCase):
    @staticmethod
    def _entry(symbol, qty, atr_pct, price=268.29, limit=268.50):
        return gate.Leg(symbol=symbol, side=1, qty=qty, limit_price=limit,
                        atr_pct=atr_pct, price=price, expected_move_atr_pct=1.5)

    def test_caps_trim_a_leg_rather_than_deleting_the_idea(self):
        """Two 40-share legs are 10.7% NAV each — legal alone, 21.5% together
        against a 20% net ceiling. The gate is the sizing authority, so the
        second leg is cut to 34 shares and the batch still happens."""
        st = make_state()
        decision = gate.Decision()
        legs = [self._entry("US.IWM", 40, 1.9), self._entry("US.SPY", 40, 1.9)]
        kept, dropped, gross, net = gate.reduce_batch(legs, st, CAPS, decision)
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])
        spy = [l for l in kept if l.symbol == "US.SPY"][0]
        self.assertEqual(spy.qty, 34)
        self.assertLessEqual(net, NAV * 0.20 + 1e-6)
        self.assertTrue(any("trimmed US.SPY" in n and "net cap" in n for n in decision.notes),
                        decision.notes)

    def test_the_leg_that_shrinks_is_the_highest_stress_one_not_the_last_listed(self):
        """IWM 37 shares at ATR% 1.9 carries $283 of modelled gap; SPY 21 shares
        at ATR% 6 carries $907. Admitted in ascending risk order, IWM is untouched
        and SPY absorbs the net-room cut — whichever order the plan listed them."""
        st = make_state()
        decision = gate.Decision()
        iwm = gate.Leg(symbol="US.IWM", side=1, qty=37, limit_price=268.50, atr_pct=1.9,
                       price=268.29, expected_move_atr_pct=1.5)
        spy = gate.Leg(symbol="US.SPY", side=1, qty=21, limit_price=482.0, atr_pct=6.0,
                       price=480.0, expected_move_atr_pct=1.5)
        self.assertGreater(gate.risk_at_market(spy, CAPS), gate.risk_at_market(iwm, CAPS))
        kept, dropped, _, net = gate.reduce_batch([spy, iwm], st, CAPS, decision)
        self.assertEqual({l.symbol: l.qty for l in kept}, {"US.IWM": 37, "US.SPY": 20})
        self.assertLessEqual(net, NAV * 0.20 + 1e-6)

    def test_stress_budget_binds_even_when_gross_and_net_fit(self):
        """Three 5.9%-of-NAV legs are 17.7% net — legal. At ATR% 30 each carries a
        $2,656 modelled gap, so the book's scenario is 7.97% and the 3.5% budget
        deletes one leg and trims another to $6 shares each. The budget caps the
        book; it never sized the leg (round-2 item 2's distinction, kept honest
        by this test)."""
        st = make_state()
        decision = gate.Decision()
        legs = [self._entry(s, 22, 30.0) for s in ("US.IWM", "US.SPY", "US.QQQ")]
        kept, dropped, gross, net = gate.reduce_batch(legs, st, CAPS, decision)
        self.assertEqual({l.symbol: l.qty for l in kept}, {"US.IWM": 22, "US.QQQ": 6})
        self.assertEqual([l.symbol for l, _ in dropped], ["US.SPY"])
        self.assertIn("gap-stress", dropped[0][1])
        self.assertLessEqual(gross, NAV * 0.20 + 1e-6)
        stress = sum(gate.risk_at_market(l, CAPS) for l in kept) / NAV * 100.0
        self.assertLessEqual(stress, CAPS["risk"]["gap_stress_max_pct_nav"] + 1e-9)

    def test_a_stress_trim_below_the_fee_floor_deletes_the_leg(self):
        """G-29 has to be re-checked AFTER a trim: 1 share at $268 cannot pay a
        $2 round trip, so a budget that squeezes a leg that far must remove it."""
        pol = copy.deepcopy(CAPS)
        pol["risk"]["gap_stress_max_pct_nav"] = 0.01
        st = make_state()
        decision = gate.Decision()
        kept, dropped, _, _ = gate.reduce_batch([self._entry("US.IWM", 22, 30.0)],
                                                st, pol, decision)
        self.assertEqual(kept, [])
        self.assertIn("gap-stress budget", dropped[0][1])

    def test_exits_do_not_consume_the_stress_budget(self):
        """An exit REDUCES exposure to an overnight gap. Charging its ATR to the
        budget like a long would make the budget fire hardest on the exact night
        we are getting out — and could then delete the de-risking leg."""
        st = make_state()
        decision = gate.Decision()
        exit_leg = gate.Leg(symbol="US.IWM", side=2, qty=22, limit_price=268.0,
                            atr_pct=30.0, price=268.29, is_exit=True)
        entry = self._entry("US.SPY", 40, 30.0)
        kept, dropped, gross, net = gate.reduce_batch([exit_leg, entry], st, CAPS, decision)
        self.assertEqual(dropped, [], decision.notes)
        self.assertEqual({l.symbol: l.qty for l in kept}, {"US.IWM": 22, "US.SPY": 28})
        stress = sum(gate.risk_at_market(l, CAPS) for l in kept if not l.is_exit)
        self.assertLessEqual(stress / NAV * 100.0, CAPS["risk"]["gap_stress_max_pct_nav"])

    def test_exits_are_never_the_reduction_victim(self):
        st = make_state()
        decision = gate.Decision()
        exit_leg = gate.Leg(symbol="US.IWM", side=2, qty=22, limit_price=268.0,
                            atr_pct=60.0, price=268.29, is_exit=True)
        entry = self._entry("US.SPY", 40, 30.0)
        kept, dropped, _, _ = gate.reduce_batch([exit_leg, entry], st, CAPS, decision)
        self.assertIn(exit_leg, kept)
        self.assertTrue(all(not l.is_exit for l, _ in dropped))

    def test_concurrency_cap_g_3(self):
        st = make_state(positions=[{"code": s, "qty": "1", "qty_avbl": "1"}
                                   for s in ("US.AAPL", "US.MSFT", "US.NVDA", "US.GOOGL")])
        decision = gate.Decision()
        kept, dropped, _, _ = gate.reduce_batch([self._entry("US.IWM", 5, 1.9)],
                                                st, CAPS, decision)
        self.assertEqual(kept, [])
        self.assertIn("G-3", dropped[0][1])

    def test_adding_to_a_held_name_is_not_a_new_concurrent_position(self):
        st = make_state(positions=[{"code": s, "qty": "1", "qty_avbl": "1"}
                                   for s in ("US.AAPL", "US.MSFT", "US.NVDA", "US.IWM")])
        decision = gate.Decision()
        kept, dropped, _, _ = gate.reduce_batch([self._entry("US.IWM", 5, 1.9)],
                                                st, CAPS, decision)
        self.assertEqual(len(kept), 1, dropped)


class Breakers(unittest.TestCase):
    def test_weekly_outranks_daily_and_both_are_logged(self):
        b = POL["breakers"]
        weekly_thr = float(b["weekly_loss_pct_nav"]["value"])
        st = make_state()
        # One number past the WEEKLY rung trips both, whatever the shipped ladder is:
        # the point is precedence and full evaluation, not today's threshold.
        out = gate.evaluate_breakers(st, POL, daily_loss_pct=weekly_thr + 0.5,
                                     weekly_loss_pct=weekly_thr + 0.5,
                                     drawdown_from_peak_pct=1.0)
        self.assertEqual(out["state"], "HALT_ACK_WEEKLY")
        fired = {f["state"] for f in out["all_fired"]}
        self.assertIn("HALT_NIGHT", fired, "evaluation must not be suppressed by precedence")
        self.assertTrue(out["logged_all"])

    def test_the_shipped_ladder_is_reachable_in_order(self):
        """Each rung has to be able to fire BEFORE the rung ranked above it is reached,
        or the number is decoration. This caught a real one on 2026-11-20: with the
        daily breaker loosened to 4.0% for a 90% book, the weekly rung first set to 7.0%
        — then 6.0% — landed below the $94,000 halt floor, which is ranked ABOVE it, so
        the weekly state could never be the one reported. It is 5.5% now."""
        b = POL["breakers"]
        daily = float(b["daily_loss_pct_nav"]["value"])
        weekly = float(b["weekly_loss_pct_nav"]["value"])
        halt = float(b["nav_floor_halt_usd"])
        stop = float(b["nav_floor_stop_competition_usd"])
        amber = float(b["nav_floor_amber_usd"])
        self.assertLess(daily, weekly, "daily must trip before the weekly it is ranked under")
        self.assertGreater(NAV * (1 - weekly / 100.0), halt,
                           "the weekly rung sits below the halt floor that outranks it")
        self.assertGreater(halt, stop)
        self.assertGreater(amber, halt, "amber is the earliest warning, not the last")

    def test_nav_floor_outranks_loss_percentages(self):
        cash = dict(FLAT_CASH)
        cash["total_asset"] = "93500"
        cash["balance"] = "93500"
        cash["max_power_long"] = "187000"
        st = make_state(cash=cash)
        out = gate.evaluate_breakers(st, POL, 0.0, 0.0, 0.0)
        self.assertEqual(out["state"], "HALT_ACK")

    def test_permanent_floor_is_highest_after_exchange_halt(self):
        cash = dict(FLAT_CASH)
        cash["total_asset"] = "89000"
        cash["balance"] = "89000"
        cash["max_power_long"] = "178000"
        st = make_state(cash=cash)
        out = gate.evaluate_breakers(st, POL, 9.0, 9.0, 9.0)
        self.assertEqual(out["state"], "STOP_COMPETITION")

    def test_exchange_halt_wins_over_everything(self):
        st = make_state()
        cash = dict(FLAT_CASH)
        cash["total_asset"] = "89000"
        cash["balance"] = "89000"
        cash["max_power_long"] = "178000"
        st = make_state(cash=cash)
        out = gate.evaluate_breakers(st, POL, 9.0, 9.0, 9.0, halted_by_exchange=True)
        self.assertEqual(out["state"], "CIRCUIT_HALT_PLATFORM")

    def test_clean_book_is_ok(self):
        st = make_state()
        out = gate.evaluate_breakers(st, POL, 0.0, 0.0, 0.0)
        self.assertEqual(out["state"], "OK")


class GateRun(unittest.TestCase):
    def test_silence_is_a_valid_output_and_is_journaled(self):
        st = make_state()
        decision = gate.run_gate([], st, POL, IN_SESSION, plan_id="p-empty")
        self.assertEqual(decision.approved, [])
        self.assertIn("approved=0", " ".join(decision.notes))

    def test_one_clean_entry_approved_at_measured_size(self):
        st = make_state()
        decision = gate.run_gate([{"symbol": "US.IWM", "side": 1, "limit_price": 268.50,
                                   "price": 268.29, "atr_pct": 1.9,
                                   "expected_move_atr_pct": 1.5, "setup": "SetupA"}],
                                st, POL, IN_SESSION, plan_id="p1")
        self.assertEqual(len(decision.approved), 1)
        self.assertEqual(decision.approved[0].qty, 55)
        self.assertIn("per_name_cap", decision.approved[0].reason)
        self.assertEqual(decision.state, "OK")

    def test_everything_rejected_reports_NO_TRADES_not_OK(self):
        st = make_state()
        decision = gate.run_gate([{"symbol": "US.NOTOINUNIVERSE", "side": 1,
                                   "limit_price": 5.0, "price": 5.0, "atr_pct": 3.0,
                                   "expected_move_atr_pct": 3.0}],
                                st, POL, IN_SESSION)
        self.assertEqual(decision.approved, [])
        self.assertEqual(decision.state, "NO_TRADES")
        self.assertEqual(len(decision.rejected), 1)

    def test_non_quiescent_account_blocks_the_whole_gate(self):
        """T-9 + F2: with an order in flight the buying power is not expressible,
        so the gate refuses rather than sizing on a guess."""
        rest = {"balance": "99743.91", "hold": "250.99", "long_mv": "0", "short_mv": "0",
                "max_power_long": "199737.82", "total_asset": "99994.9", "mv": "0"}
        st = make_state(cash=rest, orders=[{"order_id": "1", "status": 2}])
        decision = gate.run_gate([{"symbol": "US.IWM", "side": 1, "limit_price": 268.50,
                                   "price": 268.29, "atr_pct": 1.9,
                                   "expected_move_atr_pct": 1.5}],
                                st, POL, IN_SESSION)
        self.assertEqual(decision.approved, [])
        self.assertEqual(decision.state, "HALT_ACK")
        self.assertTrue(any("precondition failed" in r for _, r in decision.rejected),
                        decision.rejected)
        self.assertTrue(any("gate refused" in n for n in decision.notes), decision.notes)


class HaltPersistence(unittest.TestCase):
    """§5.7 says what fires; these say how long it stays fired.

    The states are evaluated every poll, but a halt only protects the account if a
    *later* pass refuses to trade because of it. With auto-approved plans nobody is
    necessarily awake at 03:00, so a halt that lives in one poll's return value is
    a halt for the length of that poll."""

    def test_a_night_halt_expires_with_its_session_and_resumes_at_half_size(self):
        night = [breaker_row("HALT_NIGHT", IN_SESSION)]
        self.assertTrue(gate.halt_active(POL, IN_SESSION, fired=night)["blocks"])
        next_session = gate.halt_active(POL, IN_SESSION + dt.timedelta(days=1),
                                        fired=night)
        self.assertIsNotNone(next_session)
        self.assertFalse(next_session["blocks"])
        self.assertEqual(next_session["size_scale"], 0.5)

    def test_two_consecutive_night_halts_promote_to_an_ack(self):
        fired = [breaker_row("HALT_NIGHT", IN_SESSION - dt.timedelta(days=1)),
                 breaker_row("HALT_NIGHT", IN_SESSION)]
        halt = gate.halt_active(POL, IN_SESSION, fired=fired)
        self.assertEqual(halt["state"], "HALT_ACK",
                         "two nights of 2%% loss is not one bad tape: %s" % halt)
        self.assertTrue(halt["blocks"])

    def test_an_ack_clears_an_ack_halt_and_nothing_else(self):
        fired = [breaker_row("HALT_ACK", IN_SESSION)]
        acked = [{"kind": "HALT",
                  "ts_sgt": (IN_SESSION + dt.timedelta(hours=8)).isoformat()}]
        self.assertIsNone(gate.halt_active(POL, IN_SESSION, fired=fired,
                                           ack_records=acked))
        # ... and `STOP_COMPETITION` has no resume path, because the file that
        # acknowledges it is one the agent itself can write.
        still = gate.halt_active(POL, IN_SESSION,
                                 fired=[breaker_row("STOP_COMPETITION", IN_SESSION)],
                                 ack_records=acked)
        self.assertEqual(still["state"], "STOP_COMPETITION")
        self.assertTrue(still["blocks"])

    def test_a_halt_blocks_entries_and_still_lets_exits_through(self):
        """A halt is a refusal to add risk, not an order to stand still holding it."""
        st = make_state()
        decision = gate.run_gate(
            [{"symbol": "US.IWM", "side": 1, "price": 268.29, "limit_price": 268.40,
              "atr_pct": 1.9, "expected_move_atr_pct": 1.5, "setup": "A"},
             {"symbol": "US.IWM", "side": 2, "price": 268.29, "limit_price": 263.10,
              "atr_pct": 1.9, "qty": 55, "is_exit": True, "setup": "exit"}],
            st, POL, IN_SESSION,
            halt=gate.halt_active(POL, IN_SESSION,
                                  fired=[breaker_row("HALT_NIGHT", IN_SESSION)]))
        self.assertEqual(decision.state, "HALT_NIGHT")
        self.assertEqual([l.side for l in decision.approved], [2])


class CandidateFileCannotSize(unittest.TestCase):
    """DAC-2, the PX-1 no-smuggling proof.

    The candidate file is the research layer's voice; the size is not its say. Because
    `thesis_id_of` hashes the candidate as received, editing `qty` there moves the id
    and must leave the leg where the guardrails put it. If it moved the size too, a
    sealed plan would carry a number no risk rule computed, and the dashboard would
    still explain the trade with the thesis that justified a different one.
    """

    CAND = {"symbol": "US.IWM", "side": 1, "price": 268.29, "limit_price": 268.40,
            "atr_pct": 1.9, "expected_move_atr_pct": 1.5, "setup": "measured breakout",
            "why": "the tape took the print and nothing has contested it",
            "refs": [{"title": "fixture", "tool": "quote_cur_kline",
                      "when": "2026-11-18 20:41 SGT"}],
            "radar_mode": "instrumented"}

    def _run(self, cand):
        return gate.run_gate([cand], make_state(), POL, IN_SESSION)

    # DASHBOARD.md D-5, closed: `run_gate` sizes every entry from policy, so a
    # candidate carrying a qty keeps none of it. This test was parked as an
    # expectedFailure by whoever documented the hole, deliberately left strict — an
    # unexpected success is what tells the person who fixes the sizing path that a
    # test was waiting there. It now runs for real, and asserts both halves: the size
    # is policy's, and the mutation still leaves a trace in the thesis id.
    def test_dac2_mutating_qty_moves_the_id_and_not_the_size(self):
        sized = gate.size_leg(NAV, 268.29, 1.9, POL)      # 55, per the dimension rule
        small = self._run(dict(self.CAND, qty=20))
        large = self._run(dict(self.CAND, qty=40))
        plain = self._run(dict(self.CAND))
        for decision in (small, large, plain):
            self.assertEqual(len(decision.approved), 1,
                             "a leg inside every cap was refused: %s"
                             % [why for _, why in decision.rejected])
        self.assertEqual([d.approved[0].qty for d in (small, large, plain)],
                         [sized] * 3)
        ids = [d.approved[0].thesis_id for d in (small, large, plain)]
        self.assertEqual(len(set(ids)), 3, "the mutation left no trace: %s" % ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
