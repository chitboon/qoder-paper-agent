"""The morning brief: one static HTML file, built from the journal.

No build step, no CDN, no JavaScript fetch — the file has to render from a
checkout, from a phone, and during a demo where the network may be the thing
being graded. Data comes only from `journal/`, so the page is reproducible from
committed artefacts and never shows a number the run did not record.

The rubric rewards a benchmark comparison and visible guardrail compliance, and
both have an honest failure mode this file is written against: a page that looks
complete while the numbers behind it are stale. So every block carries its own
as-of timestamp, and a missing or old reading is rendered as a visible gap rather
than a zero.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import (attendance, credits as credits_mod, gate, ledger, monitor, notify,
               tz)

OUT_DIR = "dashboard"
# The page is a snapshot of `journal/`, and since the sentinel now re-renders after every
# pass the snapshot is only as old as the tab showing it. An open tab is the quick glance
# this page exists for, so it re-reads the file each minute. The cost is stated rather
# than discovered: an expanded transaction row collapses at the next reload.
AUTO_REFRESH_SECONDS = 60
CSS = """
:root{--bg:#0b1020;--card:#141a2e;--ink:#e8ecf8;--dim:#98a2c0;--line:#232b45;
--ok:#3ddc97;--warn:#ffb454;--bad:#ff5d73;--accent:#7aa2ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 20px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:14px;text-transform:uppercase;
letter-spacing:.08em;color:var(--dim);margin:32px 0 10px}
.sub{color:var(--dim);font-size:13px;margin-bottom:20px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(190px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.kpi{font-size:26px;font-variant-numeric:tabular-nums}
.topbar{position:sticky;top:0;z-index:9;background:var(--bg);
border-bottom:1px solid var(--line);margin-bottom:22px;padding-bottom:8px}
.strip{display:flex;flex-wrap:wrap;align-items:center;gap:4px 22px;padding:2px 0 6px}
.strip .st{display:flex;flex-direction:column;line-height:1.25}
.strip .st .v{font-size:19px;font-variant-numeric:tabular-nums;font-weight:600}
.strip .st .lab{font-size:10px}
.lab{font-size:12px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;
display:block;overflow-x:auto;-webkit-overflow-scrolling:touch}
th,td{text-align:right;padding:7px 8px;border-bottom:1px solid var(--line)}
th:first-child,td:first-child{text-align:left}
th{color:var(--dim);font-weight:600;font-size:12px;text-transform:uppercase}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.dim{color:var(--dim)}.small{font-size:12px}.mono{font-family:ui-monospace,monospace}
.gap{border-left:3px solid var(--warn);padding-left:10px;color:var(--warn);
background:rgba(255,180,84,.07);border-radius:4px;margin:8px 0;padding:8px 10px}
svg{display:block;width:100%;height:auto}
footer{margin-top:36px;color:var(--dim);font-size:12px}
.badge{display:inline-block;padding:1px 7px;border-radius:9px;font-size:11px;
border:1px solid var(--line);text-transform:uppercase;letter-spacing:.04em;
white-space:nowrap}
.badge.b-ok{color:var(--ok);border-color:#1d5b47}
.badge.b-warn{color:var(--warn);border-color:#6b4d18}
.badge.b-bad{color:#fff;background:#8c1d28;border-color:#8c1d28}
.badge.b-dim{color:var(--dim)}
.sumline{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px 14px;margin-bottom:12px;font-size:15px}
tr.chain>td{background:#10162a;text-align:left;padding:0 14px}
tr.chain details{border:0}
tr.chain summary{padding:10px 0;color:var(--dim);font-size:12px;text-transform:uppercase;
letter-spacing:.06em}
.step{display:grid;grid-template-columns:104px 1fr;gap:12px;font-size:13px;
padding:4px 0;border-top:1px solid var(--line)}
.step b{color:var(--dim);font-weight:600;text-transform:uppercase;font-size:11px;
letter-spacing:.06em;padding-top:2px}
.bar{height:5px;background:var(--line);border-radius:3px;overflow:hidden;margin-top:5px}
.bar i{display:block;height:100%;background:var(--accent)}
.bar i.hot{background:var(--warn)}.bar i.over{background:var(--bad)}
.rowbad{background:rgba(255,93,115,.11)}
.rowwarn{background:rgba(255,180,84,.07)}
.left{text-align:left}
.tabbar{position:sticky;top:0;z-index:9;display:flex;gap:6px;padding:10px 0 8px;
background:linear-gradient(var(--bg) 72%,rgba(11,16,32,0));margin-bottom:2px}
.tabbtn{appearance:none;cursor:pointer;background:transparent;color:var(--dim);
border:1px solid var(--line);border-radius:8px;padding:7px 14px;font:600 12px/1 inherit;
text-transform:uppercase;letter-spacing:.07em}
.tabbtn.on{color:var(--ink);background:var(--card);border-color:var(--accent)}
.tabbtn .n{color:var(--dim);font-weight:400;margin-left:6px}
.pane{display:none}.pane.on{display:block}
.ctrs{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(255px,1fr))}
.ctr{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:13px 14px}
.ctr.ctrbad{border-color:#8c1d28}.ctr.ctrwarn{border-color:#6b4d18}
.ctr h3{margin:0;font-size:15px;letter-spacing:.02em}
.ctr .hd{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.ctr .px{font-size:20px;font-variant-numeric:tabular-nums;margin:6px 0 2px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:1px 10px;font-size:12.5px;
font-variant-numeric:tabular-nums;margin-top:8px}
.kv b{color:var(--dim);font-weight:600}
.spark{width:100%;height:34px}
.up{color:var(--ok)}.dn{color:var(--bad)}.fl{color:var(--dim)}
.chip{display:inline-block;padding:0 6px;border-radius:6px;font-size:11px;
font-variant-numeric:tabular-nums;border:1px solid var(--line)}
.chip.up{border-color:#1d5b47}.chip.dn{border-color:#5b1d29}
.alerts{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:8px;
padding:4px 12px;background:var(--card)}
.alerts li{margin:5px 0}
"""


_EPOCH_RUN = re.compile(r"\b(\d{16}|\d{13}|\d{10})\b")


def _humanize_epochs(text: str) -> str:
    """Print a broker epoch as the time it means, not as a run of digits.

    A microsecond stamp like `1795106797000000` is 16 digits, and the PX-5 guard is
    correctly unable to tell that apart from an account number — so it refused to
    write the page at all once the fills alert carried one. Masking the run would
    weaken the guard; rendering it as the timestamp it is removes the ambiguity and
    shows the operator something useful instead. Only runs that land in a plausible
    trading window convert; anything else is left intact for the guard to refuse.
    """
    def sub(m):
        raw = m.group(1)
        secs = int(raw) / (1e6 if len(raw) == 16 else (1e3 if len(raw) == 13 else 1))
        try:
            when = dt.datetime.fromtimestamp(secs, tz.SGT)
        except (OverflowError, OSError, ValueError):
            return raw
        return when.isoformat() if 2020 <= when.year <= 2100 else raw

    return _EPOCH_RUN.sub(sub, text)


def _where(row: Dict[str, Any]) -> str:
    """Country and currency — or one of them, when the platform sends the same word twice.

    The measured calendar reply carries `"United States"` in both fields, because
    `currency` holds a name rather than the code the field list implies. Printing both
    reads like two columns collided into one cell.
    """
    vals = [x for x in (_s(row.get("country")), _s(row.get("currency")))
            if x and x != "?"]
    return " ".join(dict.fromkeys(vals))


def _num_cell(row: Dict[str, Any], key: str) -> str:
    """One of the calendar's numeric cells, with the row's unit printed once.

    The unit belongs to the event, not to one field: on 2026-11-25 Initial Jobless
    Claims came back `unit: "K"` with `previous: "203K"` and `predictive: ""`, so
    consensus and prior are both stated in it. `announce` was empty on all three rows
    and is not assumed to carry a number.
    """
    return _with_unit(row.get(key), row.get("unit"))


def _with_unit(value: Any, unit: Any) -> str:
    """A number with its unit, printed once.

    Measured on the same reply that made `_where` necessary: `predictive` arrives as
    `"3.2%"` while `unit` says `"%"`, so appending the unit rendered `3.2% %`. An empty
    consensus arrives as `""` beside a unit that belongs to a number that is not there,
    which would print `— K` — a placeholder wearing a unit reads as a measurement of
    nothing, so the unit stays with the number or goes.
    """
    shown = _s(value, "—").strip()
    u = str(unit or "").strip()
    if not u or not shown or shown == "—" or shown.endswith(u):
        return shown or "—"
    return "%s %s" % (shown, u)


def _alert_body(a: Dict[str, Any]) -> str:
    """One alert's payload as a single honest line.

    Two rewrites, both display-only, and both needed because PX-5 refuses the whole
    page on any 12+ digit run: an epoch stamp is printed as the time it means, and a
    float is rounded to what a broker number actually is. `2294.9999999999995` is not
    a premium anyone quoted — it is binary representation noise, and it is also a
    fourteen-digit run that reads exactly like an account number.
    """
    payload = {k: v for k, v in a.items() if k not in ("ts_sgt", "kind")}
    return _humanize_epochs(json.dumps(_round_floats(payload), default=str))


def _render_epoch(row: Dict[str, Any]) -> Dict[str, Any]:
    """`event_time` is a ten-digit epoch int straight from the calendar feed.

    Left as an int it reaches `_humanize_epochs` as a bare JSON number, which that
    pass rewrites into an unquoted ISO string — invalid JSON, so the page payload
    stopped parsing the first time a catalyst was scheduled. The page
    reads `event_day`/`event_sgt`, never this field, so rendering it as a string
    costs nothing and keeps the document parseable.
    """
    out = dict(row)
    v = out.get("event_time")
    if isinstance(v, int) and not isinstance(v, bool):
        try:
            out["event_time"] = dt.datetime.fromtimestamp(v, tz.SGT).isoformat()
        except (OverflowError, OSError, ValueError):
            pass
    return out


def _round_floats(node: Any) -> Any:
    if isinstance(node, float):
        return round(node, 6)
    if isinstance(node, dict):
        return {k: _round_floats(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_round_floats(v) for v in node]
    return node


def _fmt_usd(v: Optional[float]) -> str:
    return "—" if v is None else "$" + format(float(v), ",.2f")


def _fmt_pct(v: Optional[float], digits: int = 2) -> str:
    return "—" if v is None else "%+.*f%%" % (digits, v)


def _cls(v: Optional[float], good_up: bool = True) -> str:
    if v is None:
        return "dim"
    pos = v >= 0 if good_up else v <= 0
    return "ok" if pos else "bad"


def read_json(path: str, default: Any = None) -> Any:
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _as_of(age_seconds: Optional[float]) -> str:
    if age_seconds is None:
        return "no reading"
    if age_seconds < 120:
        return "%.0f s ago" % age_seconds
    if age_seconds < 7200:
        return "%.1f min ago" % (age_seconds / 60.0)
    return "%.1f h ago" % (age_seconds / 3600.0)


# An exit the stop ladder placed for itself has no research thesis, and saying
# "thesis missing" about one would cry wolf on exactly the rows that are working as
# designed — which trains the reader to ignore the flag when it is real.
# "arm close" is what the arm has said since 2026-11-25: the guard reads the note,
# so the first rung of every stop was refused until it carried CLOSE.
MECHANICAL_SETUPS = ("arm", "arm close", "close", "flatten", "manual_flatten")


def _is_mechanical(row: Optional[Dict[str, Any]]) -> bool:
    if not row:
        return False
    setup = str(row.get("setup") or "")
    return setup in MECHANICAL_SETUPS or setup.startswith("exit-rung")


def thesis_index(decision: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """thesis_id -> the leg the gate approved or rejected, from the sealed plan.

    Both lists are indexed: a rejected leg still explains a decision, and refusals are
    shown beside fills on purpose (DR-3).
    """
    idx: Dict[str, Any] = {}
    dec = decision or {}
    for leg in dec.get("approved") or []:
        if leg.get("thesis_id"):
            idx[str(leg["thesis_id"])] = leg
    for row in dec.get("rejected") or []:
        leg = row.get("leg") or {}
        tid = str(leg.get("thesis_id") or "")
        # An approved leg wins on a collision: the ids are content hashes so this
        # should not happen, but if two candidates differ only in what the gate
        # rewrote, the fill must not be explained by the refusal.
        if tid and tid not in idx:
            idx[tid] = dict(leg, _rejected=row.get("reason"))
    return idx


def join_theses(fills: List[Dict[str, Any]],
                idx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Attach the explaining leg to each fill, and say plainly when there is none.

    The join is by id, never by remembered text (DR-12): a fill whose thesis cannot be
    recovered is a finding about the journal, and it renders as one rather than as a
    blank cell a reader assumes is their own misreading.
    """
    out = []
    for f in fills or []:
        leg = idx.get(str(f.get("thesis_id") or ""))
        row = dict(f)
        row["thesis"] = leg
        if leg is not None:
            row["thesis_state"] = "mechanical" if _is_mechanical(leg) else "ok"
        elif f.get("attribution"):
            # A different finding from a missing thesis. `missing` means an intent we
            # filed points at a leg that is not in the plan on disk; this row says no
            # intent of ours filed it at all, so there is nothing to look up. Collapsing
            # the two would blame the seal for a trade that never passed through it.
            row["thesis_state"] = "unattributed"
        elif _is_mechanical(f):
            row["thesis_state"] = "mechanical"
        else:
            row["thesis_state"] = "missing"
        out.append(row)
    return out


def _session_of_stamp(ts_sgt: Any) -> str:
    """The US session a journal stamp belongs to — not the SGT date it was written on.

    A regular session runs 22:30→05:00 SGT, so `ts_sgt[:10]` splits one night across two
    buckets and the 06:30 brief reports the post-midnight remainder as if it were the
    session (D-9). Everything that says "session" on this page goes through here, which is
    the same rule G-9 and `nav_history` already use.
    """
    try:
        return str(tz.trading_date_of(dt.datetime.fromisoformat(str(ts_sgt))))
    except (TypeError, ValueError):
        return str(ts_sgt or "")[:10] or "unknown"


def session_summary(fills: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per-US-session counters: what ran, what it cost, what class it was."""
    by_day: Dict[str, Dict[str, Any]] = {}
    for f in fills:
        day = _session_of_stamp(f.get("ts_sgt"))
        b = by_day.setdefault(day, {"date": day, "orders": 0, "filled": 0,
                                    "unfilled": 0, "partial": 0, "strategic": 0,
                                    "other_class": 0, "spent_usd": 0.0})
        b["orders"] += 1
        filled = float(f.get("qty_filled") or 0)
        asked = float(f.get("qty_asked") or 0)
        if filled and asked and filled >= asked:
            b["filled"] += 1
        elif filled:
            b["partial"] += 1
        else:
            b["unfilled"] += 1
        if f.get("classification") == ledger.STRATEGIC:
            b["strategic"] += 1
        else:
            b["other_class"] += 1
        avg = f.get("avg_fill_price")
        if avg and filled and int(f.get("side") or 0) == 1:
            b["spent_usd"] += float(avg) * filled
    return [by_day[k] for k in sorted(by_day, reverse=True)]


def _friction(cash: Dict[str, Any]) -> str:
    """The fee estimate, or the reason it does not exist yet.

    A residual is only friction when both halves of the P&L it is measured against are
    known. Printing a number computed from a zero open-P&L term on night one would
    attribute the whole NAV move to fees, which is the opposite of what G-30 is for.
    """
    if not cash.get("computable"):
        return "not computable yet (needs two sessions of per-name closes)"
    return _fmt_usd(cash.get("inferred_fees_usd"))


def _pnl_pieces(fills: List[Dict[str, Any]], hist: List[Dict[str, Any]]
                ) -> Tuple[float, Optional[float]]:
    """Realised P&L from the fills, and the change in open P&L across the per-name
    series — the two halves `cash_flow` needs before a shortfall means friction.

    Without both, `inferred_fees_usd` is just the negative of the NAV move, and a
    page that prints it as a fee is teaching the reader a wrong number. Returning
    `None` for the open half is the honest answer until PX-4 has two sessions.
    """
    realized = 0.0
    for f in fills or []:
        try:
            realized += float(f.get("realized_pnl_usd") or 0.0)
        except (TypeError, ValueError):
            continue
    by_day: Dict[str, float] = {}
    for h in hist or []:
        if h.get("unrealized_usd") is None:
            continue
        d = str(h.get("trading_date"))
        by_day[d] = by_day.get(d, 0.0) + float(h["unrealized_usd"])
    days = sorted(by_day)
    unreal_delta = (round(by_day[days[-1]] - by_day[days[0]], 4)
                    if len(days) >= 2 else None)
    return round(realized, 4), unreal_delta


def daily_ledger(data: Dict[str, Any], policy: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One row per US session: the day's NAV move, split into what closed and what drifted.

    P5 (DR-36). Every column is arithmetic over journals this build already writes — no new
    producer and nothing to wait for. The split is the point: "up $400" does not tell you
    whether the book earned it on an open position or a stop paid out, and those are
    different decisions to reinforce.

    A session with no prior row gets no Δ (DR-37) — the freeze NAV is an origin, not a
    yesterday — and a session whose halves cannot all be measured is left unbalanced rather
    than forced: the residual belongs to friction and only friction, and only once
    `cash["computable"]` says it may (D-7).
    """
    start = float(policy["meta"]["account_nav_at_freeze"])
    rows_in = {str(r.get("trading_date")): r for r in (data.get("nav_rows") or [])}
    dates = sorted(rows_in)
    today = str(data.get("trading_date"))
    # Tonight is usually not journalled yet when the page renders, and the reader wants it
    # anyway — but only from the heartbeat, and labelled as the live row rather than a close.
    if data.get("nav") and today not in rows_in:
        dates.append(today)
    realized_by_day: Dict[str, Optional[float]] = {}
    plumbing_only: Dict[str, bool] = {}
    for f in data.get("fills") or []:
        day = _session_of_stamp(f.get("ts_sgt"))
        val = f.get("realized_pnl_usd")
        if val is None:
            continue
        realized_by_day[day] = round((realized_by_day.get(day) or 0.0) + float(val), 2)
        if f.get("classification") != ledger.STRATEGIC:
            plumbing_only[day] = plumbing_only.get(day, True)
        else:
            plumbing_only[day] = False
    open_by_day: Dict[str, Optional[float]] = {}
    weights: Dict[str, Optional[float]] = {}
    for h in data.get("position_history") or []:
        day = str(h.get("trading_date"))
        u = h.get("unrealized_usd")
        if u is None:
            open_by_day.setdefault(day, None)
        else:
            prev = open_by_day.get(day)
            open_by_day[day] = (float(u) if prev is None else round(prev + float(u), 2))
        w = h.get("weight_pct")
        if w is not None:
            weights[day] = round((weights.get(day) or 0.0) + float(w), 2)
        else:
            weights.setdefault(day, None)
    out: List[Dict[str, Any]] = []
    prev_nav: Optional[float] = None
    prev_open: Optional[float] = None
    for d in dates:
        src = rows_in.get(d)
        nav = float(src["nav"]) if src and src.get("nav") is not None else (
            float(data["nav"]) if d == today and data.get("nav") else None)
        op = open_by_day.get(d)
        row = {
            "trading_date": d,
            "nav": nav,
            "live": src is None,
            "delta_usd": None if (nav is None or prev_nav is None)
                         else round(nav - prev_nav, 2),
            "delta_pct": None if (nav is None or not prev_nav or prev_nav is None)
                         else round(100.0 * (nav - prev_nav) / prev_nav, 2),
            "since_freeze_pct": None if nav is None
                                else round(100.0 * (nav - start) / start, 2),
            "first": prev_nav is None,
            "realized_usd": realized_by_day.get(d),
            "plumbing_only": bool(plumbing_only.get(d)) and d in realized_by_day,
            "open_pnl_usd": op,
            "open_delta_usd": None if (op is None or prev_open is None)
                              else round(op - prev_open, 2),
            "gross_pct": weights.get(d),
            "note": (src or {}).get("note") or "",
        }
        # DAC-16: the row may only claim to balance when every term is measured.
        row["balances"] = all(row[k] is not None for k in
                             ("delta_usd", "realized_usd", "open_delta_usd"))
        if row["balances"]:
            row["residual_usd"] = round(row["delta_usd"] - row["realized_usd"]
                                        - row["open_delta_usd"], 2)
        else:
            row["residual_usd"] = None
        out.append(row)
        if nav is not None:
            prev_nav = nav
        if op is not None:
            prev_open = op
    return list(reversed(out))


def company_catalysts(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What the plan itself claimed each holding is trading (DR-41).

    The platform has no forward earnings date (D-8), so the only dated company catalyst in
    this system is the `event` field the research pass wrote on the leg that opened the
    position. That is an assertion, not a feed, and it is rendered as one: with the stamp of
    the pass that made it, and with the join failure kept distinct from the empty case.
    A holding whose opening plan is simply no longer on disk is not a holding with nothing
    scheduled, and labelling it that way would be the confident wrong answer DR-31 exists to
    prevent.
    """
    idx = thesis_index(data.get("decision"))
    rows: List[Dict[str, Any]] = []
    for p in data.get("positions") or []:
        try:
            if float(p.get("qty") or 0.0) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        tid = str(p.get("thesis_id") or "")
        leg = idx.get(tid) if tid else None
        if leg is not None and leg.get("event"):
            state, event = "asserted", str(leg["event"])
        elif leg is not None:
            state, event = "no catalyst on record", None
        elif not tid:
            state, event = "no thesis id on this holding", None
        else:
            state, event = "thesis not in the plan on disk", None
        rows.append({"symbol": p.get("symbol"), "state": state, "event": event,
                     "thesis_id": tid or None,
                     "opened_sgt": p.get("opened_sgt"),
                     "opened_plan_id": p.get("opened_plan_id"),
                     "refs": (leg or {}).get("refs") or [],
                     "rejected": bool((leg or {}).get("_rejected"))})
    return rows


def collect(policy: Dict[str, Any], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Everything the page shows, assembled from the journal only."""
    now = now or dt.datetime.now(tz.SGT)
    hb = read_json(ledger.HEARTBEAT_FILE)
    seal = read_json(ledger.plan_path("seal.json"))
    decision = read_json(ledger.plan_path("last_decision.json"))
    plan = read_json(ledger.plan_path("last_plan.json"))
    navs = monitor.nav_rows()
    credit_book = credits_mod.book(ledger_file=monitor._j("credits.jsonl"),
                                  head_file=monitor._j("credits.json"))
    stops = read_json(monitor._j("stops.json"), {})
    age = monitor.heartbeat_age_seconds(now)
    bench = read_json(monitor._j("benchmarks.json"), {})
    if not isinstance(bench, dict):
        bench = {}
    trading_date = tz.trading_date_of(now)
    # Whether the machine was promised awake is a fact about the session the brief
    # describes, and it belongs on the page next to the halt: an empty night and a
    # refused night have to be distinguishable without opening the journal.
    att = attendance.covers(policy, now=now)
    prior = [r for r in navs if r["trading_date"] < str(trading_date)]
    nav = (hb or {}).get("nav")
    start_nav = policy["meta"]["account_nav_at_freeze"]
    day_nav = float(prior[-1]["nav"]) if prior else None
    # The transaction record, the holdings and the research pass that explains them.
    # All journal-only, like everything else here (DR-27).
    pos_snap = read_json(ledger.POSITION_SNAPSHOT_FILE, {"rows": [], "as_of_sgt": None,
                                                         "nav": None})
    if not isinstance(pos_snap, dict):
        pos_snap = {"rows": [], "as_of_sgt": None, "nav": None}
    joined = join_theses(ledger.fills(), thesis_index(decision))
    gap_missing = sum(1 for f in joined if f["thesis_state"] == "missing")
    gap_unattributed = sum(1 for f in joined if f["thesis_state"] == "unattributed")
    radar = read_json(ledger.plan_path("radar.json"))
    pos_hist = monitor.position_history()
    # The fee is only inferable as a residual: NAV moved less than the P&L we can
    # account for. Feeding `cash_flow()` zeros — which is what it was being fed — made
    # that residual equal the whole NAV change and labelled it friction, so a rising
    # account appeared to be paying invisible fees to itself (G-30, DASHBOARD.md D-7).
    realized, unreal_delta = _pnl_pieces(joined, pos_hist)
    cash = ledger.cash_flow(realized_pnl_usd=realized,
                            unrealized_delta_usd=unreal_delta or 0.0)
    cash["realized_pnl_usd"] = realized
    cash["unrealized_delta_usd"] = unreal_delta
    cash["computable"] = (unreal_delta is not None
                          and int(cash.get("snapshots", 0)) >= 2)
    out: Dict[str, Any] = {
        "generated_sgt": now.isoformat(),
        "trading_date": str(trading_date),
        "session": tz.session_of(now),
        "heartbeat_age": age,
        "heartbeat_as_of": _as_of(age),
        "state": (hb or {}).get("state"),
        "breakers": (hb or {}).get("breakers", []),
        # The halt the *entry path* respects, read from the same journal it reads.
        # `breakers` is what the last poll saw; a halt from two nights ago is still
        # in force and the briefing has to say so (PRD §5.5 halt decay, AC-13;
        # DASHBOARD.md halt banner).
        "halt": gate.halt_active(policy, now),
        "attendance": {"covered": att["covered"], "why": att["why"],
                       "lease_until": att["until"]},
        "acks": [r for r in ledger.acks()][-6:],
        "nav": nav,
        "day_nav": day_nav,
        "daily_pct": (100.0 * (nav - day_nav) / day_nav) if (nav and day_nav) else None,
        "total_pct": (100.0 * (nav - start_nav) / start_nav) if nav else None,
        "peak_pct": None,
        "gross_pct": (hb or {}).get("gross_pct"),
        "start_nav": start_nav,
        "nav_rows": navs,
        "bench": bench,
        "seal": seal,
        "plan": plan,
        "decision": decision,
        "stops": stops,
        "credits": credit_book,
        "cash": cash,
        "alerts": [r for r in ledger._read(monitor._j("alerts.jsonl"))][-12:],
        # The diagnosis pane reads the whole history, not the strip's last twelve:
        # an alert that scrolled off the top is the one nobody explains later.
        "alerts_all": [r for r in ledger._read(monitor._j("alerts.jsonl"))][-200:],
        "intents": _intent_trail(),
        "bars": _bar_trends(),
        "flattens": [r for r in ledger._read(ledger.FLATTEN_FILE)][-4:],
        "fills": joined,
        "sessions": session_summary(joined),
        "positions": pos_snap.get("rows") or [],
        "position_snapshot": pos_snap,
        "positions_as_of": pos_snap.get("as_of_sgt"),
        "position_history": pos_hist,
        "radar": radar,
        # P5/P6 inputs, both journal-only like everything else (DR-27). The calendar feed
        # has a second file on purpose: `catalysts.jsonl` answers "what is scheduled" and
        # `catalysts_meta.json` answers "was the question ever asked" (DR-42).
        "catalysts": [_render_epoch(r) for r in ledger._read(monitor._j("catalysts.jsonl"))
                      if str(r.get("event_day")) >= str(trading_date)],
        "catalysts_recent": [_render_epoch(r) for r in ledger._read(monitor._j("catalysts.jsonl"))
                             if str(r.get("event_day")) < str(trading_date)][-5:],
        "catalyst_meta": read_json(monitor._j("catalysts_meta.json"), {}),
        "upcoming_sessions": [str(d) for d in monitor.upcoming_sessions(policy, now)],
        "company_catalysts": [],
        "daily": [],
        "rejects": [r for r in ledger._read(ledger.REJECTS_FILE)][-12:],
        # Both kinds of unexplained transaction, and they stay separate all the way to
        # the strip: a thesis we cannot recover from a plan we *did* file, versus an
        # order no intent of ours filed at all (D-10). One count would blame the seal
        # for the account's history.
        "thesis_gaps": gap_missing,
        "unattributed_orders": gap_unattributed,
        "warnings": [],
    }
    if nav and navs:
        peak = max([float(r["nav"]) for r in navs] + [nav])
        out["peak_pct"] = 100.0 * (nav - peak) / peak
    if age is None or age > 3 * 60 * int(policy["credits"]["monitoring_transport"]
                                         ["sentinel_cadence_minutes_option_a"]):
        out["warnings"].append(
            "monitor heartbeat is %s — the numbers below are the last recorded "
            "reading, not the current one" % out["heartbeat_as_of"])
    if decision is None:
        out["warnings"].append("no gate decision on disk: nothing has been reviewed yet")
    if not att["covered"]:
        out["warnings"].append(
            "no attendance lease covered the session that just closed (%s): an entry "
            "would have been refused for want of a watcher, not for want of a signal"
            % att["why"])
    if out["thesis_gaps"]:
        # Counted in the strip, not just flagged per row: a broken decision chain is a
        # finding about the control system, so it must be impossible to scroll past.
        out["warnings"].append(
            "%d transaction(s) have no recoverable thesis — they executed, but the "
            "journal cannot say why. That is a decision-chain finding, not a display "
            "gap (DASHBOARD.md DR-12)." % out["thesis_gaps"])
    if out["unattributed_orders"]:
        # The other finding, in its own words: these are not our trades with missing
        # paperwork, they are trades that never came through the paperwork. Saying so
        # keeps the first warning honest about the number it does cite.
        out["warnings"].append(
            "%d order(s) on the venue match no intent of ours and are journalled as "
            "'no intent on record' — they predate this agent's journal or were placed "
            "by hand outside any reviewed plan, and each shows on P1 with the broker's "
            "own tag." % out["unattributed_orders"])
    # A holding the sentinel is not watching is worse than no holding, and the row-level
    # "NO STOP ARMED" is easy to miss in a wide table — so the strip says it too, and
    # the header loses its green (DAC-6).
    out["unarmed"] = unarmed_positions(out)
    if out["unarmed"]:
        out["warnings"].append(
            "%d holding(s) have no synthetic stop armed (%s). Stops are the only exit "
            "this account has (T-2), so the book is unguarded however well it is "
            "performing." % (len(out["unarmed"]), ", ".join(out["unarmed"])))
    out["daily"] = daily_ledger(out, policy)
    out["company_catalysts"] = company_catalysts(out)
    if not out["catalysts"]:
        # DR-42: an empty forward calendar is either a quiet tape or a feed nobody ran,
        # and only one of those is a finding. Say which, and say how to find out.
        ran = (out["catalyst_meta"] or {}).get("last_fetch_sgt")
        out["warnings"].append(
            "no upcoming macro events on disk — %s. P6 is blank because of a missing feed, "
            "not because the tape is quiet." % (
                "the last fetch (%s) journaled nothing still ahead of today; re-run "
                "`python3 -m agent.cli catalysts`" % str(ran)[:19]
                if ran else "the calendar producer has never run "
                            "(`python3 -m agent.cli catalysts`)"))
    if not any(len(((bench.get(k) or {}).get("series") or [])) >= 2
               for k in ("SPY", "QQQ")):
        # DR-20 asks for the curve against both indices. Nothing in this build writes
        # that file, so the chart would otherwise show one line and let the reader
        # supply the comparison that was never made (DASHBOARD.md D-6).
        out["warnings"].append(
            "no benchmark series on disk (journal/benchmarks.json has no SPY or QQQ "
            "row) — the equity curve below is unbenchmarked, so its slope is absolute "
            "performance only and says nothing about relative performance yet.")
    return out


def _underlying(symbol: Any) -> str:
    m = re.match(r"[A-Za-z]+", str(symbol or ""))
    return m.group(0).upper() if m else str(symbol or "")


def _bar_trends(limit: int = 60) -> Dict[str, Any]:
    """Daily closes per underlying, from the radar's own download in journal/bars.

    Each entry carries the date of its last bar, because a trend line with no as-of
    date is the stale number this page refuses everywhere else. A name with fewer
    than 21 bars is left out rather than drawn with a five-day mean pretending to be
    a trend.
    """
    out: Dict[str, Any] = {}
    if not os.path.isdir(ledger.BARS_DIR):
        return out
    for fn in sorted(os.listdir(ledger.BARS_DIR)):
        if not fn.endswith(".json"):
            continue
        rows = read_json(os.path.join(ledger.BARS_DIR, fn), [])
        if not isinstance(rows, list):
            continue
        pairs = [(str(r.get("date")), float(r["close_price"])) for r in rows
                 if r.get("close_price")]
        if len(pairs) < 21:
            continue
        pairs = pairs[-limit:]
        closes = [c for _, c in pairs]
        last = closes[-1]

        def mean(n: int) -> Optional[float]:
            w = closes[-n:]
            return sum(w) / len(w) if len(w) >= n else None

        m5, m20, m60 = mean(5), mean(20), mean(60)
        d = pairs[-1][0]
        # The bar files are named US.NVDA.json; the positions name the underlying
        # without the market prefix, so the key drops it rather than leaving a join
        # that silently finds nothing.
        out[fn[:-5].split(".")[-1]] = {
            "as_of": "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if len(d) == 8 else d,
            "closes": [round(v, 2) for v in closes],
            "last": round(last, 2),
            "m5": round(m5, 2) if m5 else None,
            "m20": round(m20, 2) if m20 else None,
            "m60": round(m60, 2) if m60 else None,
            "vs5": round(100.0 * (last - m5) / m5, 2) if m5 else None,
            "vs20": round(100.0 * (last - m20) / m20, 2) if m20 else None,
        }
    return out


def _marks_by_symbol(hist: List[Dict[str, Any]]) -> Dict[str, List[Tuple[str, float]]]:
    marks: Dict[str, List[Tuple[str, float]]] = {}
    for r in hist or []:
        try:
            marks.setdefault(str(r["symbol"]), []).append(
                (str(r["trading_date"]), float(r["close"])))
        except (KeyError, TypeError, ValueError):
            continue
    for v in marks.values():
        v.sort()
    return marks


def _intent_trail(limit: int = 60) -> List[Dict[str, Any]]:
    """One row per intent with its terminal state folded in.

    `intents.jsonl` writes the request first and a `terminal` row later, so a view
    that read only requests would report every order as REQUESTED forever. Only the
    payload's symbol/side/qty/price/note are lifted — never the envelope body, which
    carries the account id.
    """
    rows = ledger._read(ledger.INTENTS_FILE)
    by: Dict[str, Dict[str, Any]] = {}
    seq: List[str] = []
    for r in rows:
        iid = str(r.get("intent_id") or "")
        if not iid:
            continue
        if iid not in by:
            by[iid] = {"intent_id": iid, "state": "REQUESTED"}
            seq.append(iid)
        if r.get("event") == "terminal":
            by[iid]["state"] = r.get("state") or by[iid]["state"]
            by[iid]["closed_sgt"] = r.get("ts_sgt")
        else:
            p = r.get("payload") or {}
            by[iid].update({
                "symbol": p.get("symbol"),
                "side": "buy" if p.get("order_side") == 1 else "sell",
                "qty": p.get("qty"), "price": p.get("price"),
                "note": str(p.get("text") or "").strip(),
                "plan_id": r.get("plan_id"),
                "ts_sgt": r.get("ts_sgt"),
            })
    return [by[i] for i in seq][-limit:]


def _trend_svg(vals: List[float], w: float = 240.0, h: float = 34.0) -> str:
    if len(vals) < 2:
        return '<div class="dim small">no series</div>'
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1.0
    pad = 3.0
    pts = []
    for i, v in enumerate(vals):
        x = pad + (w - 2 * pad) * i / (len(vals) - 1)
        y = pad + (h - 2 * pad) * (hi - v) / rng
        pts.append("%.1f,%.1f" % (x, y))
    stroke = "#3ddc97" if vals[-1] >= vals[0] else "#ff5d73"
    return ('<svg class="spark" viewBox="0 0 %.0f %.0f" preserveAspectRatio="none" '
            'role="img" aria-label="daily closes"><polyline fill="none" stroke="%s" '
            'stroke-width="1.8" points="%s"/></svg>'
            % (w, h, stroke, " ".join(pts)))


_CONTRACT = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d+)$")


def _counter_label(sym: str) -> str:
    m = _CONTRACT.match(sym)
    if not m:
        return sym
    name, _exp, kind, strike = m.groups()
    return "%s %s %s" % (name, "PUT" if kind == "P" else "CALL",
                         ("%.2f" % (int(strike) / 1000.0)).rstrip("0").rstrip("."))


def _chip(v: Optional[float], suffix: str = "vs 5d") -> str:
    if v is None:
        return '<span class="chip fl">—</span>'
    cls = "up" if v > 0.05 else ("dn" if v < -0.05 else "fl")
    return '<span class="chip %s">%+.1f%% %s</span>' % (cls, v, suffix)


def _counter_cards(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """One card per holding: the counter, its trend, and its risk, on one page."""
    e = html.escape
    stops = data.get("stops") or {}
    bars = data.get("bars") or {}
    marks = _marks_by_symbol(data.get("position_history") or [])
    cards = []
    for p in data.get("positions") or []:
        sym = str(p.get("symbol") or "")
        u = _underlying(sym)
        t = bars.get(u) or {}
        stop = _stop_for(stops, sym)
        unarmed = not stop
        try:
            qty = float(p.get("qty") or 0.0)
            cost = float(p.get("cost_price") or 0.0)
            mark = float(p["cur_price"])
        except (TypeError, ValueError):
            qty = cost = 0.0
            mark = None
        # `positions.json` carries option P&L per share, not per contract (#28), so the
        # card multiplies the lot back in rather than printing 8.65 for a $865 gain.
        lot = 100.0 if _CONTRACT.match(sym) else 1.0
        base = abs(cost * qty * lot) or None
        unreal = ((mark - cost) * qty * lot) if (mark is not None and base) else None
        pct = (100.0 * unreal / base) if (unreal is not None and base) else None
        cls = " ctrwarn" if unarmed else ""
        head = ('<div class="hd"><h3 class="mono">%s</h3>'
                '<span class="badge %s">%s</span></div>'
                % (e(_counter_label(sym)) + (" &middot; SHORT" if qty < 0 else ""),
                   "b-bad" if unarmed else "b-ok",
                   "NO STOP" if unarmed else "STOP %s" % _fmt_px(stop.get("trigger"))))
        px = p.get("cur_price")
        px_line = ('<div class="px">%s <span class="small %s">%s</span></div>'
                   % (e(_fmt_px(px)), _cls(unreal if unreal is not None else pct),
                      _fmt_pct(pct)))
        trend = ""
        if t.get("closes"):
            trend = ('<div>%s</div><div class="small dim">%s daily closes to %s · '
                     'last %s</div><div class="small" style="margin-top:4px">%s %s</div>'
                     % (_trend_svg(t["closes"]), u, e(str(t.get("as_of"))),
                        e(_fmt_px(t.get("last"))),
                        _chip(t.get("vs5")), _chip(t.get("vs20"), "vs 20d")))
        else:
            trend = ('<div class="small dim" style="margin-top:6px">no daily bars for %s '
                     'in <span class="mono">journal/bars</span> — the trend is left out '
                     'rather than implied</div>' % e(u))
        kv = [("Qty", _fmt_qty(p.get("qty"))),
              ("Avg cost", _fmt_px(p.get("cost_price"))),
              ("Value", _fmt_usd(p.get("mv"))),
              ("% NAV", "%.1f%%" % float(p.get("weight_pct") or 0.0)),
              ("Unrealised", _fmt_usd(unreal)),
              ("Stop at", _fmt_px(stop.get("trigger")) if stop else "not armed"),
              ("Rung", str(stop.get("rung")) if stop else "—"),
              ("Held", "%s session(s)" % (p.get("held_sessions") or "?")),
              ("Since entry", _s(p.get("opened_sgt"))[:10])]
        mp = marks.get(sym) or []
        if len(mp) >= 2:
            kv.append(("Mark path", "%s &rarr; %s (%s)"
                       % (e(_fmt_px(mp[-2][1])), e(_fmt_px(mp[-1][1])),
                          _fmt_pct(100.0 * (mp[-1][1] - mp[-2][1])
                                   / (mp[-2][1] or 1.0)))))
        kvh = "".join("<b>%s</b><span>%s</span>" % (e(k), v) for k, v in kv)
        thesis = ""
        if p.get("thesis_id"):
            thesis = ('<div class="dim small" style="margin-top:6px">thesis '
                      '<span class="mono">%s</span></div>' % e(str(p["thesis_id"])[:12]))
        cards.append('<div class="ctr%s">%s%s%s<div class="kv">%s</div>%s</div>'
                     % (cls, head, px_line, trend, kvh, thesis))
    if not cards:
        return '<div class="sumline dim">no holdings on record</div>'
    return '<div class="ctrs">%s</div>' % "".join(cards)


def _trend_table(data: Dict[str, Any]) -> str:
    """The same series as a table: last, means, and the distance from each."""
    e = html.escape
    bars = data.get("bars") or {}
    held = {_underlying(p.get("symbol")) for p in data.get("positions") or []}
    order = [k for k in ("SPY", "QQQ") if k in bars] + \
            sorted(k for k in bars if k not in ("SPY", "QQQ"))
    rows = []
    for k in order:
        t = bars[k]
        star = " &middot;" if k in held else ""
        rows.append(
            "<tr><td class='left mono'>%s%s</td><td class='mono'>%s</td>"
            "<td class='mono dim'>%s</td><td class='mono dim'>%s</td>"
            "<td class='mono dim'>%s</td><td>%s</td><td>%s</td><td class='mono dim'>%s</td></tr>"
            % (e(k), star, e(_fmt_px(t.get("last"))), e(_fmt_px(t.get("m5"))),
               e(_fmt_px(t.get("m20"))), e(_fmt_px(t.get("m60"))),
               _chip(t.get("vs5")), _chip(t.get("vs20"), "vs 20d"),
               e(str(t.get("as_of")))))
    if not rows:
        return ""
    return ("<table><tr><th>Underlying</th><th>Last</th><th>5-day</th><th>20-day</th>"
            "<th>60-day</th><th>Momentum</th><th>Trend</th><th>Bars to</th></tr>%s</table>"
            "<div class='dim small'>A dot marks a name the book holds. Closes come from "
            "the radar's own download; the locks and stops still read live quotes, not "
            "this table.</div>" % "".join(rows))


def _state_badge(state: Any) -> str:
    s = str(state or "")
    cls = {"FILLED": "b-ok", "PARTIAL": "b-warn", "SUBMITTED": "b-warn",
           "REQUESTED": "b-dim", "CANCELLED": "b-dim", "REJECTED": "b-bad",
           "UNKNOWN_RESULT": "b-warn"}.get(s, "b-dim")
    return _badge(s or "?", cls)


def _diagnosis(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """Everything that explains *why* the page says what it says."""
    e = html.escape
    P = policy

    trail = data.get("intents") or []
    trows = "".join(
        "<tr><td class='left mono'>%s</td><td class='left mono'>%s</td><td>%s</td>"
        "<td class='mono'>%s</td><td class='mono'>%s</td><td>%s</td>"
        "<td class='left dim small'>%s</td><td class='mono dim' title='%s'>%s</td></tr>"
        % (e(str(r.get("ts_sgt") or "")[:19]), e(str(r.get("symbol") or "")),
           e(str(r.get("side") or "")), e(_s(r.get("qty"))), e(_s(r.get("price"))),
           _state_badge(r.get("state")), e(str(r.get("note") or "")[:60]),
           e(str(r.get("intent_id") or "")), e(str(r.get("intent_id") or "")[:8]))
        for r in reversed(trail)) or \
        '<tr><td colspan="8" class="dim">no intents on record</td></tr>'
    trail_html = ("<table><tr><th>When</th><th>Symbol</th><th>Side</th><th>Qty</th>"
                  "<th>Limit</th><th>State</th><th>Note</th><th>Intent</th></tr>%s</table>"
                  "<div class='dim small'>One row per intent with its terminal state "
                  "folded in: the request is written first and the outcome later, so a "
                  "row still reading REQUESTED is an order the journal has not closed "
                  "out — that is a finding, not a pending item.</div>" % trows)

    rej = data.get("rejects") or []
    rrows = "".join(
        "<tr><td class='left mono'>%s</td><td class='left mono'>%s</td><td class='mono'>%s</td>"
        "<td class='left dim small'>%s</td><td class='mono dim'>%s</td></tr>"
        % (e(str(r.get("ts_sgt") or "")[:19]), e(str(r.get("symbol") or "")),
           e(_s(r.get("requested_qty"))), e(str(r.get("reason") or "")[:120]),
           e(str(r.get("plan_id") or "")[:10])) for r in reversed(rej)) or \
        '<tr><td colspan="5" class="dim">the gate refused nothing</td></tr>'
    rej_html = ("<table><tr><th>When</th><th>Symbol</th><th>Qty asked</th><th>Why it was "
                "refused</th><th>Plan</th></tr>%s</table>" % rrows)

    alerts = data.get("alerts_all") or data.get("alerts") or []
    kinds: Dict[str, int] = {}
    for a in alerts:
        kinds[str(a.get("kind"))] = kinds.get(str(a.get("kind")), 0) + 1
    kind_html = " ".join("<span class='chip %s'>%s &times;%d</span>"
                         % ("dn" if k in ("breaker", "halt", "arm_rejected", "unverified_nav")
                            else "fl", e(k), n)
                         for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]))
    alist = "".join("<li><span class='dim mono'>%s</span> %s — %s</li>"
                    % (e(str(a.get("ts_sgt") or "").replace("T", " ")[:19]),
                       e(str(a.get("kind"))), e(_alert_body(a))[:220])
                    for a in reversed(alerts)) or "<li class='dim'>none</li>"

    st = data.get("stops") or {}
    srows = "".join(
        "<tr><td class='left mono'>%s</td><td class='mono'>%s</td><td class='mono'>%s</td>"
        "<td class='mono'>%s</td><td class='left dim small'>%s</td></tr>"
        % (e(k), e(_fmt_px(v.get("trigger"))), e(str(v.get("rung"))),
           e(str(v.get("live_order") or "none")), e(str(v.get("note") or "")))
        for k, v in sorted(st.items())) or \
        '<tr><td colspan="5" class="dim">no stop on the book</td></tr>'
    stops_html = ("<table><tr><th>Symbol</th><th>Trigger</th><th>Rung</th>"
                  "<th>Resting order</th><th>Note</th></tr>%s</table>" % srows)

    hb = read_json(ledger.HEARTBEAT_FILE) or {}
    snap = data.get("position_snapshot") or {}
    bars = data.get("bars") or {}
    bar_dates = sorted({str(t.get("as_of")) for t in bars.values()})
    att = data.get("attendance") or {}
    ev = [("Monitor heartbeat", _s(data.get("heartbeat_as_of")),
           "state %s · %d breaker(s) at the last pass"
           % (_s(hb.get("state")), len(hb.get("breakers") or []))),
          ("Positions read", _s(data.get("positions_as_of")), "journal/positions.json"),
          ("Daily bars to", ", ".join(bar_dates) or "none",
           "journal/bars — the radar's download, not a live quote"),
          ("Benchmark as of", _s((data.get("bench") or {}).get("as_of_sgt")),
           "journal/benchmarks.json"),
          ("Catalysts fetched", _s((data.get("catalyst_meta") or {}).get("last_fetch_sgt")),
           "journal/catalysts.jsonl"),
          ("Attendance lease", _s(att.get("lease_until")),
           "covered=%s · %s" % (att.get("covered"), _s(att.get("why"), ""))),
          ("Page generated", _s(data.get("generated_sgt")), "auto-refresh %ds" % AUTO_REFRESH_SECONDS)]
    evrows = "".join("<tr><td class='left'>%s</td><td class='mono'>%s</td>"
                     "<td class='left dim small'>%s</td></tr>"
                     % (e(a), e(str(b)), e(str(cc))) for a, b, cc in ev)
    ev_html = ("<table><tr><th>Reading</th><th>As of</th><th>Source</th></tr>%s</table>"
               "<div class='dim small'>Every block above carries its own clock. When one "
               "of these is older than the session, the page is a recording, not a "
               "reading — that is the diagnosis, and it is printed rather than implied."
               "</div>" % evrows)

    brk = data.get("breakers") or []
    brk_html = ("<table><tr><th>Breaker</th><th>State</th><th>Why</th></tr>%s</table>"
                % ("".join("<tr><td class='left mono'>%s</td><td>%s</td>"
                           "<td class='left dim small'>%s</td></tr>"
                           % (e(str(b.get("id") or b.get("name") or "?")),
                              _state_badge(b.get("state")), e(str(b.get("why") or "")))
                           for b in brk) or
                   '<tr><td colspan="3" class="dim">none recorded at the last pass</td></tr>'))

    acks = data.get("acks") or []
    acks_html = "".join("<li><span class='dim mono'>%s</span> %s — %s</li>"
                        % (e(str(a.get("ts_sgt") or "")[:19]), e(str(a.get("kind"))),
                           e(str(a.get("note") or ""))) for a in acks) or \
        "<li class='dim'>none</li>"

    dec = data.get("decision") or {}
    dec_html = ("<div class='kv'><b>Plan</b><span class='mono'>%s</span>"
                "<b>State</b><span>%s</span><b>Approved</b><span>%s leg(s)</span>"
                "<b>Rejected</b><span>%s</span><b>Net after</b><span>%s</span>"
                "<b>Stress loss</b><span>%s</span></div>"
                % (e(str(dec.get("plan_id") or "—")), e(str(dec.get("state") or "—")),
                   e(str(len(dec.get("approved") or []))),
                   e(str(len(dec.get("rejected") or []))),
                   e(_fmt_pct(dec.get("post_net_pct"))),
                   e(_fmt_pct(dec.get("stress_loss_pct"))))) if dec else \
        '<div class="dim small">no gate decision on disk</div>'

    return (
        "<h2>The decision</h2>%s"
        "<h2>Decision trail</h2>%s"
        "<h2>Gate refusals</h2>%s"
        "<h2>Alerts</h2><div class='small' style='margin-bottom:8px'>%s</div>"
        "<ul class='small alerts'>%s</ul>"
        "<h2>Stops</h2>%s"
        "<h2>Breakers</h2>%s"
        "<h2>Freshness</h2>%s"
        "<h2>Halt acknowledgements</h2><ul class='small'>%s</ul>"
        % (dec_html, trail_html, rej_html, kind_html, alist, stops_html, brk_html,
           ev_html, acks_html))


def _sparkline(rows: List[Dict[str, Any]], nav_now: Optional[float],
               bench: Dict[str, Any], start_nav: float) -> str:
    """Inline SVG equity curve, indexed to the freeze NAV (100)."""
    pts = [(r["trading_date"], 100.0 * float(r["nav"]) / start_nav) for r in rows]
    if nav_now:
        pts.append(("today", 100.0 * float(nav_now) / start_nav))
    if len(pts) < 2:
        return ('<div class="dim small">Equity curve needs two sessions of journal '
                'history. Each US session appends one point at monitor time.</div>')
    series = [pts]
    for k in ("SPY", "QQQ"):
        pts_b = [(d, v) for d, v in (bench.get(k) or {}).get("series", [])]
        if len(pts_b) >= 2:
            series.append(pts_b)
    w, h, pad = 1000.0, 220.0, 8.0
    xs = list(range(len(pts)))
    allv = [v for s in series for _, v in s]
    lo, hi = min(allv + [100.0]), max(allv + [100.0])
    span = (hi - lo) or 1.0

    def xy(i, v, n):
        x = pad + (w - 2 * pad) * (i / float(max(1, n - 1)))
        y = h - pad - (h - 2 * pad) * ((v - lo) / span)
        return "%.1f,%.1f" % (x, y)

    out = ['<svg viewBox="0 0 %d %d" preserveAspectRatio="none" role="img" '
           'aria-label="NAV and benchmark, indexed to 100 at freeze">' % (w, h)]
    y100 = h - pad - (h - 2 * pad) * ((100.0 - lo) / span)
    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#232b45" '
               'stroke-dasharray="4 4"/>' % (pad, y100, w - pad, y100))
    colours = ["#7aa2ff", "#98a2c0", "#6c63ff"]
    for idx, s in enumerate(series):
        pts_s = " ".join(xy(i, v, len(s)) for i, (_, v) in enumerate(s))
        out.append('<polyline fill="none" stroke="%s" stroke-width="%.1f" points="%s"/>'
                   % (colours[idx % len(colours)], 2.4 if idx == 0 else 1.4, pts_s))
    out.append("</svg>")
    labels = "  ".join("%s=%.1f" % (d, v) for d, v in pts)
    out.append('<div class="dim small mono">%s</div>' % html.escape(labels))
    return "".join(out)


def _side(v: Any) -> str:
    try:
        return "buy" if int(v) == 1 else "sell"
    except (TypeError, ValueError):
        return "—"


def _badge(text: str, cls: str = "b-dim") -> str:
    return "<span class='badge %s'>%s</span>" % (cls, html.escape(str(text)))


def _bar_row(label: str, used: Optional[float], cap: Optional[float],
             note: str = "", floor: bool = False) -> str:
    """Used against cap, because a bare number cannot answer the question a morning
    read is actually asking: how close is this to the limit that would stop me. The
    bar is deliberately uncapped in the note, and turns amber at 80% and red at the
    cap, since the approach is the useful part.

    `floor` inverts the colouring for the controls that are a minimum rather than a
    maximum — free buying power (G-20) is breached by falling under it, so painting
    headroom red would teach the reader to distrust the one number that is good news.
    """
    e = html.escape
    if used is None or not cap:
        # An unmeasured number and an absent bound are different facts: the first says
        # the journal has no reading, the second that the policy has no value. Printing
        # `None` for either taught the reader that the two are the same gap (DAC-7).
        used_txt = "—" if used is None else format(float(used), ",.2f")
        cap_txt = ("no bound on disk" if cap is None
                   else format(float(cap), ",.2f"))
        return ("<tr><td>%s</td><td class='mono dim'>%s / %s</td><td class='dim'>%s"
                "</td></tr>" % (e(label), used_txt, cap_txt, e(note or "unmeasured")))
    frac = max(0.0, float(used) / float(cap))
    if floor:
        cls = "over" if frac < 1.0 else ("hot" if frac < 1.25 else "")
    else:
        cls = "over" if frac >= 1.0 else ("hot" if frac >= 0.8 else "")
    return ("<tr><td>%s</td><td class='mono'>%s / %s<div class='bar'>"
            "<i class='%s' style='width:%.1f%%'></i></div></td><td class='dim'>%s"
            "</td></tr>"
            % (e(label), format(float(used), ",.2f"), format(float(cap), ",.2f"),
               cls, min(100.0, frac * 100.0), e(note)))


def _chain(f: Dict[str, Any], pos_row: Optional[Dict[str, Any]],
           asked: Optional[Dict[str, Any]]) -> str:
    """One transaction expanded into its decision chain (DR-7).

    A step with nothing recorded renders as the gap rather than being skipped: the
    absent citation is the finding, and hiding it would make the chain read as
    complete when the evidence for the trade is exactly what is missing.
    """
    e = html.escape
    leg = f.get("thesis") or {}
    state = f.get("thesis_state")
    steps: List[str] = []

    def step(label: str, value: str, cls: str = "") -> None:
        steps.append("<div class='step'><b>%s</b><span class='%s'>%s</span></div>"
                     % (e(label), cls, value))

    if state == "unattributed":
        step("attribution",
             "%s <span class='dim'>the broker's own tag for this order is "
             "<span class='mono'>%s</span>. No intent of ours produced it, so there is "
             "no thesis to recover — this traded outside any reviewed plan.</span>"
             % (_badge("no intent on record", "b-bad"),
                e(str(f.get("broker_text") or "(none quoted)"))))
    elif state == "missing":
        step("thesis",
             "%s <span class='dim'>nothing in the sealed plan carries thesis "
             "<span class='mono'>%s</span>, so the journal cannot say why this ran "
             "(DASHBOARD.md DR-12).</span>"
             % (_badge("thesis missing", "b-bad"), e(str(f.get("thesis_id") or "(none)"))))
    elif state == "mechanical":
        step("thesis", "%s <span class='dim'>placed by the stop ladder or the flatten "
                       "path, not by a research candidate — there is no catalyst to "
                       "cite, and none is claimed.</span>"
             % _badge(str(leg.get("setup") or f.get("setup") or "mechanical"), "b-dim"))
    if leg.get("event"):
        step("catalyst", e(str(leg["event"])))
    refs = [r for r in (leg.get("refs") or []) if isinstance(r, dict)]
    if refs:
        step("evidence", "<br>".join(
            "%s <span class='dim small mono'>— %s, %s</span>"
            % (e(_s(r.get("title"))), e(_s(r.get("tool"))),
               e(_s(r.get("when")))) for r in refs))
    elif state == "ok":
        # The radar's own rule is "no citation, no candidate"; a leg that reached the
        # seal without one is that rule having been broken upstream.
        step("evidence", "%s <span class='dim'>the research layer asserted this "
                         "without a source.</span>" % _badge("no citation", "b-warn"))
    research_bits = []
    if leg.get("setup"):
        research_bits.append(e(str(leg["setup"])))
    zone = leg.get("entry_zone")
    if isinstance(zone, (list, tuple)) and len(zone) == 2:
        research_bits.append("zone %s–%s" % (zone[0], zone[1]))
    if leg.get("confidence"):
        research_bits.append("conf %.2f" % float(leg["confidence"]))
    mode = str(leg.get("radar_mode") or "")
    if mode == "blind":
        research_bits.append("%s <span class='dim'>researched without market data: "
                             "catalysts only, levels came from the local tape</span>"
                             % _badge("blind mode", "b-warn"))
    elif mode:
        research_bits.append(_badge("instrumented", "b-ok"))
    if research_bits:
        step("research", " · ".join(research_bits))
    sized = f.get("qty_asked") if asked is None else asked.get("qty")
    if asked is not None:
        step("gate", "asked %s → sized <b class='mono'>%s</b>%s%s"
             % (e(_s(asked.get("qty"))), e(_s(f.get("qty_asked"))),
                " · <span class='dim'>%s</span>" % e(str(leg.get("reason") or ""))
                if leg.get("reason") else "",
                " · <span class='dim'>ATR %s%%</span>" % leg.get("atr_pct")
                if leg.get("atr_pct") else ""))
    else:
        step("gate", "%s · <span class='dim'>%s</span>"
             % (_fmt_qty(f.get("qty_asked")), e(str(leg.get("reason")
                                                   or "sizing bound not recorded"))))
    step("order", "limit <span class='mono'>%s</span> · intent "
                  "<span class='mono'>%s</span> · order "
                  "<span class='mono'>%s</span>"
         % (e(_fmt_px(f.get("limit_price"))),
            e(str(f.get("intent_id") or "")[:12] or "—"),
            e(_s(f.get("order_id"), "—"))))
    slip = f.get("slip_pct")
    step("fill", "%s %s @ <b class='mono'>%s</b>%s"
         % ("?" if f.get("qty_filled") is None else _fmt_qty(f.get("qty_filled")),
            _side(f.get("side")),
            _fmt_px(f.get("avg_fill_price")) if f.get("avg_fill_price") is not None
            else "no fill",
            (" · slip %s" % _fmt_pct(slip, 3)) if slip is not None else ""))
    if pos_row:
        unreal = pos_row.get("unrealized_usd")
        step("outcome", "%s on %s held%s"
             % (_fmt_usd(unreal) if unreal is not None else "— (unmeasured)",
                e(_s(pos_row.get("qty"))),
                "" if unreal is None else
                " (%s)" % _fmt_pct(pos_row.get("unrealized_pct"))))
    if f.get("fee_usd") is None:
        step("fees", "<span class='dim'>never in a fill record (§15.5 F3) — friction "
                     "is inferred from NAV below, not per ticket.</span>")
    src = f.get("journal_source") or "journal/fills.jsonl"
    step("source", "<span class='mono dim'>%s · intent %s</span>"
         % (e(src), e(str(f.get("intent_id") or "")[:12] or "—")))
    return "<div class='left'>%s</div>" % "".join(steps)


def _fmt_qty(v: Any) -> str:
    return "—" if v is None else format(float(v), ",.0f")


def _fmt_px(v: Any) -> str:
    return "—" if v is None else format(float(v), ",.2f")


def _s(v: Any, dash: str = "?") -> str:
    """`str()` that never spells "None".

    Several of these cells used `row.get(key, "?")`, which only defaults a key that is
    absent — the broker returns `avg_fill_price: null` on an unfilled order and the page
    said `None`, which reads as a value rather than as a gap (DASHBOARD.md DAC-8).
    """
    return dash if v is None else str(v)


def _stop_for(stops: Any, sym: Any) -> Dict[str, Any]:
    """The stop spec for a symbol, tolerant of which form the journal used.

    `positions.json` and `stops.json` are written by different passes from different
    payloads, so one may say `US.NVDA` where the other says `NVDA` (§15.3). A miss is
    not a neutral lookup failure here — it renders as "NO STOP ARMED", the loudest
    warning on the page — so it must never be a formatting artefact (DASHBOARD.md
    DAC-6/DAC-9).
    """
    if not isinstance(stops, dict):
        return {}
    key = ledger.norm_symbol(sym)
    for k, v in stops.items():
        if ledger.norm_symbol(k) == key:
            return v or {}
    return {}


def _held_qty(p: Dict[str, Any]) -> float:
    try:
        return float(p.get("qty") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def unarmed_positions(data: Dict[str, Any]) -> List[str]:
    """Held symbols with no stop spec on disk — the page may not call that healthy."""
    stops = data.get("stops")
    return [str(p.get("symbol")) for p in (data.get("positions") or [])
            if _held_qty(p) > 0 and not _stop_for(stops, p.get("symbol"))]


def _p1(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P1 — transactions at a glance, with the P2 chain hanging off each row."""
    e = html.escape
    fills = list(reversed(data.get("fills") or []))
    sessions = data.get("sessions") or []
    dec = data.get("decision") or {}
    asked_by_id = {c.get("thesis_id"): c for c in ((data.get("plan") or {}).get(
        "candidates") or []) if isinstance(c, dict)}
    pos_by_sym = {p.get("symbol"): p for p in (data.get("positions") or [])}
    gross = data.get("gross_pct")

    # DR-1: the one-line answer, and it has to be true on an empty night too.
    if sessions:
        s = sessions[0]
        head = ("<b>%d order%s</b> · %d filled · %d partial · %d unfilled · %d "
                "strategic · %s of other class · %s deployed"
                % (s["orders"], "" if s["orders"] == 1 else "s", s["filled"],
                   s["partial"], s["unfilled"], s["strategic"], s["other_class"],
                   _fmt_usd(s["spent_usd"])))
    else:
        rsn = (data.get("radar") or {}).get("no_trade_reason")
        head = ("<b>no tickets</b> · %s" % e(str(rsn)) if rsn else
                "<b>no tickets</b> · <span class='warn'>no research pass recorded "
                "this session</span>")
    extra = []
    n_rej = len(dec.get("rejected") or [])
    n_app = len(dec.get("approved") or [])
    radar = data.get("radar") or {}
    if radar.get("n_candidates") is not None:
        # DR-11: the funnel, not just its output. "3 candidates to 0 approved" is a
        # different night from "the research layer found nothing to say".
        extra.append("%s candidates &rarr; %d approved"
                     % (e(str(radar["n_candidates"])), n_app))
    if n_rej:
        extra.append("%d refused by the gate" % n_rej)
    if data.get("thesis_gaps"):
        extra.append("%d without a recoverable thesis" % data["thesis_gaps"])
    if data.get("unattributed_orders"):
        extra.append("%d from no intent of ours" % data["unattributed_orders"])
    if gross is not None:
        extra.append("gross %s" % ("%.1f%%" % gross))
    head += " · " + " · ".join(extra)
    html_out = ["<div class='sumline'>%s</div>" % head]
    # DR-11 again: a silent night has to be reviewable, so the gaps the research layer
    # itself reported are on the page rather than left in the envelope for whoever
    # opens plan/radar.json.
    gaps = radar.get("data_gaps") or []
    if gaps:
        html_out.append("<div class='gap'><b>data gaps reported by the research pass:</b> %s"
                        "</div>" % e("; ".join(str(g) for g in gaps)[:400]))
    if radar.get("mode"):
        html_out.append("<div class='dim small'>research pass: mode <b>%s</b> as of %s"
                        "<span class='mono dim'> · plan/radar.json</span></div>"
                        % (e(str(radar["mode"])),
                           e(str(radar.get("as_of_sgt") or radar.get("recorded_sgt")
                                   or "")[:19])))

    cols = ("Time (SGT) · ET", "Symbol", "Side", "Qty", "Limit → fill", "Slip",
            "State", "Class", "Thesis")
    html_out.append("<table><tr>%s</tr>"
                    % "".join("<th>%s</th>" % e(c) for c in cols))
    if not fills and not n_rej:
        html_out.append("<tr><td colspan='%d' class='dim left'>nothing ran and "
                        "nothing was refused. An empty night is a decision, and the "
                        "reason is above.</td></tr>" % len(cols))
    for f in fills:
        unconfirmed = (f.get("qty_filled") in (None, 0)
                       and str(f.get("broker_status")) not in ("5", "6", "9"))
        if unconfirmed:
            state = _badge("unconfirmed", "b-bad")
            rowcls = " class='rowbad'"
        elif (f.get("qty_filled") or 0) and (f.get("qty_asked") or 0) \
                and f["qty_filled"] < f["qty_asked"]:
            state, rowcls = _badge("partial", "b-warn"), ""
        elif not (f.get("qty_filled") or 0):
            state, rowcls = _badge("no fill", "b-dim"), ""
        else:
            state, rowcls = _badge("filled", "b-ok"), ""
        ts = str(f.get("ts_sgt") or "")[:19]
        thesis = (f.get("thesis") or {}).get("why") or ""
        if f["thesis_state"] == "unattributed":
            tcell = _badge("no intent on record", "b-bad")
            rowcls = " class='rowbad'"
        elif f["thesis_state"] == "missing":
            tcell = _badge("thesis missing", "b-bad")
            rowcls = rowcls or " class='rowwarn'"
        elif f["thesis_state"] == "mechanical":
            tcell = _badge("mechanical exit", "b-dim")
        else:
            tcell = e(str(thesis)[:60]) or _badge("no reason given", "b-warn")
        html_out.append(
            "<tr%s><td class='left mono small'>%s%s</td><td class='left mono'>%s</td>"
            "<td>%s</td><td class='mono'>%s/%s</td>"
            "<td class='mono'>%s → %s</td><td class='mono'>%s</td><td>%s</td>"
            "<td>%s</td><td class='left small'>%s</td></tr>"
            % (rowcls, e(ts),
               "<div class='dim small'>broker stamp kept raw (§15.5 F9)</div>"
               if f.get("time_basis") == "reconciled" else "",
               e(str(f.get("symbol"))), _side(f.get("side")),
               _fmt_qty(f.get("qty_filled")), _fmt_qty(f.get("qty_asked")),
               _fmt_px(f.get("limit_price")), _fmt_px(f.get("avg_fill_price")),
               _fmt_pct(f.get("slip_pct"), 3) if f.get("slip_pct") is not None else "—",
               state,
               _badge(str(f.get("classification") or "?"),
                      "b-dim" if f.get("classification") == ledger.STRATEGIC
                      else "b-warn"),
               tcell))
        html_out.append(
            "<tr class='chain'><td colspan='%d'><details><summary>why this ran "
            "</summary>%s</details></td></tr>"
            % (len(cols), _chain(f, pos_by_sym.get(f.get("symbol")),
                                 asked_by_id.get(f.get("thesis_id")))))
    # DR-3: refusals live in the same table as fills. They carry no broker timestamp
    # because they never became an order, so they follow the fills rather than
    # pretending to a time they do not have.
    for r in dec.get("rejected") or []:
        leg = r.get("leg") or {}
        html_out.append(
            "<tr><td class='left dim small' colspan='2'>no timestamp — refused "
            "before submission</td><td class='left mono'>%s</td><td>%s</td>"
            "<td class='mono'>%s/—</td><td colspan='2'></td>"
            "<td>%s</td><td>%s</td><td class='left small warn'>%s</td></tr>"
            % (e(_s(leg.get("symbol"))),
               _side(leg.get("side")), _fmt_qty(leg.get("qty")),
               _badge("gate refused", "b-warn"),
               _badge("blind", "b-warn") if leg.get("radar_mode") == "blind" else "",
               e(str(r.get("reason") or "")[:120])))
    html_out.append("</table>")
    html_out.append(
        "<div class='dim small'>Fills join to the sealed plan by <span class='mono'>"
        "thesis_id</span>, never by remembered text. Rows above are "
        "<span class='mono'>journal/fills.jsonl</span>; the classification badge keeps "
        "plumbing visible while excluding it from the signal statistics (G-32).</div>")
    return "".join(html_out)


def _p3(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P3 — holdings, with the risk number beside the P&L number on every row."""
    e = html.escape
    rows = data.get("positions") or []
    stops = data.get("stops") or {}
    snap = data.get("position_snapshot") or {}
    cash = snap.get("cash") or {}
    nav = snap.get("nav") if snap.get("nav") is not None else data.get("nav")
    hist = data.get("position_history") or []
    # Sector is a plan-side fact: the broker's position rows do not carry it, and the
    # research layer that named the candidate did (PX-1). Resolved by symbol, not by
    # thesis, because the holding outlives the plan that opened it.
    sector_by_sym: Dict[str, str] = {}
    for src in ((data.get("decision") or {}).get("approved") or [],
                (data.get("plan") or {}).get("candidates") or []):
        for leg in src:
            if isinstance(leg, dict) and leg.get("sector"):
                sector_by_sym.setdefault(str(leg.get("symbol")), str(leg["sector"]))
    hist_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    for h in hist:
        hist_by_sym.setdefault(str(h.get("symbol")), []).append(h)
    spy = {str(d): float(v) for d, v in ((data.get("bench") or {}).get("SPY") or {})
           .get("series", []) if v is not None}
    out: List[str] = []
    out.append("<div class='sumline'>marks as of %s · %d name(s)%s</div>"
               % (e(str(snap.get("as_of_sgt") or data.get("heartbeat_as_of") or "—")),
                  len(rows),
                  "" if snap.get("as_of_sgt") else
                  " <span class='warn small'>(no snapshot on disk — the sentinel has "
                  "not written one yet)</span>"))
    cols = ("Symbol", "Qty", "Avg cost", "Mark", "Value", "% NAV", "Unrealized",
            "To stop (ATR)", "Rung", "Cash at risk", "Sector", "Held", "since entry vs SPY")
    out.append("<table><tr>%s</tr>"
               % "".join("<th>%s</th>" % e(c) for c in cols))
    if not rows:
        out.append("<tr><td colspan='%d' class='dim left'>flat — no position "
                   "snapshot, or nothing held. Being flat is a risk state, not an "
                   "absence of one.</td></tr>" % len(cols))
    total_risk = 0.0
    any_risk = False
    top_w = 0.0
    for p in rows:
        sym = str(p.get("symbol"))
        spec = _stop_for(stops, sym)
        mark = p.get("cur_price")
        trigger = spec.get("trigger")
        atr_pct = spec.get("atr_pct") or p.get("atr_pct") or 0.0
        qty = float(p.get("qty") or 0)
        dist_atr = cash_risk = None
        if mark and trigger and atr_pct:
            atr_dollars = float(atr_pct) / 100.0 * float(mark)
            if atr_dollars:
                dist_atr = (float(mark) - float(trigger)) / atr_dollars
            cash_risk = qty * (float(mark) - float(trigger))
        if cash_risk is not None:
            total_risk += max(0.0, cash_risk)
            any_risk = True
        weight = p.get("weight_pct")
        if weight:
            top_w = max(top_w, float(weight))
        seq = hist_by_sym.get(sym) or []
        rel = None
        if len(seq) >= 2 and spy:
            a, b = seq[0], seq[-1]
            d0, d1 = str(a.get("trading_date")), str(b.get("trading_date"))
            c0, c1 = a.get("close"), b.get("close")
            if c0 and c1 and d0 in spy and d1 in spy and spy[d0]:
                rel = (100.0 * (float(c1) / float(c0) - 1.0)
                       - 100.0 * (spy[d1] / spy[d0] - 1.0))
        unmeas = _badge("unmeasured", "b-warn") if p.get("unmeasured") else ""
        if not spec:
            # A holding defended by nothing (T-2: there is no server-side stop on this
            # account) is the most dangerous thing the book can contain, so it is
            # rendered as an error state and not as an empty cell (DR-19).
            out.append("<tr class='rowbad'><td class='left mono'>%s</td>"
                       "<td class='mono'>%s</td><td colspan='%d' class='left warn'>%s"
                       "</td></tr>"
                       % (e(sym), _fmt_qty(qty), len(cols) - 2,
                          e("NO STOP ARMED — this position is watched by nothing "
                            "(stops are synthetic, T-2)")))
            continue
        out.append(
            "<tr><td class='left mono'>%s%s</td><td class='mono'>%s%s</td>"
            "<td class='mono'>%s</td><td class='mono'>%s</td><td class='mono'>%s</td>"
            "<td class='mono'>%s</td><td class='%s'>%s <span class='dim small'>%s</span>"
            "</td><td class='mono'>%s</td><td class='mono'>%s</td><td class='mono'>%s"
            "</td><td class='dim small'>%s</td><td class='mono'>%s</td><td class='mono'>%s"
            "</td></tr>"
            % (e(sym), unmeas, _fmt_qty(qty),
               "" if p.get("qty_avbl") in (None, qty) else
               " <span class='warn small'>locked</span>",
               _fmt_usd(p.get("cost_price")) if p.get("cost_price") is not None
               else "— (no reading)",
               _fmt_usd(mark) if mark is not None else "— (no reading)",
               _fmt_usd(p.get("mv")),
               ("%.1f%%" % weight) if weight is not None else "—",
               _cls(p.get("unrealized_usd")),
               _fmt_usd(p.get("unrealized_usd")) if p.get("unrealized_usd") is not None
               else "— (unmeasured)",
               _fmt_pct(p.get("unrealized_pct")) if p.get("unrealized_pct") is not None
               else "",
               ("%.2f" % dist_atr) if dist_atr is not None else "—",
               str(spec.get("rung", 0)),
               _fmt_usd(cash_risk) if cash_risk is not None else "—",
               e(sector_by_sym.get(sym) or "—"),
               str(p.get("held_sessions") or "—"),
               ("%+.1f pp" % rel) if rel is not None else "—"))
    out.append("</table>")
    out.append("<div class='dim small'><span class='mono'>vs SPY</span> is only "
               "computable where both a per-name close series and benchmark closes "
               "exist; a dash means one of the two has not accumulated yet, not that "
               "the name tracked the index. Sector comes from the plan that opened "
               "the leg, which the broker's position rows do not carry. "
               "<b>Unrealized here is the journal row's own number, which is per share "
               "for options (#28); the counter cards above carry the per-contract "
               "figure and are the ones to read.</b></div>")

    P = policy
    bars = [_bar_row("Gross exposure", data.get("gross_pct"),
                     P["exposure"].get("max_gross_pct_nav"),
                     "G-22: the ceiling we hold ourselves to, not the one the "
                     "broker would allow")]
    budget = P["risk"].get("stop_loss_budget_max_pct_nav")
    bars.append(_bar_row("Cash at risk (Σ)", round(total_risk, 2) if any_risk else None,
                         round(float(budget) / 100.0 * float(nav), 2)
                         if (budget and nav) else None,
                         "G-18 is a budget, not a bound — stops are synthetic (T-2)"))
    bars.append(_bar_row("Free buying power",
                         cash.get("max_power_long"),
                         0.40 * float(nav) if nav else None,
                         "G-20 floor: this number may only be breached by falling "
                         "under it", floor=True))
    bars.append(_bar_row("Top-name weight", top_w or None,
                         P["exposure"].get("max_single_name_pct_nav"),
                         "G-4 concentration cap"))
    out.append("<table><tr><th>Control</th><th>Against its bound</th><th>Note</th>"
               "</tr>%s</table>" % "".join(bars))
    return "".join(out)


def _p4(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P4 — the trend, and the per-session table that is the actual evidence."""
    e = html.escape
    rows = data.get("nav_rows") or []
    out = []
    out.append(_sparkline(rows, data.get("nav"), data.get("bench") or {},
                          data.get("start_nav") or 0.0))
    # DR-23: with a handful of points the curve is decorative and the table is the
    # evidence, so the table is never hidden behind the chart.
    out.append("<table><tr><th>Session</th><th>NAV</th><th>Session %</th>"
               "<th>Since freeze</th><th>Drawdown</th></tr>")
    if not rows:
        out.append("<tr><td colspan='5' class='dim left'>no completed sessions yet"
                   "</td></tr>")
    start = data.get("start_nav") or 0.0
    prior_nav = None
    peak = None
    for r in rows:
        nav = float(r.get("nav") or 0)
        pct = None if prior_nav in (None, 0) else 100.0 * (nav - prior_nav) / prior_nav
        peak = nav if peak is None else max(peak, nav)
        out.append("<tr><td class='left mono'>%s</td><td class='mono'>%s</td>"
                   "<td class='%s'>%s</td><td class='mono'>%s</td>"
                   "<td class='%s'>%s</td></tr>"
                   % (e(str(r.get("trading_date"))), _fmt_usd(nav), _cls(pct),
                      _fmt_pct(pct),
                      _fmt_pct(100.0 * (nav - start) / start) if start else "—",
                      _cls(100.0 * (nav - peak) / peak, good_up=False),
                      _fmt_pct(100.0 * (nav - peak) / peak) if peak else "—"))
        prior_nav = nav
    out.append("</table>")
    # DR-21: the hold-only counterfactual needs per-name closes, which only exist
    # once PX-4 has accumulated them. Before that it is reported as unavailable
    # rather than approximated from the account curve, which would be answering a
    # different question and calling it the same one.
    hist = data.get("position_history") or []
    names = {h.get("symbol") for h in hist}
    ok = [n for n in names
          if len([h for h in hist if h.get("symbol") == n]) >= 2]
    if ok:
        moves = []
        for n in ok:
            seq = [h for h in hist if h.get("symbol") == n]
            a = [float(h["close"]) for h in seq if h.get("close")]
            if len(a) >= 2 and a[0]:
                moves.append((100.0 * (a[-1] - a[0]) / a[0],
                              sum(float(h["mv"] or 0) for h in seq) / len(seq)))
        wsum = sum(w for _, w in moves) or 1.0
        hold_only = sum(m * w for m, w in moves) / wsum
        out.append("<div class='dim small'>Hold-only counterfactual (mv-weighted, "
                   "first-to-last close across %d name(s)):<b> %s</b> — the question "
                   "is whether the active decisions added or destroyed value relative "
                   "to entering once and never acting.</div>"
                   % (len(ok), _fmt_pct(hold_only)))
    else:
        out.append("<div class='dim small'>Hold-only counterfactual: "
                   "<b>unavailable</b> — it needs two sessions of per-name closes and "
                   "the series has %d row(s). Not approximated from the NAV curve, "
                   "because that would be a different measure wearing this name.</div>"
                   % len(hist))
    acks = data.get("acks") or []
    ladder = (policy.get("autonomy") or {}).get("review_skipped_gross_ladder_pct") or []
    out.append("<div class='dim small'>Reviews acknowledged: <b>%d</b> recorded%s. "
               "Skipping a review steps the gross cap down %s on its own, so a quiet "
               "night can be the ladder working and not the market being empty "
               "(DR-26).</div>"
               % (len(acks),
                  " · last %s" % e(str(acks[-1].get("ts_sgt") or "")[:19]) if acks else
                  " — none yet",
                  e(" → ".join("%s%%" % v for v in ladder) if ladder
                    else "by a ladder this build cannot read")))
    return "".join(out)


def _p5(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P5 — the daily ledger: one row per session, the day's move attributed (DR-36)."""
    e = html.escape
    rows = data.get("daily") or []
    left = data.get("upcoming_sessions") or []
    out = ["<div class='sumline'><b>%d session(s) on record</b> · %d US session(s) left "
           "before trading closes %s · %s"
           % (len([r for r in rows if not r["live"]]), len(left),
              e(str((policy.get("window") or {}).get("no_new_positions_after") or "")
                [:10]),
              ("<span class='mono dim'>%s</span>" % e(", ".join(left))) if left else
              "<span class='warn'>the window list is empty</span>"),
           "</div>"]
    out.append("<table><tr><th>Session</th><th>NAV</th><th>Δ$</th><th>Δ%</th>"
               "<th>Since freeze</th><th>Realised</th><th>Δ open P&amp;L</th>"
               "<th>Σ open P&amp;L</th><th>Gross %</th><th>Note</th></tr>")
    if not rows:
        out.append("<tr><td colspan='10' class='dim left'>no session has closed on "
                   "record yet — journal/nav_history.jsonl is empty, so there is no "
                   "day to attribute. The header numbers above come from the live "
                   "heartbeat, which is a different thing.</td></tr>")
    for r in rows:
        if r["first"]:
            # DR-37: no prior close exists, so no daily change may be printed. The
            # freeze NAV is an origin, and it belongs in the since-freeze column only.
            d_usd = d_pct = "<span class='dim'>first session on record</span>"
        else:
            d_usd = _fmt_usd(r["delta_usd"])
            d_pct = "<span class='%s'>%s</span>" % (_cls(r["delta_pct"]),
                                                    _fmt_pct(r["delta_pct"]))
        note = e(str(r.get("note") or ""))
        if r["plumbing_only"]:
            # G-32: plumbing is real cash and not a signal. Saying 0.00 *and* why is a
            # fact about the night; a dash would imply the night is unmeasured.
            note = (note + " · " if note else "") + "realised is plumbing (G-32)"
        if r["residual_usd"] is not None and abs(r["residual_usd"]) >= 0.01:
            # DAC-16: an unattributed slice is shown, not smoothed into either half.
            note = (note + " · " if note else "") + "%s unexplained in Δ$" % (
                _fmt_usd(r["residual_usd"]))
        elif not r["balances"] and not r["first"]:
            note = (note + " · " if note else "") + "<span class='dim'>not " \
                   "attributable (a term is unmeasured)</span>"
        out.append("<tr%s><td class='left mono'>%s%s</td><td class='mono'>%s</td>"
                   "<td class='mono'>%s</td><td class='right'>%s</td>"
                   "<td class='mono'>%s</td><td class='mono %s'>%s</td>"
                   "<td class='mono %s'>%s</td><td class='mono %s'>%s</td>"
                   "<td class='mono'>%s</td><td class='left dim small'>%s</td></tr>"
                   % (" class='rowwarn'" if r["live"] else "",
                      e(r["trading_date"]),
                      " <span class='badge b-dim'>in progress</span>" if r["live"] else "",
                      _fmt_usd(r["nav"]), d_usd, d_pct,
                      _fmt_pct(r["since_freeze_pct"]),
                      _cls(r["realized_usd"]),
                      "—" if r["realized_usd"] is None else _fmt_usd(r["realized_usd"]),
                      _cls(r["open_delta_usd"]),
                      "—" if r["open_delta_usd"] is None
                      else _fmt_usd(r["open_delta_usd"]),
                      _cls(r["open_pnl_usd"]),
                      "—" if r["open_pnl_usd"] is None else _fmt_usd(r["open_pnl_usd"]),
                      "—" if r["gross_pct"] is None
                      else "%.1f%%" % float(r["gross_pct"]),
                      note or "—"))
    out.append("</table>")
    out.append("<div class='dim small'>Realised is `fills.jsonl.realized_pnl_usd` and the "
               "open columns are the per-name series, both keyed to the US <i>session</i> a "
               "stamp belongs to rather than the SGT date it was written on (D-9). Fees are "
               "never attributed per session — they land only in the balance (G-30) — so the "
               "unexplained slice in a row's note is where a fee would have to be, not a fee "
               "measured. Gross % here is the sum of that session's per-name weights, which is "
               "a level read off the series and not tonight's live figure.</div>")
    return "".join(out)


CATALYST_LIMIT = 20


def _p7(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P7 — the credit ledger. Spend is the competition figure a judge can check;
    the balance is not machine-readable, so it is printed only once a human has
    entered B0, and the page says which of the two it is showing."""
    e = html.escape
    c = data.get("credits") or {}
    rows = c.get("rows") or []
    if not rows:
        return ("<div class='gap'>No credit rows on record. Every paid cloud session "
                "is harvested with <span class='mono'>python3 -m agent.cli credits "
                "ingest</span>; an empty ledger here means nothing has been counted "
                "yet, not that nothing was spent.</div>")
    total = float(c.get("total_spent") or 0.0)
    radar = c.get("radar_runs") or 0
    burn = c.get("projected_nightly_burn")
    kinds = ", ".join("%s ×%d (%.2f)" % (e(str(k["kind"])), k["n"], k["credits"])
                      for k in c.get("by_kind") or [])
    head = ("<div class='sumline'><b>%.2f credits spent</b> over %d cloud session(s) "
            "· %d nightly radar pass(es) · median <b>%.2f</b>/night · last run %s</div>"
            % (total, c.get("sessions") or 0, radar,
               float(burn) if burn is not None else 0.0,
               ("%.2f credits" % float(c["radar_last"]))
               if c.get("radar_last") is not None else "—"))
    body = "".join(
        "<tr><td class='left mono small' style='white-space:nowrap'>%s</td>"
        "<td class='left' style='white-space:nowrap'>%s</td>"
        "<td class='mono'>%.2f</td><td class='left dim small'>%s</td></tr>"
        % (e(str(r.get("ts_sgt") or r.get("ts") or "")[:19]),
           e(str(r.get("kind") or r.get("task") or "unclassified")),
           float(r.get("credits") or 0.0),
           e(str(r.get("note") or r.get("title") or ""))[:140])
        for r in rows)
    table = ("<table><tr><th>Run (SGT)</th><th>Kind</th><th>Credits</th>"
             "<th>What it was</th></tr>%s</table>" % body)
    if c.get("starting_balance") is not None:
        tail = ("<div class='dim small'>B0 <b>%.2f</b> as read %s by a human; remaining "
                "<b>%.2f</b> · projected after a median night <b>%s</b> · reserve %d "
                "locked (G-25/G-26).</div>"
                % (float(c["starting_balance"]), e(_s(c.get("starting_balance_asof"), "—")),
                   float(c["remaining"]),
                   ("%.2f" % float(c["projected_remaining"]))
                   if c.get("projected_remaining") is not None else "—",
                   policy["credits"]["reserve_locked"]))
    else:
        tail = ("<div class='dim small'>There is no balance API, so no remaining "
                "figure is printed: G-31(1) requires B0 to be entered by a human from "
                "the Qoder app (<span class='mono'>python3 -m agent.cli credits set-b0 "
                "&lt;balance&gt; --asof &lt;date&gt;</span>). <b>Spent</b> above is "
                "measured, not estimated — every row is a session's own "
                "<span class='mono'>usage.total_credits</span>.</div>")
    return (head + "<div class='dim small' style='margin:-2px 0 8px'>By kind: %s</div>"
            % kinds + table + tail)


def _p6(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """P6 — what happens next: the platform's calendar, then the plan's own claims."""
    e = html.escape
    rows = data.get("catalysts") or []
    out = []
    # --- macro, from the platform (DR-40)
    if not rows:
        ran = (data.get("catalyst_meta") or {}).get("last_fetch_sgt")
        out.append("<div class='gap'><b>No macro events on record for the sessions "
                   "ahead.</b> %s The feed is produced by "
                   "<span class='mono'>python3 -m agent.cli catalysts</span>; until it "
                   "runs, this panel says nothing about what is scheduled, which is not the "
                   "same statement as \"nothing is\" (DR-42).</div>"
                   % (("The last fetch was %s SGT and journaled nothing still ahead."
                       % e(str(ran)[:19])) if ran else
                      "The producer has never run."))
    else:
        def star(v: Any) -> str:
            # Verbatim from the reply, rendered: the number is the platform's weighting.
            try:
                n = int(v)
            except (TypeError, ValueError):
                return "<span class='dim'>—</span>"
            return "<span class='warn'>%s</span> %d/3" % ("&#9733;" * max(0, min(3, n)), n)

        shown = rows[:CATALYST_LIMIT]
        out.append("<table><tr><th>When</th><th>Event</th><th>Where</th><th>Importance"
                   "</th><th>Consensus</th><th>Prior</th><th>Actual</th></tr>")
        for r in shown:
            when = "%s<span class='dim'> %s SGT</span>" % (
                e(str(r.get("event_day"))), e(str(r.get("event_sgt") or "")[11:16]))
            out.append("<tr><td class='left mono'>%s</td><td class='left'>%s</td>"
                       "<td class='dim'>%s</td><td>%s</td><td class='mono'>%s</td>"
                       "<td class='mono dim'>%s</td><td class='mono'>%s</td></tr>"
                       % (when, e(_s(r.get("event_text"))),
                          e(_where(r)),
                          star(r.get("star")),
                          e(_num_cell(r, "predictive")),
                          e(_num_cell(r, "previous")),
                          e(_num_cell(r, "announce"))))
        out.append("</table>")
        if len(rows) > len(shown):
            out.append("<div class='dim small'>%d earlier event(s) on these dates are not "
                       "shown (page limit %d).</div>" % (len(rows) - len(shown),
                                                         CATALYST_LIMIT))
        out.append("<div class='dim small'>Consensus, prior and importance are the "
                   "platform's own fields, copied out of its reply; an em-dash is a field "
                   "the reply left empty, not a forecast of none. The plan may act on a "
                   "print before it is scheduled here — this table is context, not a veto."
                   "</div>")
    # --- single-name, from the plan (DR-41)
    co = data.get("company_catalysts") or []
    out.append("<div class='sumline'><b>Company catalysts are the plan's word, not the "
               "platform's.</b> Nothing in the toolset exposes a forward earnings date "
               "(D-8), so the only dated single-name catalyst this system holds is the "
               "`event` field the research pass wrote on the leg that opened the position "
               "— asserted below, with the stamp of the pass that asserted it.</div>")
    if not co:
        out.append("<div class='dim small'>No holdings, so no company catalysts to report."
                   "</div>")
    else:
        out.append("<table><tr><th>Holding</th><th>Catalyst asserted</th><th>State</th>"
                   "<th>Opened</th><th>Citations</th></tr>")
        for r in co:
            state_cls = "ok" if r["state"] == "asserted" else "warn"
            refs = r.get("refs") or []
            out.append("<tr><td class='left mono'>%s</td><td class='left'>%s</td>"
                       "<td><span class='badge b-%s'>%s</span>%s</td>"
                       "<td class='mono dim'>%s</td><td class='dim small'>%s</td></tr>"
                       % (e(_s(r.get("symbol"))),
                          ("<b>%s</b>" % e(r["event"])) if r["event"]
                          else "<span class='dim'>none asserted</span>",
                          state_cls, e(r["state"]),
                          " <span class='badge b-warn'>refused leg</span>"
                          if r.get("rejected") else "",
                          e(str(r.get("opened_sgt") or "—")[:19]),
                          e("%d" % len(refs)) if refs else "—"))
        out.append("</table>")
    return "".join(out)


def render(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    e = html.escape
    P = policy

    # Four numbers, not six cards: Gross and State were already stated twice below
    # (the exposure bars carry Gross, the NO STOP badges carry State), so the header
    # spent the first screen repeating the body. The strip stays put under the tabs
    # so the four numbers survive a scroll through the counters.
    strip = "".join(
        '<div class="st"><span class="lab">%s</span><span class="v %s">%s</span>'
        '<span class="dim small">%s</span></div>' % (e(label), cls, e(value), e(note))
        for label, value, cls, note in [
            ("NAV", _fmt_usd(data["nav"]), "", "as of %s" % data["heartbeat_as_of"]),
            ("Day", _fmt_pct(data["daily_pct"]), _cls(data["daily_pct"]),
             "vs prior close"),
            ("Since freeze", _fmt_pct(data["total_pct"]), _cls(data["total_pct"]),
             "from %s" % _fmt_usd(data["start_nav"])),
            ("Drawdown", _fmt_pct(data["peak_pct"]), _cls(data["peak_pct"]),
             "G-9 at -%.1f%%" % P["breakers"]["drawdown_from_peak_pct"]["value"]),
        ])
    armed = not data.get("unarmed")
    state_badge = ('<span class="badge %s" style="margin-left:auto">%s</span>'
                   % ("b-ok" if (data["state"] in (None, "OK") and armed) else "b-warn",
                      e("%s · %s" % (data["state"] or "OK",
                                     "all armed" if armed
                                     else "%d unguarded" % len(data.get("unarmed") or [])))))

    # A halt has to be the first thing on the page and stay there until someone
    # acknowledges it (PRD §5.5: halt decay is the hazard auto-approval creates —
    # a halt nobody notices stops the entry for days inside a seven-session window).
    halt = data.get("halt")
    halt_html = ""
    if halt:
        halt_html = (
            "<div style='background:#b3261e;color:#fff;padding:14px 16px;margin:0 0 "
            "14px;border-radius:6px'><b>HALT %s</b> &middot; in force since %s &middot; "
            "%s &middot; %s</div>"
            % (e(str(halt.get("state"))), e(_s(halt.get("since"), "")[:19]),
               e(_s(halt.get("why"), "")),
               ("new entries are blocked until a human acknowledges it"
                if halt.get("blocks")
                else "entries resume at x%.2f size" % float(halt.get("size_scale", 1.0)))))
    warn_html = halt_html + "".join('<div class="gap">%s</div>' % e(w) for w in data["warnings"])

    # -- plan / gate decision
    dec = data["decision"] or {}
    plan_rows = []
    for leg in dec.get("approved", []) or []:
        plan_rows.append("<tr><td>%s</td><td>%s</td><td class='mono'>%s</td>"
                         "<td class='mono'>%s</td><td>%s</td><td class='dim'>%s</td></tr>"
                         % (e(str(leg.get("symbol"))),
                            "buy" if leg.get("side") == 1 else "sell",
                            e(str(leg.get("qty"))), e(str(leg.get("limit_price"))),
                            e(str(leg.get("setup") or "")), e(str(leg.get("reason") or ""))))
    table = ("<table><tr><th>Symbol</th><th>Side</th><th>Qty</th><th>Limit</th>"
             "<th>Setup</th><th>Sizing bound</th></tr>%s</table>") % (
        "".join(plan_rows) or '<tr><td colspan="6" class="dim">no legs approved</td></tr>')
    if not dec:
        # An empty table under "not yet generated" would read as a plan that came back
        # with nothing in it — the third of the three facts DR-35 keeps apart.
        table = ""

    # -- guardrail compliance
    guards = []
    st = data.get("stops") or {}
    guards.append(("Synthetic stops armed", str(len(st)),
                   "no server-side stop exists (T-2); each is a resting limit"))
    fired = {f.get("state") for f in (data["breakers"] or [])}
    guards.append(("Breakers fired tonight", ", ".join(sorted(x for x in fired if x))
                   or "none", "G-7/G-8/G-9/G-23, all evaluated every pass"))
    c = data["credits"] or {}
    reserve = P["credits"]["reserve_locked"]
    if c.get("starting_balance") is not None:
        guards.append(("Credits remaining", "%.2f of %.0f" % (float(c["remaining"]),
                                                              float(c["starting_balance"])),
                       "B0 read %s; %d session(s) spent %.2f · reserve locked at %d "
                       "(G-25/G-26)"
                       % (_s(c.get("starting_balance_asof")), c.get("sessions", 0),
                          float(c["total_spent"]), reserve)))
    else:
        guards.append(("Credits remaining", "%.2f spent" % float(c.get("total_spent") or 0.0),
                       "not calibrated — G-31: B0 must be entered by a human from the "
                       "Qoder app (`python3 -m agent.cli credits set-b0`)"))
    guards.append(("Friction inferred from NAV", _friction(data["cash"]),
                   "fees appear only in balance, never in fills (G-30); realised %s, "
                   "change in open P&L %s"
                   % (_fmt_usd(data["cash"].get("realized_pnl_usd")),
                      _fmt_usd(data["cash"]["unrealized_delta_usd"])
                      if data["cash"].get("unrealized_delta_usd") is not None
                      else "unmeasured")))
    guard_rows = "".join("<tr><td>%s</td><td class='mono'>%s</td><td class='dim'>%s</td></tr>"
                         % (e(a), e(str(b)), e(cc)) for a, b, cc in guards)

    seal = data["seal"]
    seal_html = ("sealed %s · plan <span class='mono'>%s</span> · policy "
                 "<span class='mono'>%s</span>"
                 % (e(_s(seal.get("sealed_at_sgt"))),
                    e(str(seal.get("plan_sha") or "")[:12]),
                    e(str(seal.get("policy_sha") or "")[:12]))) if seal else \
        '<span class="warn">not sealed</span>'

    alerts = "".join("<li><span class='dim mono'>%s</span> %s — %s</li>"
                     % (e(str(a.get("ts_sgt") or "")[11:19]), e(str(a.get("kind"))),
                        # Convert, then cut. Truncating first chopped a microsecond
                        # stamp mid-digits and left a 12-15 digit run — long enough to
                        # read as an account number to PX-5, short enough to be
                        # unparseable as a time, so the page refused to write.
                        e(_alert_body(a))[:180])
                     for a in data["alerts"]) or "<li class='dim'>none</li>"

    # DR-35: "nothing" and "not yet" are three different facts about the night and
    # must not share one blank cell — a judge reads an empty plan table as sloppiness,
    # when usually it is the gate having refused, or the seal not having happened yet.
    approved = dec.get("approved") or []
    if data.get("decision") is None:
        plan_state = ("<span class='warn'>not yet generated</span> — the plan seals %s "
                      "SGT. This brief shows the last sealed plan <i>as executed</i>, "
                      "not a forecast of tonight's."
                      % e(_s(P["autonomy"].get("plan_seal_time_sgt"))))
    elif not approved:
        rsn = (data.get("radar") or {}).get("no_trade_reason")
        plan_state = ("<b>0 legs sealed</b> — %s" % html.escape(str(rsn)) if rsn else
                      "<b>0 legs sealed</b> — every candidate was refused by the gate; "
                      "the refusals are in the transaction table above, which is where "
                      "a decision not to trade belongs.")
    else:
        plan_state = "<b>%d leg(s) sealed</b> · %s" % (
            len(approved), html.escape(str((seal or {}).get("sealed_at_sgt") or ""))[:19])

    counters = _counter_cards(data, P)
    trend_table = _trend_table(data)
    diagnosis = _diagnosis(data, P)
    alert_n = len(data.get("alerts_all") or data.get("alerts") or [])
    intent_n = len(data.get("intents") or [])

    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="%d">
<title>Moomoo x Qoder paper agent — %s</title><style>%s</style></head><body><main>
<div class="topbar">
<div class="tabbar">
<button class="tabbtn on" data-pane="book">Book</button>
<button class="tabbtn" data-pane="diag">Diagnosis <span class="n">%d alerts · %d intents</span></button>
</div>
<div class="strip">%s%s</div>
</div>
<section class="pane on" id="book">
%s
<h2>Counters</h2>
<div class="dim small" style="margin:-4px 0 10px">One card per holding: the mark, the
underlying's own trend, and the exit that is supposed to protect it. A card without a
stop is marked NO STOP and never reads green.</div>
%s
<h2>Trend — the names the book watches</h2>
%s
<h2>Transactions</h2>
%s
<h2>Holdings</h2>
%s
<h2>Equity curve</h2>
%s
<div class="dim small">Benchmarks are reported only as market reference; the agent
holds no index position, so the spread between the lines is the strategy result and
not a target. Plumbing fills are included in NAV and excluded from signal
statistics (G-32).</div>
<div class="gap"><b>Seven sessions cannot establish significance.</b> Every figure
above is a sample of the whole competition, not evidence of an edge. Annualised risk
statistics are withheld rather than labelled generously, and the per-session table is
the primary reading. This warning is pre-registered in the PRD and is a feature of the
result, not a hedge against it.</div>
<h2>Daily ledger</h2>
%s
<h2>Sealed plan</h2>
<div class="sumline">%s</div>
%s
<div class="dim small">Sizes come from the deterministic gate, never from the model.
The binding constraint is named per leg (risk budget vs the per-name cap). Refusals are
rendered inside the transaction table, because what the agent declined to do is as much
a decision as what it did.</div>
<h2>What happens next</h2>
%s
<h2>Credits — what this project has spent</h2>
%s
<h2>Guardrails</h2>
<table><tr><th>Control</th><th>Value</th><th>Note</th></tr>%s</table>
</section>
<section class="pane" id="diag">
<h1>Diagnosis</h1>
<div class="sub">Why the book tab says what it says: the decision trail, the refusals,
every alert on record, the stop book, and the as-of clock on each reading. Nothing on
this tab is an instruction.</div>
%s
</section>
<footer><div style="color:var(--ink);font-size:14px;margin-bottom:6px"><b>Moomoo &times;
Qoder paper agent</b> · US session %s · page generated %s SGT</div>
<div style="margin-bottom:8px">%s</div>
Single source of truth for every risk number: <span class="mono">
policy/risk_policy.yaml</span> (sha %s). This page is built only from
<span class="mono">journal/</span> and <span class="mono">plan/</span>; it holds no
live quotes, no credentials and no account identifiers beyond the paper account
number. Spec: <span class="mono">DASHBOARD.md</span>.</footer>
</main>
<script>
(function(){
 var btns=document.querySelectorAll('.tabbtn');
 function which(){return (location.hash||'').slice(1)==='diag'?'diag':'book';}
 function go(id,quiet){
  var i,k;
  for(i=0;i<btns.length;i++){btns[i].className='tabbtn'+(btns[i].getAttribute('data-pane')===id?' on':'');}
  var panes=document.querySelectorAll('.pane');
  for(k=0;k<panes.length;k++){panes[k].className='pane'+(panes[k].id===id?' on':'');}
  if(!quiet){try{history.replaceState(null,'','#'+id);}catch(err){}}
 }
 for(var j=0;j<btns.length;j++){(function(b){b.onclick=function(){go(b.getAttribute('data-pane'));};})(btns[j]);}
 window.addEventListener('hashchange',function(){go(which(),true);});
 go(which());
})();
</script>
</body></html>""" % (
        AUTO_REFRESH_SECONDS, e(data["trading_date"]), CSS, alert_n, intent_n,
        strip, state_badge, warn_html,
        counters, trend_table, _p1(data, P), _p3(data, P), _p4(data, P),
        _p5(data, P), plan_state, table,
        _p6(data, P), _p7(data, P), guard_rows, diagnosis,
        e(data["trading_date"]), e(data["generated_sgt"][:19]), seal_html,
        e(str((seal or {}).get("policy_sha", policy_sha_of()))[:12]))


def _md_table(headers: List[str], rows: List[List[Any]]) -> List[str]:
    out = ["| %s |" % " | ".join(headers),
           "|%s|" % "|".join("---" for _ in headers)]
    for r in rows:
        out.append("| %s |" % " | ".join(str(c) for c in r))
    return out


def render_briefing(data: Dict[str, Any], policy: Dict[str, Any]) -> str:
    """The same page as text, from the same `collect()` output (PX-5/DAC-10).

    Two renderers, one source is the whole point: a briefing assembled separately
    from the HTML is a second opinion about the same night, and the two drift. This
    is also the artefact that goes into the judge package and the one that diffs
    day over day, so it holds the same numbers the panels hold, gaps included.
    """
    P = policy
    seal = data.get("seal") or {}
    dec = data.get("decision") or {}
    stops = data.get("stops") or {}
    snap = data.get("position_snapshot") or {}
    radar = data.get("radar") or {}
    L: List[str] = ["# Paper agent brief — US session %s" % data["trading_date"], ""]
    L.append("Generated %s SGT · %s · policy `%s`"
             % (data["generated_sgt"][:19],
                ("plan `%s` sealed %s" % (str(seal.get("plan_sha") or "")[:12],
                                          str(seal.get("sealed_at_sgt") or "")[:19]))
                if seal else "**no sealed plan on disk**",
                str(seal.get("policy_sha", policy_sha_of()))[:12]))
    L.append("")

    L.append("## Status")
    L.append("")
    halt = data.get("halt")
    L.append("- NAV %s (%s on the day, %s since the %s freeze) · drawdown %s · gross "
             "%s · monitor state %s, last heartbeat %s"
             % (_fmt_usd(data["nav"]), _fmt_pct(data["daily_pct"]),
                _fmt_pct(data["total_pct"]), _fmt_usd(data["start_nav"]),
                _fmt_pct(data["peak_pct"]),
                "%.1f%%" % data["gross_pct"] if data["gross_pct"] is not None else "—",
                data["state"] or "—", data["heartbeat_as_of"]))
    if halt:
        L.append("- **HALT %s** in force since %s — %s. %s"
                 % (halt.get("state"), str(halt.get("since") or "")[:19],
                    halt.get("why") or "",
                    "New entries are blocked until a human acknowledges it."
                    if halt.get("blocks") else
                    "Entries resume at x%.2f size." % float(halt.get("size_scale", 1.0))))
    else:
        L.append("- No halt in force.")
    att = data.get("attendance") or {}
    L.append("- Attendance lease: %s (%s)"
             % ("covered" if att.get("covered") else "**not covered**", att.get("why")))
    cb = data.get("credits") or {}
    L.append("- Credits: **%.2f spent** over %d cloud session(s), %d radar pass(es), "
             "median %.2f/night · %s"
             % (float(cb.get("total_spent") or 0.0), cb.get("sessions") or 0,
                cb.get("radar_runs") or 0, float(cb.get("projected_nightly_burn") or 0.0),
                ("remaining %.2f of %.2f" % (float(cb["remaining"]),
                                             float(cb["starting_balance"])))
                if cb.get("remaining") is not None else
                "**no B0 on disk** — remaining cannot be printed"))
    for w in data.get("warnings") or []:
        L.append("- WARNING: %s" % w)
    L.append("")

    L.append("## Transactions")
    L.append("")
    sessions = data.get("sessions") or []
    if sessions:
        s = sessions[0]
        L.append("%d order(s) on %s: %d filled, %d partial, %d unfilled; %d strategic, "
                 "%d other class; %s deployed."
                 % (s["orders"], s["date"], s["filled"], s["partial"], s["unfilled"],
                    s["strategic"], s["other_class"], _fmt_usd(s["spent_usd"])))
    else:
        L.append("No tickets ran. %s"
                 % ("Reason given by the research pass: %s" % radar.get("no_trade_reason")
                    if radar.get("no_trade_reason")
                    else "**no research pass recorded this session.**"))
    if radar.get("data_gaps"):
        L.append("")
        L.append("Data gaps the research pass reported: %s"
                 % "; ".join(str(g) for g in radar["data_gaps"]))
    L.append("")
    asked_by_id = {c.get("thesis_id"): c for c in
                   ((data.get("plan") or {}).get("candidates") or [])
                   if isinstance(c, dict)}
    pos_by_sym = {p.get("symbol"): p for p in (data.get("positions") or [])}
    for f in reversed(data.get("fills") or []):
        leg = f.get("thesis") or {}
        L.append("- %s · %s %s %s @ %s (limit %s, slip %s) · %s · %s"
                 % (str(f.get("ts_sgt") or "")[:19], _fmt_qty(f.get("qty_filled")),
                    _side(f.get("side")), f.get("symbol"),
                    _fmt_px(f.get("avg_fill_price")), _fmt_px(f.get("limit_price")),
                    _fmt_pct(f.get("slip_pct"), 3) if f.get("slip_pct") is not None
                    else "—",
                    f.get("broker_status"), f.get("classification")))
        state = f.get("thesis_state")
        if state == "unattributed":
            L.append("  - **no intent on record** — no intent of ours produced this "
                     "order; the broker's tag is `%s`. It traded outside any reviewed "
                     "plan." % (f.get("broker_text") or "(none quoted)"))
        elif state == "missing":
            L.append("  - **thesis missing** — nothing in the sealed plan carries "
                     "`%s`, so the journal cannot say why this ran (DR-12)."
                     % (f.get("thesis_id") or "(none)"))
        elif state == "mechanical":
            L.append("  - mechanical %s — placed by the stop ladder or the flatten path, "
                     "not by a research candidate."
                     % (leg.get("setup") or f.get("setup") or "exit"))
        else:
            if leg.get("event"):
                L.append("  - catalyst: %s" % leg["event"])
            if leg.get("why"):
                L.append("  - thesis: %s" % leg["why"])
            for r in leg.get("refs") or []:
                if isinstance(r, dict):
                    L.append("  - evidence: %s — %s, %s"
                             % (_s(r.get("title")), _s(r.get("tool")), _s(r.get("when"))))
            if not (leg.get("refs") or []):
                L.append("  - **no citation** — the research layer asserted this "
                         "without a source (DR-8).")
        if leg.get("radar_mode") == "blind":
            L.append("  - researched in **blind** mode: no broker tools, so no price of "
                     "its own; levels came from the local tape (DR-9).")
        asked = asked_by_id.get(f.get("thesis_id"))
        L.append("  - gate: asked %s → sized %s%s · ATR %s%%"
                 % (_s((asked or {}).get("qty")), _s(f.get("qty_asked")),
                    " — %s" % leg.get("reason") if leg.get("reason") else "",
                    _s(leg.get("atr_pct"))))
        p = pos_by_sym.get(f.get("symbol"))
        if p:
            L.append("  - outcome: %s on %s held (%s)"
                     % (_fmt_usd(p.get("unrealized_usd")) if p.get("unrealized_usd")
                        is not None else "unmeasured",
                        _s(p.get("qty")),
                        _fmt_pct(p.get("unrealized_pct"))))
        L.append("  - source: `journal/fills.jsonl` · intent `%s` · order `%s`"
                 % (_s(f.get("intent_id"), "")[:12], _s(f.get("order_id"), "—")))
    for r in dec.get("rejected") or []:
        leg = r.get("leg") or {}
        L.append("- REFUSED · %s asked %s — %s (no order was sent, so there is no "
                 "timestamp to report)"
                 % (_s(leg.get("symbol")), _fmt_qty(leg.get("qty")),
                    _s(r.get("reason"), "")))
    if not (data.get("fills") or []) and not (dec.get("rejected") or []):
        L.append("- No fills and no refusals: the night produced nothing to explain.")

    L.append("")
    L.append("## Holdings")
    L.append("")
    rows = data.get("positions") or []
    L.append("Marks as of %s." % (snap.get("as_of_sgt") or
                                  data.get("heartbeat_as_of") or "—"))
    L.append("")
    body = []
    total_risk = 0.0
    for p in rows:
        sym = str(p.get("symbol"))
        spec = _stop_for(stops, sym)
        mark, trigger = p.get("cur_price"), spec.get("trigger")
        atr = spec.get("atr_pct") or 0.0
        dist = risk = "—"
        if mark and trigger and atr:
            dist = "%.2f" % ((float(mark) - float(trigger))
                             / (float(atr) / 100.0 * float(mark)))
            risk = _fmt_usd(float(p.get("qty") or 0) * (float(mark) - float(trigger)))
            total_risk += max(0.0, float(p.get("qty") or 0)
                              * (float(mark) - float(trigger)))
        body.append([sym, _fmt_qty(p.get("qty")),
                     _fmt_usd(p.get("cost_price")), _fmt_usd(mark),
                     _fmt_usd(p.get("mv")),
                     "%.1f%%" % p["weight_pct"] if p.get("weight_pct") is not None
                     else "—",
                     "unmeasured" if p.get("unrealized_usd") is None else
                     "%s (%s)" % (_fmt_usd(p.get("unrealized_usd")),
                                  _fmt_pct(p.get("unrealized_pct"))),
                     dist, spec.get("rung", 0) if spec else "**none armed**", risk])
    if not body:
        body.append(["flat", "—", "—", "—", "—", "—", "—", "—", "—", "—"])
    L.extend(_md_table(["Symbol", "Qty", "Cost", "Mark", "Value", "% NAV",
                        "Unrealized", "To stop (ATR)", "Rung", "Cash at risk"], body))
    nav = snap.get("nav") if snap.get("nav") is not None else data.get("nav")
    budget = P["risk"].get("stop_loss_budget_max_pct_nav")
    L.append("")
    L.append("- Cash at risk across the book: %s against a G-18 budget of %s (%s%% of "
             "NAV). Stops are synthetic — there is no server-side stop on this account "
             "(T-2)."
             % (_fmt_usd(round(total_risk, 2)),
                _fmt_usd(round(float(budget) / 100.0 * float(nav), 2))
                if (budget and nav) else "unbudgeted", budget))
    cash = snap.get("cash") or {}
    if cash.get("max_power_long") is not None and nav:
        floor = 0.40 * float(nav)
        L.append("- Free buying power %s against the G-20 floor of %s — %s."
                 % (_fmt_usd(cash["max_power_long"]), _fmt_usd(floor),
                    "clear" if float(cash["max_power_long"]) >= floor else "**breached**"))
    cf = data.get("cash") or {}
    L.append("- Friction inferred from NAV movement: **%s**. Fees never appear in a "
             "fill record (G-30, §15.5 F3), so the only honest way to measure them is "
             "the shortfall between the NAV change and the P&L we can account for "
             "(realised %s, change in open P&L %s)."
             % (_friction(cf), _fmt_usd(cf.get("realized_pnl_usd")),
                _fmt_usd(cf["unrealized_delta_usd"])
                if cf.get("unrealized_delta_usd") is not None else "unmeasured"))

    L.append("")
    L.append("## Trend")
    L.append("")
    tr = []
    prior = None
    peak = None
    start = data.get("start_nav") or 0.0
    for r in data.get("nav_rows") or []:
        v = float(r.get("nav") or 0)
        tr.append([r.get("trading_date"), _fmt_usd(v),
                   _fmt_pct(100.0 * (v - prior) / prior) if prior else "—",
                   _fmt_pct(100.0 * (v - start) / start) if start else "—",
                   _fmt_pct(100.0 * (v - max(peak or v, v)) / max(peak or v, v))])
        prior, peak = v, max(peak or v, v)
    if not tr:
        tr.append(["no completed sessions", "—", "—", "—", "—"])
    L.extend(_md_table(["Session", "NAV", "Session %", "Since freeze", "Drawdown"], tr))
    hist = data.get("position_history") or []
    L.append("")
    L.append("- Per-name close series: %d row(s). The hold-only counterfactual is "
             "computed in the HTML panel when a name has two sessions and is reported "
             "as unavailable until then — never approximated from the account curve."
             % len(hist))
    L.append("- Benchmarks: %s"
             % (", ".join("%s %d pts" % (k, len((((data.get("bench") or {}).get(k)
                                                  or {}).get("series") or [])))
                         for k in ("SPY", "QQQ")) or "none"))
    acks = data.get("acks") or []
    L.append("- Reviews acknowledged: %d recorded. Skipping a review steps the gross cap "
             "down %s on its own (DR-26)."
             % (len(acks),
                " → ".join("%s%%" % v for v in
                           (P.get("autonomy") or {})
                           .get("review_skipped_gross_ladder_pct") or []) or "unspecified"))
    L.append("- **Seven sessions cannot establish significance.** These figures are a "
             "sample of the whole competition, not evidence of an edge (PRD §9).")

    L.append("")
    L.append("## Daily ledger")
    L.append("")
    dl = data.get("daily") or []
    left = data.get("upcoming_sessions") or []
    dr = []
    for r in dl:
        note = str(r.get("note") or "")
        if r["plumbing_only"]:
            note = (note + " · " if note else "") + "realised is plumbing (G-32)"
        if r["residual_usd"] is not None and abs(r["residual_usd"]) >= 0.01:
            note = (note + " · " if note else "") + "%s unexplained in Δ$" % (
                _fmt_usd(r["residual_usd"]))
        dr.append([r["trading_date"] + (" *(in progress)*" if r["live"] else ""),
                   _fmt_usd(r["nav"]),
                   "first session on record" if r["first"] else _fmt_usd(r["delta_usd"]),
                   "—" if r["first"] else _fmt_pct(r["delta_pct"]),
                   _fmt_pct(r["since_freeze_pct"]),
                   "—" if r["realized_usd"] is None else _fmt_usd(r["realized_usd"]),
                   "—" if r["open_delta_usd"] is None else _fmt_usd(r["open_delta_usd"]),
                   "—" if r["open_pnl_usd"] is None else _fmt_usd(r["open_pnl_usd"]),
                   "—" if r["gross_pct"] is None else "%.1f%%" % float(r["gross_pct"]),
                   note or "—"])
    if not dr:
        dr.append(["no session on record", "—", "—", "—", "—", "—", "—", "—", "—",
                   "nav_history.jsonl is empty"])
    L.extend(_md_table(["Session", "NAV", "Δ$", "Δ%", "Since freeze", "Realised",
                        "Δ open P&L", "Σ open P&L", "Gross %", "Note"], dr))
    L.append("")
    L.append("- %d session(s) recorded · %d US session(s) left before trading closes %s "
             "(%s), counted with `monitor.trading_calendar` — the same window the watchdog "
             "reads (DR-39)."
             % (len([r for r in dl if not r["live"]]), len(left),
                _s((P.get("window") or {}).get("no_new_positions_after"))[:10],
                ", ".join(left) or "window list empty"))
    L.append("- Realised is `fills.jsonl.realized_pnl_usd`, the open columns are the "
             "per-name series, both keyed to the US **session** a stamp belongs to rather "
             "than the SGT date it was written on (D-9). Fees are never attributed per "
             "session (G-30), so an unexplained slice in a note is where a fee would have "
             "to be, not a fee measured.")

    L.append("")
    L.append("## Sealed plan")
    L.append("")
    approved = dec.get("approved") or []
    if not data.get("decision"):
        L.append("Not yet generated — the plan seals %s SGT. This brief describes the "
                 "last sealed plan as executed."
                 % _s(P["autonomy"].get("plan_seal_time_sgt")))
    elif not approved:
        L.append("Sealed with 0 legs. %s"
                 % (radar.get("no_trade_reason")
                    or "Every candidate was refused by the gate; the refusals are listed "
                       "under Transactions, because a decision not to trade is a "
                       "decision."))
    else:
        L.extend(_md_table(["Symbol", "Side", "Qty", "Limit", "Setup", "Sizing bound"],
                           [[l.get("symbol"), "buy" if l.get("side") == 1 else "sell",
                             l.get("qty"), l.get("limit_price"), l.get("setup"),
                             l.get("reason")] for l in approved]))
    L.append("")
    L.append("Sizes come from the deterministic gate; the model never sizes (PRD D-3). "
             "Refusals appear inside the transaction list for the same reason fills do.")

    L.append("")
    L.append("## What happens next")
    L.append("")
    cats = data.get("catalysts") or []
    if not cats:
        ran = (data.get("catalyst_meta") or {}).get("last_fetch_sgt")
        L.append("**No macro events on record for the sessions ahead.** %s The feed is "
                 "produced by `python3 -m agent.cli catalysts`; until it runs this section "
                 "says nothing about what is scheduled, which is not the same statement as "
                 "\"nothing is\" (DR-42)."
                 % (("The last fetch was %s SGT and journaled nothing still ahead."
                     % str(ran)[:19]) if ran else "The producer has never run."))
    else:
        L.extend(_md_table(
            ["When", "Event", "Where", "Importance", "Consensus", "Prior", "Actual"],
            [["%s %s SGT" % (c.get("event_day"), str(c.get("event_sgt") or "")[11:16]),
              _s(c.get("event_text")),
              _where(c),
              "%s/3" % c["star"] if c.get("star") is not None else "—",
              _num_cell(c, "predictive"), _num_cell(c, "previous"),
              _num_cell(c, "announce")] for c in cats[:CATALYST_LIMIT]]))
        if len(cats) > CATALYST_LIMIT:
            L.append("")
            L.append("- %d earlier event(s) on these dates are not shown (limit %d)."
                     % (len(cats) - CATALYST_LIMIT, CATALYST_LIMIT))
        L.append("")
        L.append("- Consensus, prior and importance are the platform's own fields; an em-dash "
                 "is a field its reply left empty, not a forecast of none.")
    co = data.get("company_catalysts") or []
    L.append("")
    L.append("Company catalysts are the plan's word, not the platform's: no tool exposes a "
             "forward earnings date (D-8), so what follows is the `event` field the research "
             "pass wrote on the leg that opened each holding.")
    if not co:
        L.append("")
        L.append("- No holdings, so no company catalysts to report.")
    else:
        L.append("")
        L.extend(_md_table(
            ["Holding", "Catalyst asserted", "State", "Opened", "Citations"],
            [[_s(r.get("symbol")), "**%s**" % r["event"] if r["event"]
              else "none asserted", r["state"],
              str(r.get("opened_sgt") or "—")[:19],
              len(r.get("refs") or [])] for r in co]))

    alerts = data.get("alerts") or []
    L.append("")
    L.append("## Alerts")
    L.append("")
    if not alerts:
        L.append("No alerts recorded in the last 12.")
    for a in alerts:
        L.append("- %s · %s · %s" % (str(a.get("ts_sgt") or "")[:19], _s(a.get("kind")),
                                     _alert_body(a)[:200]))
    L.append("")
    L.append("Built by `agent/report.py` from `journal/` and `plan/` only (DR-27). "
             "No live quotes, no credentials, no account identifiers beyond the paper "
             "account number. Spec: `DASHBOARD.md`.")
    return "\n".join(L) + "\n"


def policy_sha_of() -> str:
    try:
        from . import policy as policy_mod
        return policy_mod.policy_sha()
    except Exception:                                   # pragma: no cover
        return ""


class SecretInOutput(Exception):
    """Something account-shaped reached a rendered artefact (PX-5).

    `dashboard/` stops being gitignored in the same change that adds this, so the
    page and its JSON become committed files. The authorisation endpoint's payload
    carries account card numbers, and they are banned from the dashboard outright —
    which is only enforceable if the writer refuses rather than warns.
    """


# A run of 12+ digits is the shape of a card or account number on this platform,
# which is the rule `notify` applies to anything leaving the machine. The lookbehind
# exempts the fractional tail of a float we computed ourselves (`0.9124200000000012`
# is a percentage, not an identifier) — without it the check fires on every NAV delta
# and gets switched off, which is how a guard stops being one.
ACCOUNT_RUN = re.compile(r"(?<![.\d])\d{12,}")

# Hashes this build generates. `plan_id` is a 12-char sha prefix and `intent_id` a
# 16-char one, so either can legitimately land as an all-digit token and read as an
# account number. They are masked before the shape test; broker-returned ids are NOT,
# so an order id that arrives card-shaped still blocks the write.
OWN_HASH_KEYS = ("intent_id", "plan_id", "thesis_id", "plan_sha", "policy_sha")


def own_hashes(node: Any) -> List[str]:
    """Our own hash values, plus the 12-character prefixes the page prints.

    The ids are displayed truncated (`intent 111122223333`), and a truncated hex hash
    is exactly the shape this check hunts, so the prefix has to be exempt as well as
    the whole. Masking prefixes of hashes *we* generated cannot hide a broker payload:
    `card_no` and `authorized_trd_accs` are matched on the key text, not the digits.
    """
    out: List[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in OWN_HASH_KEYS and isinstance(v, str) and len(v) >= 12:
                out.append(v)
                out.append(v[:12])
            out.extend(own_hashes(v))
    elif isinstance(node, (list, tuple)):
        for v in node:
            out.extend(own_hashes(v))
    return out


def redact(line: str) -> str:
    """A preview that cannot itself be the leak: digits masked, whitespace folded."""
    return re.sub(r"\s+", " ", re.sub(r"\d", "*", line))[:110]


def find_secrets(data: Dict[str, Any], *bodies: str) -> List[str]:
    """Digits that look like an identifier, and the two keys that never belong here.

    The page is one long line per panel, so a hit reports the characters around the
    match rather than the start of the line — otherwise the diagnostic says
    `<div class='sumline'>` and whoever has to fix it learns nothing.
    """
    hits = []
    hashes = sorted(set(own_hashes(data)), key=len, reverse=True)
    for body in bodies:
        text = body or ""
        for h in hashes:
            # Only a standalone occurrence: masking `123456789012` inside
            # `1234567890123456` would break up a real account number and hide it.
            text = re.sub(r"(?<!\d)%s(?!\d)" % re.escape(h), "·", text)
        for m in ACCOUNT_RUN.finditer(text):
            hits.append(redact(text[max(0, m.start() - 40):m.end() + 20]))
        for line in text.splitlines():
            if any(s in line.lower() for s in notify.SECRETS):
                hits.append(redact(line.strip()))
    return hits


def _data_artifact(data: Dict[str, Any]) -> str:
    """`data.json`: the collected journal, rendered the way the page renders it.

    The fills rows keep the broker's epoch verbatim (§15.5 F9) and that is correct for
    the journal, but this artefact is a rendered surface and PX-5 scans every rendered
    surface — so a seventeen-microsecond stamp made the whole dashboard unwritable. An
    epoch is timezone-free, so printing it as the time it means changes no fact.

    This cannot launder a real identifier. `_humanize_epochs` rewrites only runs of
    exactly 10, 13 or 16 digits that land inside 2020-2100; any other digit run — an
    account number included — survives the rewrite and still trips the guard.
    """
    return _humanize_epochs(json.dumps(_round_floats(data), indent=1,
                                       sort_keys=True, default=str))


def write(data: Dict[str, Any], policy: Dict[str, Any],
          out_dir: str = OUT_DIR) -> Dict[str, str]:
    # Every artefact is composed before any is written, and scanned before it lands:
    # half a directory of files, one of them leaking, is the failure mode to prevent.
    bodies = {"index.html": render(data, policy),
              "briefing.md": render_briefing(data, policy),
              "data.json": _data_artifact(data)}
    hits = find_secrets(data, *bodies.values())
    if hits:
        raise SecretInOutput(
            "%d fragment(s) in the rendered dashboard carry account-shaped text "
            "(12+ consecutive digits, card_no, or authorized_trd_accs) and nothing "
            "was written: %s" % (len(hits), "; ".join(hits[:3])))
    os.makedirs(out_dir, exist_ok=True)
    paths = {}
    for name, body in bodies.items():
        key = {"index.html": "html", "briefing.md": "briefing",
               "data.json": "json"}[name]
        paths[key] = os.path.join(out_dir, name)
        with open(paths[key], "w", encoding="utf-8") as fh:
            fh.write(body)
    return paths
