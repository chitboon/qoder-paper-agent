"""scripts/close_leg.py — the selective close path (added 2026-11-25).

Before this existed the only sanctioned way to close was `flatten.py`, which
closes everything. The tests pin the three refusals the script claims: a locked
position is cancelled and left alone, a quantity we do not hold is refused, and
the note it builds carries CLOSE so the manual-cash guard accepts an ANT sale.
"""

import importlib.util
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import broker, gate, ledger                      # noqa: E402
from fake_broker import make_executor                       # noqa: E402

POL = None


def setUpModule():
    from agent import policy as policy_mod
    global POL
    POL = policy_mod.load_policy()


def load_script():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(here, "scripts", "close_leg.py")
    spec = importlib.util.spec_from_file_location("close_leg", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CloseLeg(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, self.dir = make_executor(POL)
        self.script = load_script()
        real = broker.EnvelopeTransport
        self.addCleanup(setattr, broker, "EnvelopeTransport", real)
        broker.EnvelopeTransport = lambda pol, directory=None: self.fake

    def args(self, **kw):
        base = {"symbol": "US.ANT", "qty": 100, "limit": 82.15,
                "reason": "operator: realise the cash leg"}
        base.update(kw)
        out = []
        for k, v in base.items():
            out += ["--" + k, str(v)]
        return out + ["--execute"]

    def test_a_close_of_a_manual_cash_name_is_sent_and_marked_close(self):
        self.fake.seed_position("US.ANT", 100, 88.0)
        rc = self.script.main(self.args())
        self.assertEqual(rc, 0)
        sent = [c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["args"]["order_side"], broker.SIDE_SELL)
        self.assertEqual(sent[0]["args"]["qty"], "100")
        self.assertEqual(sent[0]["args"]["price"], "82.15")
        self.assertIn("CLOSE", sent[0]["args"]["text"].upper())

    def test_a_quantity_we_do_not_hold_is_refused(self):
        self.fake.seed_position("US.ANT", 40, 88.0)
        rc = self.script.main(self.args())
        self.assertEqual(rc, 2)
        self.assertEqual([c for c in self.fake.calls if c["tool"] == broker.ORDER_TOOL],
                         [])

    def test_a_locked_position_is_cancelled_and_the_close_waits(self):
        """T-9: a resting sell owns every share. The close is not stacked on it."""
        self.fake.seed_position("US.ANT", 100, 88.0)
        held, avbl = self.ex.position_qty("US.ANT")
        self.ex.place(gate.Leg(symbol="US.ANT", side=broker.SIDE_SELL, qty=100,
                               limit_price=80.0, atr_pct=0.0, price=80.0,
                               setup="close", is_exit=True, reason="stop"),
                      "manual-close", ledger.STRATEGIC)
        self.assertEqual(self.fake.positions_raw[0]["qty_avbl"], 0)
        rc = self.script.main(self.args())
        self.assertEqual(rc, 3)
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"] == broker.CANCEL_TOOL]), 1)
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"] == broker.ORDER_TOOL]), 1,
                         "only the original resting order exists")


if __name__ == "__main__":
    unittest.main()
