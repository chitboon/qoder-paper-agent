"""The overnight watcher: breakers, synthetic stops, and the failure to do either.

Runs on a cadence (every few minutes while the US session is open) and does one
pass per invocation, because under the agent-as-transport architecture each pass
is itself an agent run. State that must survive between passes lives in
`journal/`, never in a variable.

Three hazards this module is written against, all measured rather than imagined:

  *The stop that looks armed and is not.* There is no server-side stop order, so
   an armed stop is a resting limit we placed minutes ago. If that order dies —
   cancelled, rejected, or filled at another rung — and the position is still
   open, we are naked with a dashboard that says otherwise. Every pass therefore
   re-derives "is there a live exit for this position" from the broker's own
   order book, not from our notes.

  *The breaker that cannot see the loss.* G-7/G-8 need a NAV that reflects open
   positions. §15.7 T-1 verified `total_asset` carries live marks, so intraday
   drawdown is real; but a NAV we cannot verify is not a small print problem, it
   is `fail_closed.on_unverified_nav: no_new_orders`.

  *The rung ladder that runs out.* `escalation_max_rungs` is the control on
   distance-to-touch once market orders stopped existing (T-2). When the ladder
   is spent and the position is still open, the only remaining action is
   `unarmed_trigger_action: flatten` — not a warning.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import broker, executor, gate, identity, ledger, tz

def _j(name: str) -> str:
    """Journal path, resolved when called.

    The directory is a module global that a relocated deployment (or a test)
    reassigns after import; a default argument would have frozen the old value at
    definition time and quietly written into the repo journal during tests."""
    return os.path.join(ledger.JOURNAL_DIR, name)


# ------------------------------------------------------------------ stop book

class StopBook:
    """Per-position synthetic stop state, persisted between passes."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or _j("stops.json")
        # Read back through self.path: a default-constructed book is the production
        # path, and testing the unset `path` argument here made a sentinel that was
        # started without an explicit book forget every rung already resting.
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as fh:
                self.data = json.load(fh)
        else:
            self.data = {}

    def get(self, symbol: str) -> Dict[str, Any]:
        return self.data.get(symbol, {"rung": 0, "trigger": None, "atr_pct": None,
                                      "side": 2, "charged_usd": 0.0, "live_order": None})

    def set(self, symbol: str, **kw: Any) -> None:
        cur = self.get(symbol)
        cur.update(kw)
        self.data[symbol] = cur
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1, sort_keys=True)
        os.replace(tmp, self.path)

    def drop(self, symbol: str) -> None:
        if symbol in self.data:
            del self.data[symbol]
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=1, sort_keys=True)
            os.replace(tmp, self.path)


def alert(kind: str, detail: Dict[str, Any], path: Optional[str] = None) -> None:
    path = path or _j("alerts.jsonl")
    """Anything the human must see in the morning brief, whether or not a chat
    message was deliverable at 03:00 SGT (§15.5 F8: notifications are not proven)."""
    ledger._append(path, {"kind": kind, **detail})


# ------------------------------------------------------------------ NAV history

def append_nav(nav: float, trading_date: dt.date, note: str = "",
               path: Optional[str] = None,
               ts: Optional[dt.datetime] = None) -> None:
    path = path or _j("nav_history.jsonl")
    """One row per US session, keyed by trading_date rather than the SGT clock.

    Idempotent per date because the sentinel runs every few minutes; without the
    dedupe, `peak` would become "highest NAV since the last poll" and G-9 would
    never fire (PRD §1's date-attribution rule applied to our own journal).
    """
    rows = [r for r in ledger._read(path) if r.get("trading_date") != str(trading_date)]
    rows.append({"trading_date": str(trading_date), "nav": float(nav),
                 "note": note,
                 "ts_sgt": (ts or dt.datetime.now(tz.SGT)).isoformat()})
    rows.sort(key=lambda r: r["trading_date"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        # JSONL, one row per line — `ledger._read` is a line reader, and a pretty
        # printed array here parses as garbage on the next poll.
        fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, path)


def nav_rows(path: Optional[str] = None) -> List[Dict[str, Any]]:
    path = path or _j("nav_history.jsonl")
    return ledger._read(path)


# ------------------------------------------------------------------- holdings
#
# The account has always known what it holds — `AccountState.positions` is read on
# every pass and `Monitor` builds a held-map from it — but nothing persisted it, so
# the brief could say gross was 12.4% and not of what (DASHBOARD.md D-3).

def held_rows(positions: Optional[List[Dict[str, Any]]],
              nav: Optional[float] = None) -> List[Dict[str, Any]]:
    """Normalise the broker's position rows into what the brief shows.

    `unrealized_usd` is **computed from cost x mark**, never read from the broker's
    `profit` field: that field is null on a flat account (§15.3) and its marking basis
    was only partly settled (§15.7 T-1). A figure we derive is one we can explain; a
    figure we copy is indefensible the moment it disagrees with the mark.

    Absent inputs stay `None`. An unmeasured holding rendered as a flat one is the
    difference between a visible gap and a quiet lie (DR-18/DAC-8).
    """
    rows: List[Dict[str, Any]] = []
    for p in positions or ():
        if not isinstance(p, dict):
            continue
        sym = ledger.norm_symbol(p.get("code") or p.get("symbol")
                                 or p.get("stock_code"))
        if not sym:
            continue
        qty = identity._num(p, "qty", "total_qty")
        avbl = identity._num(p, "qty_avbl", "available_qty")
        cost = identity._num(p, "cost_price", "avg_price", "avg_cost_price",
                             "open_price")
        # `nominal_price` is the mark on this endpoint (§15.7), and deliberately does
        # NOT appear in the cost list above: reading a mark as a basis would fabricate
        # a flat position out of a live one.
        mark = identity._num(p, "cur_price", "nominal_price", "last_price", "price")
        mv = identity._num(p, "mv", "market_val", "position_amount")
        if mv is None and qty is not None and mark is not None:
            mv = qty * mark
        unreal = unreal_pct = None
        if None not in (qty, cost, mark) and cost:
            unreal = round(qty * (mark - cost), 4)
            unreal_pct = round(100.0 * (mark - cost) / cost, 4)
        rows.append({"symbol": sym, "qty": qty, "qty_avbl": avbl,
                     "cost_price": cost, "cur_price": mark,
                     "mv": round(mv, 4) if mv is not None else None,
                     "weight_pct": (round(100.0 * mv / nav, 4)
                                    if (mv is not None and nav) else None),
                     "unrealized_usd": unreal, "unrealized_pct": unreal_pct,
                     # A row the broker gave us but we cannot price is still a row: the
                     # panel needs to show the hole rather than drop the holding.
                     "unmeasured": None in (qty, cost, mark) or not cost})
    return rows


def entry_context(symbol: str) -> Dict[str, Any]:
    """Where this holding came from: the last journaled entry fill that added it.

    The answer to "why do I own this" for a position that was opened on an earlier
    night, when the plan being displayed is tonight's. Absent history returns an
    empty context and the panel says so — it does not fall back to the current plan,
    which would credit tonight with yesterday's decision.
    """
    for f in reversed(ledger.fills()):
        if (ledger.norm_symbol(f.get("symbol")) == symbol
                and int(f.get("side") or 0) == 1
                and (f.get("qty_filled") or 0) > 0):
            return {"opened_plan_id": f.get("plan_id"),
                    "opened_intent_id": f.get("intent_id"),
                    "opened_order_id": f.get("order_id"),
                    "thesis_id": f.get("thesis_id") or None,
                    "opened_sgt": f.get("ts_sgt")}
    return {}


def append_position_history(rows: List[Dict[str, Any]], trading_date: dt.date,
                            path: Optional[str] = None) -> int:
    """One row per held name per US session, idempotent per (date, symbol).

    The same dedupe `append_nav` needs and for the same reason: the sentinel polls
    every few minutes, so an append-only history without a key would make a session
    as many rows as there were polls, and a per-name "trend" would be a picture of
    polling frequency rather than of the market.
    """
    path = path or ledger.POSITION_HISTORY_FILE
    existing = [r for r in ledger._read(path)
                if r.get("trading_date") != str(trading_date)]
    for r in rows:
        if r.get("mv") is None and r.get("qty") is None:
            continue
        existing.append({"trading_date": str(trading_date), "symbol": r["symbol"],
                         "close": r.get("cur_price"), "mv": r.get("mv"),
                         "weight_pct": r.get("weight_pct"),
                         "unrealized_usd": r.get("unrealized_usd")})
    existing.sort(key=lambda r: (r.get("trading_date", ""), r.get("symbol", "")))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True, default=str) + "\n"
                         for r in existing))
    os.replace(tmp, path)
    return len(existing)


def position_history(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return ledger._read(path or ledger.POSITION_HISTORY_FILE)


def snapshot_positions(state: Optional[identity.AccountState],
                       now: Optional[dt.datetime] = None,
                       path: Optional[str] = None) -> Dict[str, Any]:
    """Persist the latest holdings and extend the per-name series (PX-3/PX-4)."""
    now = now or dt.datetime.now(tz.SGT)
    nav = float(state.nav) if state is not None else None
    rows = held_rows(state.positions if state else [], nav)
    sessions: Dict[str, set] = {}
    for h in position_history():
        sessions.setdefault(str(h.get("symbol")), set()).add(str(h.get("trading_date")))
    for r in rows:
        r.update(entry_context(r["symbol"]))
        r["held_sessions"] = len(sessions.get(r["symbol"], ())) or None
    out = {"as_of_sgt": now.isoformat(), "nav": nav,
           "source": "sim_trade_position_list", "rows": rows,
           # Levels, not deltas: the exposure caps in G-18/G-20/G-22 are all "against
           # NAV right now", and `cash_flow()` only reports movement between snapshots.
           "cash": (state.as_dict() if state is not None else {})}
    path = path or ledger.POSITION_SNAPSHOT_FILE
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, sort_keys=True, default=str)
    os.replace(tmp, path)
    append_position_history(rows, tz.trading_date_of(now))
    return out


# The index series the brief draws the book against (DASHBOARD.md DR-20), as bare
# codes: `cli bars` asks the platform for `US.SPY` and a reader looks for `SPY`.
BENCHMARK_SYMBOLS = ("SPY", "QQQ")


def _bar_day(row: Dict[str, Any]) -> str:
    """The bar's session date as `YYYY-MM-DD`, whichever shape the platform used.

    The kline reply carries `date` as an integer (`20260801`) and `time_key` as epoch
    milliseconds, while the NAV and per-name series are keyed by ISO dates. Joining a
    benchmark to the equity curve is a date comparison, so the two have to be spelled
    the same way — and a silent mismatch draws a chart that is merely wrong.
    """
    raw = row.get("date")
    if raw in (None, ""):
        raw = row.get("time_key")
    s = str(raw).strip()
    if not s:
        return ""
    if s.isdigit():
        if len(s) == 8:
            return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
        if len(s) in (10, 13):
            secs = int(s) / 1000.0 if len(s) == 13 else float(s)
            return dt.datetime.utcfromtimestamp(secs).strftime("%Y-%m-%d")
    return s[:10]


def record_benchmarks(bars_by_symbol: Dict[str, List[Dict[str, Any]]],
                      now: Optional[dt.datetime] = None,
                      path: Optional[str] = None) -> Dict[str, int]:
    """Fold the index closes already fetched for ATR into journal/benchmarks.json.

    D-6: the page has drawn a benchmark since the first panel and nothing ever wrote
    the file, so the curve carried one line and read as a decision instead of a gap.
    This costs no new call — `cli bars` already pulls daily klines to measure
    volatility, and an index is the same request with a different symbol.

    Absolute closes, not rebased: the chart indexes both series to 100 itself so they
    can share an axis, and rebasing here would put two opinions about the same float
    in two files that are then free to disagree.
    """
    now = now or dt.datetime.now(tz.SGT)
    path = path or _j("benchmarks.json")
    doc: Dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (ValueError, OSError):
            doc = {}
    if not isinstance(doc, dict):
        doc = {}
    written: Dict[str, int] = {}
    for sym, rows in (bars_by_symbol or {}).items():
        bare = ledger.norm_symbol(sym)
        if bare not in BENCHMARK_SYMBOLS:
            continue
        series = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            day = _bar_day(r)
            try:
                close = float(r.get("close_price"))
            except (TypeError, ValueError):
                continue
            if day:
                series.append([day, close])
        if series:
            doc[bare] = {"series": series, "fetched_sgt": now.isoformat()}
            written[bare] = len(series)
    if not written:
        return written
    doc["source"] = broker.KLINE_TOOL
    doc["as_of_sgt"] = now.isoformat()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True, default=str)
    os.replace(tmp, path)
    return written


# The macro calendar (DASHBOARD.md PX-6). These are the reply's own key names: the
# tool's documented shape, copied out rather than renamed, so a row in the journal can
# be checked against a raw reply without a translation step in the middle.
CATALYST_FIELDS = ("event_text", "country", "currency", "unit", "star",
                   "predictive", "previous", "announce", "unique_id")


def calendar_rows(reply: Any) -> List[Dict[str, Any]]:
    """Find the event list in a calendar reply, wherever the platform put it.

    This build has never called the calendar tool, so unlike the kline reply (whose
    `data.kline_list` shape cost a live round-trip to learn) the nesting is unverified.
    Rather than bet on one path, walk the reply for the first list of dicts that carries
    `event_text` — and if the shape is different in a way this cannot see, the caller
    gets an empty list, `cli catalysts` escalates on "dates asked, nothing journaled", and
    the page names the gap (DR-42) instead of showing a confident empty table.
    """
    seen: List[Any] = [reply]
    queue: List[Any] = [reply]
    while queue:
        node = queue.pop(0)
        if isinstance(node, list):
            rows = [r for r in node if isinstance(r, dict) and "event_text" in r]
            if rows:
                return rows
            for item in node:
                if isinstance(item, (dict, list)) and not any(item is s for s in seen):
                    seen.append(item)
                    queue.append(item)
        elif isinstance(node, dict):
            for value in node.values():
                if isinstance(value, (dict, list)) and not any(value is s for s in seen):
                    seen.append(value)
                    queue.append(value)
    return []


def _event_day(value: Any) -> str:
    """One date format for `event_day`, because the dashboard filters on it.

    P6 keeps the rows still ahead with a string compare against the ISO trading date, and
    a compact `20261120` sorts above every ISO date — so a row journalled in the
    request's own format would read as "scheduled for the future" forever. That is D-9's
    shape again: two true-looking formats that mean different things downstream.
    """
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    s = str(value).strip()
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return s        # a stamp this cannot read is kept as sent; the page shows it verbatim


def _catalyst_key(row: Dict[str, Any], event_day: str) -> str:
    """Idempotency key: the platform's `unique_id` when it sent one.

    The fallback is a digest of what identifies the event, not of the whole row: a
    revision to `predictive` (consensus moves before a print) must overwrite the row,
    not sit beside it as a second event.
    """
    uid = row.get("unique_id")
    if uid not in (None, ""):
        return "uid:%s" % uid
    basis = "%s|%s|%s" % (_event_day(event_day), row.get("event_text"),
                          row.get("country"))
    return "key:" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12]


def record_catalysts(events: Any, event_day: str,
                     now: Optional[dt.datetime] = None,
                     path: Optional[str] = None) -> int:
    """Journal one date's macro prints into journal/catalysts.jsonl (PX-6).

    One row per event, keyed by the reply's `unique_id` and overwritten on re-fetch, so
    a consensus revision updates the row instead of duplicating it. `event_day` is stored
    ISO whatever format the caller used. The row keeps the platform's epoch seconds
    untouched and adds an SGT rendering beside it, because the page is read on an SGT
    clock and a 20:30 ET print is the next SGT morning — a date bucket alone would hide
    which side of the reader's night it falls on.

    Nothing is invented to fill a field the reply omitted: keys that are absent stay
    absent, and the panel renders them as gaps (DR-31).
    """
    now = now or dt.datetime.now(tz.SGT)
    path = path or _j("catalysts.jsonl")
    day = _event_day(event_day)
    rows = ledger._read(path)
    by_key = {_catalyst_key(r, str(r.get("event_day") or "")): r
              for r in rows if isinstance(r, dict)}
    added = 0
    for row in events or []:
        if not isinstance(row, dict):
            continue
        out: Dict[str, Any] = {"event_day": day,
                               "source": broker.CALENDAR_TOOL,
                               "fetched_sgt": now.isoformat()}
        for k in CATALYST_FIELDS:
            if row.get(k) is not None:
                out[k] = row[k]
        secs = row.get("event_time")
        try:
            # Seconds, not the milliseconds the kline reply used (§15.3): the two tools
            # differ, and reading one convention onto the other prints 1970.
            out["event_time"] = int(secs)
            out["event_sgt"] = dt.datetime.fromtimestamp(
                int(secs), tz=dt.timezone.utc).astimezone(tz.SGT).isoformat()
        except (TypeError, ValueError):
            pass
        by_key[_catalyst_key(row, day)] = out
        added += 1
    if not added:
        return 0
    ordered = sorted(by_key.values(),
                     key=lambda r: (str(r.get("event_day")),
                                    int(r.get("event_time") or 0)))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r, sort_keys=True, default=str) + "\n"
                         for r in ordered))
    os.replace(tmp, path)
    return added


def record_catalyst_run(dates: List[str], counts: Dict[str, int],
                        now: Optional[dt.datetime] = None,
                        path: Optional[str] = None) -> Dict[str, Any]:
    """Journal that the calendar was asked, even if it answered with nothing.

    Without this, a fetched-but-quiet day and a day nobody requested look identical on
    the page — both are an absent `catalysts.jsonl` — and DR-42 needs them apart. It is
    also the only way to notice that the reply shape above is wrong: three dates asked,
    zero rows stored, no error is the signature of a parser that found no `event_text`.
    """
    now = now or dt.datetime.now(tz.SGT)
    path = path or _j("catalysts_meta.json")
    doc = {"source": broker.CALENDAR_TOOL, "last_fetch_sgt": now.isoformat(),
           "dates": sorted(set(dates)), "events_by_date": counts,
           "events_total": sum(int(v or 0) for v in counts.values())}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True, default=str)
    os.replace(tmp, path)
    return doc


def loss_reference(trading_date: dt.date, path: Optional[str] = None
                   ) -> Dict[str, float]:
    path = path or _j("nav_history.jsonl")
    """Yesterday's close, the Friday-before-this-week's close, and the all-time peak."""
    rows = nav_rows(path)
    prior = [r for r in rows if r["trading_date"] < str(trading_date)]
    nav_start = float(prior[-1]["nav"]) if prior else 0.0
    peak = max([float(r["nav"]) for r in rows] or [0.0])
    week = 0.0
    monday = trading_date - dt.timedelta(days=trading_date.weekday())
    for r in rows:
        d = dt.date.fromisoformat(r["trading_date"])
        if d < monday:
            continue
        week = float(r["nav"])
        break
    if week == 0.0 and prior:
        week = nav_start
    return {"nav_start": nav_start, "peak": peak, "week_start": week}


# --------------------------------------------------------------------- monitor

@dataclass
class Actions:
    exits: List[Dict[str, Any]] = field(default_factory=list)
    flattens: List[Dict[str, Any]] = field(default_factory=list)
    alerts: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"exits": self.exits, "flattens": self.flattens,
                "alerts": self.alerts, "notes": self.notes}


class Monitor:
    """One pass of the watcher. `poll` never places an entry — only exits."""

    def __init__(self, ex: executor.Executor, pol: Dict[str, Any],
                 stops: Optional[Dict[str, Dict[str, Any]]] = None,
                 book: Optional[StopBook] = None) -> None:
        self.ex = ex
        self.pol = pol
        self.book = book or StopBook()
        if stops:
            for sym, spec in stops.items():
                self.book.set(sym, **spec)

    # ---------------------------------------------------------------- helpers
    def _last_price(self, symbol: str, position: Dict[str, Any]) -> float:
        for key in ("nominal_price", "cur_price", "price"):
            v = position.get(key)
            if v:
                return float(v)
        return 0.0

    def _live_exit_for(self, symbol: str, side: int) -> Optional[Dict[str, Any]]:
        for o in self.ex.live_orders():
            if (broker.row_symbol(o) == symbol
                    and int(o.get("order_side", o.get("side", -1))) == int(side)):
                return o
        return None

    def _budget_left(self, state: Optional[identity.AccountState]) -> float:
        """Dollars still allowed for stop-ladder friction (G-18).

        Returns infinity when NAV is unknown. G-18 is a fee/slippage allowance,
        not a safety limit, and treating an arithmetic failure as "budget spent"
        would convert a bad reading into an automatic flatten.
        """
        spent = sum(float(s.get("charged_usd", 0.0)) for s in self.book.data.values())
        if state is None:
            return float("inf")
        return self.pol["risk"]["stop_loss_budget_max_pct_nav"] / 100.0 * state.nav - spent

    # ------------------------------------------------------------------- pass
    def poll(self, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
        now = now or dt.datetime.now(tz.SGT)
        acts = Actions()
        cash = self.ex.t.cash()
        try:
            st = identity.build_state(cash, self.ex.t.positions(),
                                      self.ex.t.orders(), self.pol)
            ledger.snapshot_cash(cash, note="poll")
        except identity.IdentityError as exc:
            # The account arithmetic itself failed to reconcile. Everything that
            # needs a NAV — sizing, the loss breakers, G-18's budget — is
            # unavailable, but the exits are not: at 03:00 with a broken reading
            # and a falling tape, the action we must still be able to take is get
            # out. So the loop below runs with st=None and a loud alert.
            st = None
            ledger.snapshot_cash(cash, note="poll-unverified")
            acts.alerts.append("NAV unverified: %s" % exc)
            alert("unverified_nav", {"why": str(exc)})

        # NAV verifiability gates SIZING and the percentage breakers. It does NOT
        # gate the stop watcher: a trigger is a price comparison against a position
        # we already own, and refusing to look at it because the account-level
        # arithmetic is unclear would strand the book with nothing working. An
        # earlier version of this function returned here — which turned a data
        # problem into a missing stop.
        nav_error = "nav unverified" if st is None else None
        if st is not None:
            try:
                identity.assert_tradable(st, self.pol)
            except identity.IdentityError as exc:
                nav_error = str(exc)

        # The daily/weekly breakers are computed against a series nobody else
        # writes: without this line `loss_reference` is permanently empty and the
        # first session is the last session in which G-9 and G-10 can fire. Only a
        # reconciled NAV enters the series — a mis-verified number would poison
        # tomorrow's `nav_start` and the all-time peak with it.
        if st is not None:
            append_nav(st.nav, tz.trading_date_of(now), note="poll", ts=now)

        refs = loss_reference(tz.trading_date_of(now))
        if st is not None and refs["nav_start"] <= 0:
            # No prior row means this is the first session the sentinel has ever
            # measured, not that the breakers are undefined: the account was frozen
            # at `meta.account_nav_at_freeze`, a read value with its provenance in
            # the policy. Falling back to it makes G-7/G-8/G-9 live from night one
            # instead of night two, which in a seven-session window is the whole
            # difference between a guardrail and a post-mortem.
            baseline = float(self.pol["meta"]["account_nav_at_freeze"])
            refs = {"nav_start": baseline,
                    "peak": max(refs["peak"], baseline, st.nav),
                    "week_start": refs["week_start"] or baseline}
        if st is None or refs["nav_start"] <= 0:
            # Either the NAV will not reconcile or there is no prior session to
            # measure against. Both mean the loss breakers are UNDEFINED, and an
            # undefined percentage read as 0.0% is a breaker that never fires.
            why = ("NAV unverified: loss breakers cannot be computed" if st is None
                   else "no nav history: daily/weekly breakers cannot be computed")
            acts.alerts.append(why)
            alert("breaker_unavailable", {"why": why})
            brk = {"state": "HALT_ACK", "all_fired": [{"state": "HALT_ACK", "why": why}],
                   "nav": st.nav if st else None}
        else:
            brk = gate.evaluate_breakers(
                st, self.pol,
                daily_loss_pct=100.0 * (refs["nav_start"] - st.nav) / refs["nav_start"],
                weekly_loss_pct=100.0 * (refs["week_start"] - st.nav) / refs["week_start"]
                if refs["week_start"] else 0.0,
                drawdown_from_peak_pct=100.0 * (refs["peak"] - st.nav) / refs["peak"]
                if refs["peak"] else 0.0)
        if nav_error:
            acts.alerts.append("account precondition: %s" % nav_error)
            alert("unverified_nav", {"why": nav_error})
        for f in brk["all_fired"]:
            if f["state"] != "OK":
                ledger._append(ledger.BREAKER_FILE, f)
                alert("breaker", f)
        if brk["state"] in self.pol["breakers"]["flatten_states"]:
            # Hard stop: liquidate whatever the account precondition says, because
            # the flatten path is exactly the exit machinery that keeps working.
            acts.flattens.append(self.ex.flatten("breaker %s" % brk["state"]))
            acts.alerts.append("%s: flatten issued" % brk["state"])
            return self._heartbeat(now, st, acts, state=brk["state"],
                                   breakers=brk["all_fired"])
        if brk["state"] != "OK":
            acts.alerts.append("%s: no new entries" % brk["state"])

        # -- synthetic stops
        held = {broker.row_symbol(p): p for p in self.ex.t.positions()}
        wait = float(self.pol["stop_execution"]["reconcile_pass_seconds"])
        for sym in list(self.book.data):
            spec = self.book.get(sym)
            side = int(spec.get("side", 2))
            pos = held.get(sym)
            if pos is None:
                # Absence from one position list is not evidence of an exit. Under
                # the file handoff a read answers the request that was queued, so a
                # reply can predate the fill that opened this position — and that is
                # indistinguishable from a closed book. Dropping the spec there
                # deletes the only record of a stop that has to exist the moment the
                # name reappears, so the position would be watched by nothing while
                # the heartbeat said OK. Two consecutive readings have to agree
                # before the book forgets, whichever way the exit looks.
                strikes = int(spec.get("absent_passes", 0)) + 1
                live_now = self._live_exit_for(sym, side)
                if strikes < 2:
                    self.book.set(sym, absent_passes=strikes)
                    acts.notes.append(
                        "%s is in the stop book but not in this position list; the "
                        "spec is kept for one more reading" % sym)
                    continue
                if live_now is not None:
                    # An exit resting against a position two readings agree we do not
                    # hold defends nothing and keeps the name locked (`qty_avbl` 0,
                    # T-9). An unfilled cancel costs $0 (T-10), so cleaning it up is
                    # the cheap side; leaving it to lock a later trade is not.
                    oid = str(live_now.get("order_id", ""))
                    if not self.ex.cancel(oid, "monitor"):
                        acts.alerts.append(
                            "%s: exit %s rests with no position and the cancel is not "
                            "answered yet; the spec is kept until it is" % (sym, oid))
                        continue
                    acts.notes.append("%s: orphaned exit %s cancelled" % (sym, oid))
                self.book.drop(sym)
                acts.notes.append("%s absent from two readings; stop book dropped" % sym)
                continue
            if spec.get("absent_passes"):
                self.book.set(sym, absent_passes=0)
                acts.notes.append("%s reappeared in the position list; stop kept" % sym)
            trigger = float(spec["trigger"])
            atr = float(spec.get("atr_pct", 0.0) or 0.0)
            last = self._last_price(sym, pos)
            if last <= 0:
                acts.alerts.append("%s has no price; cannot evaluate its stop" % sym)
                continue
            crossed = last <= trigger if side == 2 else last >= trigger
            live = self._live_exit_for(sym, side)
            rung = int(spec.get("rung", 0))
            if live is None and not crossed:
                # Nothing is working and the stop is not through. Place the first
                # rung now: an exit sent *after* the trigger is crossed is already
                # chasing, and this is the state the resting order exists to avoid.
                self._arm(sym, spec, side, atr, trigger, now, acts)
            elif not crossed:
                if rung == 0:
                    # An exit of ours is resting but the book still says unarmed:
                    # this pass queued the arm on an earlier invocation and the
                    # answer arrived since. Adopt it — order id, age, and the fee it
                    # cost — otherwise G-18 under-counts the ladder and the next
                    # escalation re-prices an order that is already working.
                    # `placed_at` is this pass, not the broker's stamp: §15.5 F9 says
                    # `create_time` is ET on some endpoints, and a five-hour error
                    # there would skip the reconcile window straight to rung 2.
                    self.book.set(sym, rung=1, live_order=str(live.get("order_id", "")),
                                  placed_at=now.isoformat(),
                                  charged_usd=float(spec.get("charged_usd", 0.0))
                                  + float(self.pol["fees"]["per_order_usd_observed"]))
                    acts.notes.append("%s: adopted the exit already resting at the broker "
                                      "as rung 1" % sym)
            elif live is not None:
                # A rung of ours is resting. Give it `reconcile_pass_seconds`
                # (measured above the 13-16 s state latency) before deciding it is
                # not going to fill; cancelling and re-pricing any earlier would
                # fight the latency and stack rungs we cannot see yet.
                resting = self._elapsed_since(sym, spec, live, now)
                if resting is None or resting < wait:
                    acts.notes.append("%s: rung %d resting, waiting out the "
                                      "reconcile window" % (sym, rung or 1))
                else:
                    self._escalate(sym, spec, side, atr, trigger, rung, wait, st,
                                   now, acts,
                                   why="rung %d unfilled after %.0fs" % (rung or 1,
                                                                         resting))
            else:
                # Crossed and nothing working — the rung died (cancelled, rejected,
                # or filled at the exchange but not yet in the ledger).
                self._escalate(sym, spec, side, atr, trigger, rung, wait, st, now, acts,
                               why="stop through with no exit working")

        state = "OK" if not acts.alerts else brk["state"] if brk["state"] != "OK" \
            else "ATTENTION"
        return self._heartbeat(now, st, acts, state=state, breakers=brk["all_fired"])

    def _elapsed_since(self, sym: str, spec: Dict[str, Any], live: Dict[str, Any],
                       now: dt.datetime) -> Optional[float]:
        """How long our resting rung has been working, in seconds.

        Only our own `placed_at` is used. The broker's `create_time` is ET wall
        clock on some endpoints and SGT on others (§15.5 F9), and subtracting a
        naive stamp from an aware one is either a TypeError or a five-hour lie.
        Unknown age returns None, which the caller treats as "wait", never as
        "old" — escalating on a missing timestamp would cancel a fill that was
        about to happen.
        """
        stamp = spec.get("placed_at")
        if not stamp:
            return None
        try:
            then = dt.datetime.fromisoformat(stamp)
        except ValueError:
            return None
        if then.tzinfo is None:
            return None
        return (now - then).total_seconds()

    def _escalate(self, sym: str, spec: Dict[str, Any], side: int, atr: float,
                  trigger: float, rung: int, wait: float,
                  st: identity.AccountState, now: dt.datetime,
                  acts: Actions, why: str) -> None:
        """Cancel the unfilled rung and place the next, wider one."""
        nxt = max(rung, 1) + 1
        if self.ex.ladder_exhausted(rung):
            acts.flattens.append(self.ex.flatten(
                "stop ladder exhausted on %s at rung %d (%s)" % (sym, rung, why)))
            acts.alerts.append("%s: ladder exhausted (%s), flattened" % (sym, why))
            alert("ladder_exhausted", {"symbol": sym, "rung": rung, "why": why})
            return
        if self._budget_left(st) <= 0:
            acts.flattens.append(self.ex.flatten(
                "G-18 stop-loss budget exhausted before rung %d on %s" % (nxt, sym)))
            acts.alerts.append("%s: G-18 budget exhausted, flattened" % sym)
            alert("stop_budget_exhausted", {"symbol": sym, "rung": rung})
            return
        pl = self.ex.step_exit(sym, side, trigger, atr, nxt, "monitor",
                               classification=spec.get("classification",
                                                       ledger.STRATEGIC))
        acts.exits.append(dict(pl.as_dict(), why=why))
        if pl.state == "SENT":
            per_leg = float(self.pol["fees"]["per_order_usd_observed"])
            self.book.set(sym, rung=nxt, live_order=pl.order_id,
                          placed_at=now.isoformat(),
                          charged_usd=float(spec.get("charged_usd", 0.0)) + per_leg)
            if nxt >= int(self.pol["stop_execution"]["escalation_max_rungs"]):
                acts.alerts.append("%s: FINAL rung %d placed at %.2f (trigger %.2f)"
                                   % (sym, nxt, pl.price, trigger))
                alert("final_rung", {"symbol": sym, "rung": nxt, "price": pl.price})
        elif pl.state == "REJECTED" and "no position" in pl.note:
            self.book.drop(sym)
            acts.notes.append("%s: position already gone" % sym)
        else:
            acts.notes.append("%s rung %d deferred: %s" % (sym, nxt, pl.note))

    def _arm(self, sym: str, spec: Dict[str, Any], side: int, atr: float,
             trigger: float, now: dt.datetime, acts: Actions) -> None:
        """Place the first exit rung for an unarmed position, from leg_1 offsets."""
        price = self.ex.rung_price(trigger, side, atr, 1)
        qty, avbl = self.ex.position_qty(sym)
        if avbl <= 0:
            acts.alerts.append("%s: no exit is working and the position is locked (%s/%s)"
                               % (sym, avbl, qty))
            alert("unarmed_locked", {"symbol": sym, "qty": qty, "avbl": avbl})
            return
        leg = gate.Leg(symbol=sym, side=side, qty=int(avbl), limit_price=price,
                       atr_pct=atr, price=trigger,
                       setup="arm close" if side == 2 else "arm",
                       is_exit=True, reason="arming synthetic stop")
        pl = self.ex.place(leg, "monitor", spec.get("classification", ledger.STRATEGIC))
        acts.exits.append(dict(pl.as_dict(), armed=pl.state == "SENT"))
        if pl.state == "SENT":
            self.book.set(sym, rung=1, live_order=pl.order_id, placed_at=now.isoformat(),
                          charged_usd=float(spec.get("charged_usd", 0.0))
                          + float(self.pol["fees"]["per_order_usd_observed"]),
                          arm_rejections=0, last_rejected=None)
        elif pl.state != "AWAITING_AGENT":
            # The position is still unprotected, so this is never a footnote: the
            # 2026-11-20 defect was exactly this being recorded as `armed=True`,
            # after which the arm was refused on every later pass and ANT traded
            # through its trigger with nothing working. The rejection is now named
            # in the heartbeat every pass and alerted when the reason changes.
            rejs = int(spec.get("arm_rejections", 0)) + 1
            self.book.set(sym, live_order=None, arm_rejections=rejs,
                          last_rejected=pl.note)
            acts.alerts.append("%s: stop arm is NOT working (%s): %s"
                               % (sym, pl.state, pl.note))
            if spec.get("last_rejected") != pl.note:
                alert("arm_rejected", {"symbol": sym, "state": pl.state,
                                       "why": pl.note})

    def _heartbeat(self, now: dt.datetime, st: identity.AccountState,
                   acts: Actions, state: str,
                   breakers: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        out = {"ts_sgt": now.isoformat(), "state": state,
               "nav": st.nav if st else None,
               "gross_pct": (100.0 * st.gross / st.nav) if st and st.nav else 0.0,
               "quiescent": st.quiescent if st else None,
               "breakers": breakers or [],
               "actions": acts.as_dict(), "warnings": list(st.warnings) if st else []}
        # Holdings are persisted here because this is the one place every pass already
        # has a reconciled `AccountState`. The write is wrapped, and wrapped on purpose:
        # the sentinel exists to defend the positions, so a failure to *draw* them must
        # never abort the pass that is arming their stops. A missing panel is a bad
        # morning; a skipped ladder is the thing the build exists to prevent.
        try:
            snapshot_positions(st, now)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            out["warnings"].append("holdings snapshot failed: %s" % exc)
            alert("snapshot_failed", {"what": "positions", "why": str(exc)})
        tmp = ledger.HEARTBEAT_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(out, indent=1, sort_keys=True, default=str))
        os.replace(tmp, ledger.HEARTBEAT_FILE)
        return out


def heartbeat_time(path: Optional[str] = None) -> Optional[dt.datetime]:
    """When the sentinel last wrote, or None if it never has."""
    path = path or ledger.HEARTBEAT_FILE
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        hb = json.load(fh)
    return dt.datetime.fromisoformat(hb["ts_sgt"])


def heartbeat_age_seconds(now: Optional[dt.datetime] = None,
                          path: Optional[str] = None) -> Optional[float]:
    hb = heartbeat_time(path)
    if hb is None:
        return None
    now = now or dt.datetime.now(tz.SGT)
    return (tz.to_sgt(now) - hb).total_seconds()


def session_seconds_since(policy: Dict[str, Any], then: dt.datetime,
                          now: dt.datetime) -> float:
    """Tradeable time between two instants: the sum of the scheduled sessions that
    overlap it.

    The sentinel only writes while a session is live, so its wall-clock age across
    the 05:00 -> 20:00 SGT gap measures the market being shut, not the agent being
    dead. On 2026-11-19 the watchdog ticked one second after the open, found the
    last heartbeat from the previous close, and raised a HALT_ACK that would have
    blocked the night's entries on a false positive.
    """
    then, now = tz.to_sgt(then), tz.to_sgt(now)
    if now <= then:
        return 0.0
    half = policy["window"].get("half_sessions")
    total = 0.0
    for day in sorted(trading_calendar(policy)):
        start, end = tz.session_bounds(day, close_et=tz.half_session_close(day, half))
        lo, hi = max(then, start), min(now, end)
        if hi > lo:
            total += (hi - lo).total_seconds()
    return total


def watchdog_verdict(policy: Dict[str, Any],
                     now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The watchdog is a deadline, not a restart — a restart would spend credits
    we have not budgeted and could double-run the monitor."""
    now = now or dt.datetime.now(tz.SGT)
    if not session_is_live(policy, now):
        # Before this branch the watchdog measured a clock, not a market: a tick on
        # a Saturday saw Friday's last heartbeat as hours stale and would have
        # raised a HALT_ACK that blocks the NEXT real trading night until a human
        # acks an incident that never happened.
        return {"state": NOT_MONITORING, "age_seconds": heartbeat_age_seconds(now),
                "why": "no regular session is open on this date", "action": "none"}
    hb = heartbeat_time()
    # three missed polls, not one: the cadence is an agent run, and one skipped
    # run is normal — three in a row means the scheduler or the credit budget died.
    limit = 3 * 60 * int(policy["credits"]["monitoring_transport"]
                         ["sentinel_cadence_minutes_option_a"])
    if hb is None:
        return {"state": "STALE", "why": "no heartbeat file at all",
                "action": "no_new_orders", "age_seconds": None}
    hb_age = (now - hb).total_seconds()
    # Counted in session time, so the overnight gap between the 05:00 close and
    # tonight's open is not held against a sentinel that had nothing to poll.
    live_age = session_seconds_since(policy, hb, now)
    if live_age > limit:
        return {"state": "STALE", "age_seconds": round(hb_age, 1),
                "session_age_seconds": round(live_age, 1), "limit_seconds": limit,
                "why": "sentinel has not written for %d min of session time" % (limit // 60),
                "action": "no_new_orders"}
    from . import attendance        # cycle-avoiding: attendance reads this calendar
    att = attendance.covers(policy, now=now)
    if not att["covered"]:
        # A fresh heartbeat from a process that is about to be killed by a sleeping
        # machine is the one failure the heartbeat cannot report: nothing that is
        # asleep writes a stale file. The lease is the only artefact that answers
        # "will this still be running at the close", so an uncovered session is a
        # halt even while everything else looks healthy.
        return {"state": UNATTENDED, "age_seconds": round(hb_age, 1),
                "session_age_seconds": round(live_age, 1), "limit_seconds": limit,
                "why": att["why"], "action": "no_new_orders"}
    return {"state": "OK", "age_seconds": round(hb_age, 1),
            "session_age_seconds": round(live_age, 1), "limit_seconds": limit,
            "action": "none"}


WATCHDOG_WHY = "watchdog: sentinel heartbeat stale"
WATCHDOG_UNATTENDED_WHY = "watchdog: no attendance lease for this session"
NOT_MONITORING = "NOT_MONITORING"
UNATTENDED = "UNATTENDED"


def trading_calendar(policy: Dict[str, Any]) -> set:
    """The US session dates this run may act on: `window.trading_days_remaining`
    minus `window.closed`.

    The policy spells the dates as month+day labels (`nov26`), so the year comes
    from the window's own deadline. This set is what separates a dead sentinel
    from a night nothing was scheduled to run on."""
    w = policy["window"]
    year = int(str(w["submission_deadline"])[:4])

    def parse(label: str) -> dt.date:
        # `nov18`, no separator, no year — and a bad label must not read as a free
        # pass: an unparsed date is absent from the calendar, which silences the
        # watchdog for a whole trading night.
        import re
        m = re.match(r"^([A-Za-z]{3})(\d{1,2})$", str(label).strip())
        if not m:
            raise ValueError("window label %r is not month+day like `nov18`" % label)
        return dt.datetime.strptime("%s %s %d" % (m.group(1), m.group(2), year),
                                    "%b %d %Y").date()

    return {parse(d) for d in w["trading_days_remaining"]} - \
        {parse(d) for d in (w.get("closed") or ())}


def upcoming_sessions(policy: Dict[str, Any], now: Optional[dt.datetime] = None,
                      limit: Optional[int] = None) -> List[dt.date]:
    """The sessions still ahead of the reader, today included, oldest first.

    `trading_calendar` minus the days already gone — not a weekday count. P5 counts down
    from it, P6 asks the calendar about it, and both then agree with the watchdog about
    which nights exist at all (DASHBOARD.md DR-39, DR-30).
    """
    now = tz.to_sgt(now or dt.datetime.now(tz.SGT))
    days = sorted(d for d in trading_calendar(policy) if d >= now.date())
    return days[:limit] if limit else days


def session_is_live(policy: Dict[str, Any],
                    now: Optional[dt.datetime] = None) -> bool:
    """True while the regular session of a scheduled trading date is open, half
    days included (Nov 27 closes 13:00 ET, so watching until 05:00 SGT would read
    a closed tape as a live one)."""
    now = tz.to_sgt(now or dt.datetime.now(tz.SGT))
    td = tz.et_date_of(now)            # one ET date spans 22:30 -> 05:00 SGT
    if td not in trading_calendar(policy):
        return False
    start, end = tz.session_bounds(
        td, close_et=tz.half_session_close(td, policy["window"].get("half_sessions")))
    return start <= now < end


def heartbeat_stamp(path: Optional[str] = None) -> Optional[str]:
    path = path or ledger.HEARTBEAT_FILE
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return str(json.load(fh).get("ts_sgt", "")) or None
    except (ValueError, OSError):
        return None


def watchdog_halt(policy: Dict[str, Any],
                  now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """FR-7's second half: a dead sentinel is a halt, not a log line.

    The monitor cannot de-risk after its own failure, so this is the part that can:
    it appends the entry-blocking row `gate.halt_active` honours at the next plan,
    and `HALT_ACK` needs a human `ack` to clear — which IS the escalation, rather
    than an alert somebody hopes to read at 03:00.

    Idempotent per outage. The watchdog runs on its own cron, so without this one
    dead sentinel would append a fresh incident every tick and the journal would
    read as twenty halts instead of one. A halt is re-raised only when the sentinel
    wrote a heartbeat after the last watchdog row and then went stale again.
    """
    v = watchdog_verdict(policy, now)
    now = now or dt.datetime.now(tz.SGT)
    if v["state"] not in ("STALE", UNATTENDED):
        return dict(v, halted=False, journal=None)
    why = WATCHDOG_WHY if v["state"] == "STALE" else WATCHDOG_UNATTENDED_WHY
    hb_ts = heartbeat_stamp()
    prior = [r for r in ledger.breaker_rows()
             if str(r.get("why", "")).startswith(why)]
    if prior and not (hb_ts and str(hb_ts) > str(prior[-1].get("ts_sgt", ""))):
        return dict(v, halted=False, journal=None,
                    already="outage already halted at %s" % prior[-1].get("ts_sgt"))
    age = v["age_seconds"]
    limit_min = (v.get("limit_seconds") or 0) // 60
    detail = v["why"] if v["state"] == UNATTENDED else "%s%s" % (
        "no heartbeat file at all" if age is None else "%d min old" % int(age / 60),
        ", limit %d min" % limit_min if limit_min else "")
    row = {"state": "HALT_ACK", "ts_sgt": now.isoformat(),
           "why": "%s (%s)" % (why, detail), "by": "watchdog"}
    ledger._append(ledger.BREAKER_FILE, row)
    return dict(v, halted=True, journal=row)
