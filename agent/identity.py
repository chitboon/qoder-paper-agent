"""Account-identity and NAV-formula validation — the fail-closed layer.

Everything here is a *precondition*, not a metric. The platform facts these
checks encode were measured, not assumed (PRD §15.5/§15.7):

    total_asset = balance + hold + |long_mv| - |short_mv|     [VERIFIED, both states]
    max_power_long = 2 * balance                              [VERIFIED, long-only books]
    max_power_long = 2 * balance - short margin reserve       [MEASURED, reserve unmodelled]
    a resting SELL reserves the position (qty_avbl -> 0)       [VERIFIED, T-9]
    position state lags the ledger by 13-16 s                  [VERIFIED, F2]
    fee is invisible in fill/position fields, only in cash      [VERIFIED, F3]

    A WRITTEN option reserves margin that never appears in `hold`, so on a short book
    buying power is below `2 x balance` by an amount no named field describes. That is
    a measurement gap, not an equality to assert; see `build_state` identity 2.

    The `max_power_long` line read `balance + total_asset` until 2026-11-19 23:50, when
    the first held-and-quiescent book showed the two differ by exactly the mark, and
    the assert built on the old form began raising on accounts that own something.
    See PRD §15.12 and `build_state` below; the flat readings that "verified" it
    cannot distinguish the two.

The consequence of getting these wrong is not a bad number on the dashboard —
it is sizing against a NAV the broker does not agree with, or re-pricing an exit
into a deadlock. So a mismatch raises `IdentityError` and the caller must treat
that as HALT, never as "warn and continue" (round-2 review issue 4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

MONEY_TOL_USD = 0.01           # cent-level; short-state balance showed fractional cents
QTY_TOL = 1e-9

# Order status codes, as the account spells them.
#
# Two independent records agree and the table this replaces agreed with neither:
# PRD §15.5's M0 probe table logs orders 002-005 as filling at `status 4`, and the
# nine rows now returned by `sim_trade_history_order_list` for acc 5829933 give the
# same reading — every status-4 row has cum_qty == qty and a non-zero avg_fill_price,
# every status-5 row has cum_qty 0. So 4 is a completed fill and 5 is an order that
# died unfilled. Both are finished. The old set put 4 in the pending column on the
# strength of one ambiguous early read, and because the history endpoint keeps
# today's filled rows, `is_quiescent()` then said "still working" for the rest of the
# session after the first fill: no buying power expressible, no sizing, no plan.
STATUS_TERMINAL = {5, 6, 8, 9, 10}    # 5 died unfilled, 6/9 cancelled, 8 discarded,
                                      # 10 expired
STATUS_NEEDS_QTY = 4                  # 4 = filled, but partial fills wear the same code


def order_status(o: Dict[str, Any]) -> Optional[int]:
    """The status code, from whichever field name this endpoint used (F6)."""
    for key in ("status", "order_status"):
        if o.get(key) is not None:
            try:
                return int(o[key])
            except (TypeError, ValueError):
                return None
    return None


def order_is_settled(o: Dict[str, Any]) -> bool:
    """True when the order has nothing left to do at the broker.

    An unrecognised code is NOT settled. The cost of that reading is one wasted
    cancel and one extra poll; the cost of the opposite reading is declaring
    FLAT_CONFIRMED, or arming a second exit, over a share that is still working.
    """
    st = order_status(o)
    if st is None:
        return False
    if st in STATUS_TERMINAL:
        return True
    if st == STATUS_NEEDS_QTY:
        filled = _num(o, "cum_qty", "filled_qty", "filled_quantity")
        qty = _num(o, "qty", "total_qty")
        return filled is not None and qty is not None and filled >= qty
    return False


def order_is_live(o: Dict[str, Any]) -> bool:
    """The complement of `order_is_settled`, named for the call sites that read
    better in the positive (`[o for o in orders if order_is_live(o)]`)."""
    return not order_is_settled(o)


class IdentityError(Exception):
    """A precondition failed. Callers halt; they do not degrade."""


@dataclass
class AccountState:
    """One reconciled reading of the paper account."""
    nav: float                       # total_asset — the verified live-mark NAV (§15.7 T-1)
    balance: float
    hold: float
    long_mv: float
    short_mv: float                  # signed, negative when short
    gross: float
    net: float
    cash: float
    max_power_long: float
    free_bp: Optional[float]         # None when not expressible (non-quiescent)
    quiescent: bool
    positions: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "nav": self.nav, "balance": self.balance, "hold": self.hold,
            "long_mv": self.long_mv, "short_mv": self.short_mv, "gross": self.gross,
            "net": self.net, "cash": self.cash, "max_power_long": self.max_power_long,
            "free_bp": self.free_bp, "quiescent": self.quiescent,
            "warnings": list(self.warnings),
        }


def _num(row: Dict[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        if k in row and row[k] is not None:
            try:
                return float(row[k])
            except (TypeError, ValueError):
                return None
    return None


def is_quiescent(orders: Sequence[Dict[str, Any]]) -> bool:
    """No order in a non-terminal state.

    Why history and not the live book: F7 showed order status lagging the ledger,
    so `position_list` can read empty while an order is still working. Deciding
    "nothing in flight" from the faster-moving surface is how you place a second
    exit on top of the first (T-9).
    """
    for o in orders or ():
        if not order_is_settled(o):
            return False
    return True


def positions_quiescent(positions: Sequence[Dict[str, Any]]) -> bool:
    """No locked quantity, which is the observable half of T-9.

    A resting sell shows `qty > 0` with `qty_avbl == 0`. Re-issuing an exit at
    that moment is rejected by the reserve, so `step_0_cancel_first` is not
    tidiness — it is the only sequence the platform accepts.
    """
    for p in positions or ():
        qty = _num(p, "qty", "total_qty") or 0.0
        avbl = _num(p, "qty_avbl", "available_qty")
        if avbl is None:
            return False
        if qty > QTY_TOL and abs(qty - avbl) > QTY_TOL:
            return False
    return True


def assert_paper_account(accounts: Sequence[Dict[str, Any]], policy: Dict[str, Any]
                         ) -> Dict[str, Any]:
    """G-1: exact-string acc_id AND a title containing the challenge name.

    The title alone is not proof — an unrelated account can contain the word —
    and the id alone is not proof if the file was hand-edited. Both must hold,
    and the comparison is exact string equality because a numeric coercion of a
    long id can silently land on a different account.
    """
    acc_cfg = policy["account"]
    want_id = acc_cfg["acc_id"]
    want_title = acc_cfg["must_contain_title"]
    if not isinstance(want_id, str):
        raise IdentityError("policy acc_id is not a string (G-1 forbids int compare)")
    for row in accounts or ():
        got_id = row.get("acc_id", row.get("account_id"))
        if not isinstance(got_id, str):
            continue
        if got_id == want_id:
            title = str(row.get("acc_site_friendlier_name",
                                row.get("account_title", row.get("title", ""))))
            if want_title.lower() not in title.lower():
                raise IdentityError(
                    "acc_id %s matched but its title %r does not contain %r — "
                    "this is not the challenge paper account" % (got_id, title, want_title))
            if row.get("trd_acc_status") not in (None, 1):
                raise IdentityError("paper account %s is not active" % got_id)
            # Measured on sim_trade_account_list: the challenge account is
            # `market_id 100` and the only `account_type 2` in the list, while the
            # six generic paper accounts (US/KR/HK/SG/JP/futures) are type 1. A
            # policy that pointed at a generic paper account would pass the title
            # test only by accident, so the market is checked against the policy
            # rather than assumed — this is the G-2 encoding evidence.
            if "market_id" in row and int(row["market_id"]) != int(acc_cfg["market_id"]):
                raise IdentityError(
                    "acc_id %s is market %r, not the policy market %r (G-2)"
                    % (got_id, row["market_id"], acc_cfg["market_id"]))
            return row
    raise IdentityError(
        "paper account %r not present in the authorised list; refusing to trade" % want_id)


def sanitise_account_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Strip everything except id + markets before anything writes a row.

    The old `account_authorized_trd_accs` payload contained live account card
    numbers, so this was the only form any persisted artefact was allowed to hold
    (PRD §2 standing constraint). The probe now returns sim accounts only, which
    carry no card number — but the strip stays, because a consumer that reads
    `enable_market` must not have to care which endpoint produced the row.
    """
    markets = list(row.get("enable_market") or [])
    if not markets and row.get("market_id") is not None:
        markets = [int(row["market_id"])]
    out = {"account_id": str(row.get("acc_id", row.get("account_id", ""))),
           "enable_market": markets}
    if not out["account_id"]:
        raise IdentityError("sanitise called on a row with no acc_id")
    return out


def sanitise_account_rows(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [sanitise_account_row(r) for r in rows or ()]


def universe_symbols(policy: Dict[str, Any]) -> List[str]:
    """The frozen tradable set, bare codes (no market prefix), uppercase.

    A symbol outside this list is not a smaller position — it is an instrument
    nobody reviewed, so both the gate and the transport boundary check it.
    """
    uni = policy["universe"]
    return [str(s).upper() for s in list(uni["etfs"]) + list(uni["stocks"])]


def build_state(cash_info: Dict[str, Any],
                positions: Sequence[Dict[str, Any]],
                orders: Sequence[Dict[str, Any]],
                policy: Dict[str, Any],
                position_view: Optional[Dict[str, float]] = None,
                ) -> AccountState:
    """Reconcile one snapshot and validate the measured identities over it."""
    nav = _num(cash_info, "total_asset")
    balance = _num(cash_info, "balance")
    hold = _num(cash_info, "hold")
    long_mv = _num(cash_info, "long_mv")
    short_mv = _num(cash_info, "short_mv")
    max_power = _num(cash_info, "max_power_long")
    missing = [n for n, v in (("total_asset", nav), ("balance", balance), ("hold", hold),
                              ("long_mv", long_mv), ("short_mv", short_mv),
                              ("max_power_long", max_power)) if v is None]
    if missing:
        raise IdentityError("cash_info missing field(s) %s — cannot compute NAV" % missing)
    # shorts are reported as a NEGATIVE mv on this API (§15.7), which is why
    # `net` below adds rather than subtracts and why `gross` uses abs().

    # --- identity 1: NAV decomposition, verified in flat and long states
    lhs = nav
    rhs = balance + hold + long_mv - abs(short_mv)
    if abs(lhs - rhs) > MONEY_TOL_USD:
        raise IdentityError(
            "NAV identity failed: total_asset %.4f != balance + hold + long_mv "
            "- |short_mv| %.4f (delta %.4f). The account fields no longer describe "
            "one state; under the fail-closed rule this means NO new orders, not "
            "withheld metrics." % (lhs, rhs, lhs - rhs))

    state_quiet = is_quiescent(orders) and positions_quiescent(positions)

    # --- identity 2: buying power, expressible ONLY when quiescent
    free_bp: Optional[float]
    warnings: List[str] = []
    if state_quiet:
        # `buying_power_formula_verified` recorded `max_power_long = balance +
        # total_asset`, and the fake implemented it, so the two agreed for as long as
        # the only quiescent readings were taken flat. They are not the same statement
        # once anything is held: total_asset already contains the marks, so adding it
        # to balance counts the position twice.
        #
        # Three readings off the real account, all exact to the cent:
        #   flat          balance 99994.90  max_power 199989.80
        #   resting buy   balance 99511.955 max_power 199023.91
        #   holding 2 puts balance 99570.27 max_power 199140.54   (long_mv 452)
        # Each one is `2 x balance`. The old form gives 199592.54 on the third, which
        # is off by exactly the mark — so the assert that exists to catch a mis-shaped
        # account would instead halt the first account that ever held something.
        #
        # Not an options bug: any funded long trips it. It stayed hidden because every
        # prior reading that held inventory was non-quiescent (a resting sell), and the
        # non-quiescent branch declines to evaluate rather than asserting.
        bp_expect = 2.0 * balance
        if abs(short_mv) > MONEY_TOL_USD:
            # A written option makes the venue reserve margin against the account, and
            # the reserve is NOT in `hold`. Measured 2026-11-20 on acc 5829933 holding
            # short 1 x AMZN261218P230000, balance 99,318.64 both times, nothing
            # resting: 00:52 max_power_long 191,427.28 and 00:59 191,425.28, against
            # 2 x balance 198,637.28 -- reserves of 7,210.00 and 7,212.00. Two readings
            # seven minutes apart differ by $2, so the reserve tracks the mark and
            # equality is not a property we can assert without a formula for it.
            #
            # So assert the half we have measured and journal the half we have not: a
            # short may only ever REDUCE buying power. max_power above 2 x balance with
            # a short on the book is not a sizing difference, it is an account that no
            # longer means what these fields say, and it still halts.
            if max_power - bp_expect > MONEY_TOL_USD:
                raise IdentityError(
                    "buying-power identity failed: max_power_long %.4f EXCEEDS 2 x "
                    "balance %.4f (delta %.4f) while short mv %.4f is on the book. A "
                    "written position can reserve margin, it cannot create capacity."
                    % (max_power, bp_expect, max_power - bp_expect, short_mv))
            reserve = bp_expect - max_power
            if reserve > MONEY_TOL_USD:
                warnings.append(
                    "buying power carries an unmodelled short reserve of %.2f USD "
                    "(2 x balance %.2f - max_power_long %.2f); it is not in `hold` and "
                    "no named field describes it, so G-20 uses max_power_long as "
                    "reported" % (reserve, bp_expect, max_power))
        elif abs(max_power - bp_expect) > MONEY_TOL_USD:
            raise IdentityError(
                "buying-power identity failed: max_power_long %.4f != 2 x balance "
                "%.4f (delta %.4f) while quiescent and long-only." %
                (max_power, bp_expect, max_power - bp_expect))
        gross = abs(long_mv) + abs(short_mv)
        free_bp = max_power - gross - hold
    else:
        # hold is an asset that does not net against purchasing capacity, so the
        # formula overstates capacity on a resting order (F5). Refuse to guess.
        gross = abs(long_mv) + abs(short_mv)
        free_bp = None
        warnings.append("non-quiescent: max_power_long is not expressible, so G-20 "
                        "cannot be evaluated; new orders are blocked until quiescent")

    net = long_mv + short_mv          # signed short makes this net exposure
    cash = balance

    # --- cross-check cash against the position view when the caller supplies one
    if position_view:
        view_long = sum(v for v in position_view.values() if v > 0)
        if long_mv > 0 and abs(view_long - long_mv) > max(1.0, 0.02 * long_mv):
            warnings.append("position_list mv %0.2f disagrees with cash_info long_mv "
                            "%0.2f beyond the 13-16 s lag allowance" % (view_long, long_mv))

    return AccountState(nav=nav, balance=balance, hold=hold, long_mv=long_mv,
                        short_mv=short_mv, gross=gross, net=net, cash=cash,
                        max_power_long=max_power, free_bp=free_bp,
                        quiescent=state_quiet, positions=list(positions or ()),
                        warnings=warnings)


def assert_tradable(state: AccountState, policy: Dict[str, Any],
                    require_quiescent: bool = True) -> None:
    """The gate's precondition. Raises IdentityError rather than returning False,
    so a forgotten check becomes a crash in the run rather than a silent pass."""
    if state.nav <= 0:
        raise IdentityError("NAV %.4f is not positive" % state.nav)
    floors = policy["breakers"]
    if state.nav < floors["nav_floor_stop_competition_usd"]:
        raise IdentityError("NAV %.2f below the permanent stop-competition floor" % state.nav)
    if require_quiescent and not state.quiescent:
        raise IdentityError("account is not quiescent (order in flight or position locked); "
                            "new orders are blocked (PRD §5.7, T-9)")
    if state.free_bp is None:
        raise IdentityError("free buying power is unverified; refusing to size")
