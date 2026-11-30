"""Identity-layer tests: measured platform behaviour, not assumptions.

Fixtures are the raw responses recorded in journal/fixtures/identity_probe_2026-11-18.json
(orders 011 and its cancel). If one of these tests starts failing after a code
change, the change broke a property the broker was observed to have.
"""

import copy
import json
import os
import unittest

from agent import identity, policy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(REPO, "journal", "fixtures", "identity_probe_2026-11-18.json")

FLAT = {"balance": "99994.9", "hold": "0", "long_mv": "0", "short_mv": "0",
        "max_power_long": "199989.8", "total_asset": "99994.9", "mv": "0"}
RESTING_BUY = {"balance": "99743.91", "hold": "250.99", "long_mv": "0", "short_mv": "0",
               "max_power_long": "199737.82", "total_asset": "99994.9", "mv": "0"}
ORDER_NEW = [{"order_id": "3382583", "status": 2, "code": "US.IWM"}]
ORDER_DEAD_UNFILLED = [{"order_id": "3382583", "status": 5}]
POS_LOCKED = [{"code": "US.IWM", "qty": "5", "qty_avbl": "0"}]
POS_FREE = [{"code": "US.IWM", "qty": "5", "qty_avbl": "5"}]


def _cash(row):
    return {k: (float(v) if isinstance(v, str) else v) for k, v in row.items()}


# Observed on the real account 2026-11-19 23:53 SGT, holding the first option leg
# this project has ever opened. Both numbers are as `sim_trade_cash_info` answered.
HEDGED_LONG = {"balance": "99570.27", "hold": "0", "long_mv": "452", "short_mv": "0",
               "max_power_long": "199140.54", "total_asset": "100022.27", "mv": "452"}


class HeldPositionPower(unittest.TestCase):
    """`max_power_long = balance + total_asset` was verified flat, where it is the
    same statement as `2 x balance` because total_asset is then just balance. It is
    not the same statement once anything is held: total_asset already contains the
    marks, so the old form counts the position twice and the assert that exists to
    catch a mis-shaped account halts the first account that ever owns something.

    Measured with 2 NVDA puts in: balance 99570.27, long_mv 452, total_asset
    100022.27, max_power_long 199140.54 -- exactly 2 x balance, and 452 short of
    the old formula. The same relation held on the resting-order reading an hour
    earlier (2 x 99511.955 = 199023.91), where it coincides with
    `balance + total_asset - hold` because that state has marks of zero.
    """

    def setUp(self):
        self.pol = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

    def test_a_held_position_does_not_trip_the_buying_power_assert(self):
        st = identity.build_state(_cash(HEDGED_LONG), POS_FREE, ORDER_DEAD_UNFILLED, self.pol)
        self.assertTrue(st.quiescent)
        self.assertAlmostEqual(st.max_power_long, 2.0 * st.balance, places=2)

    def test_free_power_nets_the_position_out(self):
        st = identity.build_state(_cash(HEDGED_LONG), POS_FREE, ORDER_DEAD_UNFILLED, self.pol)
        self.assertAlmostEqual(st.free_bp, 199140.54 - 452.0, places=2)

    def test_the_old_formula_now_fails_closed_instead_of_passing(self):
        """An account quoting the flat-state relation while holding marks is a
        account we cannot describe, and the guardrail must say so."""
        bad = dict(HEDGED_LONG, max_power_long=str(99570.27 + 100022.27))
        with self.assertRaises(identity.IdentityError) as ctx:
            identity.build_state(_cash(bad), POS_FREE, ORDER_DEAD_UNFILLED, self.pol)
        self.assertIn("buying-power identity failed", str(ctx.exception))

    def test_flat_state_still_satisfies_both_forms(self):
        """The reading that hid the bug: when nothing is held the two agree, so a
        verification suite that only ever looked flat could not have found it."""
        st = identity.build_state(_cash(FLAT), (), (), self.pol)
        self.assertAlmostEqual(st.max_power_long, st.balance + st.nav, places=2)
        self.assertAlmostEqual(st.max_power_long, 2.0 * st.balance, places=2)


class WrittenOptionBuyingPower(unittest.TestCase):
    """The first written put took the book into the one state no formula describes.

    Measured on acc 5829933, 2026-11-20, holding short 1 x AMZN261218P230000 with
    nothing resting (`hold` back to 0, so the documented resting-order tell does not
    see it): balance 99,318.64 both times, and `2 x balance` = 198,637.28 against
    max_power_long 191,427.28 at 00:52 and 191,425.28 at 00:59. Two readings seven
    minutes apart differ by $2, which is what it means for the venue to reserve margin
    against the short's mark. Demanding equality there halts every pass — `state`,
    `plan`, `execute`, `monitor`, `report` — on an account that is simply short
    something, including the pass that would have to price an exit.
    """

    CASH = {"balance": "99318.64", "hold": "0", "long_mv": "762", "short_mv": "-148",
            "max_power_long": "191425.28", "total_asset": "99932.64", "mv": "614"}
    POSITIONS = [{"code": "US.NVDA261218P130000", "qty": "2", "qty_avbl": "2"},
                 {"code": "US.GOOGL261218C310000", "qty": "1", "qty_avbl": "1"},
                 {"code": "US.AMZN261218P230000", "qty": "-1", "qty_avbl": "-1"}]

    def setUp(self):
        self.pol = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

    def _state(self, **over):
        return identity.build_state(_cash(dict(self.CASH, **over)), self.POSITIONS,
                                    ORDER_DEAD_UNFILLED, self.pol)

    def test_nav_identity_holds_with_a_short_on_the_book(self):
        st = self._state()
        self.assertAlmostEqual(st.balance + st.hold + st.long_mv - abs(st.short_mv),
                               st.nav, places=2)

    def test_a_short_reserve_journals_instead_of_halting(self):
        st = self._state()
        self.assertTrue(st.quiescent)
        reserve = 2.0 * st.balance - st.max_power_long
        self.assertAlmostEqual(reserve, 7212.00, places=2)
        self.assertTrue(any("short reserve" in w for w in st.warnings), st.warnings)

    def test_free_bp_uses_the_power_the_venue_actually_quotes(self):
        """Not 2 x balance: sizing against power the account does not have is the
        failure this whole layer exists to prevent."""
        st = self._state()
        self.assertAlmostEqual(st.free_bp, 191425.28 - (762.0 + 148.0), places=2)

    def test_a_short_that_appears_to_create_capacity_still_halts(self):
        with self.assertRaises(identity.IdentityError) as ctx:
            self._state(max_power_long="199000.0")
        self.assertIn("EXCEEDS", str(ctx.exception))

    def test_a_clean_short_book_raises_no_reserve_warning(self):
        st = self._state(max_power_long="198637.28")
        self.assertFalse(any("short reserve" in w for w in st.warnings), st.warnings)


class FixtureIntegrity(unittest.TestCase):
    def test_fixtures_match_code_constants(self):
        """The recorded raw payload must equal the fixture used here."""
        if not os.path.exists(FIXTURE):
            self.skipTest("local raw fixture absent (journal/ is gitignored)")
        with open(FIXTURE) as fh:
            raw = json.load(fh)
        self.assertEqual(raw["id1_resting_buy"]["cash_info"], RESTING_BUY)
        self.assertEqual(raw["id2_after_cancel_unfilled"]["cash_info"], FLAT)


class NavIdentity(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

    def test_flat_state_validates(self):
        st = identity.build_state(_cash(FLAT), [], [], self.pol)
        self.assertEqual(st.nav, 99994.9)
        self.assertEqual(st.free_bp, 199989.8 - 0 - 0)
        self.assertTrue(st.quiescent)

    def test_resting_buy_still_satisfies_nav_identity(self):
        """Measured: 99994.90 = 99743.91 + 250.99 — hold is reserved OUT of
        balance and added back, so NAV is unchanged by a resting order."""
        st = identity.build_state(_cash(RESTING_BUY), [], ORDER_NEW, self.pol)
        self.assertEqual(st.nav, 99994.9)
        self.assertAlmostEqual(st.balance + st.hold + st.long_mv - abs(st.short_mv),
                               st.nav, places=2)

    def test_tampered_hold_fails_closed(self):
        bad = copy.deepcopy(RESTING_BUY)
        bad["hold"] = "350.99"          # 100 unexplained dollars of reserve
        with self.assertRaises(identity.IdentityError):
            identity.build_state(_cash(bad), [], ORDER_NEW, self.pol)

    def test_missing_field_raises_not_none(self):
        bad = copy.deepcopy(FLAT)
        del bad["total_asset"]
        with self.assertRaises(identity.IdentityError):
            identity.build_state(_cash(bad), [], [], self.pol)


class BuyingPowerQuiescence(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

    def test_bp_not_expressible_while_order_rests(self):
        """Measured: max_power_long 199737.82 vs balance+total_asset 199738.81 —
        off by exactly the reserved fee. Any formula over named fields would be
        a guess, so the value is None and G-20 cannot run."""
        st = identity.build_state(_cash(RESTING_BUY), [], ORDER_NEW, self.pol)
        self.assertIsNone(st.free_bp)
        self.assertFalse(st.quiescent)
        self.assertTrue(st.warnings)

    def test_assert_tradable_blocks_non_quiescent(self):
        st = identity.build_state(_cash(RESTING_BUY), [], ORDER_NEW, self.pol)
        with self.assertRaises(identity.IdentityError):
            identity.assert_tradable(st, self.pol)

    def test_locked_position_is_not_quiescent(self):
        """T-9: a resting SELL reserves the position (qty 5 / qty_avbl 0)."""
        self.assertFalse(identity.positions_quiescent(POS_LOCKED))
        self.assertTrue(identity.positions_quiescent(POS_FREE))
        self.assertTrue(identity.positions_quiescent([]))

    def test_cancel_of_unfilled_order_costs_nothing(self):
        st = identity.build_state(_cash(FLAT), [], ORDER_DEAD_UNFILLED, self.pol)
        self.assertTrue(st.quiescent)
        self.assertEqual(st.balance, 99994.9)


class StatusCodesFromTheAccount(unittest.TestCase):
    """The enum as the paper account actually spells it, row for row.

    These are copies of real rows from `sim_trade_history_order_list` for acc
    5829933 on 2026-11-19, not illustrations. The table this replaces put status 4 in
    the pending set, which read every completed fill as still working — and because
    the history endpoint keeps today's filled rows, `is_quiescent()` would then have
    returned False for the rest of the session: no sizing, no plan, and a dashboard
    that says "trailing side effect" while the account is flat.
    """

    FILLED = {"order_id": "3382474", "symbol": "IWM", "side": 1, "qty": "5",
              "cum_qty": "5", "avg_fill_price": "268.37", "order_type": 1,
              "status": 4}
    DIED_UNFILLED = {"order_id": "3382398", "symbol": "IWM", "side": 1, "qty": "1",
                    "cum_qty": "0", "avg_fill_price": "0", "order_type": 1,
                    "status": 5}
    RESTING = {"order_id": "3382583", "symbol": "IWM", "side": 1, "qty": "1",
               "cum_qty": "0", "avg_fill_price": "0", "order_type": 1, "status": 2}

    def test_a_status_4_fill_is_settled(self):
        self.assertTrue(identity.order_is_settled(self.FILLED))
        self.assertFalse(identity.order_is_live(self.FILLED))
        self.assertTrue(identity.is_quiescent([self.FILLED, self.DIED_UNFILLED]))

    def test_status_5_with_nothing_filled_is_settled(self):
        self.assertTrue(identity.order_is_settled(self.DIED_UNFILLED))

    def test_a_resting_order_is_not_settled(self):
        self.assertFalse(identity.order_is_settled(self.RESTING))
        self.assertFalse(identity.is_quiescent([self.FILLED, self.RESTING]))

    def test_partial_wearing_status_4_is_still_working(self):
        """The one case where the code alone is not enough: the API has been seen to
        use 4 for both a full fill and a partial, so the quantity is what decides.
        Getting this backwards is stacking a second exit on the first (T-9)."""
        partial = dict(self.FILLED, cum_qty="2")
        self.assertFalse(identity.order_is_settled(partial))
        self.assertTrue(identity.order_is_live(partial))

    def test_an_unmapped_status_is_live_not_dead(self):
        self.assertFalse(identity.order_is_settled(dict(self.FILLED, status=44)))
        self.assertFalse(identity.order_is_settled(dict(self.FILLED, status=None)))


class AccountGuard(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))

    def test_both_id_and_title_must_match(self):
        good = [{"acc_id": "5829933", "acc_site_friendlier_name": "Moomoo Challenge Paper",
                 "trd_acc_status": 1}]
        row = identity.assert_paper_account(good, self.pol)
        self.assertEqual(row["acc_id"], "5829933")

    def test_title_only_does_not_pass(self):
        rows = [{"acc_id": "999999999999999999",
                 "acc_site_friendlier_name": "Moomoo Challenge Paper", "trd_acc_status": 1}]
        with self.assertRaises(identity.IdentityError):
            identity.assert_paper_account(rows, self.pol)

    def test_id_only_does_not_pass(self):
        rows = [{"acc_id": "5829933", "acc_site_friendlier_name": "Personal Margin",
                 "trd_acc_status": 1}]
        with self.assertRaises(identity.IdentityError):
            identity.assert_paper_account(rows, self.pol)

    def test_int_acc_id_never_matches_string(self):
        """Exact string compare: a numeric id must not coerce into a match."""
        rows = [{"acc_id": 5829933, "acc_site_friendlier_name": "Challenge", "trd_acc_status": 1}]
        with self.assertRaises(identity.IdentityError):
            identity.assert_paper_account(rows, self.pol)

    def test_absent_paper_account_halts(self):
        with self.assertRaises(identity.IdentityError):
            identity.assert_paper_account([], self.pol)

    def test_sanitise_strips_everything_but_id_and_markets(self):
        raw = {"acc_id": "5829933", "enable_market": [100],
               "acc_card_no": "8888000011112222", "acc_site_friendlier_name": "Challenge",
               "channel_code": "x", "acc_role": 1}
        out = identity.sanitise_account_row(raw)
        self.assertEqual(sorted(out), ["account_id", "enable_market"])
        self.assertNotIn("8888000011112222", json.dumps(out))
        self.assertNotIn("acc_card_no", json.dumps(out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
