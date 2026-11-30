"""The credit ledger (G-31) — the one place the project's spend is counted.

There is no balance API: `list_sessions` exposes per-session `usage.total_credits`
but nothing shows what is left, so the figure a judge asks for is the one this
module sums — **spent**, session by session — and the balance stays a human entry.

Three files, three jobs, because merging them is how the ledger would drift:

  * `journal/credits.jsonl` — append-only, one row per paid session (the policy's
    `credits.ledger_file`). Rows are deduped by `session_id`, so a harvest may be
    run twice without double-counting a session.
  * `journal/credits.json` — the head record: the human-entered starting balance
    B0 and its as-of date. The two rows measured before this module existed stay
    here and are read as a fallback, never migrated in place.
  * nothing else. The dashboard renders this; it does not compute spend itself.

`total_spent = sum(rows)`, `remaining = B0 - total_spent` — in that order, because
the first draft of G-31 defined `spent = B0 - sum(ledger)`, which is the balance.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import statistics
from typing import Any, Dict, Iterable, List, Optional, Tuple

LEDGER_FILE = os.path.join("journal", "credits.jsonl")
HEAD_FILE = os.path.join("journal", "credits.json")
SGT = dt.timezone(dt.timedelta(hours=8))


def _kind(row: Dict[str, Any]) -> str:
    return str(row.get("kind") or row.get("task") or "unclassified")


def _key(row: Dict[str, Any]) -> Tuple[str, ...]:
    sid = str(row.get("session_id") or "")
    if sid:
        return ("sid", sid)
    return ("row", str(row.get("ts_sgt") or ""), "%.4f" % float(row.get("credits") or 0),
            _kind(row))


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _head(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    return d if isinstance(d, dict) else {}


def rows(ledger_file: Optional[str] = None,
         head_file: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every measured row, deduped and in time order. The jsonl wins a tie: it is
    the append-only record, the json head is legacy plus manual input."""
    ledger_file = ledger_file or LEDGER_FILE
    head_file = head_file or HEAD_FILE
    seen: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for row in _read_jsonl(ledger_file):
        seen[_key(row)] = row
    for row in _head(head_file).get("spent") or []:
        seen.setdefault(_key(row), row)
    def when(r: Dict[str, Any]) -> str:
        return str(r.get("ts_sgt") or r.get("ts") or "")
    return sorted(seen.values(), key=when)


def _radar_rows(rs: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in rs if "radar" in _kind(r)]


def book(ledger_file: Optional[str] = None,
         head_file: Optional[str] = None) -> Dict[str, Any]:
    """Spent, remaining and the projected burn — the three quantities G-31 orders
    explicitly, plus the per-night rows the page prints underneath them."""
    rs = rows(ledger_file, head_file)
    total = round(sum(float(r.get("credits") or 0.0) for r in rs), 2)
    head = _head(head_file or HEAD_FILE)
    b0 = head.get("starting_balance")
    b0 = float(b0) if isinstance(b0, (int, float)) else None
    radar = _radar_rows(rs)
    burn = round(statistics.median([float(r.get("credits") or 0.0) for r in radar]), 2) \
        if radar else None
    remaining = round(b0 - total, 2) if b0 is not None else None
    return {
        "rows": rs[-40:],
        "sessions": len(rs),
        "total_spent": total,
        "starting_balance": b0,
        "starting_balance_asof": head.get("starting_balance_asof"),
        "remaining": remaining,
        "projected_nightly_burn": burn,
        "projected_remaining": (round(remaining - burn, 2)
                                if remaining is not None and burn is not None else None),
        "radar_runs": len(radar),
        "radar_last": (float(radar[-1].get("credits") or 0.0) if radar else None),
        "by_kind": _by_kind(rs),
    }


def _by_kind(rs: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    acc: Dict[str, Dict[str, Any]] = {}
    for r in rs:
        k = _kind(r)
        a = acc.setdefault(k, {"kind": k, "n": 0, "credits": 0.0})
        a["n"] += 1
        a["credits"] = round(a["credits"] + float(r.get("credits") or 0.0), 2)
    return sorted(acc.values(), key=lambda x: -x["credits"])


def append(records: Iterable[Dict[str, Any]],
           ledger_file: Optional[str] = None) -> Tuple[int, int, List[str]]:
    """Append harvested rows, skipping any session already counted. Returns
    (added, skipped, reasons). A row without a positive `credits` or a session id
    is refused rather than written: an unidentifiable row cannot be deduped."""
    ledger_file = ledger_file or LEDGER_FILE
    existing = {_key(r) for r in rows(ledger_file)}
    added, skipped, why = 0, 0, []
    parent = os.path.dirname(ledger_file)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(ledger_file, "a", encoding="utf-8") as fh:
        for rec in records:
            rec = dict(rec)
            try:
                credits = float(rec.get("credits"))
            except (TypeError, ValueError):
                skipped += 1
                why.append("no numeric credits")
                continue
            if credits <= 0:
                skipped += 1
                why.append("credits must be positive")
                continue
            if not rec.get("session_id"):
                skipped += 1
                why.append("no session_id")
                continue
            k = _key(rec)
            if k in existing:
                skipped += 1
                why.append("already counted (%s)" % rec["session_id"])
                continue
            rec["credits"] = round(credits, 2)
            rec.setdefault("kind", "unclassified")
            rec.setdefault("ts_sgt", dt.datetime.now(SGT).isoformat())
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
            existing.add(k)
            added += 1
    return added, skipped, why


def set_balance(value: float, asof: str, note: str = "",
                head_file: Optional[str] = None) -> Dict[str, Any]:
    """Record B0 — the balance a human read in the Qoder app (G-31(1)). This repo
    may not invent it, so the caller must name the date it was read."""
    if float(value) <= 0:
        raise ValueError("starting balance must be positive")
    head_file = head_file or HEAD_FILE
    head = _head(head_file) or {"spent": []}
    head["starting_balance"] = round(float(value), 2)
    head["starting_balance_asof"] = str(asof)
    head["starting_balance_note"] = note or ("read by a human from the Qoder app on %s"
                                             % asof)
    parent = os.path.dirname(head_file)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = head_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(head, fh, indent=1, sort_keys=True)
    os.replace(tmp, head_file)
    return head
