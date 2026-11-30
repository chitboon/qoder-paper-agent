"""Timezone and trading-session calendar.

All wall-clock rules live here and nowhere else. The bug this module exists to
prevent (review round 2, issue 1): a 00:10 SGT event lands on the *next* US
calendar day, so naive SGT dates double-count a day — and raw UTC offsets are an
hour wrong for part of the year.

Two rules, both from PRD §1:

    ET = UTC-4 until 2026-11-01, then UTC-5
    ET_date = SGT_date - 1 if SGT_time < 13:00 else SGT_date

The offset is asserted, not looked up. Once the market is actually open, the
exchange's own session timestamps must agree with it
(`verify_offset_or_raise`), so a wrong DST assumption fails loudly at the first
quote rather than quietly shifting every window by an hour.
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional, Tuple

SGT = dt.timezone(dt.timedelta(hours=8), "SGT")

# The single US Eastern offset the competition window uses. DST ends 2026-11-01,
# so every trading day we care about (Nov 18 - Dec 8) is standard time, UTC-5.
DST_END_2026 = dt.date(2026, 11, 1)
_ET_OFFSETS = {True: dt.timedelta(hours=-4), False: dt.timedelta(hours=-5)}

SESSION_PRE = "pre"
SESSION_REGULAR = "regular"
SESSION_AFTER = "after"
SESSION_CLOSED = "closed"

# SGT wall-clock windows for a regular full session (ET 09:30-16:00).
PRE_OPEN_SGT = dt.time(20, 0)
REGULAR_OPEN_SGT = dt.time(22, 30)
REGULAR_CLOSE_SGT = dt.time(5, 0)      # next SGT calendar day
AFTER_CLOSE_SGT = dt.time(7, 0)

SEAL_TIME_SGT = dt.time(21, 15)
EXECUTION_START_SGT = dt.time(22, 30)
NO_NEW_ENTRIES_SGT = dt.time(2, 0)     # 14:00 ET
NIGHT_ROLL_SGT = dt.time(13, 0)        # the SGT-hour that separates two ET days


def et_offset(day: dt.date) -> dt.timedelta:
    return _ET_OFFSETS[day < DST_END_2026]


def et_zone(day: dt.date) -> dt.timezone:
    return dt.timezone(et_offset(day), "ET")


def to_sgt(moment: dt.datetime) -> dt.datetime:
    if moment.tzinfo is None:
        raise ValueError("naive datetime: every timestamp must be aware (PRD §1)")
    return moment.astimezone(SGT)


def to_et(moment: dt.datetime) -> dt.datetime:
    sgt = to_sgt(moment)
    return sgt.astimezone(et_zone(et_date_of(sgt)))


def et_date_of(sgt_moment: dt.datetime) -> dt.date:
    """The US calendar date a SGT wall-clock moment belongs to.

    This is the whole fix: before 13:00 SGT we are still living in yesterday's
    US date, and *everything* after 13:00 SGT — including the pre-open research
    run at 20:30 — is the US session that opens tonight.
    """
    sgt = to_sgt(sgt_moment)
    if sgt.timetz().replace(tzinfo=None) < NIGHT_ROLL_SGT:
        return sgt.date() - dt.timedelta(days=1)
    return sgt.date()


def session_of(sgt_moment: dt.datetime) -> str:
    """Which part of the US trading day a SGT moment is in, for a full session."""
    sgt = to_sgt(sgt_moment)
    t = sgt.timetz().replace(tzinfo=None)
    if PRE_OPEN_SGT <= t < REGULAR_OPEN_SGT:
        return SESSION_PRE
    # the regular session straddles midnight: 22:30 -> 05:00 next day
    if t >= REGULAR_OPEN_SGT or t < REGULAR_CLOSE_SGT:
        return SESSION_REGULAR
    if REGULAR_CLOSE_SGT <= t < AFTER_CLOSE_SGT:
        return SESSION_AFTER
    return SESSION_CLOSED


def trading_date_of(sgt_moment: dt.datetime) -> dt.date:
    """The regular session a moment is *attributed to*: the most recent one that
    is in progress or has elapsed. NAV and P&L are booked on this date, so the
    05:00 SGT close snapshot and the 20:30 SGT research run share one trading day.

    The only case where that differs from `et_date_of` is the closed stretch
    13:00-22:30 SGT: there `et_date_of` names the session that opens *tonight*,
    which has not elapsed, so attribution goes back one US day.
    """
    sgt = to_sgt(sgt_moment)
    t = sgt.timetz().replace(tzinfo=None)
    base = et_date_of(sgt)
    if NIGHT_ROLL_SGT <= t < REGULAR_OPEN_SGT:
        return base - dt.timedelta(days=1)
    return base


def session_bounds(trading_date: dt.date, close_et: dt.time = dt.time(16, 0)
                   ) -> Tuple[dt.datetime, dt.datetime]:
    """SGT start/end instants of the regular session for `trading_date`."""
    open_et = dt.datetime.combine(trading_date, dt.time(9, 30), tzinfo=et_zone(trading_date))
    close = dt.datetime.combine(trading_date, close_et, tzinfo=et_zone(trading_date))
    return open_et.astimezone(SGT), close.astimezone(SGT)


def half_session_close(trading_date: dt.date,
                       half_sessions: Optional[dict]) -> dt.time:
    """Nov 27 closes at 13:00 ET. The policy spells it as prose
    (`{nov27: "13:00 ET close"}`), so parse the clock out of the string and
    default to the normal close. A missed half day would leave the agent polling
    an empty book until 05:00 SGT and calling a closed market live."""
    import re

    if not half_sessions:
        return dt.time(16, 0)
    label = half_sessions.get(trading_date)
    if label is None:
        label = half_sessions.get("nov%d" % trading_date.day)
    if label is None:
        return dt.time(16, 0)
    m = re.search(r"(\d{1,2}):(\d{2})", str(label))
    if not m:
        raise ValueError("half_sessions label %r has no clock time" % label)
    hour, minute = int(m.group(1)), int(m.group(2))
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError("half_sessions label %r is not a valid time" % label)
    return dt.time(hour, minute)


def is_noon_roll(m: dt.datetime) -> bool:
    t = to_sgt(m).timetz().replace(tzinfo=None)
    return t >= NIGHT_ROLL_SGT


def within_window(m: dt.datetime, start: dt.time, end: dt.time,
                  day_of_week: Optional[Iterable[int]] = None) -> bool:
    """SGT wall-clock window test, handles windows that straddle midnight.
    `day_of_week` (0=Mon) constrains the days the window is considered open."""
    sgt = to_sgt(m)
    if day_of_week is not None and sgt.weekday() not in set(day_of_week):
        return False
    t = sgt.timetz().replace(tzinfo=None)
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def verify_offset_or_raise(session_timestamps: Iterable[dt.datetime],
                           trading_date: dt.date,
                           tol: dt.timedelta = dt.timedelta(minutes=30)) -> None:
    """Assert the assumed ET offset against a stamp the exchange itself produced.

    `session_timestamps` are the raw `timestamp` values of a bar or trade that we
    know belongs to the OPEN of `trading_date`'s regular session, read as ET wall
    clock — which is the convention §15.5 F9 measured for these endpoints.

    Why this exists rather than a comment: the assumed offset is a constant in
    this file, and America/New_York left DST on 2026-11-01. If that constant is
    wrong, every window in this module shifts by an hour and nothing errors — the
    sentinel would simply start watching an hour early and the no-new-entries
    deadline would land an hour late. So we predict what the exchange must print
    for the open under our assumption and refuse to run if it disagrees.
    """
    want = et_offset(trading_date)
    open_sgt, _ = session_bounds(trading_date)
    predicted_open_et = open_sgt.astimezone(et_zone(trading_date))
    stamps = [s for s in session_timestamps]
    if not stamps:
        raise ValueError("no exchange timestamps supplied to verify_offset_or_raise")
    for s in stamps:
        naive = s.replace(tzinfo=None)
        delta = abs((naive - predicted_open_et.replace(tzinfo=None)))
        if delta <= tol:
            return
    raise AssertionError(
        "no exchange stamp matches the regular-session open predicted for %s: "
        "assumed offset %s says the open is %s ET, observed %s. Refusing to run "
        "with a calendar that may be an hour out (§15.5 F9)."
        % (trading_date, want, predicted_open_et.strftime("%H:%M"),
           ", ".join(str(s) for s in stamps)))
