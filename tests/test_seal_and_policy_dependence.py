"""Seal validation and the policy-dependence property the release checklist asked
for: tighten a limit, the plan output must change; loosen it, it must change back.

If the gate ignored a policy number, the number would look configured while the
guardrail was decorative — which is review round 2 issue 4 in a different costume.
"""

import copy
import datetime as dt
import hashlib
import os
import unittest

from agent import gate, identity, policy
from agent import tz

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POL = policy.load_policy(os.path.join(REPO, "policy", "risk_policy.yaml"))
SGT = tz.SGT
FLAT_CASH = {"balance": "99994.9", "hold": "0", "long_mv": "0", "short_mv": "0",
             "max_power_long": "199989.8", "total_asset": "99994.9", "mv": "0"}
NOW = dt.datetime(2026, 11, 19, 0, 30, tzinfo=SGT)
CAND = [{"symbol": "US.IWM", "side": 1, "limit_price": 268.50, "price": 268.29,
         "atr_pct": 1.9, "expected_move_atr_pct": 1.5, "setup": "SetupA"}]


def state(pol=POL):
    return identity.build_state({k: float(v) for k, v in FLAT_CASH.items()}, [], [], pol)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class PolicyDependence(unittest.TestCase):
    def _run(self, pol):
        return gate.run_gate(CAND, state(), pol, NOW, plan_id="p")

    def test_tightening_the_name_cap_shrinks_the_position(self):
        base = self._run(POL)
        self.assertEqual(base.approved[0].qty, 55)          # bound by the 15% cap
        tight = copy.deepcopy(POL)
        tight["exposure"]["max_single_name_pct_nav"] = 5
        out = self._run(tight)
        self.assertEqual(out.approved[0].qty, 18)
        self.assertLess(out.approved[0].qty, base.approved[0].qty)

    def test_loosening_the_name_cap_moves_the_binding_constraint(self):
        """Widen G-4 from 15% to 40% and the leg does NOT jump to the risk
        budget's 98 shares — the 20% net ceiling is the next cap in line and
        trims it to 74. Three constraints, one visible winner, is exactly what
        'a policy edit changes the plan output' has to mean."""
        loose = copy.deepcopy(POL)
        # The test is about WHICH cap binds, so it states the ceiling rather than
        # borrowing it: the shipped net ceiling moved to 90% on 2026-11-20 and would
        # let the leg run to the full 98-share risk budget, which proves nothing here.
        loose["exposure"]["net_range_pct"] = [-40, 20]
        loose["exposure"]["max_gross_pct_nav"] = 80
        loose["exposure"]["cash_target_pct"] = [80, 100]
        loose["exposure"]["max_single_name_pct_nav"] = 40
        out = self._run(loose)
        self.assertEqual(out.approved[0].qty, 74)
        self.assertIn("risk_budget", out.approved[0].reason)
        self.assertTrue(any("trimmed US.IWM 98->74 by net cap" in n for n in out.notes),
                        out.notes)

    def test_the_fee_floor_survives_a_cap_loosening(self):
        """G-29 is not sized by any exposure cap: even with the name cap wide
        open, a leg too small to pay its own round trip is refused.

        The leg is made small by the risk budget, not by a qty on the candidate. The
        candidate used to carry `qty: 2` to get there, which only worked because the
        gate was still honouring a supplied size (D-5) — and a floor proved through the
        sizing hole was not really proved.
        """
        loose = copy.deepcopy(POL)
        loose["exposure"]["max_single_name_pct_nav"] = 60
        loose["risk"]["risk_per_trade_pct_nav"] = 0.02      # sizes 3 shares = $805
        tiny = [{"symbol": "US.IWM", "side": 1, "limit_price": 268.50,
                 "price": 268.29, "atr_pct": 1.9, "expected_move_atr_pct": 1.5}]
        out = gate.run_gate(tiny, state(), loose, NOW)
        self.assertEqual(out.approved, [])
        self.assertIn("fee-floor", out.rejected[0][1])

    def test_tightening_risk_per_trade_shrinks_a_vol_name_leg(self):
        cand = [{"symbol": "US.SPY", "side": 1, "limit_price": 482.0, "price": 480.0,
                 "atr_pct": 8.0, "expected_move_atr_pct": 1.5, "setup": "SetupA"}]
        base = gate.run_gate(cand, state(), POL, NOW)
        tight = copy.deepcopy(POL)
        tight["risk"]["risk_per_trade_pct_nav"] = 0.25
        out = gate.run_gate(cand, state(), tight, NOW)
        self.assertLess(out.approved[0].qty, base.approved[0].qty)

    def test_fee_floor_is_not_sized_on_a_wider_cap(self):
        """A leg below min_order_notional must be rejected whatever the caps say,
        because a fixed $1 fee does not care how the position was sized."""
        pol = copy.deepcopy(POL)
        pol["exposure"]["max_single_name_pct_nav"] = 60
        pol["risk"]["risk_per_trade_pct_nav"] = 0.02        # sizes 3 shares = $805
        tiny = [{"symbol": "US.IWM", "side": 1, "limit_price": 268.50,
                 "price": 268.29, "atr_pct": 1.9, "expected_move_atr_pct": 1.5}]
        out = gate.run_gate(tiny, state(), pol, NOW)
        self.assertEqual(out.approved, [])
        self.assertIn("fee-floor", out.rejected[0][1])

    def test_stress_budget_is_live_and_cannot_leave_an_unprofitable_leg(self):
        """A 0.01% budget squeezes the leg to 1 share, which then fails the fee
        floor and is deleted rather than traded — the trim and the floor are both
        live, in that order."""
        pol = copy.deepcopy(POL)
        pol["risk"]["gap_stress_max_pct_nav"] = 0.01
        out = self._run(pol)
        self.assertEqual(out.approved, [])
        self.assertIn("gap-stress budget", out.rejected[0][1])
        self.assertTrue(any("dropped: unprofitable once trimmed" in n for n in out.notes),
                        out.notes)


class SealValidation(unittest.TestCase):
    def setUp(self):
        self.pol_sha = sha("policy-bytes")
        self.seal = gate.Seal(plan_sha=sha("plan"), policy_sha=self.pol_sha,
                              sealed_at=NOW - dt.timedelta(minutes=20),
                              world_at_seal={"nav_regime": "risk_on",
                                             "candidate_set_sha": "abc"})

    def test_a_thoroughly_sealed_plan_passes(self):
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW,
                                         {"nav_regime": "risk_on", "candidate_set_sha": "abc"})
        self.assertTrue(ok, reasons)

    def test_same_instant_seal_and_execution_is_refused(self):
        """The veto window is not real if sealing and running happen together."""
        self.seal.sealed_at = NOW - dt.timedelta(seconds=30)
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW, {})
        self.assertFalse(ok)
        self.assertIn("veto window", reasons[0])

    def test_plan_edited_after_seal_needs_reseal_not_approval(self):
        """§5.5 path 1 is standing-constraint edit + regenerate. A raw edit to
        `tonight_plan.yaml` changes the bytes under a seal that still looks valid."""
        self.seal.plan_sha = sha("hand-edited-by-a-human")
        self.seal.sealed_at = NOW - dt.timedelta(minutes=20)
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW, {},
                                         current_plan_sha=sha("the-file-on-disk-now"))
        self.assertFalse(ok)
        self.assertIn("plan bytes changed after sealing", reasons[0])

    def test_matching_plan_bytes_are_not_flagged(self):
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW, {},
                                         current_plan_sha=self.seal.plan_sha)
        self.assertTrue(ok, reasons)

    def test_policy_changed_after_seal_refuses_to_run(self):
        ok, reasons = gate.validate_seal(self.seal, POL, sha("someone widened a cap"),
                                         NOW, {})
        self.assertFalse(ok)
        self.assertIn("changed after sealing", reasons[0])

    def test_legacy_seal_without_a_policy_sha_is_not_trusted(self):
        self.seal.policy_sha = None
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW, {})
        self.assertFalse(ok)
        self.assertIn("predates seal verification", reasons[0])

    def test_regime_drift_without_revalidation_blocks_execution(self):
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW,
                                         {"nav_regime": "risk_off",
                                          "candidate_set_sha": "abc"})
        self.assertFalse(ok)
        self.assertIn("revalidated", reasons[0])

    def test_revalidation_clears_the_drift(self):
        self.seal.revalidated_at = NOW - dt.timedelta(seconds=90)
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW,
                                         {"nav_regime": "risk_off",
                                          "candidate_set_sha": "abc"})
        self.assertTrue(ok, reasons)

    def test_nav_tick_is_not_regime_drift(self):
        """Otherwise the plan would demand an LLM re-run every 15 minutes and the
        credit budget would be gone by Nov 22 for no decision change."""
        self.seal.world_at_seal["nav"] = 99994.9
        ok, reasons = gate.validate_seal(self.seal, POL, self.pol_sha, NOW,
                                         {"nav_regime": "risk_on", "nav": 99100.0,
                                          "candidate_set_sha": "abc"})
        self.assertTrue(ok, reasons)

    def test_gate_returns_halt_when_seal_is_bad(self):
        self.seal.sealed_at = NOW
        out = gate.run_gate(CAND, state(), POL, NOW, seal=self.seal,
                            current_policy_sha=self.pol_sha, world_now={})
        self.assertEqual(out.approved, [])
        self.assertEqual(out.state, "HALT_ACK")
        self.assertTrue(any("seal invalid" in n for n in out.notes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
