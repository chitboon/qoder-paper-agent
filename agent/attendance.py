"""The watcher's attendance lease — `journal/attendance.json`.

A position on this account is protected by exactly one thing: a process that is
alive and polling. §15.5 F1 and §15.7 T-2 settled that — `sim_trade_input_order`
accepts `order_type` 1 only, the market type is refused by the broker, and
conditional/trailing orders exist solely on live-account endpoints — so there is
no resting stop the platform would honour if we stopped running.

The heartbeat the watchdog reads proves the sentinel was alive a few minutes ago.
It cannot prove the machine will still be awake at 05:00 when the session closes,
and that is the question an entry actually depends on. So the lease is an explicit,
human-granted promise covering the whole session, and `sleephold` makes the promise
true by asking macOS not to idle-sleep for exactly that many seconds.

Two properties matter for the guardrail:

* **Only a human grants it.** No automation may extend its own permission to trade,
  so an agent that wants to place an order has to ask, and the ask is journaled.
* **It fails closed.** No lease, or a lease that stops short of the close, and
  `execute` refuses entries. Exits and flatten are never refused for attendance —
  leaving a position unattended is bad, but refusing to close one is worse.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import signal
import subprocess
from typing import Any, Dict, Optional

from . import ledger, tz

# The hold has to outlast the session, not just reach it: the closing flatten and
# the morning brief are part of the same promise.
GRACE_MINUTES = 30

CAFFEINATE = "/usr/bin/caffeinate"


def lease_path(path: Optional[str] = None) -> str:
    # Resolved at call time, like bars_path(), so a test can rebind
    # ledger.ATTENDANCE_FILE and point the lease somewhere else.
    return path or ledger.ATTENDANCE_FILE


def read(path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    p = lease_path(path)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def session_close(policy: Dict[str, Any],
                  now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    """The SGT instant this moment's US session ends, or None if no session is
    scheduled on the date the moment belongs to.

    Imported lazily because `monitor` reads the lease to decide whether it is
    watching a market it can no longer protect, and a module cycle at import time
    would be the one thing that could not be fixed by reading the code carefully.
    """
    from . import monitor

    now = tz.to_sgt(now or dt.datetime.now(tz.SGT))
    td = tz.et_date_of(now)
    if td not in monitor.trading_calendar(policy):
        return None
    close_et = tz.half_session_close(td, policy["window"].get("half_sessions"))
    return tz.session_bounds(td, close_et=close_et)[1]


def required_until(policy: Dict[str, Any],
                   now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    close = session_close(policy, now)
    if close is None:
        return None
    return close + dt.timedelta(minutes=GRACE_MINUTES)


def covers(policy: Dict[str, Any], path: Optional[str] = None,
           now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Is the machine promised awake past the end of this session?"""
    now = tz.to_sgt(now or dt.datetime.now(tz.SGT))
    need = required_until(policy, now)
    if need is None:
        return {"covered": True, "why": "no session is scheduled on this date",
                "lease": None, "until": None}
    lease = read(path)
    if not lease:
        return {"covered": False,
                "why": "no attendance lease on disk; the session closes at %s SGT "
                       "and nothing has promised the machine is awake then"
                       % need.strftime("%Y-%m-%d %H:%M"),
                "lease": None, "until": None}
    until = dt.datetime.fromisoformat(lease["covers_until"])
    ok = until >= need
    return {"covered": ok,
            "why": ("lease runs to %s SGT, past the %s SGT close + %d min grace"
                    % (until.strftime("%H:%M"), need.strftime("%d %b %H:%M"),
                       GRACE_MINUTES)) if ok else
                   ("lease stops at %s SGT, before this session needs it (%s SGT)"
                    % (until.strftime("%Y-%m-%d %H:%M"), need.strftime("%Y-%m-%d %H:%M"))),
            "lease": lease, "until": until.isoformat()}


def _terminate(old: Dict[str, Any]) -> Optional[str]:
    """Stop the hold we started, never a hold we did not start.

    `ps -o comm=` prints the executable PATH (`/usr/bin/caffeinate`), while the
    bare name appears when it was launched by name, so the comparison is on the
    basename — matching the whole string would read a live hold as a foreign
    process, leave it running past the close it was bounded to, and re-granting
    would stack assertions instead of replacing one.
    """
    pid = old.get("caffeinate_pid")
    if not pid:
        return None
    try:
        who = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "comm="],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "pid %s could not be checked; no signal was sent" % pid
    if not who:
        return None                                  # already exited; nothing to stop
    if os.path.basename(who) != "caffeinate":
        return "left pid %s alone (it is %r, not caffeinate)" % (pid, who)
    try:
        os.kill(int(pid), signal.SIGTERM)
    except (OSError, ValueError):
        return "pid %s was already gone" % pid
    return None


def grant(policy: Dict[str, Any], minutes: Optional[int] = None, reason: str = "",
          spawn: bool = True, path: Optional[str] = None,
          now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Promise the machine stays awake, and ask macOS to keep that promise.

    `minutes` is capped at the session's own need: a lease for a week would outlive
    the session it protects and read as a claim that nothing ever needs re-checking.
    """
    now = tz.to_sgt(now or dt.datetime.now(tz.SGT))
    need = required_until(policy, now)
    if need is None:
        raise ValueError("no US session is scheduled on %s — there is nothing to "
                         "be present for" % tz.et_date_of(now))
    need_seconds = max(60, int(math.ceil((need - now).total_seconds())))
    # ceil, not int. The truncation was a gate that could not be passed: `until` is
    # capped to `need` and `covers` requires `until >= need`, so a grant landing a
    # fraction of a second off a whole second — which is every grant — produced a
    # lease that failed its own check and entries stayed refused forever.
    # `minutes` may only shorten the promise, never stretch it past the session:
    # a lease for a week would outlive the thing it is supposed to prove.
    seconds = need_seconds if minutes is None else \
        max(60, min(int(minutes) * 60, need_seconds))
    until = now + dt.timedelta(seconds=seconds)
    if until > need:
        until = need

    old = read(path)
    note = _terminate(old) if old else None

    pid = None
    if spawn:
        args = [CAFFEINATE, "-i", "-s", "-t", str(seconds)]
        pid = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL).pid
    rec = {"granted_at": now.isoformat(), "covers_until": until.isoformat(),
           "seconds": seconds, "caffeinate_pid": pid, "reason": reason,
           "session_close": need.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
           "replaced": note}
    p = lease_path(path)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True, default=str)
    os.replace(tmp, p)
    _append_ledger(rec)
    return rec


def _append_ledger(rec: Dict[str, Any]) -> None:
    ledger._append(ledger.ATTENDANCE_LOG, {"state": "LEASE_GRANTED", **rec})


def power_note() -> str:
    """What macOS says about the lid and the plug, for the human running this.

    `caffeinate -i` refuses *idle* sleep. It does not refuse clamshell sleep, and
    no unprivileged command can — so a closed lid still stops the watcher, and the
    operator has to be told that rather than reassured.
    """
    try:
        out = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return "power state unreadable on this host"
    first = (out.splitlines() or [""])[0].strip()
    return first or "power state unreadable on this host"
