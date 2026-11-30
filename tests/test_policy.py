"""Policy-loader invariants and the calendar rules.

These are the tests that keep a guardrail from becoming decoration: a typo'd key,
a loosened number nobody meant to loosen, an exposure band that cannot be
satisfied, or a DST assumption that is an hour off for two weeks.
"""

import copy
import datetime as dt
import json
import os
import shutil
import tempfile
import unittest

from agent import policy, tz

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
YAML = os.path.join(REPO, "policy", "risk_policy.yaml")
SGT = tz.SGT


class Loader(unittest.TestCase):
    def setUp(self):
        self.good = policy.load_policy(YAML)

    def test_real_file_loads(self):
        self.assertEqual(self.good["account"]["acc_id"], "5829933")
        # Counted against the policy's own ceiling rather than a literal: the number
        # here was 22 until BE made it 23, and a hard-coded count goes red on every
        # logged amendment without saying anything about it. `policy._validate`
        # already refuses to load more names than `max_names`, so passing this line
        # means the two edits moved together — which is the invariant that matters.
        names = self.good["universe"]["etfs"] + self.good["universe"]["stocks"]
        self.assertEqual(len(names), self.good["universe"]["max_names"])

    def test_unknown_key_is_refused_not_ignored(self):
        bad = copy.deepcopy(self.good)
        bad["risk"]["risk_per_trade_pct"] = 0.4          # plausible typo for a real key
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)

    def test_missing_key_is_refused(self):
        bad = copy.deepcopy(self.good)
        del bad["breakers"]["nav_floor_halt_usd"]
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)

    def test_missing_section_is_refused(self):
        bad = copy.deepcopy(self.good)
        del bad["fail_closed"]
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)

    def test_int_acc_id_refused(self):
        bad = copy.deepcopy(self.good)
        bad["account"]["acc_id"] = 5829933
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)

    def test_duplicate_universe_symbol_refused(self):
        bad = copy.deepcopy(self.good)
        bad["universe"]["stocks"] = bad["universe"]["stocks"] + ["SPY"]
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)

    def test_every_measured_platform_fact_is_pinned_as_an_invariant(self):
        """A claim measured off the broker is written into the policy; if someone
        edits it back to the hopeful version, the loader must refuse it."""
        for dotted, flips in {
            "stop_execution.order_type_market_supported": True,
            "stop_execution.step_0_cancel_first": False,
            "autonomy.shorting_allowed": True,
            "fail_closed.nav_mark_basis_verified": False,
            "fail_closed.buying_power_evaluated_only_when_quiescent": False,
            "account.live_trading_forbidden": False,
        }.items():
            bad = copy.deepcopy(self.good)
            sec, key = dotted.split(".")
            bad[sec][key] = flips
            with self.assertRaises(policy.PolicyError, msg=dotted):
                policy.validate(bad)


class ExposureSatisfiability(unittest.TestCase):
    """Amendment B: implementation found G-5 and G-12 mutually contradictory."""

    def setUp(self):
        self.good = policy.load_policy(YAML)

    def test_amended_band_is_consistent(self):
        exp = self.good["exposure"]
        self.assertLessEqual(100.0 - exp["cash_target_pct"][0], exp["net_range_pct"][1] + 1e-9)

    def test_the_original_contradiction_is_caught(self):
        bad = copy.deepcopy(self.good)
        # The contradiction is between the band and the NET CEILING, so the fixture
        # states the ceiling it means. Inheriting the shipped one made this redder on
        # 2026-11-20 when net_range_pct moved to 90, without anything about the
        # validator's behaviour changing.
        bad["exposure"]["net_range_pct"] = [-40, 20]
        bad["exposure"]["cash_target_pct"] = [30, 50]     # demands 50-70% invested
        with self.assertRaises(policy.PolicyError) as ctx:
            policy.validate(bad)
        self.assertIn("contradict", str(ctx.exception))

    def test_a_name_cap_above_the_net_ceiling_is_decorative(self):
        bad = copy.deepcopy(self.good)
        bad["exposure"]["net_range_pct"] = [-40, 20]      # as above: the pair is the test
        bad["exposure"]["cash_target_pct"] = [80, 100]    # consistent with that ceiling
        bad["exposure"]["max_single_name_pct_nav"] = 35
        with self.assertRaises(policy.PolicyError) as ctx:
            policy.validate(bad)
        self.assertIn("decorative", str(ctx.exception))

    def test_shorting_cannot_be_reopened_by_editing_the_yaml(self):
        """The contradiction test above is conditional on G-28 being shut, so this
        checks the other side: flipping shorting_allowed in the file is not enough
        to open it, and the band check stays inert until F8 gives us the arithmetic."""
        bad = copy.deepcopy(self.good)
        bad["exposure"]["cash_target_pct"] = [30, 50]
        bad["autonomy"]["shorting_allowed"] = True
        with self.assertRaises(policy.PolicyError) as ctx:
            policy.validate(bad)
        self.assertIn("shorting_allowed", str(ctx.exception))

    def test_stress_budget_below_per_trade_risk_is_refused(self):
        bad = copy.deepcopy(self.good)
        bad["risk"]["gap_stress_max_pct_nav"] = 0.25
        with self.assertRaises(policy.PolicyError):
            policy.validate(bad)


class SealHashBinding(unittest.TestCase):
    def test_changed_policy_bytes_after_seal_are_refused(self):
        sha = policy.policy_sha(YAML)
        policy.load_policy(YAML, seal_sha=sha)           # matches
        with self.assertRaises(policy.PolicyError):
            policy.load_policy(YAML, seal_sha="0" * 64)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._mirror = policy.MIRROR_PATH
        policy.MIRROR_PATH = os.path.join(self.tmp, "risk_policy.json")

    def tearDown(self):
        policy.MIRROR_PATH = self._mirror
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_shipped_mirror_matches_the_yaml_it_clones(self):
        """QCA has no PyYAML, so the runtime there reads the mirror. A mirror
        regenerated after the last YAML edit means the deployed gate is sizing on
        superseded risk numbers — and it would do so silently."""
        self.assertTrue(os.path.exists(os.path.join(REPO, "policy", "risk_policy.json")),
                        "policy/risk_policy.json missing; run scripts/build_policy_json.py")
        with open(os.path.join(REPO, "policy", "risk_policy.json"), encoding="utf-8") as fh:
            src = json.load(fh)["_source_sha256"]
        self.assertEqual(src, policy.policy_sha(YAML),
                         "mirror is stale; run scripts/build_policy_json.py")

    def test_mirror_is_the_only_fallback_and_refuses_to_be_stale(self):
        want = policy.write_mirror(YAML, policy.MIRROR_PATH)
        data = policy._from_mirror(YAML, policy.read_raw(YAML))
        self.assertEqual(data["account"]["acc_id"], "5829933")
        self.assertEqual(want, policy.policy_sha(YAML))
        edited = policy.read_raw(YAML) + b"\n# edited after the mirror was built\n"
        with self.assertRaises(policy.PolicyError) as ctx:
            policy._from_mirror(YAML, edited)
        self.assertIn("stale", str(ctx.exception))

    def test_no_yaml_and_no_mirror_is_a_halt_not_a_default(self):
        missing = os.path.join(self.tmp, "nowhere.yaml")
        with self.assertRaises(FileNotFoundError):
            policy.load_policy(missing)


class Calendar(unittest.TestCase):
    """PRD §1: the 00:10 SGT rule that made every dated statistic wrong."""

    def test_after_midnight_sgt_is_still_yesterdays_us_date(self):
        self.assertEqual(tz.et_date_of(dt.datetime(2026, 11, 19, 0, 10, tzinfo=SGT)),
                         dt.date(2026, 11, 18))

    def test_after_noon_sgt_is_todays_us_date(self):
        self.assertEqual(tz.et_date_of(dt.datetime(2026, 11, 19, 13, 1, tzinfo=SGT)),
                         dt.date(2026, 11, 19))

    def test_at_exactly_1300_sgt_the_date_rolls(self):
        self.assertEqual(tz.et_date_of(dt.datetime(2026, 11, 19, 12, 59, tzinfo=SGT)),
                         dt.date(2026, 11, 18))
        self.assertEqual(tz.et_date_of(dt.datetime(2026, 11, 19, 13, 0, tzinfo=SGT)),
                         dt.date(2026, 11, 19))

    def test_attribution_never_blames_an_unopened_session(self):
        """A 20:30 SGT research run is preparing tonight's session; the session
        that has *elapsed* is still yesterday's. Booking tonight's P&L before the
        open would double-count the day."""
        for hh, mm, want in [(7, 0, dt.date(2026, 11, 18)),
                             (12, 0, dt.date(2026, 11, 18)),
                             (13, 30, dt.date(2026, 11, 18)),
                             (20, 30, dt.date(2026, 11, 18)),
                             (22, 35, dt.date(2026, 11, 19)),
                             (2, 0, dt.date(2026, 11, 18)),
                             (5, 30, dt.date(2026, 11, 18))]:
            got = tz.trading_date_of(dt.datetime(2026, 11, 19, hh, mm, tzinfo=SGT))
            self.assertEqual(got, want, "SGT %02d:%02d" % (hh, mm))

    def test_session_windows(self):
        for hh, mm, want in [(21, 0, tz.SESSION_PRE), (22, 31, tz.SESSION_REGULAR),
                             (0, 10, tz.SESSION_REGULAR), (4, 59, tz.SESSION_REGULAR),
                             (5, 1, tz.SESSION_AFTER), (6, 59, tz.SESSION_AFTER),
                             (7, 1, tz.SESSION_CLOSED), (12, 0, tz.SESSION_CLOSED)]:
            got = tz.session_of(dt.datetime(2026, 11, 19, hh, mm, tzinfo=SGT))
            self.assertEqual(got, want, "SGT %02d:%02d" % (hh, mm))

    def test_et_wall_clock_of_the_session_open(self):
        o, c = tz.session_bounds(dt.date(2026, 11, 19))
        self.assertEqual((o.astimezone(SGT).hour, o.astimezone(SGT).minute), (22, 30))
        self.assertEqual((c.astimezone(SGT).hour, c.astimezone(SGT).minute), (5, 0))
        self.assertEqual(c.astimezone(SGT).date(), dt.date(2026, 11, 20))

    def test_offset_assumption_matches_dst_end(self):
        self.assertEqual(tz.et_offset(dt.date(2026, 11, 1)), dt.timedelta(hours=-5))
        self.assertEqual(tz.et_offset(dt.date(2026, 10, 31)), dt.timedelta(hours=-4))

    def test_offset_is_verified_against_exchange_timestamps(self):
        """The broker stamps rows in ET wall clock. If our assumed offset is wrong
        — the DST boundary is the realistic way — every session boundary and every
        breaker date is off by an hour, silently."""
        open_sgt, close_sgt = tz.session_bounds(dt.date(2026, 11, 19))
        open_et = tz.to_et(open_sgt).replace(tzinfo=None)
        self.assertEqual((open_et.hour, open_et.minute), (9, 30))
        tz.verify_offset_or_raise([open_et, tz.to_et(close_sgt).replace(tzinfo=None)],
                                  dt.date(2026, 11, 19))
        with self.assertRaises(AssertionError):
            tz.verify_offset_or_raise([open_et + dt.timedelta(hours=1)],
                                      dt.date(2026, 11, 19))

    def test_naive_datetime_is_refused(self):
        with self.assertRaises(ValueError):
            tz.to_et(dt.datetime(2026, 11, 19, 9, 30))

    def test_half_session_label_parses(self):
        self.assertEqual(tz.half_session_close(dt.date(2026, 11, 27), {"nov27": "13:00 ET close"}),
                         dt.time(13, 0))
        self.assertEqual(tz.half_session_close(dt.date(2026, 11, 20), {"nov27": "13:00 ET close"}),
                         dt.time(16, 0))
        with self.assertRaises(ValueError):
            tz.half_session_close(dt.date(2026, 11, 27), {"nov27": "early close"})

    def test_window_that_straddles_midnight(self):
        self.assertTrue(tz.within_window(dt.datetime(2026, 11, 19, 1, 0, tzinfo=SGT),
                                         dt.time(22, 30), dt.time(5, 0)))
        self.assertFalse(tz.within_window(dt.datetime(2026, 11, 19, 12, 0, tzinfo=SGT),
                                          dt.time(22, 30), dt.time(5, 0)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
