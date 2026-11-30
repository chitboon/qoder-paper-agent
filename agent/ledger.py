"""Journal, write-ahead intents, cash-delta accounting and reconciliation.

Three jobs, each with a failure this file is written against:

  1. **Write-ahead intent.** A submitted order is not idempotent. If a run dies
     or an API call times out with an unknown result, a naive retry places the
     order twice. So intent -> action -> terminal is journaled before and after
     every risk-increasing action, and an intent that reached a terminal state is
     never re-issued (FR-4 no-resubmit rule, round-2 review issue 6).
  2. **Cash-delta accounting.** The fee does not appear in fill or position
     records (§15.5 F3) — it only shows up in `balance`. So P&L and cost are
     reconstructed from the cash journal, not summed from fills (G-29/G-30),
     otherwise every cost benchmark is understated by ~$2 a round trip.
  3. **Two statistics classes.** Plumbing and minimum-activity trades are noise
     for a 7-session sample but real money in the account. They stay in every
     account-level number and are excluded only from signal-level statistics,
     with a reconciliation line that proves nothing went missing (G-32/AC-15).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

JOURNAL_DIR = "journal"
INTENTS_FILE = os.path.join(JOURNAL_DIR, "intents.jsonl")
INTENT_TERMINAL_FILE = os.path.join(JOURNAL_DIR, "intent_terminal.json")
CASH_FILE = os.path.join(JOURNAL_DIR, "cash.jsonl")
FILLS_FILE = os.path.join(JOURNAL_DIR, "fills.jsonl")
REJECTS_FILE = os.path.join(JOURNAL_DIR, "rejects.jsonl")
BREAKER_FILE = os.path.join(JOURNAL_DIR, "breakers.jsonl")
ACKS_FILE = os.path.join(JOURNAL_DIR, "acks.jsonl")
HEARTBEAT_FILE = os.path.join(JOURNAL_DIR, "heartbeat.json")
FLATTEN_FILE = os.path.join(JOURNAL_DIR, "flatten.json")
PLANS_FILE = os.path.join(JOURNAL_DIR, "plans.jsonl")
# Written by the fills reconcile (PX-2) and the position snapshot (PX-3/PX-4).
POSITION_SNAPSHOT_FILE = os.path.join(JOURNAL_DIR, "positions.json")
POSITION_HISTORY_FILE = os.path.join(JOURNAL_DIR, "position_history.jsonl")
# The watcher's promise about the machine, not about the market: latest lease plus
# its append-only history. Constants so a test can rebind them like the others.
ATTENDANCE_FILE = os.path.join(JOURNAL_DIR, "attendance.json")
ATTENDANCE_LOG = os.path.join(JOURNAL_DIR, "attendance.jsonl")

# The gated plan artefacts live beside the journal, and both the control plane and
# the dashboard read them, so the directory has one owner and one resolver.
PLAN_DIR = "plan"

# Daily bars are journal input, not plan output: `plan` re-derives ATR from them,
# so a missing file is an unmeasured guardrail rather than a formatting problem.
BARS_DIR = os.path.join(JOURNAL_DIR, "bars")


def plan_path(name: str) -> str:
    """Resolved when called: a relocated deployment or a test reassigns PLAN_DIR
    after import, and an import-time join would keep reading the repo copy."""
    return os.path.join(PLAN_DIR, name)


def bars_path(symbol: str) -> str:
    return os.path.join(BARS_DIR, symbol + ".json")

PLUMBING = "PLUMBING"
ACTIVITY_MIN = "ACTIVITY_MIN"
STRATEGIC = "STRATEGIC"
CLASSES = (PLUMBING, ACTIVITY_MIN, STRATEGIC)


def _now_sgt() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def intent_id(payload: Dict[str, Any]) -> str:
    """Stable id for an intent: order fields + client token, sha256'd.

    Deliberately NOT a clock value — the same intent re-derived after a crash
    must produce the same id, otherwise memoisation cannot find it.
    """
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


def _append(path: str, record: Dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    record = dict(record)
    record.setdefault("ts_sgt", _now_sgt().isoformat())
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")


def _read(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


# --------------------------------------------------------------------- intents

class IntentLog:
    """Write-ahead ledger of risk-increasing actions."""

    def __init__(self, path: Optional[str] = None,
                 terminal_path: Optional[str] = None) -> None:
        # Resolved at call time, like every other journal path: a default argument
        # binds `INTENTS_FILE` when this module is imported, so a test or a
        # relocated deployment that reassigns the module global keeps writing into
        # the repo's journal/ — which is how a unit test once left a fake SUBMITTED
        # intent in the real ledger.
        self.path = path or INTENTS_FILE
        self.terminal_path = terminal_path or INTENT_TERMINAL_FILE

    def _terminal(self) -> Dict[str, Any]:
        if not os.path.exists(self.terminal_path):
            return {}
        with open(self.terminal_path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def write_intent(self, payload: Dict[str, Any], plan_id: str,
                     classification: str = STRATEGIC,
                     thesis_id: str = "") -> str:
        if classification not in CLASSES:
            raise ValueError("unknown classification %r" % classification)
        iid = intent_id(payload)
        # `thesis_id` is a SIBLING of payload, never a key inside it: `iid` is the hash
        # of payload, and FR-4's whole no-resubmit guarantee depends on that hash being
        # a function of the order bytes alone. A thesis that could change the intent id
        # would let the same order be sent twice.
        _append(self.path, {"event": "intent", "intent_id": iid, "plan_id": plan_id,
                           "classification": classification, "payload": payload,
                           "thesis_id": thesis_id, "state": "REQUESTED"})
        return iid

    def already_terminal(self, iid: str) -> Optional[Dict[str, Any]]:
        return self._terminal().get(iid)

    def reject_count(self, iid: str) -> int:
        """How many times this exact intent has been refused.

        A REJECTED intent provably never reached the broker, so re-sending it
        cannot duplicate a position — the one hazard FR-4 exists to prevent. The
        count is what lets a caller retry a corrected or transiently-refused order
        without turning a note the guards will never accept into a submission
        every pass of the sentinel loop.
        """
        return sum(1 for r in _read(self.path)
                   if r.get("event") == "terminal" and r.get("intent_id") == iid
                   and r.get("state") == "REJECTED")

    def request_open(self, iid: str) -> bool:
        """True when a submission was written ahead and has never been resolved.

        The handoff answers a write on a later invocation, so between the two the
        intent is neither terminal nor absent. Without this, the wrapper that
        re-runs the command after answering would place the order a second time and
        the account would hold double the position — the failure FR-4 is named for.
        A crash *before* submission leaves the intent open forever, and that is the
        accepted side: skipping an entry adds no risk, duplicating one doubles it."""
        if self.already_terminal(iid) is not None:
            return False
        return any(r.get("intent_id") == iid for r in self.all_intents())

    # States that close an intent for re-issue purposes. SUBMITTED is included on
    # purpose: we do not yet know the fill, but we DO know the order exists at the
    # broker, and re-sending it is the duplicate-buy failure FR-4 names.
    TERMINAL_STATES = ("FILLED", "PARTIAL", "CANCELLED", "REJECTED",
                       "SUBMITTED", "UNKNOWN_RESULT")

    def mark_terminal(self, iid: str, state: str, detail: Dict[str, Any]) -> None:
        """state: one of TERMINAL_STATES."""
        if state not in self.TERMINAL_STATES:
            raise ValueError("bad terminal state %r" % state)
        table = self._terminal()
        table[iid] = {"state": state, "detail": detail, "ts_sgt": _now_sgt().isoformat()}
        os.makedirs(os.path.dirname(self.terminal_path) or ".", exist_ok=True)
        tmp = self.terminal_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(table, fh, indent=1, sort_keys=True)
        os.replace(tmp, self.terminal_path)          # atomic: a crash cannot truncate it
        _append(self.path, {"event": "terminal", "intent_id": iid, "state": state})

    def all_intents(self) -> List[Dict[str, Any]]:
        return [r for r in _read(self.path) if r.get("event") == "intent"]


class DuplicateOrderError(Exception):
    pass


def guard_duplicate(log: IntentLog, iid: str) -> None:
    """Never re-issue an intent that already reached a terminal state.

    A timeout leaves the result UNKNOWN, and UNKNOWN is terminal for this
    purpose: the fix is to read `history_order_list`, not to submit again.
    """
    prev = log.already_terminal(iid)
    if prev is not None:
        raise DuplicateOrderError(
            "intent %s already terminal as %s; read today's orders instead of "
            "re-submitting (FR-4)" % (iid, prev["state"]))


# ---------------------------------------------------------------- cash journal

def snapshot_cash(cash_info: Dict[str, Any], note: str = "",
                  path: Optional[str] = None) -> Dict[str, Any]:
    path = path or CASH_FILE
    rec = {k: float(cash_info[k]) for k in
           ("balance", "hold", "long_mv", "short_mv", "total_asset", "max_power_long")
           if k in cash_info}
    _append(path, {"note": note, **rec})
    return rec


def cash_flow(path: Optional[str] = None, realized_pnl_usd: float = 0.0,
              unrealized_delta_usd: float = 0.0) -> Dict[str, float]:
    path = path or CASH_FILE
    """Decompose the NAV change the account shows against the P&L we can explain.

    The fee appears ONLY in `balance`/`total_asset` (§15.5 F3) — not in the fill
    or position records — so it cannot be summed from trade data. What it CAN be
    is inferred: if NAV moved less than the price P&L accounts for, the shortfall
    is friction we failed to record. That is the G-29 trap expressed as a check
    that runs on every morning brief, not as a comment in a spec.
    """
    rows = _read(path)
    if len(rows) < 2:
        return {"snapshots": len(rows), "balance_delta": 0.0, "nav_delta": 0.0,
                "inferred_fees_usd": 0.0, "unexplained_usd": 0.0}
    first, last = rows[0], rows[-1]
    balance_delta = last["balance"] - first["balance"]
    nav_delta = last["total_asset"] - first["total_asset"]
    explained = realized_pnl_usd + unrealized_delta_usd
    inferred_fees = round(explained - nav_delta, 4)
    return {"snapshots": len(rows),
            "balance_delta": round(balance_delta, 4),
            "nav_delta": round(nav_delta, 4),
            "explained_pnl_usd": round(explained, 4),
            # >0: NAV fell short of the price P&L, i.e. unrecorded friction
            "inferred_fees_usd": inferred_fees,
            # residual after attributing the shortfall to fees; must be ~0
            "unexplained_usd": 0.0 if inferred_fees >= 0 else round(explained - nav_delta, 4)}


def classify(tag: Optional[str], text: Optional[str]) -> str:
    """Journal tag wins; otherwise the order text marker decides."""
    if tag in CLASSES:
        return tag
    t = (text or "").upper()
    if "PROBE" in t or "PLUMBING" in t:
        return PLUMBING
    if "ACTIVITY" in t:
        return ACTIVITY_MIN
    return STRATEGIC


# -------------------------------------------------------------------- reject log

def record_ack(kind: str, note: str, path: Optional[str] = None) -> None:
    """The 08:00 touchpoint, as a file. `HALT_ACK` means a human read the incident;
    nothing in the code can decide that, so the acknowledgement has to be an action
    with a timestamp rather than a flag the agent is allowed to set itself."""
    path = path or ACKS_FILE
    _append(path, {"kind": kind, "note": note})


def acks(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return _read(path or ACKS_FILE)


def breaker_rows(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return _read(path or BREAKER_FILE)


def log_reject(candidates: Iterable[Dict[str, Any]], reasons: Iterable[str],
               plan_id: str, path: Optional[str] = None) -> None:
    path = path or REJECTS_FILE
    """Every rejection is journaled with a reason, so 'silence' is reviewable
    rather than mysterious (FR-4)."""
    for cand, reason in zip(candidates, reasons):
        _append(path, {"plan_id": plan_id, "symbol": cand.get("symbol"),
                       "requested_qty": cand.get("qty"), "reason": reason})


# ----------------------------------------------------------------------- fills
#
# `FILLS_FILE` existed for the whole build and nothing wrote it, so the account had no
# transaction record — only intents and their terminal states, whose successful-send
# detail is `{order_id, stage}` and carries no price (DASHBOARD.md D-2). What a fill
# actually cost lives at the broker; this joins it to our own ledger.

# Stripped only when it is a recognised market prefix, so `US.NVDA` and `NVDA` become
# the same holding (§15.3: what we send is not what the account stores) while a real
# dotted ticker such as `BRK.B` keeps its dot.
MARKET_PREFIXES = ("US.", "HK.", "SG.", "MY.", "AU.", "CN.", "SZ.", "SH.")


def norm_symbol(sym: Any) -> str:
    s = str(sym or "").strip().upper()
    for p in MARKET_PREFIXES:
        if s.startswith(p):
            return s[len(p):] or s
    return s


def order_id_of(row: Dict[str, Any]) -> str:
    return str(row.get("order_id") or row.get("deal_order_id")
               or row.get("id") or "").strip()


def _num(row: Dict[str, Any], *keys: str) -> Optional[float]:
    """First key that actually carries a number, else None.

    Absent must stay None rather than becoming 0.0: the broker answers a flat account
    with `realized_profit: null`, and a 0 there is a claimed measurement, not an
    empty one (§15.5 F13). Unparseable is treated as absent for the same reason —
    the value was not returned, not that it was returned as zero.
    """
    for k in keys:
        v = row.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def fills(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return _read(path or FILLS_FILE)


def written_order_ids(path: Optional[str] = None) -> set:
    return {str(r.get("order_id")) for r in fills(path)}


def reconcile_fills(order_rows: Iterable[Dict[str, Any]],
                    terminal: Dict[str, Any],
                    intents: Optional[Dict[str, Any]] = None,
                    written: Optional[set] = None,
                    path: Optional[str] = None) -> Dict[str, Any]:
    """Join the broker's order records onto our intent ledger.

    Returns `{"rows": [...new fill records...], "unclaimed": [...]}`. **Unclaimed is the
    important output.** An order at the broker with no matching intent is something that
    traded which no reviewed plan proposed — the failure AC-15 exists to catch — so it is
    surfaced instead of dropped, and the caller must not be able to ignore it.

    Decisions are taken from **quantities, not status codes**. `identity.py` reads
    4 = filled / 5 = unfilled from nine live rows, while `fake_broker` models the
    reverse; `cum_qty` against `qty` is directly observable and true under either, so
    the code is recorded raw and never used to decide whether we own anything.

    Timestamps are kept raw for the same reason. Broker stamps are microseconds and
    §15.5 F9 found `create_time` rendered in ET on some endpoints, so converting them
    here would bake a five-hour error into every row: `ts_sgt` is when *we learned* of
    the fill and `time_basis` says so, which the panel is required to display.
    """
    intents = intents if intents is not None else intents_by_id()
    written = written if written is not None else written_order_ids(path)
    by_order: Dict[str, str] = {}
    for iid, rec in (terminal or {}).items():
        oid = str((rec or {}).get("detail", {}).get("order_id", "") or "").strip()
        if oid:
            by_order[oid] = iid
    rows: List[Dict[str, Any]] = []
    unclaimed: List[Dict[str, Any]] = []
    for o in order_rows or []:
        if not isinstance(o, dict):
            continue
        oid = order_id_of(o)
        if not oid or oid in written:
            continue
        sym = norm_symbol(o.get("code") or o.get("symbol") or o.get("stock_code"))
        qty_asked = _num(o, "qty", "total_qty")
        qty_filled = _num(o, "cum_qty", "filled_qty", "filled_quantity")
        limit = _num(o, "price", "nominal_price")
        avg = _num(o, "avg_fill_price", "average_price", "deal_avg_price")
        iid = by_order.get(oid, "")
        intent = intents.get(iid) or {}
        payload = intent.get("payload") or {}
        if not iid:
            # No intent of ours produced this order. It still traded, so it still
            # belongs on the page: dropping it here is what made a ten-fill account
            # render one transaction. Record what the broker says, mark the
            # attribution as absent rather than guessing a plan, and let the caller
            # escalate on `unclaimed` as well.
            unclaimed.append({"order_id": oid, "symbol": sym, "side": o.get("order_side", o.get("side")),
                              "qty": qty_asked, "qty_filled": qty_filled,
                              "broker_status": o.get("status", o.get("order_status")),
                              "broker_ts_raw": o.get("create_time", o.get("update_time"))})
            rows.append({
                "intent_id": "", "order_id": oid,
                "plan_id": "", "classification": "", "thesis_id": "",
                "attribution": "no intent on record",
                "symbol": sym,
                "side": int(o.get("order_side", o.get("side", 0)) or 0),
                "qty_asked": qty_asked, "qty_filled": qty_filled,
                "limit_price": limit, "avg_fill_price": avg,
                "slip_pct": (round(100.0 * (avg - limit) / limit, 4)
                             if avg is not None and limit and qty_filled else None),
                "realized_pnl_usd": _num(o, "realized_profit", "profit"),
                "fee_usd": None,
                "broker_status": o.get("status", o.get("order_status")),
                # The broker's own order tag ("M0-PLUMBING-006", "STRATEGIC ...") is the
                # only attribution these rows have. Carried verbatim, never parsed.
                "broker_text": str(o.get("text") or ""),
                "broker_ts_raw": o.get("create_time", o.get("update_time")),
                "time_basis": "reconciled",
                "source": "sim_trade_history_order_list",
                "broker_market": o.get("market"),
            })
            continue
        slip = None
        # Slippage is a property of a trade that happened. An unfilled order answers
        # `avg_fill_price: "0"`, and subtracting that from the limit reports -100%
        # slippage on a leg that never traded.
        if avg is not None and limit and qty_filled:
            slip = round(100.0 * (avg - limit) / limit, 4)
        rows.append({
            "intent_id": iid, "order_id": oid,
            "plan_id": str(intent.get("plan_id", "")),
            "classification": str(intent.get("classification", "")),
            "thesis_id": str(intent.get("thesis_id", "") or ""),
            "symbol": sym,
            "side": int(o.get("order_side", o.get("side", payload.get("order_side", 0))) or 0),
            "qty_asked": qty_asked, "qty_filled": qty_filled,
            "limit_price": limit, "avg_fill_price": avg, "slip_pct": slip,
            # null stays null: the broker returns `profit`/`realized_profit` as null on a
            # flat account, and coercing to 0 makes every statistic silently wrong.
            "realized_pnl_usd": _num(o, "realized_profit", "profit"),
            "fee_usd": None,      # never in fill records (§15.5 F3, G-30)
            "broker_status": o.get("status", o.get("order_status")),
            "broker_ts_raw": o.get("create_time", o.get("update_time")),
            "time_basis": "reconciled",
            "source": "sim_trade_history_order_list",
            # The market code the record carries (2 for US) is recorded for audit and
            # never compared: we request market 100, and an equality assertion against
            # the record fails on every US order while looking like an empty result.
            "broker_market": o.get("market"),
        })
    for r in rows:
        _append(path or FILLS_FILE, r)
    return {"rows": rows, "unclaimed": unclaimed}


def intents_by_id(path: Optional[str] = None) -> Dict[str, Any]:
    """Latest record per intent id, including the write-ahead line."""
    out: Dict[str, Any] = {}
    for rec in _read(path or INTENTS_FILE):
        iid = rec.get("intent_id")
        if iid:
            cur = out.get(iid, {})
            cur.update({k: v for k, v in rec.items() if k != "event"})
            out[iid] = cur
    return out


# ---------------------------------------------------------------- reconciliation

def reconcile(account_nav_now: float, nav_start: float,
              fills: List[Dict[str, Any]], fees_usd: float,
              external_flows_usd: float = 0.0, tol_usd: float = 1.0) -> Dict[str, Any]:
    """Prove that account-level change equals strategy-level change (AC-15).

    If they differ, something was executed that was not in any reviewed plan —
    which is the failure mode where a benchmark comparison becomes meaningless
    because the reader cannot tell whose trades produced the return.
    """
    realized = sum(float(f.get("realized_pnl", f.get("pnl", 0.0)) or 0.0) for f in fills)
    explained = nav_start + realized - fees_usd + external_flows_usd
    gap = account_nav_now - explained
    return {
        "account_nav": account_nav_now,
        "explained_nav": round(explained, 4),
        "gap_usd": round(gap, 4),
        "reconciled": abs(gap) <= tol_usd,
        "n_fills": len(fills),
        "fees_usd": fees_usd,
    }


def split_by_class(fills: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Account-level keeps all three classes; signal-level uses only STRATEGIC."""
    out: Dict[str, Dict[str, Any]] = {c: {"n": 0, "realized_usd": 0.0, "fees_usd": 0.0}
                                      for c in CLASSES}
    for f in fills:
        cls = classify(f.get("classification"), f.get("text"))
        bucket = out[cls]
        bucket["n"] += 1
        bucket["realized_usd"] += float(f.get("realized_pnl", f.get("pnl", 0.0)) or 0.0)
        bucket["fees_usd"] += float(f.get("fee", 0.0) or 0.0)
    for bucket in out.values():
        bucket["realized_usd"] = round(bucket["realized_usd"], 4)
        bucket["fees_usd"] = round(bucket["fees_usd"], 4)
    return out


# ------------------------------------------------------------- flatten machine

FLATTEN_REQUESTED = "FLATTEN_REQUESTED"
FLAT_CONFIRMED = "FLAT_CONFIRMED"
FLAT_FAILED = "FLAT_FAILED"


def flatten_state(path: Optional[str] = None) -> Optional[str]:
    path = path or FLATTEN_FILE
    rows = _read(path)
    return rows[-1]["state"] if rows else None


def set_flatten_state(state: str, detail: Dict[str, Any],
                      path: Optional[str] = None) -> None:
    path = path or FLATTEN_FILE
    if state not in (FLATTEN_REQUESTED, FLAT_CONFIRMED, FLAT_FAILED):
        raise ValueError("bad flatten state %r" % state)
    _append(path, {"state": state, "detail": detail})


def confirm_flat(positions: List[Dict[str, Any]], orders: List[Dict[str, Any]],
                 cash_info: Dict[str, Any], policy: Dict[str, Any]) -> Tuple[bool, str]:
    """Confirm from position + cash, NEVER from order status (§15.5 F7).

    Order status lags the ledger by 13-16 s, so a status-based confirmation
    would either hang in FLATTEN_REQUESTED after success or, worse, report
    FLAT_CONFIRMED while a position is still open.
    """
    qty_key = policy["account"].get("qty_field", "qty")
    open_qty = 0.0
    for p in positions or ():
        q = float(p.get(qty_key, p.get("qty", 0)) or 0)
        if q:
            open_qty += abs(q)
    long_mv = float(cash_info.get("long_mv", 0) or 0)
    short_mv = float(cash_info.get("short_mv", 0) or 0)
    hold = float(cash_info.get("hold", 0) or 0)
    if open_qty or abs(long_mv) or abs(short_mv):
        return False, "still open: qty=%s long_mv=%s short_mv=%s" % (open_qty, long_mv, short_mv)
    if hold:
        return False, "hold=%s still reserved: an exit order has not reached a terminal state" % hold
    return True, "flat confirmed from position_list + cash_info (not order status)"
