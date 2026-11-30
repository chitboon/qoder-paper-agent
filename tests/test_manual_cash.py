"""The manual-cash exception: what it admits, what it still refuses.

Added 2026-11-20 with `manual_cash` in the policy and `scripts/cash_leg.py`. The
point of these tests is that the exception is narrow. The venue will take these
orders — `sim_trade_max_buy_sell(US.ANT, $100, BUY)` answered 993 shares and
`max_sell_short_qty` answered 1,574 — so every one of the refusals below has to
come from our own code, and each test names the failure it is closing off.
"""

import copy
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(REPO, "tests")))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

from agent import broker, ledger   # noqa: E402
import cash_leg                      # noqa: E402
from fake_broker import make_executor  # noqa: E402

POL = None


def setUpModule():
    from agent import policy as policy_mod
    global POL
    POL = policy_mod.load_policy()


def order_args(**kw):
    base = dict(acc_id=POL["account"]["acc_id"], market=POL["account"]["market_id"],
                symbol="US.ANT", order_type=1, order_side=1, qty="100",
                price="100.00", order_trade_time_type=1,
                text="STRATEGIC operator directive manual-cash")
    base.update(kw)
    return base


class TheSubmitGuard(unittest.TestCase):
    """`guard_request` is the last line, and it is what the exception loosens."""

    def guard(self, **kw):
        broker.guard_request(broker.ORDER_TOOL, order_args(**kw), POL)

    def test_a_marked_leg_in_an_exception_name_is_admitted(self):
        self.guard()

    def test_the_same_leg_without_the_marker_is_refused(self):
        """Otherwise a plan leg whose radar happened to name ANT inherits the
        licence, and the frozen universe has quietly stopped being frozen."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.guard(text="STRATEGIC breakout above the open plan-20261120")
        self.assertIn("manual-cash", str(ctx.exception))

    def test_a_name_not_on_the_list_is_still_outside_the_universe(self):
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.guard(symbol="US.PLANE")
        self.assertIn("not on manual_cash.symbols", str(ctx.exception))

    def test_the_dollar_ceiling_binds_at_the_boundary_not_only_in_the_script(self):
        """qty x price is computable from one request, so a hand-built or edited
        payload cannot slip a bigger leg past the guard."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.guard(qty="150")
        self.assertIn("max_notional_per_order_usd", str(ctx.exception))

    def test_an_unmarked_sell_of_an_exception_name_is_refused_as_a_naked_short(self):
        """G-4 was lifted for opening one leg and closing it. `max_sell_short_qty`
        1,574 says the venue would take the short, so the note has to say CLOSE."""
        with self.assertRaises(broker.RequestRefused) as ctx:
            self.guard(order_side=2, text="STRATEGIC taking profit manual-cash")
        self.assertIn("does not say CLOSE", str(ctx.exception))

    def test_closing_a_held_exception_name_passes(self):
        self.guard(order_side=2, qty="100", price="103.90",
                   text="STRATEGIC exit-rung1 close monitor")

    def test_universe_names_are_untouched_by_the_exception(self):
        """The ordinary path must not start requiring markers or ceilings."""
        self.guard(symbol="US.NVDA", qty="9", price="148.03",
                   text="STRATEGIC momentum plan-20261120")

    def test_switching_the_path_off_returns_the_old_refusal(self):
        pol = copy.deepcopy(POL)
        pol["manual_cash"]["enabled"] = False
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, order_args(), pol)
        self.assertIn("switched off", str(ctx.exception))

    def test_a_policy_without_the_section_fails_closed(self):
        """An older or hand-trimmed policy file must not read as permission."""
        pol = copy.deepcopy(POL)
        del pol["manual_cash"]
        with self.assertRaises(broker.RequestRefused) as ctx:
            broker.guard_request(broker.ORDER_TOOL, order_args(), pol)
        self.assertIn("outside the frozen universe", str(ctx.exception))


class ThePolicyItself(unittest.TestCase):
    def test_a_name_cannot_be_frozen_and_excepted_at_once(self):
        """In both lists means the guard's universe branch admits it and the
        manual-cash ceiling is never applied: the exception silently becomes the
        loosest rule."""
        from agent import policy as policy_mod
        pol = copy.deepcopy(POL)
        pol["universe"]["max_names"] += 1
        pol["universe"]["stocks"] = list(pol["universe"]["stocks"]) + ["ANT"]
        with self.assertRaises(policy_mod.PolicyError) as ctx:
            policy_mod.validate(pol)
        self.assertIn("cannot be both frozen and an exception", str(ctx.exception))

    def test_a_ceiling_above_the_per_name_cap_is_rejected_as_decoration(self):
        from agent import policy as policy_mod
        pol = copy.deepcopy(POL)
        pol["manual_cash"]["max_notional_per_order_usd"] = 99999
        with self.assertRaises(policy_mod.PolicyError) as ctx:
            policy_mod.validate(pol)
        self.assertIn("this ceiling is decoration", str(ctx.exception))


class TheScript(unittest.TestCase):
    """`main()` against the fake, because the ordering is the safety property."""

    def setUp(self):
        self.ex, self.fake, self.dir = make_executor(POL)

    def sent(self):
        return [c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]

    def run_main(self, *argv):
        with mock.patch.object(broker, "EnvelopeTransport",
                               lambda pol, directory=None: self.fake):
            return cash_leg.main(list(argv))

    def base(self, **kw):
        a = dict(symbol="US.ANT", qty=100, price=100.00, stop=90.01,
                 reason="operator directive")
        a.update(kw)
        return ["--symbol", a["symbol"], "--qty", str(a["qty"]), "--price",
                "%.2f" % a["price"], "--stop", "%.2f" % a["stop"],
                "--reason", a["reason"]]

    def test_dry_run_queues_nothing_and_arms_nothing(self):
        rc = self.run_main(*self.base())
        self.assertEqual(rc, 0)
        self.assertEqual(self.sent(), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "stops.json")))

    def test_execute_arms_the_stop_before_the_order_exists(self):
        """A trigger written after the reply leaves the position held by nothing
        for the length of the handshake, and the sentinel cannot arm what it has
        never been told about."""
        from agent import monitor as mon
        rc = self.run_main(*(self.base() + ["--execute"]))
        self.assertEqual(rc, 0, self.fake.calls)
        spec = mon.StopBook().get("US.ANT")
        self.assertAlmostEqual(float(spec["trigger"]), 90.01, places=2)
        self.assertEqual(int(spec["side"]), 2)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("manual-cash", self.sent()[0]["args"]["text"])
        with open(ledger.INTENTS_FILE, encoding="utf-8") as fh:
            self.assertIn("US.ANT", fh.read())

    def test_a_stop_five_cents_too_wide_is_refused_by_the_dollar_bound(self):
        """100 sh x $10.00 = $1,000 and the ceiling at this NAV is $999.95. This
        is the number the policy comment says it says."""
        rc = self.run_main(*(self.base(stop=90.00) + ["--execute"]))
        self.assertEqual(rc, 2)
        self.assertEqual(self.sent(), [])

    def test_a_size_over_the_ceiling_is_refused_and_nothing_is_queued(self):
        rc = self.run_main(*(self.base(qty=150) + ["--execute"]))
        self.assertEqual(rc, 2)
        self.assertEqual(self.sent(), [])

    def test_a_stop_above_the_entry_is_not_a_stop(self):
        rc = self.run_main(*(self.base(stop=110.00) + ["--execute"]))
        self.assertEqual(rc, 2)
        self.assertEqual(self.sent(), [])

    def test_the_last_slot_under_g3_is_taken_and_a_name_off_the_list_refused(self):
        """Concurrency is 4 and the exception leg is allowed to be the fourth; a
        fifth name is not on manual_cash.symbols and never reaches the caps."""
        for n, px in (("US.NVDA", 148.03), ("US.MSFT", 504.96), ("US.WMT", 90.0)):
            self.fake.seed_position(n, 1, px)
        rc = self.run_main(*(self.base() + ["--execute"]))
        self.assertEqual(rc, 0, "fourth name must still fit")
        rc2 = self.run_main("--symbol", "US.PLANE", "--qty", "10", "--price",
                            "20.00", "--stop", "19.00", "--reason", "x",
                            "--execute")
        self.assertEqual(rc2, 2)

    def test_a_contract_code_is_sent_to_the_option_path(self):
        rc = self.run_main("--symbol", "US.NVDA261218P130000", "--qty", "1",
                           "--price", "2.11", "--stop", "1.00", "--reason", "x")
        self.assertEqual(rc, 2)


class ExitNotesCarryClose(unittest.TestCase):
    """The monitor's ladder and the flatten lever must both be able to sell the
    exception name, or the hand-set stop is a number nobody can act on."""

    def setUp(self):
        self.ex, self.fake, self.dir = make_executor(POL)

    def held_ant(self):
        self.fake.positions_raw.append({"code": "ANT", "qty": 100, "qty_avbl": 100,
                                        "nominal_price": 103.90, "cur_price": 103.90})

    def sent(self):
        return [c["args"] for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]

    def test_flatten_of_an_exception_name_passes_the_guard(self):
        self.held_ant()
        out = self.ex.flatten("hand test")
        self.assertEqual(len(self.sent()), 1, out)
        broker.guard_request(broker.ORDER_TOOL, self.sent()[0], POL)
        self.assertIn("CLOSE", self.sent()[0]["text"].upper())

    def test_a_rung_of_the_synthetic_stop_passes_the_guard(self):
        self.held_ant()
        self.ex.step_exit("US.ANT", 2, 90.01, 0.0, 1, "monitor")
        self.assertEqual(len(self.sent()), 1, self.sent())
        broker.guard_request(broker.ORDER_TOOL, self.sent()[0], POL)


if __name__ == "__main__":
    unittest.main()
