"""Monitor tests: the ladder, the breakers, and the states where doing nothing is
the correct action.

Time is an argument here, not a sleep. The escalation window is
`reconcile_pass_seconds` (30 s) because the measured state latency is 13-16 s —
a watcher that reacts faster than the feed can be read is a watcher that cancels
its own fill.
"""

import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import attendance, broker, gate, ledger, monitor, tz   # noqa: E402
from fake_broker import make_executor                           # noqa: E402

POL = None
SGT = tz.SGT
NOW = dt.datetime(2026, 11, 19, 23, 30, tzinfo=SGT)      # 10:30 ET, session open


def setUpModule():
    global POL
    from agent import policy as policy_mod
    POL = policy_mod.load_policy()


class Base(unittest.TestCase):
    def setUp(self):
        self.ex, self.fake, self.dir = make_executor(POL, now=NOW)
        self.book = monitor.StopBook(os.path.join(self.dir, "stops.json"))
        self.fake.auto_fill = False

    def monitor(self, stops=None):
        return monitor.Monitor(self.ex, POL, stops=stops, book=self.book)

    def arm(self, sym="US.IWM", qty=20, price=268.29, trigger=263.0, atr=1.9):
        self.fake.seed_position(sym, qty, price)
        return {"%s" % sym: {"trigger": trigger, "atr_pct": atr, "side": 2}}


class Arming(Base):
    def test_a_position_with_nothing_working_gets_arming_rung_one(self):
        stops = self.arm()
        out = self.monitor(stops).poll(NOW)
        sells = [c for c in self.fake.calls if c["tool"].endswith("input_order")]
        self.assertEqual(len(sells), 1, out)
        self.assertEqual(sells[0]["args"]["order_side"], 2)
        want = self.ex.rung_price(263.0, 2, 1.9, 1)
        self.assertAlmostEqual(float(sells[0]["args"]["price"]), want, places=2)
        self.assertEqual(self.book.get("US.IWM")["rung"], 1)

    def test_the_next_pass_does_not_double_arm(self):
        stops = self.arm()
        m = self.monitor(stops)
        m.poll(NOW)
        m.poll(NOW + dt.timedelta(minutes=5))
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"].endswith("input_order")]), 1)

    def test_the_arm_note_says_close(self):
        """#29: the guard reads the note, and a sell of a cash name must say CLOSE
        (broker._guard_cash_symbol). The arm's note said only "arm", so the first
        rung of every cash stop was refused at the local guard."""
        stops = self.arm(sym="US.ANT", qty=100, price=88.0, trigger=78.5, atr=2.0)
        out = self.monitor(stops).poll(NOW)
        sent = [c for c in self.fake.calls if c["tool"].endswith("input_order")]
        self.assertEqual(len(sent), 1, out)
        self.assertIn("CLOSE", sent[0]["args"]["text"].upper())
        self.assertTrue(out["actions"]["exits"][0]["armed"])

    def test_a_refused_arm_is_named_and_then_retried(self):
        """#29: a refused arm used to be recorded as `armed=True` and latched, so
        the position traded through its trigger with nothing working and the
        heartbeat claimed otherwise."""
        stops = self.arm(sym="US.PEPE", qty=100, price=88.0, trigger=78.5, atr=2.0)
        out = self.monitor(stops).poll(NOW)
        ex = out["actions"]["exits"][0]
        self.assertEqual(ex["state"], "REJECTED", out)
        self.assertFalse(ex["armed"])
        self.assertTrue(any("NOT working" in a for a in out["actions"]["alerts"]), out)
        spec = self.book.get("US.PEPE")
        self.assertEqual(spec["rung"], 0, "a refusal must not arm the book")
        self.assertEqual(spec["arm_rejections"], 1)

        out = self.monitor().poll(NOW + dt.timedelta(minutes=2))
        self.assertEqual(out["actions"]["exits"][0]["state"], "REJECTED", out)
        self.assertEqual(self.book.get("US.PEPE")["arm_rejections"], 2,
                         "the second pass must re-attempt, not defer to the latch")

        for i in range(2):
            out = self.monitor().poll(NOW + dt.timedelta(minutes=4 + 2 * i))
        self.assertEqual(out["actions"]["exits"][0]["state"], "ALREADY_TERMINAL", out)
        self.assertTrue(any("NOT working" in a for a in out["actions"]["alerts"]),
                        "an unarmable stop stays visible every pass")

    def test_a_locked_position_is_alerted_not_ignored(self):
        """qty_avbl 0 with no order of ours means something we cannot see is
        working against the position. Placing anyway gets a rejection and leaves
        the stop unarmed with a note in the log — so the human gets an alert."""
        stops = self.arm()
        self.monitor(stops).poll(NOW)
        self.fake.orders_raw = []                 # our order vanishes; lock remains
        self.fake.positions_raw[0]["qty_avbl"] = 0
        out = self.monitor().poll(NOW + dt.timedelta(minutes=2))
        self.assertTrue(any("locked" in a for a in out["actions"]["alerts"]), out)
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"].endswith("input_order")]), 1)

    def test_the_stop_book_forgets_a_position_that_closed_elsewhere(self):
        """Two readings, not one. A position list answered before the fill that
        opened the position is indistinguishable from an exit, and forgetting the
        spec on that single absence would leave a live position with no recorded
        stop while the heartbeat still read OK."""
        stops = self.arm()
        self.monitor(stops).poll(NOW)
        self.fake.positions_raw = []
        out = self.monitor().poll(NOW + dt.timedelta(minutes=2))
        self.assertIn("US.IWM", out["actions"]["notes"][0])
        self.assertEqual(self.book.get("US.IWM")["rung"], 1,
                         "one absence is not a close")
        out = self.monitor().poll(NOW + dt.timedelta(minutes=4))
        self.assertTrue(any("two readings" in n for n in out["actions"]["notes"]), out)
        self.assertEqual(self.book.get("US.IWM")["rung"], 0)


class Ladder(Base):
    def test_the_rung_widens_only_after_the_reconcile_window(self):
        stops = self.arm()
        m = self.monitor(stops)
        m.poll(NOW)
        wait = POL["stop_execution"]["reconcile_pass_seconds"]
        self.fake.mark("US.IWM", 260.0)           # through the trigger, unfilled
        orders = lambda: [c for c in self.fake.calls
                          if c["tool"].endswith("input_order")]
        cancels = lambda: [c for c in self.fake.calls
                           if c["tool"].endswith("cancel_order")]

        out = m.poll(NOW + dt.timedelta(seconds=wait - 5))
        self.assertTrue(any("reconcile window" in n for n in out["actions"]["notes"]), out)
        self.assertEqual(len(cancels()), 0,
                         "escalating inside the latency window cancels a fill in flight")

        out = m.poll(NOW + dt.timedelta(seconds=wait + 5))
        self.assertEqual(len(cancels()), 1)
        self.assertEqual(len(orders()), 1,
                         "the shares are still reserved until the cancel lands")
        self.assertEqual(out["actions"]["exits"][0]["state"], "AWAITING_AGENT")

        self.fake.advance(30)                     # cancel lands, shares unlock
        self.assertEqual(self.fake.positions_raw[0]["qty_avbl"], 20)
        out = m.poll(NOW + dt.timedelta(seconds=wait + 40))
        placed = [c for c in self.fake.calls if c["tool"].endswith("input_order")]
        self.assertEqual(len(placed), 2)
        self.assertLess(float(placed[-1]["args"]["price"]), float(placed[0]["args"]["price"]))
        self.assertEqual(self.book.get("US.IWM")["rung"], 2)

    def test_an_unknown_age_waits_rather_than_escalating(self):
        stops = self.arm()
        self.monitor(stops).poll(NOW)
        self.book.set("US.IWM", rung=1, placed_at=None)
        self.fake.mark("US.IWM", 260.0)
        out = self.monitor().poll(NOW + dt.timedelta(hours=1))
        self.assertTrue(any("reconcile window" in n for n in out["actions"]["notes"]), out)
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"].endswith("cancel_order")]), 0)

    def test_a_spent_ladder_flattens_instead_of_logging_a_shrug(self):
        """`unarmed_trigger_action: flatten` — after the last rung the position is
        exposed with nothing working, which is the one state the policy refuses to
        sit in."""
        stops = self.arm()
        m = self.monitor(stops)
        m.poll(NOW)
        max_rung = POL["stop_execution"]["escalation_max_rungs"]
        self.book.set("US.IWM", rung=max_rung, placed_at=NOW.isoformat())
        self.fake.mark("US.IWM", 250.0)
        out = m.poll(NOW + dt.timedelta(minutes=2))
        self.assertEqual(len(out["actions"]["flattens"]), 1)
        self.assertEqual(ledger.flatten_state(), ledger.FLATTEN_REQUESTED)
        self.assertTrue(any("ladder exhausted" in a for a in out["actions"]["alerts"]))

    def test_the_g18_budget_stops_the_ladder_the_same_way(self):
        stops = self.arm()
        m = self.monitor(stops)
        m.poll(NOW)
        budget = POL["risk"]["stop_loss_budget_max_pct_nav"] / 100.0 * self.ex.state().nav
        self.book.set("US.IWM", rung=1, charged_usd=budget + 1)
        self.fake.mark("US.IWM", 255.0)
        out = m.poll(NOW + dt.timedelta(minutes=2))
        self.assertEqual(len(out["actions"]["flattens"]), 1)
        self.assertTrue(any("G-18" in a for a in out["actions"]["alerts"]))


class Breakers(Base):
    def poll_with_nav(self, nav, prior=(("2026-11-18", 100000.0),), now=NOW):
        for d, v in prior:
            monitor.append_nav(v, dt.date.fromisoformat(d))
        self.fake.balance = nav
        self.fake.hold = 0.0
        self.fake.long_mv = 0.0
        self.fake.positions_raw = []
        return self.monitor().poll(now)

    def test_a_daily_loss_halts_entries_without_selling_the_book(self):
        """HALT_NIGHT means stop adding risk, not realise it. Liquidating on an
        ordinary down day would turn a mark into a loss, pay a fee per leg to do it,
        and let us re-enter the same size tomorrow. The NAV is derived from the
        shipped breaker so the test says "a loss past the daily rung" rather than
        naming a threshold that the policy is allowed to move."""
        daily = float(POL["breakers"]["daily_loss_pct_nav"]["value"])
        out = self.poll_with_nav(100000.0 * (1 - (daily + 0.5) / 100.0))
        self.assertEqual(out["state"], "HALT_NIGHT", out)
        self.assertTrue(any("HALT_NIGHT" in a for a in out["actions"]["alerts"]), out)
        self.assertEqual(out["actions"]["flattens"], [])
        self.assertEqual([c for c in self.fake.calls
                          if c["tool"] in (broker.ORDER_TOOL, broker.CANCEL_TOOL)], [],
                         "a halt must not touch the broker at all")

    def test_the_competition_floor_liquidates(self):
        out = self.poll_with_nav(89000.0)
        self.assertEqual(out["state"], "STOP_COMPETITION")
        self.assertEqual(len(out["actions"]["flattens"]), 1)

    def test_the_weekly_breaker_outranks_the_daily_and_both_are_journaled(self):
        # The reference is above the halt floor's own NAV so that a weekly loss past
        # the rung still sits above $94,000 — otherwise the floor fires first (it is
        # ranked above the weekly breaker) and this ordering would never be visible.
        weekly = float(POL["breakers"]["weekly_loss_pct_nav"]["value"])
        ref = 102000.0
        out = self.poll_with_nav(ref * (1 - (weekly + 0.5) / 100.0),
                                 prior=(("2026-11-18", ref), ("2026-11-16", ref)))
        fired = {f["state"] for f in
                 [r for r in ledger._read(ledger.BREAKER_FILE)]}
        self.assertIn("HALT_NIGHT", fired)
        self.assertIn("HALT_ACK_WEEKLY", fired)
        self.assertTrue(out["state"].startswith("HALT_ACK"), out["state"])

    def test_an_unverifiable_nav_halts_entries_but_keeps_the_exits_alive(self):
        """The failure this ordering is written against: the arithmetic breaks at
        03:00 in a falling tape. No NAV means no sizing and no loss breakers, but a
        stop is a price comparison against a position we already hold — turning the
        data fault into a blind fold is how a bad reading becomes a real loss."""
        self.fake.break_reconciliation = True
        stops = self.arm(trigger=270.0)            # already through the trigger
        out = self.monitor(stops).poll(NOW)
        self.assertEqual(out["state"], "HALT_ACK")
        self.assertTrue(any("NAV unverified" in a for a in out["actions"]["alerts"]), out)
        self.assertIsNone(out["nav"])
        self.assertEqual(len(out["actions"]["exits"]), 1, "the exit still went out")
        self.assertEqual(len([c for c in self.fake.calls
                              if c["tool"].endswith("input_order")]), 1)

    def test_the_peak_is_a_high_water_mark_not_yesterday(self):
        for d, v in (("2026-11-13", 106000.0), ("2026-11-18", 100000.0)):
            monitor.append_nav(v, dt.date.fromisoformat(d))
        refs = monitor.loss_reference(dt.date(2026, 11, 19))
        self.assertEqual(refs["peak"], 106000.0)
        self.assertEqual(refs["nav_start"], 100000.0)
        out = self.poll_with_nav(99000.0)           # -1% day, -6.6% from peak
        self.assertIn("REDUCE_GROSS", {f["state"] for f in out["breakers"]}, out)


class Journal(unittest.TestCase):
    def test_one_nav_row_per_session_however_often_we_poll(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "nav.jsonl")
        for _ in range(6):
            monitor.append_nav(100000.0, dt.date(2026, 11, 19), path=path)
        monitor.append_nav(99000.0, dt.date(2026, 11, 19), path=path)
        rows = ledger._read(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nav"], 99000.0, "the latest reading of the day wins")

    def test_loss_reference_ignores_todays_own_reading(self):
        """Comparing tonight's NAV against a history row written tonight measures
        zero loss forever, which is the quietest possible way to disable G-7."""
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "nav.jsonl")
        monitor.append_nav(100000.0, dt.date(2026, 11, 18), path=path)
        monitor.append_nav(97000.0, dt.date(2026, 11, 19), path=path)
        refs = monitor.loss_reference(dt.date(2026, 11, 19), path=path)
        self.assertEqual(refs["nav_start"], 100000.0)

    def test_week_start_is_this_week_not_last_week(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "nav.jsonl")
        monitor.append_nav(101000.0, dt.date(2026, 11, 13), path=path)   # last Friday
        monitor.append_nav(100000.0, dt.date(2026, 11, 16), path=path)   # this Monday
        monitor.append_nav(99500.0, dt.date(2026, 11, 18), path=path)
        refs = monitor.loss_reference(dt.date(2026, 11, 19), path=path)
        self.assertEqual(refs["week_start"], 100000.0)


class Watchdog(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.hb = os.path.join(self.dir, "heartbeat.json")
        # Restored on teardown: these are module globals, and leaving them pointing
        # at a deleted temp dir makes the next class in the run write its journal
        # somewhere nothing reads.
        for name in ("HEARTBEAT_FILE", "BREAKER_FILE", "ACKS_FILE",
                     "ATTENDANCE_FILE", "ATTENDANCE_LOG"):
            old = getattr(ledger, name)
            self.addCleanup(setattr, ledger, name, old)
        ledger.HEARTBEAT_FILE = self.hb
        ledger.BREAKER_FILE = os.path.join(self.dir, "breakers.jsonl")
        ledger.ACKS_FILE = os.path.join(self.dir, "acks.jsonl")
        ledger.ATTENDANCE_FILE = os.path.join(self.dir, "attendance.json")
        ledger.ATTENDANCE_LOG = os.path.join(self.dir, "attendance.jsonl")
        # These tests ask whether the sentinel is alive. Whether the *machine* will
        # still be awake is a second, independent question — grant its lease so a
        # missing promise is not what every case reports (see test_attendance.py).
        attendance.grant(POL, reason="test lease", spawn=False, now=NOW)

    def _hb(self, age_seconds):
        ts = (NOW - dt.timedelta(seconds=age_seconds)).isoformat()
        with open(self.hb, "w", encoding="utf-8") as fh:
            fh.write('{"ts_sgt": "%s"}' % ts)

    def test_no_heartbeat_at_all_is_stale(self):
        v = monitor.watchdog_verdict(POL, NOW)
        self.assertEqual(v["state"], "STALE")
        self.assertEqual(v["action"], "no_new_orders")

    def test_three_missed_polls_is_stale(self):
        cadence = int(POL["credits"]["monitoring_transport"]
                       ["sentinel_cadence_minutes_option_a"])
        self._hb(3 * cadence * 60 + 60)
        self.assertEqual(monitor.watchdog_verdict(POL, NOW)["state"], "STALE")

    def test_a_recent_heartbeat_is_ok(self):
        self._hb(60)
        self.assertEqual(monitor.watchdog_verdict(POL, NOW)["state"], "OK")

    # The sentinel writes inside a session and nowhere else, so at the open the
    # newest heartbeat is always the previous close. Measured on the wall clock that
    # is 17 hours stale, and on 2026-11-19 the tick fired one second after 22:30 and
    # raised a HALT_ACK (journal/breakers.jsonl) for an outage that never happened.
    def test_a_heartbeat_from_the_previous_session_is_not_stale_at_the_open(self):
        self._stamp(NOW - dt.timedelta(hours=6))            # 17:30 SGT: market shut
        v = monitor.watchdog_verdict(POL, NOW - dt.timedelta(minutes=30))
        self.assertEqual(v["state"], "OK", v)               # 30 min of session time
        self.assertGreater(v["age_seconds"], 5 * 3600)      # wall age says 5.5 h silent
        self.assertLess(v["session_age_seconds"], 3600)

    def test_the_open_grace_is_bounded(self):
        """The gap is excused, the silence is not: three polls of *session* time
        with nothing written is still a dead sentinel, whenever it started."""
        self._stamp(NOW - dt.timedelta(hours=6))
        limit = 3 * 60 * int(POL["credits"]["monitoring_transport"]
                             ["sentinel_cadence_minutes_option_a"])
        v = monitor.watchdog_verdict(POL, NOW)              # 60 min live > 45
        self.assertEqual(v["state"], "STALE", v)
        self.assertGreater(v["session_age_seconds"], limit)

    def test_the_watchdog_does_not_halt_the_first_poll_of_a_session(self):
        """The verdict is only worth reading because of what it writes: a halt here
        would block every entry planned for the night."""
        self._stamp(NOW - dt.timedelta(hours=6))
        out = monitor.watchdog_halt(POL, NOW - dt.timedelta(minutes=30))
        self.assertFalse(out["halted"], out)
        self.assertEqual(ledger.breaker_rows(), [])

    def test_session_time_only_counts_the_sessions_it_crosses(self):
        then = NOW - dt.timedelta(hours=6)
        self.assertEqual(monitor.session_seconds_since(POL, then, then), 0.0)
        # 17:30 -> 23:30 SGT is six hours of clock and one hour of tape.
        self.assertAlmostEqual(monitor.session_seconds_since(POL, then, NOW), 3600.0,
                               delta=0.5)
        # A heartbeat from before the competition started has no session time to
        # hide behind; the walk must still call it stale rather than empty.
        self.assertGreater(
            monitor.session_seconds_since(POL, NOW - dt.timedelta(days=365), NOW), 0.0)

    def test_the_heartbeat_is_written_even_when_nothing_happened(self):
        ex, fake, d = make_executor(POL, now=NOW)
        ex._now = NOW
        monitor.Monitor(ex, POL, stops={}, book=monitor.StopBook(
            os.path.join(d, "stops.json"))).poll(NOW)
        # `make_executor` moves the journal globals into its own tmp dir, so the
        # lease granted above is no longer where the watchdog reads it — and a
        # heartbeat without a readable promise is UNATTENDED, not OK.
        attendance.grant(POL, reason="test lease", spawn=False, now=NOW)
        self.assertTrue(os.path.exists(ledger.HEARTBEAT_FILE))
        out = monitor.watchdog_verdict(POL, NOW + dt.timedelta(minutes=1))
        self.assertEqual(out["state"], "OK")

    def _stamp(self, when):
        with open(self.hb, "w", encoding="utf-8") as fh:
            fh.write('{"ts_sgt": "%s"}' % when.isoformat())

    def _stale(self):
        cadence = int(POL["credits"]["monitoring_transport"]
                      ["sentinel_cadence_minutes_option_a"])
        self._hb(3 * cadence * 60 + 60)

    # FR-7's second half. Saying "stale" into a log is not a control: the halt has
    # to land in the journal the next plan reads, or a dead sentinel costs one poll
    # of inattention instead of costing the night.
    def test_a_stale_sentinel_halts_entries_by_rule(self):
        self._stale()
        out = monitor.watchdog_halt(POL, NOW)
        self.assertTrue(out["halted"], out)
        self.assertEqual([r["state"] for r in ledger.breaker_rows()], ["HALT_ACK"])
        hal = gate.halt_active(POL, NOW)
        self.assertTrue(hal and hal["blocks"], hal)

    def test_a_fresh_heartbeat_halts_nothing(self):
        self._hb(60)
        out = monitor.watchdog_halt(POL, NOW)
        self.assertFalse(out["halted"], out)
        self.assertEqual(ledger.breaker_rows(), [])

    # The watchdog has its own cron and runs every ~20 min, so one dead scheduler
    # would otherwise write ~20 incidents a night and the journal would read as a
    # strategy in crisis rather than a machine that stopped phoning home.
    def test_the_same_outage_halts_once_not_every_tick(self):
        self._stale()
        monitor.watchdog_halt(POL, NOW)
        again = monitor.watchdog_halt(POL, NOW + dt.timedelta(minutes=20))
        self.assertFalse(again["halted"], again)
        self.assertIn("already", str(again.get("already", "")), again)
        self.assertEqual(len(ledger.breaker_rows()), 1)

    def test_a_sentinel_that_resumed_and_died_again_halts_again(self):
        self._stale()
        monitor.watchdog_halt(POL, NOW)
        later = NOW + dt.timedelta(minutes=5)
        self._stamp(later)                                  # scheduler came back
        self.assertTrue(os.path.exists(ledger.HEARTBEAT_FILE))
        again = monitor.watchdog_halt(POL, later + dt.timedelta(minutes=46))
        self.assertTrue(again["halted"], again)
        self.assertEqual(len(ledger.breaker_rows()), 2)

    def test_a_human_ack_clears_the_watchdog_halt(self):
        self._stale()
        monitor.watchdog_halt(POL, NOW)
        # An ack clears a halt only by being stamped AFTER it, so the stamp is the
        # mechanism, not metadata: without it every halt would be permanent.
        ledger.record_ack("HALT_ACK", "read the incident, scheduler restarted")
        ack = ledger.acks()[0]
        self.assertIn("ts_sgt", ack)
        hal = gate.halt_active(POL, NOW, ack_records=[
            dict(ack, ts_sgt=(NOW + dt.timedelta(minutes=1)).isoformat())])
        self.assertIsNone(hal)

    def test_an_ack_stamped_before_the_halt_does_not_clear_it(self):
        self._stale()
        monitor.watchdog_halt(POL, NOW)
        hal = gate.halt_active(POL, NOW, ack_records=[
            {"kind": "HALT_ACK", "ts_sgt": (NOW - dt.timedelta(minutes=1)).isoformat()}])
        self.assertTrue(hal and hal["blocks"], hal)

    # The halt made this branch load-bearing. While the watchdog only printed, a
    # tick on a Saturday was harmless; now it would write an unacked HALT_ACK and
    # block entries on the NEXT real trading night — a self-inflicted outage that
    # reads exactly like a real one.
    def test_a_tick_when_no_session_is_open_journaled_nothing(self):
        self._stale()                                   # last heartbeat is old
        for label, when in (("Saturday night", dt.datetime(2026, 11, 21, 23, 30, tzinfo=SGT)),
                            ("Thanksgiving", dt.datetime(2026, 11, 26, 23, 30, tzinfo=SGT)),
                            ("midday SGT", dt.datetime(2026, 11, 19, 12, 0, tzinfo=SGT))):
            v = monitor.watchdog_halt(POL, when)
            self.assertEqual(v["state"], monitor.NOT_MONITORING, label)
            self.assertFalse(v["halted"], label)
        self.assertEqual(ledger.breaker_rows(), [], "a closed market is not an incident")

    def test_the_half_session_stops_being_watchable_at_its_early_close(self):
        """Nov 27 closes 13:00 ET = 02:00 SGT. Watching to 05:00 would treat a
        closed tape as live for three hours."""
        live = dt.datetime(2026, 11, 28, 1, 30, tzinfo=SGT)
        after = dt.datetime(2026, 11, 28, 2, 30, tzinfo=SGT)
        self.assertTrue(monitor.session_is_live(POL, live))
        self.assertFalse(monitor.session_is_live(POL, after))
        self._stamp(live - dt.timedelta(hours=2))
        self.assertEqual(monitor.watchdog_halt(POL, after)["state"], monitor.NOT_MONITORING)

    def test_a_live_session_with_a_dead_sentinel_still_halts(self):
        self._stale()
        self.assertTrue(monitor.session_is_live(POL, NOW), NOW)
        self.assertTrue(monitor.watchdog_halt(POL, NOW)["halted"])


class NavBaseline(Base):
    """The loss breakers are ratios, and a ratio against nothing is not a guardrail.

    `journal/nav_history.jsonl` is written by the sentinel, not by a human: on the
    first session it is empty. Hand-writing a NAV row would put an invented number
    into the file every later percentage is measured against, so the fallback is the
    policy's own measured freeze value (`meta.account_nav_at_freeze`) — which makes
    G-7/G-8/G-9 live on night one of a seven-session window rather than night two.
    """

    def test_the_first_session_measures_loss_against_the_frozen_baseline(self):
        self.assertEqual(monitor.nav_rows(), [])
        out = self.monitor(self.arm()).poll(NOW)
        self.assertFalse(any("no nav history" in a for a in out["actions"]["alerts"]),
                         out)
        self.assertNotEqual(out["state"], "HALT_ACK", out)
        self.assertEqual(out["breakers"][0]["state"], "OK", out)

    def test_the_poll_writes_the_series_tomorrow_will_read(self):
        self.monitor(self.arm()).poll(NOW)
        rows = monitor.nav_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["trading_date"], str(tz.trading_date_of(NOW)))
        self.assertAlmostEqual(rows[0]["nav"], float(self.fake._cash()["data"]["total_asset"]),
                               places=2)
        # Idempotent per session: the sentinel runs every few minutes, and without
        # the dedupe `peak` would become "highest NAV since the last poll".
        self.monitor().poll(NOW + dt.timedelta(minutes=5))
        self.assertEqual(len(monitor.nav_rows()), 1, monitor.nav_rows())


class CatalystProducer(unittest.TestCase):
    """PX-6's producer, tested against the reply shape the tool *documents*.

    This envelope has never asked the calendar for anything, so unlike the kline nesting
    (which §15.5 F9 measured at the cost of a live round trip) the shape here is an
    assumption. These tests therefore pin the plumbing around the assumption rather than
    the assumption itself: a reply shaped differently must end as a visible gap on the
    page, not as a crash inside a sealed-plan pass.
    """

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="qoder-catalysts-")
        self.path = os.path.join(self.dir, "catalysts.jsonl")
        self.now = dt.datetime(2026, 11, 20, 6, 0, tzinfo=SGT)

    def event(self, **kw):
        base = {"unique_id": "ev-1", "event_text": "CPI y/y", "country": "US",
                "currency": "USD", "unit": "%", "star": 3, "predictive": "2.6",
                "previous": "2.5", "event_time": 1795224600}   # 2026-11-20 20:30 ET
        base.update(kw)
        return base

    def stored(self):
        return ledger._read(self.path)

    def test_the_event_list_is_found_wherever_the_reply_puts_it(self):
        for reply in ({"data": {"list": [self.event()]}},
                      {"data": {"calendar_list": [self.event()]}},
                      {"ret_code": 0, "data": {"inner": {"rows": [[self.event()]]}}},
                      [self.event()]):
            self.assertEqual(len(monitor.calendar_rows(reply)), 1, reply)

    def test_an_unfamiliar_shape_is_an_empty_list_not_a_crash(self):
        # Two ways this fails in the field: the events moved but the field was renamed, or
        # the tool answered with an error payload. Both must reach the caller as "nothing
        # found", which `cmd_catalysts` then escalates instead of journalling a quiet tape.
        self.assertEqual(monitor.calendar_rows(
            {"data": {"list": [{"name": "CPI", "id": 7}]}}), [])
        self.assertEqual(monitor.calendar_rows({"data": {"list": []}}), [])
        self.assertEqual(monitor.calendar_rows(None), [])

    def test_one_row_per_event_carrying_the_platforms_own_fields(self):
        n = monitor.record_catalysts([self.event(),
                                      self.event(unique_id="ev-2", event_text="Retail sales",
                                                 star=1)],
                                     "20261120", now=self.now, path=self.path)
        self.assertEqual(n, 2)
        rows = self.stored()
        self.assertEqual([r["event_text"] for r in rows], ["CPI y/y", "Retail sales"])
        self.assertEqual(rows[0]["star"], 3)
        self.assertEqual(rows[0]["predictive"], "2.6", "consensus stays the platform's string")
        self.assertEqual(rows[0]["source"], broker.CALENDAR_TOOL)
        # The request format is yyyyMMdd; the journal must not be, or P6's "still ahead"
        # filter compares a compact date against an ISO one and every past print qualifies.
        self.assertEqual(rows[0]["event_day"], "2026-11-20")

    def test_event_time_is_seconds_and_the_sgt_rendering_is_a_copy_not_a_rezone(self):
        # The kline reply used epoch *milliseconds* (§15.3); reading that convention onto
        # this one prints 1970 and would put every catalyst in the past.
        monitor.record_catalysts([self.event()], "20261120", now=self.now, path=self.path)
        row = self.stored()[0]
        self.assertEqual(row["event_time"], 1795224600)
        self.assertEqual(row["event_sgt"], "2026-11-21T09:30:00+08:00")
        self.assertEqual(tz.to_sgt(
            dt.datetime.fromtimestamp(1795224600, tz=dt.timezone.utc)).isoformat(),
            row["event_sgt"])

    def test_a_re_fetch_of_the_same_event_does_not_duplicate_it(self):
        monitor.record_catalysts([self.event()], "20261120", now=self.now, path=self.path)
        monitor.record_catalysts([self.event()], "20261120",
                                 now=self.now + dt.timedelta(hours=9), path=self.path)
        rows = self.stored()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["fetched_sgt"],
                         (self.now + dt.timedelta(hours=9)).isoformat())

    def test_the_request_format_and_the_journal_format_name_the_same_event(self):
        # The tool is asked with `20261120` and the row is keyed on `2026-11-20`. Without
        # normalising in the digest too, an un-id'd event doubles every re-fetch.
        monitor.record_catalysts([self.event(unique_id=None)], "20261120",
                                 now=self.now, path=self.path)
        monitor.record_catalysts([self.event(unique_id=None)], "2026-11-20",
                                 now=self.now, path=self.path)
        self.assertEqual(len(self.stored()), 1, self.stored())

    def test_a_consensus_revision_overwrites_instead_of_becoming_a_second_event(self):
        # The id is absent in this branch, so identity is (day, text, country) and the
        # digest deliberately excludes `predictive`: 2.6 -> 2.7 is the same print.
        monitor.record_catalysts([self.event(unique_id=None, predictive="2.6")],
                                 "20261120", now=self.now, path=self.path)
        monitor.record_catalysts([self.event(unique_id=None, predictive="2.7")],
                                 "20261120", now=self.now, path=self.path)
        rows = self.stored()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["predictive"], "2.7", "the newer consensus wins")

    def test_two_events_on_the_same_day_stay_two_rows(self):
        monitor.record_catalysts([self.event(unique_id="a"), self.event(unique_id="b")],
                                 "20261120", now=self.now, path=self.path)
        self.assertEqual(len(self.stored()), 2)

    def test_a_field_the_reply_omitted_stays_absent(self):
        # DR-31: the panel renders a missing consensus as a gap. A `""` written here would
        # read as "the platform says the consensus is nothing".
        monitor.record_catalysts([self.event(previous=None, predictive=None)],
                                 "20261120", now=self.now, path=self.path)
        row = self.stored()[0]
        self.assertNotIn("previous", row)
        self.assertNotIn("predictive", row)

    def test_a_quiet_day_writes_no_file(self):
        self.assertEqual(monitor.record_catalysts([], "20261120", now=self.now,
                                                  path=self.path), 0)
        self.assertFalse(os.path.exists(self.path))

    def test_the_run_record_keeps_quiet_apart_from_never_asked(self):
        # DR-42 needs these two states to be different on the page, and the only evidence
        # for "asked and quiet" is this file — an absent catalysts.jsonl proves nothing.
        meta = monitor.record_catalyst_run(["2026-11-20", "2026-11-23"],
                                           {"2026-11-20": 0, "2026-11-23": 0},
                                           now=self.now,
                                           path=os.path.join(self.dir, "meta.json"))
        self.assertEqual(meta["events_total"], 0)
        self.assertEqual(meta["dates"], ["2026-11-20", "2026-11-23"])
        self.assertEqual(meta["last_fetch_sgt"], self.now.isoformat())

    def test_the_window_ahead_excludes_closed_days_and_starts_tonight(self):
        days = monitor.upcoming_sessions(POL, now=dt.datetime(2026, 11, 19, 21, 15, tzinfo=SGT))
        self.assertEqual([str(d) for d in days],
                         ["2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24",
                          "2026-11-25", "2026-11-27"],
                         "nov26 is under policy.window.closed, and the labels are the source")


if __name__ == "__main__":
    unittest.main(verbosity=2)
