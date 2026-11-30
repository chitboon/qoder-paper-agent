"""The deterministic risk gate — the only component allowed to decide size.

The LLM researches and proposes; it does not size (PRD D-3). Every number here
comes from `policy/risk_policy.yaml` plus measured account state, so a given
plan plus a given world produces one answer, replayable from the journal.

Design rules that are load-bearing and easy to get wrong:

  * **Dimension rule.** Anything compared to a return is expressed in **ATR%**,
    never in dollars. Dividing a dollar ATR by a dollar NAV produces a nonsense
    "risk fraction" three orders of magnitude off (round-3 review item 5), so
    `sizing_formula` is checked for dimension, and a mixed-units input is
    rejected rather than coerced.
  * **Budgets are not bounds.** G-18 (stop-loss budget) and G-19 (gap stress)
    cap the *book*; they do not size a *leg*. A leg is sized by risk per trade.
  * **Batch, not leg.** Caps are evaluated after the whole batch fills, because
    two legs each under the per-name cap can jointly break gross exposure. When
    a batch violates a cap, legs are reduced in a fixed, journal-able order —
    not by whatever the executor felt like.
  * **Fail closed.** Any candidate with an unmeasurable guardrail is rejected
    with a reason, and the reason is written to the reject log so silence is
    reviewable instead of mysterious (FR-4, round-2 review issue 4).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import broker, identity, ledger, tz

EPS = 1e-12

# Fallback clock for callers that exercise the reducer directly (tests, replay).
# Mid-session, so the entry-deadline filter is not what a unit test trips over
# unless it asks for it.
_SESSION_TIME = dt.datetime(2026, 11, 19, 0, 30, tzinfo=tz.SGT)


class GateError(Exception):
    """The gate could not be run at all — distinct from 'a candidate was rejected'."""


@dataclass
class Leg:
    symbol: str
    side: int                      # 1 buy / 2 sell
    qty: int
    limit_price: float
    atr_pct: float                 # Wilder ATR as a PERCENT of price (dimension rule)
    price: float                   # last price used for notional
    setup: str = ""                # SetupA | SetupB | exit
    expected_move_atr_pct: float = 0.0
    is_exit: bool = False
    reason: str = ""
    rung_forecast: int = 1         # ladder rungs expected to fire -> fee forecast
    sector: str = ""
    # ---- thesis chain (DASHBOARD.md PX-1) -------------------------------------
    # Carried so a transaction can be explained, and read by NOTHING in this module.
    # That separation is the point: the gate's only sizing inputs are the fields
    # above, so a research layer that embellishes `why` or `confidence` moves no
    # number. `thesis_id` is the join key a fill uses to point back here.
    why: str = ""                  # the radar's one-sentence catalyst rationale
    event: str = ""                # the dated catalyst it was trading
    refs: List[Dict[str, Any]] = field(default_factory=list)   # the citations
    confidence: float = 0.0        # the model's own number; display only
    radar_mode: str = ""           # instrumented | blind — how strong the evidence was
    entry_zone: Optional[List[float]] = None   # what the research layer asked for
    thesis_id: str = ""

    @property
    def notional(self) -> float:
        return self.qty * self.price

    @property
    def stop_distance_dollars(self) -> float:
        """Dollars per share between entry and synthetic stop — a PRICE quantity."""
        return self.price * self.atr_pct / 100.0


@dataclass
class Decision:
    approved: List[Leg] = field(default_factory=list)
    rejected: List[Tuple[Leg, str]] = field(default_factory=list)
    state: str = "OK"
    post_gross_pct: float = 0.0
    post_net_pct: float = 0.0
    stress_loss_pct: float = 0.0
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"state": self.state,
                "approved": [_leg_dict(l) for l in self.approved],
                "rejected": [{"leg": _leg_dict(l), "reason": r} for l, r in self.rejected],
                "post_gross_pct": self.post_gross_pct,
                "post_net_pct": self.post_net_pct,
                "stress_loss_pct": self.stress_loss_pct,
                "notes": list(self.notes)}


def thesis_id_of(cand: Dict[str, Any]) -> str:
    """Content hash of a research candidate, used as the join key from a fill back to
    the thesis that produced it.

    Hashed over the candidate *as received*, including the fields the gate ignores.
    That is deliberate (DASHBOARD.md DAC-2): a mutated candidate must not silently
    inherit an earlier trade's explanation. The id moves, the size does not, and the
    mismatch shows up on the page as a broken join rather than as a plausible lie.
    """
    canon = json.dumps(cand, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def _leg_dict(leg: Leg) -> Dict[str, Any]:
    return {"symbol": leg.symbol, "side": leg.side, "qty": leg.qty,
            "limit_price": leg.limit_price, "atr_pct": leg.atr_pct,
            "price": leg.price, "setup": leg.setup, "notional": round(leg.notional, 2),
            "expected_move_atr_pct": leg.expected_move_atr_pct,
            "is_exit": leg.is_exit, "rung_forecast": leg.rung_forecast,
            "sector": leg.sector, "reason": leg.reason,
            # Emitted, not just held: the seal is over these bytes, so a thesis that
            # is not serialised is a thesis that never existed by morning.
            "why": leg.why, "event": leg.event, "refs": list(leg.refs),
            "confidence": leg.confidence, "radar_mode": leg.radar_mode,
            "entry_zone": leg.entry_zone, "thesis_id": leg.thesis_id}


# ---------------------------------------------------------------- indicators

def wilder_atr_pct(bars: Sequence[Dict[str, Any]], period: int = 14) -> float:
    """ATR as a percent of the last close. `bars` = daily klines, oldest first.

    Fields accepted: high/low/close or high_price/low_price/last_price. The
    percent basis is what every return comparison in the project uses; dollar
    ATR is only ever used for a price level.
    """
    if len(bars) < period + 1:
        raise GateError("ATR needs >= %d bars, got %d" % (period + 1, len(bars)))
    trs: List[float] = []
    prev_close: Optional[float] = None
    for b in bars:
        hi = float(b.get("high", b.get("high_price", 0)))
        lo = float(b.get("low", b.get("low_price", 0)))
        cl = float(b.get("close", b.get("last_price", b.get("close_price", 0))))
        if prev_close is None:
            trs.append(hi - lo)
        else:
            trs.append(max(hi - lo, abs(hi - prev_close), abs(lo - prev_close)))
        prev_close = cl
    # Wilder smoothing: first value is the simple mean of the first `period` TRs
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    last_close = float(bars[-1].get("close", bars[-1].get("last_price",
                          bars[-1].get("close_price", 0))))
    if last_close <= 0:
        raise GateError("last close is not positive; ATR%% undefined")
    return 100.0 * atr / last_close


# ---------------------------------------------------------------- sizing

def size_leg(nav: float, price: float, atr_pct_value: float, policy: Dict[str, Any]
             ) -> int:
    """Shares whose stop distance costs `risk_per_trade_pct_nav` of NAV, capped
    by the per-name limit.

        qty = (NAV * r) / (stop_atr_mult * ATR$)      ATR$ = ATR% * price / 100

    Dimension check lives here: the numerator is dollars, so the denominator has
    to be dollars too. Passing a dollar ATR as `atr_pct_value` would make the
    quotient ~1e-3 of the sane answer and silently trade nothing; passing a
    percent as a dollar ATR would size 100x too big. The bounds below catch both.

    **The cap usually wins for large caps.** At r=0.5% NAV and a 1xATR stop on a
    name with ATR% ~1.9, the risk budget alone asks for 0.5/1.9 = 26% of NAV in
    one name, which G-4 cuts to 15%. The realised per-trade risk is therefore
    15% x 1.9% = ~0.28% NAV, and the risk budget acts as a ceiling for volatile
    names rather than the operative number for quiet ones. That is worth stating
    because a reviewer reading `risk_per_trade_pct_nav: 0.5` would otherwise
    believe every position risks half a percent.
    """
    qty, _ = _size_and_bound(nav, price, atr_pct_value, policy)
    return qty


def _size_and_bound(nav: float, price: float, atr_pct_value: float,
                    policy: Dict[str, Any], scale: float = 1.0) -> Tuple[int, str]:
    """`scale` is the halt resumption factor (PRD §5.7 rank 6: the session after a
    `HALT_NIGHT` re-enters at half size). It multiplies the risk budget, not the
    per-name cap, because the number the halt is expressing is risk taken."""
    r = policy["risk"]["risk_per_trade_pct_nav"] / 100.0 * scale
    mult = policy["risk"]["stop_atr_mult"]
    if price <= 0:
        raise GateError("price must be positive to size a leg")
    if atr_pct_value <= 0:
        raise GateError("ATR%% must be positive to size a leg (got %s)" % atr_pct_value)
    if atr_pct_value > 100.0:
        raise GateError(
            "ATR%%=%s is implausible for a listed US large cap: this is a unit "
            "error, not a volatility reading. Percent and dollar-ATR may never be "
            "interchanged (dimension rule, round-3 item 5)." % atr_pct_value)
    atr_dollars = atr_pct_value / 100.0 * price
    stop_distance = mult * atr_dollars
    if stop_distance <= EPS:
        raise GateError("stop distance collapsed to zero")
    qty_by_risk = int(math.floor((nav * r) / stop_distance))
    qty_by_name = int(math.floor(_caps(nav, policy)["name"] / price))
    if qty_by_name < qty_by_risk:
        return qty_by_name, "per_name_cap"
    return qty_by_risk, "risk_budget"


def sizing_bound(nav: float, price: float, atr_pct_value: float,
                 policy: Dict[str, Any]) -> str:
    """Which constraint decided the size — surfaced in the journal and panel 2."""
    return _size_and_bound(nav, price, atr_pct_value, policy)[1]


def _caps(nav: float, policy: Dict[str, Any]) -> Dict[str, float]:
    exp = policy["exposure"]
    return {"name": nav * exp["max_single_name_pct_nav"] / 100.0,
            "sector": nav * exp["max_sector_pct_nav"] / 100.0,
            "gross": nav * exp["max_gross_pct_nav"] / 100.0,
            "net_hi": nav * exp["net_range_pct"][1] / 100.0,
            "net_lo": nav * exp["net_range_pct"][0] / 100.0}


def _fee_forecast(leg: Leg, policy: Dict[str, Any]) -> float:
    per = policy["fees"]["per_order_usd_observed"]
    legs = 1 + leg.rung_forecast            # entry + the exit it plans (incl. ladder rungs)
    return per * legs


def _edge(leg: Leg) -> float:
    return leg.qty * leg.price * leg.expected_move_atr_pct / 100.0


def apply_leg_filters(leg: Leg, state: identity.AccountState,
                      policy: Dict[str, Any], now_sgt: dt.datetime
                      ) -> Optional[str]:
    """Per-leg legality. Returns a reject reason, or None if the leg may be sized."""
    uni = policy["universe"]
    universe = set(uni["etfs"]) | set(uni["stocks"])
    base = leg.symbol.split(".")[-1]
    if base not in universe:
        return "symbol %s is outside the frozen universe (§5.1)" % leg.symbol
    if leg.side == 2 and not policy["autonomy"]["shorting_allowed"] and not leg.is_exit:
        return "short leg refused: G-28 gates shorting off (rules + unverified semantics)"
    if leg.price <= 0 or leg.qty <= 0:
        return "non-positive price/qty"
    if leg.atr_pct <= 0 or leg.atr_pct > 100.0:
        return "ATR%%=%s violates the dimension rule" % leg.atr_pct
    if leg.limit_price <= 0:
        return "limit orders must carry a price; market orders do not exist here (T-2)"
    if not leg.is_exit:
        max_off = policy["risk"]["entry_limit_offset_max_pct"] / 100.0
        if abs(leg.limit_price - leg.price) > max_off * leg.price + 1e-9:
            return ("entry limit %.4f is more than %.1f%% from reference %.4f: the "
                    "edge test prices the fill off `price`, so a limit further out "
                    "than this is a price the model was never scored on"
                    % (leg.limit_price, max_off * 100.0, leg.price))
        if leg.notional < policy["fees"]["min_order_notional_usd"]:
            return ("notional %.2f under the %.0f fee-floor: a round trip costs ~$2 "
                    "of fixed fee, which is %s%% of this position"
                    % (leg.notional, policy["fees"]["min_order_notional_usd"],
                       100.0 * _fee_forecast(leg, policy) / max(leg.notional, EPS)))
        cost = _fee_forecast(leg, policy)
        edge = _edge(leg)
        if leg.expected_move_atr_pct <= 0:
            return "entry with no expected move cannot be cost-tested"
        if edge < policy["fees"]["min_edge_vs_cost_ratio"] * cost:
            return ("expected edge %.2f below %dx round-trip cost %.2f"
                    % (edge, policy["fees"]["min_edge_vs_cost_ratio"], cost))
        caps = _caps(state.nav, policy)
        if leg.notional > caps["name"]:
            return "per-name cap %.2f exceeded by notional %.2f" % (caps["name"], leg.notional)
        if tz.within_window(now_sgt, tz.NO_NEW_ENTRIES_SGT, tz.PRE_OPEN_SGT):
            return "no new entries after %s SGT (14:00 ET)" % tz.NO_NEW_ENTRIES_SGT
    return None


# ------------------------------------------------------ batch reduction order

def risk_at_market(leg: Leg, policy: Dict[str, Any]) -> float:
    """Dollars this leg can lose in the modelled gap scenario — the ordering key.

    This is a *ranking* measure. It is not a bound on the leg (G-19 is a budget
    on the book), which is the distinction round-2 review issue 2 was made of.
    """
    gap_mult = policy["risk"]["gap_stress_atr_mult"]
    return leg.qty * leg.price * (leg.atr_pct * gap_mult) / 100.0


def reduce_batch(approved: List[Leg], state: identity.AccountState,
                 policy: Dict[str, Any], decision: Decision,
                 now_sgt: Optional[dt.datetime] = None
                 ) -> Tuple[List[Leg], List[Tuple[Leg, str]], float, float]:
    """Enforce every book-level cap on the batch, **trimming rather than
    deleting** wherever a smaller size still expresses the plan's intent.

    Returns (kept, dropped, post_gross, post_net). Order is deterministic: exits
    are always kept (they only reduce risk), then entries are admitted in
    ascending risk-at-market order, so if the book can only afford part of the
    batch the legs that shrink or go are the ones with the widest modelled gap —
    not whichever the plan happened to list last.

    Trimming, because the gate is the sizing authority: a cap that deletes a
    sound idea instead of resizing it would silently turn "20% net ceiling" into
    "at most one name per night". A leg is only dropped when no size fits, or
    when the trimmed size falls under the fee floor (G-29) or the edge-to-cost
    test — a position too small to beat a fixed $1 fee is negative EV, and
    cutting it is not the same act as sizing it down.
    """
    caps = _caps(state.nav, policy)
    entries = [l for l in approved if not l.is_exit]
    exits = [l for l in approved if l.is_exit]
    kept: List[Leg] = list(exits)
    dropped: List[Tuple[Leg, str]] = []

    gross = state.gross
    net = state.net
    # an exit reduces both; a buy-side exit (cover) would increase them, which is
    # why G-28 staying shut keeps this branch honest rather than untested-guessy
    for l in exits:
        if l.side == 2:
            gross = max(0.0, gross - l.notional)
            net -= l.notional
        else:
            gross += l.notional
            net += l.notional

    bp_floor = policy["breakers"]["free_buying_power_floor_pct_nav"] / 100.0 * state.nav
    names_held = {broker.row_symbol(p) for p in state.positions}
    live_names = {n for n in names_held if n}
    max_names = policy["exposure"]["max_concurrent_positions"]

    # Ascending risk-at-market: the batch is built from the cheapest-risk legs,
    # so whatever a cap trims away is the riskiest exposure, not the last item
    # the plan happened to mention. Ties break on symbol so two runs agree.
    order = sorted(entries, key=lambda l: (risk_at_market(l, policy), l.symbol))
    for l in order:
        if l.symbol not in live_names and len(live_names) >= max_names:
            dropped.append((l, "G-3: %d concurrent names already held, cap is %d"
                            % (len(live_names), max_names)))
            decision.notes.append("dropped: concurrency")
            continue
        room_gross = caps["gross"] - gross
        room_net = (caps["net_hi"] - net) if l.side == 1 else (net - caps["net_lo"])
        room_name = caps["name"] - _held_notional(l, state)
        room_bp = (None if state.free_bp is None
                   else state.max_power_long - state.hold - bp_floor - gross)
        rooms: List[Tuple[str, float]] = [("gross", room_gross), ("net", room_net),
                                          ("per_name", room_name)]
        if room_bp is not None:
            rooms.append(("buying_power", room_bp))
        label, room = min(rooms, key=lambda kv: kv[1])
        if l.notional > room:
            fit = int(math.floor(max(room, 0.0) / l.price))
            if fit <= 0:
                dropped.append((l, "no size fits the %s cap (room %.0f at $%.2f)"
                                % (label, room, l.price)))
                decision.notes.append("dropped: %s cap" % label)
                continue
            decision.notes.append("trimmed %s %d->%d by %s cap"
                                  % (l.symbol, l.qty, fit, label))
            l.qty = fit
            why = apply_leg_filters(l, state, policy,
                                    now_sgt or _SESSION_TIME)
            if why:
                dropped.append((l, "after trimming to the %s cap: %s" % (label, why)))
                decision.notes.append("dropped: unprofitable once trimmed")
                continue
        kept.append(l)
        live_names.add(l.symbol)
        gross += l.notional
        net += l.notional if l.side == 1 else -l.notional

    budget = policy["risk"]["gap_stress_max_pct_nav"]
    # Only entries contribute to the gap-stress budget. An exit *reduces* the
    # book's exposure to a gap; counting a de-risking leg as if it were a long
    # would make the budget fire on the very night we are getting out.
    def _stress(pool: List[Leg]) -> float:
        return sum(risk_at_market(l, policy) for l in pool if not l.is_exit)

    stress_pct = 100.0 * _stress(kept) / max(state.nav, EPS)
    while stress_pct > budget:
        victims = [l for l in kept if not l.is_exit]
        if not victims:
            # only exits remain and the budget is still broken: dropping an
            # exit would RAISE risk, so the honest answer is to report the
            # breach rather than delete a de-risking leg (AC-14 failure path).
            decision.notes.append("stress budget %.2f%% exceeded by exits alone" % budget)
            break
        victim = max(victims, key=lambda l: (risk_at_market(l, policy), l.symbol))
        room = max(0.0, budget / 100.0 * state.nav - (_stress(kept)
                                                     - risk_at_market(victim, policy)))
        per_share = (victim.price * victim.atr_pct / 100.0 *
                     policy["risk"]["gap_stress_atr_mult"])
        fit = int(math.floor(room / per_share)) if per_share > EPS else 0
        if fit <= 0:
            kept.remove(victim)
            dropped.append((victim, "gap-stress budget %.2f%% exceeded (batch %.2f%%)"
                            % (budget, stress_pct)))
            gross = max(0.0, gross - victim.notional)
            net -= victim.notional if victim.side == 1 else -victim.notional
            decision.notes.append("dropped: gap-stress")
        else:
            decision.notes.append("trimmed %s %d->%d by gap-stress"
                                  % (victim.symbol, victim.qty, fit))
            cut = (victim.qty - fit) * victim.price
            victim.qty = fit
            gross = max(0.0, gross - cut)
            net -= cut if victim.side == 1 else -cut
            # A stress trim can walk a leg under the fee floor (G-29), and a leg
            # that cannot cover its own $1 round trip must be deleted, not traded.
            why = apply_leg_filters(victim, state, policy, now_sgt or _SESSION_TIME)
            if why:
                kept.remove(victim)
                dropped.append((victim, "after trimming to the gap-stress budget: %s" % why))
                gross = max(0.0, gross - victim.notional)
                net -= victim.notional if victim.side == 1 else -victim.notional
                decision.notes.append("dropped: unprofitable once trimmed")
        stress_pct = 100.0 * _stress(kept) / state.nav
    return kept, dropped, gross, net


def _held_notional(leg: Leg, state: identity.AccountState) -> float:
    """What this symbol already occupies, so G-4 applies to the total, not the leg."""
    for p in state.positions:
        code = broker.row_symbol(p)
        if code == leg.symbol:
            return abs(float(p.get("mv", 0.0) or 0.0))
    return 0.0


# ---------------------------------------------------------------- breaker eval

BREAKER_RANKS: List[Tuple[int, str, str]] = [
    (1, "CIRCUIT_HALT_PLATFORM", "exchange halt / trading halt detected in the quote feed"),
    (2, "STOP_COMPETITION", "NAV permanently below the stop-competition floor"),
    (3, "HALT_ACK", "NAV below the $94,000 halt floor"),
    (4, "HALT_ACK_WEEKLY", "weekly loss breaker (ranked above the daily breaker)"),
    (5, "HALT_NIGHT", "daily loss breaker"),
    (6, "REDUCE_GROSS", "buying power or gross-cap violation"),
    (7, "AMBER", "NAV below the amber floor"),
    (8, "OK", "no breaker fired"),
]
RANK_BY_STATE = {name: rank for rank, name, _ in BREAKER_RANKS}


def evaluate_breakers(state: identity.AccountState, policy: Dict[str, Any],
                      daily_loss_pct: float, weekly_loss_pct: float,
                      drawdown_from_peak_pct: float,
                      halted_by_exchange: bool = False) -> Dict[str, Any]:
    """Evaluate EVERY breaker from one full state snapshot; precedence only picks
    the resulting state (round-2 review issue 3: precedence that suppresses
    *evaluation* hides the more severe condition behind the less severe one)."""
    b = policy["breakers"]
    fired: List[Dict[str, Any]] = []
    if halted_by_exchange:
        fired.append({"state": "CIRCUIT_HALT_PLATFORM", "why": "exchange halt"})
    if state.nav < b["nav_floor_stop_competition_usd"]:
        fired.append({"state": "STOP_COMPETITION",
                      "why": "NAV %.2f < %.0f" % (state.nav, b["nav_floor_stop_competition_usd"])})
    if state.nav < b["nav_floor_halt_usd"]:
        fired.append({"state": "HALT_ACK",
                      "why": "NAV %.2f < %.0f" % (state.nav, b["nav_floor_halt_usd"])})
    if weekly_loss_pct >= b["weekly_loss_pct_nav"]["value"]:
        fired.append({"state": "HALT_ACK_WEEKLY",
                      "why": "weekly %.2f%% >= %.2f%%" % (weekly_loss_pct, b["weekly_loss_pct_nav"]["value"])})
    if daily_loss_pct >= b["daily_loss_pct_nav"]["value"]:
        fired.append({"state": "HALT_NIGHT",
                      "why": "daily %.2f%% >= %.2f%%" % (daily_loss_pct, b["daily_loss_pct_nav"]["value"])})
    if drawdown_from_peak_pct >= b["drawdown_from_peak_pct"]["value"]:
        fired.append({"state": "REDUCE_GROSS",
                      "why": "drawdown %.2f%% >= %.2f%%" % (drawdown_from_peak_pct, b["drawdown_from_peak_pct"]["value"])})
    if state.free_bp is not None and state.free_bp < b["free_buying_power_floor_pct_nav"] / 100.0 * state.nav:
        fired.append({"state": "REDUCE_GROSS",
                      "why": "free buying power %.2f under the 40%% floor" % state.free_bp})
    if state.nav < b["nav_floor_amber_usd"]:
        fired.append({"state": "AMBER", "why": "NAV %.2f < %.0f amber" % (state.nav, b["nav_floor_amber_usd"])})
    if not fired:
        fired.append({"state": "OK", "why": "no breaker fired"})

    chosen = min(fired, key=lambda f: RANK_BY_STATE.get(f["state"], 99))["state"]
    # the permanent floor outranks everything except an exchange halt
    if any(f["state"] == "STOP_COMPETITION" for f in fired):
        chosen = "STOP_COMPETITION"
    if any(f["state"] == "CIRCUIT_HALT_PLATFORM" for f in fired):
        chosen = "CIRCUIT_HALT_PLATFORM"
    return {"state": chosen, "all_fired": fired,
            "logged_all": b["precedence"] == "strict_rank_but_evaluate_all",
            "nav": state.nav, "daily_loss_pct": daily_loss_pct,
            "weekly_loss_pct": weekly_loss_pct,
            "drawdown_from_peak_pct": drawdown_from_peak_pct}


# ---------------------------------------------------------------- halt persistence

# States that stop new strategic entries. AMBER and REDUCE_GROSS are deliberately
# absent: they trim exposure, they do not halt it (policy `flatten_states` and the
# §5.7 table agree on which states end the run).
ENTRY_BLOCKING_STATES = ("CIRCUIT_HALT_PLATFORM", "STOP_COMPETITION", "HALT_ACK",
                         "HALT_ACK_WEEKLY", "HALT_NIGHT")


def _session_before(day: dt.date) -> dt.date:
    """The previous US session, weekends skipped.

    Exchange holidays are not in this function: a halt that survives one extra day
    is conservative, and the alternative is a date table nobody has validated
    against the 2026 calendar (§16 open item)."""
    d = day - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def halt_active(policy: Dict[str, Any], now: dt.datetime,
                fired: Optional[List[Dict[str, Any]]] = None,
                ack_records: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """The halt the entry path must respect *now*, or None.

    The monitor journals what fired; the plan pass reads the journal. A halt that
    lives only in one poll's return value stops trading for the length of a poll and
    then resumes by accident, which is the failure G-7..G-9 were bought to prevent
    (PRD §5.7, and §5.5's halt-decay hazard: with auto-approved plans, nobody is
    necessarily awake at 03:00 to notice that the thing that halted is over).

    Resumption is per state, not per row: `HALT_NIGHT` expires with the session it
    fired in and re-enters at half size, everything that says ACK needs a human
    `ack` record stamped after it, and `STOP_COMPETITION` needs a decision the rules
    say should be declined. Two consecutive `HALT_NIGHT` sessions promote to
    `HALT_ACK`, because a strategy losing 2% two nights running is not one bad tape.
    """
    rows = ledger.breaker_rows() if fired is None else list(fired or ())
    acked = ledger.acks() if ack_records is None else list(ack_records or ())
    today = tz.trading_date_of(now)
    # Keyed by TRADING date, not the stamp's calendar day: a 23:30 SGT poll belongs
    # to the session that opened that afternoon ET, so `ts[:10]` would file the same
    # halt under two different nights and the consecutive-session rule below would
    # never see a pair (PRD §1's date-attribution rule, applied to our own journal).
    night_dates = set()
    for r in rows:
        if r.get("state") != "HALT_NIGHT":
            continue
        try:
            night_dates.add(str(tz.trading_date_of(dt.datetime.fromisoformat(
                str(r.get("ts_sgt", ""))))))
        except ValueError:
            continue

    def acked_after(ts: str) -> bool:
        # Both stamps are SGT-offset ISO-8601 at a fixed width, so the string
        # ordering is the time ordering; parsing them would only add a way to fail.
        return any(str(a.get("ts_sgt", "")) > ts for a in acked)

    candidates: List[Dict[str, Any]] = []
    for row in rows:
        state = row.get("state")
        ts = str(row.get("ts_sgt", ""))
        if state not in ENTRY_BLOCKING_STATES or not ts:
            continue
        try:
            when = dt.datetime.fromisoformat(ts)
        except ValueError:
            continue
        row_date = tz.trading_date_of(when)
        if state == "HALT_NIGHT":
            if row_date == today:
                if str(_session_before(today)) in night_dates:
                    # Two nights in a row: the pair outranks either night alone.
                    candidates.append({"state": "HALT_ACK", "since": ts,
                                       "blocks": True, "size_scale": 1.0,
                                       "why": "two consecutive HALT_NIGHT sessions "
                                              "(%s, %s)" % (_session_before(today), today)})
                    continue
                candidates.append({"state": state, "since": ts, "blocks": True,
                                   "size_scale": 1.0, "why": row.get("why", "")})
            elif row_date == _session_before(today):
                # Expired on its own, but §5.7 resumes the next session at half size.
                candidates.append({"state": state + "_RESUMING", "since": ts,
                                   "blocks": False, "size_scale": 0.5,
                                   "why": "previous session's daily-loss halt resumes "
                                          "at half size"})
            continue
        if state == "STOP_COMPETITION":
            # Permanent. The rules say a re-enable "should be declined" (§5.7 rank
            # 1), and an acknowledgement file the same agent can write is not a
            # human decision — so this state has no resume path in code. Editing
            # the policy and resealing is the only way back, and that is visible.
            candidates.append({"state": state, "since": ts, "blocks": True,
                               "size_scale": 1.0, "why": row.get("why", "")})
            continue
        if acked_after(ts):
            continue
        candidates.append({"state": state, "since": ts, "blocks": True,
                           "size_scale": 1.0, "why": row.get("why", "")})
    if not candidates:
        return None
    blocking = [c for c in candidates if c["blocks"]]
    if blocking:
        return min(blocking, key=lambda c: RANK_BY_STATE.get(c["state"], 99))
    # Nothing blocks, but a resumption scale is still owed to the last halt.
    return min(candidates, key=lambda c: c["size_scale"])


# ---------------------------------------------------------------- seal checks

SEAL_MIN_AGE_SECONDS = 600      # round-3 release checklist item 3


@dataclass
class Seal:
    """What a sealed plan recorded, so execution can prove it ran the reviewed file."""
    plan_sha: str
    policy_sha: str
    sealed_at: dt.datetime
    world_at_seal: Dict[str, Any] = field(default_factory=dict)
    revalidated_at: Optional[dt.datetime] = None

    def as_dict(self) -> Dict[str, Any]:
        return {"plan_sha": self.plan_sha, "policy_sha": self.policy_sha,
                "sealed_at": self.sealed_at.isoformat(),
                "world_at_seal": self.world_at_seal,
                "revalidated_at": (self.revalidated_at.isoformat()
                                   if self.revalidated_at else None)}


def validate_seal(seal: Seal, policy: Dict[str, Any], current_policy_sha: str,
                  now_sgt: dt.datetime, world_now: Optional[Dict[str, Any]] = None,
                  current_plan_sha: Optional[str] = None) -> Tuple[bool, List[str]]:
    """AC-11 / round-2 item 7: a hand-edited plan must not bypass the gate.

    Five things must be true before a sealed plan may execute:
      1. it is at least ten minutes old — a plan sealed and run in the same
         breath had no veto window;
      2. the plan bytes still hash to what the seal recorded — otherwise the
         "approval" covers a file nobody read;
      3. the policy file still hashes to what the seal recorded, so an edit to
         `risk_policy.yaml` after sealing cannot smuggle a limit change through;
      4. it carries a policy sha at all (a seal from before this check existed is
         not evidence of anything);
      5. if the world the plan was built on has changed (NAV regime, benchmark
         regime, candidate set), it has been revalidated — otherwise tonight runs
         against conditions the reviewer never saw.
    """
    reasons: List[str] = []
    if seal.policy_sha is None:
        reasons.append("plan carries no policy sha: it predates seal verification and "
                       "cannot be shown to have been gated by this policy")
    elif seal.policy_sha != current_policy_sha:
        reasons.append("risk_policy.yaml changed after sealing (seal %s, now %s)"
                       % (seal.policy_sha[:12], current_policy_sha[:12]))
    if current_plan_sha is not None and current_plan_sha != seal.plan_sha:
        reasons.append("plan bytes changed after sealing (seal %s, now %s): the approved "
                       "path is standing-constraint edit + regenerate, never a raw edit "
                       "(AC-11 / §5.5)" % (seal.plan_sha[:12], current_plan_sha[:12]))
    age = (now_sgt - seal.sealed_at).total_seconds()
    if age < SEAL_MIN_AGE_SECONDS:
        reasons.append("plan sealed only %.0fs ago; the veto window is not real until "
                       "it has aged %ds" % (age, SEAL_MIN_AGE_SECONDS))
    if world_at_seal_differs(seal.world_at_seal, world_now) and \
            (seal.revalidated_at is None or seal.revalidated_at < seal.sealed_at):
        reasons.append("market state changed since sealing and the plan was not "
                       "revalidated against the gate")
    return (not reasons), reasons


def world_at_seal_differs(sealed: Dict[str, Any], now: Optional[Dict[str, Any]]) -> bool:
    """Regime / NAV band / candidate-set drift that invalidates a reviewed plan.

    Deliberately narrow: a 0.01% NAV tick is not a regime change and re-running
    the LLM on every tick would burn the credit budget for no decision change.
    """
    if not sealed or now is None:
        return False
    for key in ("nav_regime", "spy_regime", "candidate_set_sha"):
        if key in sealed and key in now and sealed[key] != now[key]:
            return True
    return False


# ---------------------------------------------------------------- the gate

def run_gate(candidates: Sequence[Dict[str, Any]], state: identity.AccountState,
             policy: Dict[str, Any], now_sgt: dt.datetime,
             plan_id: str = "", seal: Optional[Seal] = None,
             current_policy_sha: str = "", world_now: Optional[Dict[str, Any]] = None,
             current_plan_sha: Optional[str] = None,
             halt: Optional[Dict[str, Any]] = None
             ) -> Decision:
    """Size, filter and batch-reduce a set of proposed legs."""
    decision = Decision()
    if seal is not None:
        ok, reasons = validate_seal(seal, policy, current_policy_sha, now_sgt, world_now,
                                    current_plan_sha)
        if not ok:
            decision.state = "HALT_ACK"
            decision.notes.extend("seal invalid: %s" % r for r in reasons)
            for cand in candidates:
                decision.rejected.append((_as_leg(cand, policy),
                                          "plan failed seal validation: " + "; ".join(reasons)))
            return decision
    try:
        identity.assert_tradable(state, policy)
    except identity.IdentityError as exc:
        decision.state = "HALT_ACK"
        decision.notes.append("gate refused: %s" % exc)
        for cand in candidates:
            decision.rejected.append((_as_leg(cand, policy), "account precondition failed: %s" % exc))
        return decision

    scale = 1.0
    if halt is not None:
        scale = float(halt.get("size_scale", 1.0)) or 1.0
        if halt.get("blocks"):
            # Exits keep working: a halt is a refusal to add risk, not an order to
            # stand still holding it. Only entry legs are rejected here.
            decision.state = halt["state"]
            entries, exits = [], []
            for cand in candidates:
                leg = _as_leg(cand, policy)
                if leg.is_exit:
                    exits.append(cand)
                    continue
                decision.rejected.append(
                    (leg, "halt %s in force since %s (%s): new entries are blocked "
                          "until it is acknowledged (PRD §5.7)"
                     % (halt["state"], str(halt.get("since", ""))[:19], halt.get("why", ""))))
                entries.append(leg)
            candidates = exits
            if entries:
                decision.notes.append("halt %s blocked %d entry leg(s)"
                                      % (halt["state"], len(entries)))
        elif scale != 1.0:
            decision.notes.append("halt resumption: entries sized x%.2f after the "
                                  "previous session's halt (PRD §5.7 rank 6)" % scale)

    sized: List[Leg] = []
    for cand in candidates:
        leg = _as_leg(cand, policy)
        if not leg.is_exit:
            # An entry is sized here and nowhere else. The gate used to re-size only
            # when the incoming qty was absent, so any candidate that bothered to
            # carry a number kept it — which handed the research layer the one
            # authority the design withholds from it (DASHBOARD.md D-5). What arrived
            # is recorded as a note so the page can still show "asked N → sized M";
            # it is never an input. Exits keep their own quantity, which is the
            # position actually held, not a sizing opinion.
            asked_qty = leg.qty
            qty, bound = _size_and_bound(state.nav, leg.price, leg.atr_pct, policy,
                                         scale=scale)
            leg.qty = qty
            leg.reason = "sized by %s" % bound
            if asked_qty and asked_qty != qty:
                decision.notes.append(
                    "%s: candidate asked %d, gate sized %d (%s)"
                    % (leg.symbol, asked_qty, qty, bound))
            if leg.qty <= 0:
                decision.rejected.append((leg, "sizing produced 0 shares"))
                continue
        why = apply_leg_filters(leg, state, policy, now_sgt)
        if why:
            decision.rejected.append((leg, why))
            continue
        sized.append(leg)

    kept, dropped, post_gross, post_net = reduce_batch(sized, state, policy, decision,
                                                        now_sgt)
    decision.approved = kept
    decision.rejected.extend(dropped)
    decision.post_gross_pct = 100.0 * post_gross / state.nav
    decision.post_net_pct = 100.0 * post_net / state.nav
    decision.stress_loss_pct = 100.0 * sum(
        risk_at_market(l, policy) for l in kept) / state.nav
    if decision.rejected and not kept:
        decision.state = "NO_TRADES"
    elif not decision.rejected:
        decision.state = "OK"
    else:
        decision.state = "REDUCED"
    if halt is not None and halt.get("blocks"):
        # The halt outranks the accounting of what survived it: a reviewer reading
        # NO_TRADES would conclude a quiet night, when the night was stopped.
        decision.state = halt["state"]
    decision.notes.append("plan_id=%s approved=%d rejected=%d"
                          % (plan_id, len(kept), len(decision.rejected)))
    return decision


def _as_leg(cand: Dict[str, Any], policy: Dict[str, Any]) -> Leg:
    return Leg(symbol=cand["symbol"], side=int(cand["side"]),
               qty=int(cand.get("qty") or 0),
               limit_price=float(cand.get("limit_price", cand.get("price", 0))),
               atr_pct=float(cand.get("atr_pct", 0)),
               price=float(cand.get("price", cand.get("limit_price", 0))),
               setup=cand.get("setup", ""),
               expected_move_atr_pct=float(cand.get("expected_move_atr_pct", 0)),
               is_exit=bool(cand.get("is_exit", False)),
               reason=cand.get("reason", ""),
               rung_forecast=int(cand.get("rung_forecast", 1)),
               sector=cand.get("sector", ""),
               why=str(cand.get("why", "") or ""),
               event=str(cand.get("event", "") or ""),
               refs=[r for r in (cand.get("refs") or []) if isinstance(r, dict)],
               confidence=float(cand.get("confidence", 0.0) or 0.0),
               radar_mode=str(cand.get("radar_mode") or cand.get("mode") or ""),
               entry_zone=cand.get("entry_zone"),
               # Round-tripped legs already carry an id and must keep it; a fresh
               # candidate gets one computed from its own bytes.
               thesis_id=str(cand.get("thesis_id") or "") or thesis_id_of(cand))
