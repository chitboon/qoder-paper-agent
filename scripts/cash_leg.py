#!/usr/bin/env python3
"""Place one hand-sized cash leg under the manual-cash exception (2026-11-20).

    python3 scripts/cash_leg.py --symbol US.ANT --qty 100 --price 100 \
        --stop 90.00 --reason "operator: IPO momentum, hand-stopped"

This is the sibling of `option_leg.py`: a human-directed single leg that does not
come out of the nightly plan, and therefore has no ATR stop and no sealed approval
behind it. It exists for one reason — `gate.wilder_atr_pct` refuses to compute on
fewer than 15 daily bars, and a name that IPO'd inside the competition window never
reaches 15 before the last tradeable session, so the ordinary path cannot size or
stop it at any point in the run. The venue is not the obstacle:
`sim_trade_max_buy_sell(US.ANT, $100, BUY)` answered 993 shares.

What replaces the ATR machinery, in this order and none of it optional:

  1. a dollar ceiling for the order (`manual_cash.max_notional_per_order_usd`),
     applied on top of G-4's per-name cap, which is measured against the name's
     TOTAL mark and not just this leg;
  2. a stop the operator types, bounded twice — by dollars
     (`max_stop_risk_pct_nav`) and by distance (`max_stop_distance_pct`) — because
     a stop that is only a dollar bound can be a tick wide and still "fit";
  3. the stop written into `journal/stops.json` BEFORE the order is queued, so the
     sentinel arms a synthetic exit against a price we chose rather than against a
     volatility number that does not exist yet. Order matters: an exit registered
     after a fill leaves a window in which the position is held by nothing.

Nothing here widens what the nightly model may do. `gate.apply_leg_filters` still
refuses any candidate outside `universe.stocks`, and the submit-time guard refuses
an order in an exception name unless the note carries `manual-cash` — so this file
is the only door, and the guard is still the last line.

    --execute is required. Without it nothing is queued and the arithmetic can be
    read first.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import (broker, executor, gate, identity, ledger, monitor,  # noqa: E402
                   policy as policy_mod)


def _held_notional(state: identity.AccountState, symbol: str) -> float:
    """What the name already occupies, so G-4 binds the total and not the leg.

    Mirrors `gate._held_notional`'s read (absolute `mv` of the matching row) but
    takes a symbol rather than a Leg, because a manual leg is not built until the
    checks have passed.
    """
    return sum(abs(float(p.get("mv", 0.0) or 0.0))
               for p in state.positions if broker.row_symbol(p) == symbol)


def _names_held(state: identity.AccountState) -> int:
    return len({broker.row_symbol(p) for p in state.positions})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True, help="US equity code")
    ap.add_argument("--qty", required=True, type=int, help="whole shares")
    ap.add_argument("--price", required=True, type=float,
                    help="limit price. The operator's number, kept as typed — this "
                         "path does not chase a tape it cannot see")
    ap.add_argument("--stop", required=True, type=float,
                    help="exit trigger for a long, in the same currency as --price. "
                         "Required: a leg with no stop is the one thing this path was "
                         "not granted for")
    ap.add_argument("--ref", type=float, default=None,
                    help="live reference price, to report how far the limit sits from "
                         "the touch. Optional: reading a quote costs an outbox round "
                         "and its 120 s reply fuse")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--policy", default=policy_mod.POLICY_PATH)
    ap.add_argument("--envelope", default=broker.ENVELOPE_DIR)
    args = ap.parse_args(argv)

    pol = policy_mod.load_policy(args.policy)
    mc = pol["manual_cash"]
    base = args.symbol.split(".")[-1].upper()

    if broker.is_option_symbol(args.symbol):
        print("BLOCKED: %s is a contract code. An option leg is sized by premium, "
              "not by share count, and has its own path: scripts/option_leg.py"
              % args.symbol)
        return 2
    if not mc["enabled"]:
        print("BLOCKED: manual_cash.enabled is false, so this path places nothing.")
        return 2
    in_universe = base in identity.universe_symbols(pol)
    if not in_universe and base not in [str(s).upper() for s in mc["symbols"]]:
        print("BLOCKED: %s is outside the frozen universe and not on "
              "manual_cash.symbols %s. The exception is per name."
              % (args.symbol, mc["symbols"]))
        return 2
    if args.qty <= 0 or args.price <= 0 or args.stop <= 0:
        print("BLOCKED: qty, price and stop must all be positive.")
        return 2

    # -- account state. Every cap below is measured against a live read, because a
    # parallel fill can move NAV and exposure mid-sentence.
    t = broker.EnvelopeTransport(pol, directory=args.envelope)
    try:
        st = identity.build_state(t.cash(), t.positions(), t.orders(), pol)
    except broker.AwaitingExecution as exc:
        print("BLOCKED: the account reads this path needs are still queued unanswered: "
              "%s\nAnswer them (agent.cli ingest) and re-run inside the %ss reply fuse."
              % (exc, pol["credits"]["monitoring_transport"]
                 ["read_reply_max_age_seconds"]))
        return 2
    except identity.IdentityError as exc:
        print("BLOCKED: the account does not reconcile, and an unverifiable NAV is a "
              "no-new-orders condition rather than a missing metric: %s" % exc)
        return 2
    try:
        identity.assert_tradable(st, pol)
    except identity.IdentityError as exc:
        print("BLOCKED: account precondition failed — %s" % exc)
        return 2

    nav = st.nav
    caps = gate._caps(nav, pol)
    exp = pol["exposure"]
    notional = args.qty * args.price
    distance = args.price - args.stop
    distance_pct = 100.0 * distance / args.price
    stop_risk = args.qty * distance
    held = _held_notional(st, args.symbol)
    fee = float(pol["fees"]["per_order_usd_observed"])
    bp_floor = pol["breakers"]["free_buying_power_floor_pct_nav"] / 100.0 * nav
    room_bp = st.max_power_long - st.hold - bp_floor - (st.gross + notional)

    print("leg       %s  buy %d sh @ limit %.2f = %.2f  |  hand stop %.2f (%.2f%% away)"
          % (args.symbol, args.qty, args.price, notional, args.stop, distance_pct))
    if not in_universe:
        print("          NOT in universe.stocks — this order rides the manual_cash "
              "exception granted per name on 2026-11-20. The nightly model is still "
              "refused this symbol by gate.apply_leg_filters.")
    print("account   NAV %.2f  gross %.2f  hold %.2f  max_power_long %.2f  quiescent %s"
          % (nav, st.gross, st.hold, st.max_power_long, st.quiescent))

    checks = []
    checks.append(("manual_cash.max_notional_per_order_usd",
                   notional <= float(mc["max_notional_per_order_usd"]) + 1e-9,
                   "%.2f vs ceiling %s (%.2f%% of NAV)"
                   % (notional, mc["max_notional_per_order_usd"],
                      100.0 * float(mc["max_notional_per_order_usd"]) / nav)))
    checks.append(("G-4 per-name (this leg + the name's existing mark)",
                   held + notional <= caps["name"] + 1e-9,
                   "%.2f + %.2f vs %.2f (%d%% of NAV)"
                   % (held, notional, caps["name"], exp["max_single_name_pct_nav"])))
    checks.append(("G-5 gross",
                   st.gross + notional <= caps["gross"] + 1e-9,
                   "%.2f vs %.2f (%d%% of NAV)"
                   % (st.gross + notional, caps["gross"], exp["max_gross_pct_nav"])))
    checks.append(("net exposure",
                   st.net + notional <= caps["net_hi"] + 1e-9,
                   "%.2f vs %.2f ceiling" % (st.net + notional, caps["net_hi"])))
    names = _names_held(st)
    checks.append(("G-3 concurrent names",
                   args.symbol in {broker.row_symbol(p) for p in st.positions}
                   or names < int(exp["max_concurrent_positions"]),
                   "%d held, cap %d%s" % (names, int(exp["max_concurrent_positions"]),
                                          " — this leg fills the last slot"
                                          if names == int(exp["max_concurrent_positions"]) - 1
                                          else "")))
    checks.append(("G-20 free buying power (2 x balance, less gross, hold and the %d%% floor)"
                   % int(pol["breakers"]["free_buying_power_floor_pct_nav"]),
                   room_bp >= notional,
                   "%.2f of room against a %.2f leg" % (room_bp, notional)))
    stop_budget = float(mc["max_stop_risk_pct_nav"]) / 100.0 * nav
    checks.append(("manual_cash.max_stop_risk_pct_nav",
                   stop_risk <= stop_budget + 1e-9,
                   "stop cost %.2f vs %.2f allowed = %.2f%% of NAV (the ATR path "
                   "budgets %.1f%%)"
                   % (stop_risk, stop_budget, mc["max_stop_risk_pct_nav"],
                      pol["risk"]["risk_per_trade_pct_nav"])))
    checks.append(("manual_cash.max_stop_distance_pct",
                   0 < distance_pct <= float(mc["max_stop_distance_pct"]),
                   "%.2f%% vs %.0f%% max, and it must sit below entry"
                   % (distance_pct, float(mc["max_stop_distance_pct"]))))
    checks.append(("G-29 fee floor",
                   notional >= float(pol["fees"]["min_order_notional_usd"]),
                   "%.2f vs %.0f floor; round trip ~%.2f = %.2f%% of the leg"
                   % (notional, float(pol["fees"]["min_order_notional_usd"]),
                      2 * fee, 100.0 * 2 * fee / notional)))

    print("\nchecked against the live book, not the plan:")
    failed = 0
    for name, ok, detail in checks:
        print("  [%s] %-58s %s" % ("PASS" if ok else "BLOCK", name, detail))
        if not ok:
            failed += 1
    # The bound stated as the number the operator can actually use: the widest
    # stop this size may carry, to the cent, off the live NAV rather than a
    # rounded percentage. `1.0% of NAV` is not a price; this is.
    print("\n          widest stop a %d-share leg may carry: %.2f — a $%.2f distance, "
          "which at this NAV is the %.2f ceiling itself. Anything lower is refused by "
          "manual_cash.max_stop_risk_pct_nav, not by judgement."
          % (args.qty, args.price - stop_budget / args.qty,
             stop_budget / args.qty, stop_budget))

    if args.ref:
        off = 100.0 * (args.price - args.ref) / args.ref
        print("\nprice     limit %.2f vs reference %.2f = %+.2f%% from the touch"
              % (args.price, args.ref, off))
        if abs(off) > pol["risk"]["entry_limit_offset_max_pct"]:
            print("          FLAGGED, not blocked. The plan path forbids an entry that "
                  "far from reference (risk.entry_limit_offset_max_pct %.1f%%) because "
                  "the model is scored on fills at `price`; here the operator set the "
                  "number and it is kept. The consequence is mechanical: an unfilled "
                  "buy keeps `hold` non-zero, the book reads non-quiescent, G-20 stops "
                  "being evaluable and every later order is blocked until it cancels."
                  % pol["risk"]["entry_limit_offset_max_pct"])
    else:
        print("\nprice     no --ref supplied, so the distance from the touch is "
              "unreported and an unfilled limit will sit reserving cash overnight")

    if failed:
        print("\n%d check(s) refuse this leg. It is not a smaller trade — the number "
              "that has to move is named above, and moving it is an amendment."
              % failed)
        return 2
    if not args.execute:
        print("\ndry run: nothing queued, no stop armed. pass --execute.")
        return 0

    # Arm first, then ask for the fill. A trigger registered after the response
    # leaves the position held by nothing for exactly as long as the handshake
    # takes, and the sentinel cannot arm a stop it has never been told about.
    book = monitor.StopBook()
    armed = args.symbol not in book.data
    book.set(args.symbol, trigger=args.stop, side=executor.SELL,
             atr_pct=0.0, rung=0, charged_usd=0.0, live_order=None,
             absent_passes=0, source="cash_leg", note=args.reason[:70])
    print("\narmed     %s trigger %.2f in journal/stops.json (atr_pct 0.0 — the "
          "ladder prices off stop_execution.leg_1_offset's floor, not ATR, because "
          "this name has no ATR)%s"
          % (args.symbol, args.stop, "" if armed else " (existing spec overwritten)"))

    ex = executor.Executor(t, pol)
    leg = gate.Leg(symbol=args.symbol, side=broker.SIDE_BUY, qty=args.qty,
                   limit_price=args.price, atr_pct=0.0, price=args.price,
                   setup="manual-cash", is_exit=False, reason=args.reason,
                   why=args.reason)
    pl = ex.place(leg, broker.MANUAL_CASH_MARKER, ledger.STRATEGIC)
    if pl.state == "REJECTED":
        if armed:
            book.drop(args.symbol)
        print("rejected  %s — the stop spec was written before the attempt and is "
              "dropped again, so nothing watches a position we do not hold" % pl.note)
        return 2
    print(json.dumps(pl.as_dict(), indent=1, sort_keys=True, default=str))
    monitor.alert("cash_leg", {"symbol": args.symbol, "qty": args.qty,
                               "limit": args.price, "stop": args.stop,
                               "notional": notional, "stop_risk": stop_risk,
                               "nav": nav, "state": pl.state,
                               "reason": args.reason, "in_universe": in_universe})
    pend = [r for r in t.pending() if r["tool"] == broker.ORDER_TOOL]
    if pend:
        print("\n%d order request(s) queued for the agent to execute:" % len(pend))
        for r in pend:
            print("  %s %s" % (r["req_id"], json.dumps(r["args"], sort_keys=True)))
        print("          A queued write is live: any scheduled pass servicing the "
              "outbox can execute it. The stop is already armed, so a fill is "
              "defended and a non-fill is not yet a position.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
