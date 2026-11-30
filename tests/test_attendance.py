"""The attendance lease: what the machine promises, and what trading refuses.

§15.5 F1 / §15.7 T-2 settled the reason these tests exist: the paper endpoint
carries no stop order, so a position is defended by a polling process and by
nothing else. A heartbeat proves the process was alive recently. Only a lease
proves the machine will still be alive at 05:00 when the session closes — and the
failure mode it guards (a laptop that sleeps at midnight) leaves no stale
heartbeat behind, because a sleeping machine writes nothing at all.
"""

import datetime as dt
import json
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import attendance, ledger, monitor, report, tz   # noqa: E402
from agent import policy as policy_mod                 # noqa: E402

POL = None
SGT = tz.SGT
NOW = dt.datetime(2026, 11, 19, 21, 0, tzinfo=SGT)      # 08:00 ET, opens 22:30 SGT
LIVE = dt.datetime(2026, 11, 19, 23, 30, tzinfo=SGT)    # 10:30 ET, session in progress
SATURDAY = dt.datetime(2026, 11, 21, 21, 0, tzinfo=SGT)  # not a session date
HALF = dt.datetime(2026, 11, 28, 1, 30, tzinfo=SGT)      # Nov 27 closed early


def setUpModule():
    global POL
    POL = policy_mod.load_policy()


class Isolated(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qoder-attendance-")
        for name in ("ATTENDANCE_FILE", "ATTENDANCE_LOG", "HEARTBEAT_FILE",
                     "BREAKER_FILE", "ACKS_FILE"):
            old = getattr(ledger, name)
            self.addCleanup(setattr, ledger, name, old)
            setattr(ledger, name, os.path.join(self.dir, name.lower()))

    def _hb(self, age_seconds, now=NOW):
        ts = (now - dt.timedelta(seconds=age_seconds)).isoformat()
        with open(ledger.HEARTBEAT_FILE, "w", encoding="utf-8") as fh:
            fh.write('{"ts_sgt": "%s"}' % ts)


class Lease(Isolated):
    def test_the_promise_runs_to_the_close_plus_grace(self):
        rec = attendance.grant(POL, spawn=False, now=NOW)
        need = attendance.session_close(POL, NOW) + dt.timedelta(
            minutes=attendance.GRACE_MINUTES)
        self.assertEqual(rec["covers_until"], need.isoformat())
        self.assertTrue(attendance.covers(POL, now=NOW)["covered"])

    def test_a_grant_at_an_awkward_second_still_covers_the_session(self):
        """The other fixtures all grant on a whole minute, and a clock that sits on
        the boundary cannot see a sub-second truncation — which is exactly how
        `int()` on the span produced a lease capped at `need` that then failed the
        `until >= need` check forever, and entries stayed refused with a lease on
        disk that looked valid."""
        awkward = NOW + dt.timedelta(milliseconds=412)
        attendance.grant(POL, spawn=False, now=awkward)
        v = attendance.covers(POL, now=awkward)
        self.assertTrue(v["covered"], v["why"])
        self.assertGreaterEqual(dt.datetime.fromisoformat(v["until"]),
                                attendance.required_until(POL, awkward))

    def test_a_lease_that_stops_short_of_the_close_is_not_coverage(self):
        close = attendance.session_close(POL, NOW)
        minutes = int(((close - dt.timedelta(minutes=45)) - NOW).total_seconds() // 60)
        rec = attendance.grant(POL, minutes=minutes, spawn=False, now=NOW)
        self.assertLess(rec["covers_until"], close.isoformat())
        v = attendance.covers(POL, now=NOW)
        self.assertFalse(v["covered"])
        self.assertIn("before this session needs it", v["why"])

    def test_minutes_can_shorten_a_promise_but_never_lengthen_it_past_the_market(self):
        """A week-long lease would read as a claim that nothing ever needs
        re-checking, so the only direction a human can move it is shorter."""
        rec = attendance.grant(POL, minutes=100000, spawn=False, now=NOW)
        self.assertLessEqual(dt.datetime.fromisoformat(rec["covers_until"]),
                             attendance.required_until(POL, NOW))

    def test_there_is_nothing_to_promise_on_a_day_the_market_does_not_open(self):
        with self.assertRaises(ValueError):
            attendance.grant(POL, spawn=False, now=SATURDAY)
        # and the absence of a lease is not an incident on that date either
        self.assertTrue(attendance.covers(POL, now=SATURDAY)["covered"])

    def test_a_half_session_needs_a_shorter_promise_not_a_longer_one(self):
        """Nov 27 closes at 13:00 ET = 02:00 SGT, not 05:00. A lease that ignored
        the early close would hold a sleep promise three hours past the market."""
        need = attendance.required_until(POL, HALF)
        self.assertEqual(need.strftime("%d %H:%M"), "28 02:30")

    def test_regranting_refuses_to_kill_a_process_it_did_not_start(self):
        """`replaced` names the pid the lease recorded. If that pid has been
        recycled by anything else, the lease must not send it a signal."""
        with open(ledger.ATTENDANCE_FILE, "w", encoding="utf-8") as fh:
            json.dump({"covers_until": (NOW + dt.timedelta(hours=9)).isoformat(),
                       "caffeinate_pid": os.getpid()}, fh)
        rec = attendance.grant(POL, spawn=False, now=NOW)
        self.assertIn("left pid", rec["replaced"])

    def test_every_grant_is_journaled_as_well_as_current(self):
        attendance.grant(POL, reason="lid open, on AC", spawn=False, now=NOW)
        rows = ledger._read(ledger.ATTENDANCE_LOG)
        self.assertEqual(rows[-1]["state"], "LEASE_GRANTED")
        self.assertEqual(rows[-1]["reason"], "lid open, on AC")

    def test_no_lease_on_disk_is_the_clear_case(self):
        v = attendance.covers(POL, now=NOW)
        self.assertFalse(v["covered"])
        self.assertIn("no attendance lease", v["why"])

    def test_a_hold_recorded_by_its_path_is_stopped_by_a_regrant(self):
        """`ps -o comm=` answers with the executable path, so a bare-name
        comparison would read our own live hold as a stranger: re-granting would
        stack sleep assertions instead of replacing one."""
        killed = []
        run = mock.Mock(stdout="/usr/bin/caffeinate\n")
        with mock.patch.object(attendance.subprocess, "run", return_value=run), \
             mock.patch.object(attendance.os, "kill",
                               lambda p, s: killed.append((p, s))):
            self.assertIsNone(attendance._terminate({"caffeinate_pid": 4242}))
        self.assertEqual(killed, [(4242, signal.SIGTERM)])

    def test_a_pid_that_already_exited_is_not_reported_as_a_foreign_process(self):
        with mock.patch.object(attendance.subprocess, "run",
                               return_value=mock.Mock(stdout="")):
            self.assertIsNone(attendance._terminate({"caffeinate_pid": 4242}))

    def test_a_recycled_pid_is_left_alone(self):
        with mock.patch.object(attendance.subprocess, "run",
                               return_value=mock.Mock(stdout="/sbin/launchd")), \
             mock.patch.object(attendance.os, "kill",
                               side_effect=AssertionError("must not signal a stranger")):
            note = attendance._terminate({"caffeinate_pid": 1})
        self.assertIn("left pid 1 alone", note)


class WatchdogReadsIt(Isolated):
    """The second question the watchdog asks, next to the heartbeat's.

    `LIVE` matters: the watchdog measures a market, not a clock, so a verdict
    outside a session is NOT_MONITORING whatever the lease says.
    """

    def test_a_fresh_heartbeat_with_no_lease_is_not_ok(self):
        self._hb(60, LIVE)
        v = monitor.watchdog_verdict(POL, LIVE)
        self.assertEqual(v["state"], monitor.UNATTENDED)
        self.assertEqual(v["action"], "no_new_orders")

    def test_a_lease_granted_makes_the_same_tick_healthy(self):
        self._hb(60, LIVE)
        attendance.grant(POL, spawn=False, now=LIVE)
        self.assertEqual(monitor.watchdog_verdict(POL, LIVE)["state"], "OK")

    def test_a_dead_sentinel_is_still_stale_without_a_lease(self):
        """Order matters: the incident that has already happened (nothing polling)
        outranks the one that might (the machine going to sleep)."""
        cadence = int(POL["credits"]["monitoring_transport"]
                      ["sentinel_cadence_minutes_option_a"])
        self._hb(3 * cadence * 60 + 60, LIVE)
        self.assertEqual(monitor.watchdog_verdict(POL, LIVE)["state"], "STALE")

    def test_the_lapse_halts_entries_exactly_once_per_outage(self):
        self._hb(60, LIVE)
        first = monitor.watchdog_halt(POL, now=LIVE)
        self.assertTrue(first["halted"])
        self.assertTrue(first["journal"]["why"].startswith(
            monitor.WATCHDOG_UNATTENDED_WHY))
        second = monitor.watchdog_halt(POL, now=LIVE + dt.timedelta(minutes=15))
        self.assertFalse(second["halted"])
        self.assertIn("already halted", second.get("already", ""))
        self.assertEqual(len(ledger.breaker_rows()), 1)


class Brief(Isolated):
    """The morning page has to tell 'nothing worth trading' apart from 'not allowed
    to trade', or a night the machine could not cover reads as a quiet one."""

    def setUp(self):
        super().setUp()
        old = monitor._j
        self.addCleanup(setattr, monitor, "_j", old)
        monitor._j = lambda name: os.path.join(self.dir, name)

    def test_an_uncovered_session_says_so_on_the_page(self):
        data = report.collect(POL, now=LIVE)
        self.assertFalse(data["attendance"]["covered"])
        self.assertTrue(any("attendance lease" in w for w in data["warnings"]),
                        data["warnings"])

    def test_a_covered_session_leaves_that_warning_off_the_page(self):
        attendance.grant(POL, spawn=False, now=LIVE)
        data = report.collect(POL, now=LIVE)
        self.assertTrue(data["attendance"]["covered"])
        self.assertFalse(any("attendance lease" in w for w in data["warnings"]))


if __name__ == "__main__":
    unittest.main()
