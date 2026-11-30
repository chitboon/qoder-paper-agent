#!/usr/bin/env python3
"""Close one existing position at a price the operator names (2026-11-25).

    python3 scripts/close_leg.py --symbol US.ANT --qty 100 --limit 82.15 \
        --reason "operator: realise the cash leg" --execute

Why this exists: `option_leg.py` and `cash_leg.py` only *open*. Until now the
only sanctioned way to close a chosen leg was `flatten.py`, which closes the whole
book — so a selective trim had to be hand-built as an `input_order` payload,
which is exactly the unattributed-fill gap (issue #27). This is the same envelope
path as the other two scripts, through the executor, so the intent ledger stays
the record of every order.

Three things it refuses, each measured on this account:

  * **A locked position.** A resting SELL reserves every share (`qty_avbl` 0,
    T-9). With `--execute` the script cancels that order and stops there: the
    unlock is only visible on the next account read, so a second order in the
    same pass would be rejected or, worse, stacked.
  * **A quantity we do not hold.** The close is `min(qty, position)` or nothing.
  * **A close that is not marked CLOSE.** The note is built here, not typed by
    the caller: an unmarked SELL of a non-universe cash name is a naked short,
    which is how the 2026-11-20 stop arm was refused (PRD §15.18).

    --execute is required; without it nothing is queued and nothing is printed to
    the broker, so the arithmetic can be read first.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import broker, executor, gate, ledger, monitor, policy as policy_mod  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True, help="US equity or option code")
    ap.add_argument("--qty", required=True, type=int,
                    help="shares, or contracts for an option")
    ap.add_argument("--limit", required=True, type=float,
                    help="the price this order rests at. For a sale that is the "
                         "bid side of the live quote, never the last trade")
    ap.add_argument("--side", choices=("sell", "buy"), default="sell",
                    help="sell closes a long; buy closes a short option")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--policy", default=policy_mod.POLICY_PATH)
    ap.add_argument("--envelope", default=broker.ENVELOPE_DIR)
    args = ap.parse_args(argv)

    pol = policy_mod.load_policy(args.policy)
    is_opt = broker.is_option_symbol(args.symbol)
    if not is_opt and broker.EQUITY_CODE.fullmatch(args.symbol) is None:
        print("BLOCKED: %s is neither an equity code nor an option contract"
              % args.symbol)
        return 2
    if args.qty < 1:
        print("BLOCKED: --qty is %d; closing nothing is not a trade." % args.qty)
        return 2
    if args.limit <= 0:
        print("BLOCKED: --limit must be positive; there is no market order (T-2).")
        return 2

    side = broker.SIDE_SELL if args.side == "sell" else broker.SIDE_BUY
    lot = int(pol["options"]["lot_size"]) if is_opt else 1
    notional = args.qty * lot * args.limit
    print("leg       %s  %s %d %s @ limit %.2f  = %.2f %s"
          % (args.symbol, args.side, args.qty, "contract(s)" if is_opt else "share(s)",
             args.limit, notional, "premium" if is_opt else "proceeds"))
    if not args.execute:
        print("\ndry run: nothing queued. pass --execute.")
        return 0

    t = broker.EnvelopeTransport(pol, directory=args.envelope)
    ex = executor.Executor(t, pol)
    held, avbl = ex.position_qty(args.symbol)
    if held < args.qty:
        print("BLOCKED: holding %.0f %s, and this close is %d."
              % (held, args.symbol, args.qty))
        return 2
    if avbl < args.qty:
        live = [o for o in ex.live_orders() if broker.row_symbol(o) == args.symbol]
        for o in live:
            oid = str(o.get("order_id", ""))
            ok = ex.cancel(oid, "manual-close")
            print("cancel    %s for %s: %s" % (oid, args.symbol,
                                               "queued" if ok else "NOT answered"))
            monitor.alert("close_leg_cancel", {"symbol": args.symbol,
                                               "order_id": oid, "ok": ok,
                                               "reason": args.reason})
        print("STOPPED: qty_avbl %.0f of %.0f — a resting order owns the position "
              "(T-9). The unlock is only visible on the next account read; re-run "
              "this command then." % (avbl, held))
        return 3

    leg = gate.Leg(symbol=args.symbol, side=side, qty=int(args.qty),
                   limit_price=args.limit, atr_pct=0.0, price=args.limit,
                   setup="close", is_exit=True, reason=args.reason,
                   why=args.reason)
    pl = ex.place(leg, "manual-close", ledger.STRATEGIC)
    print(json.dumps(pl.as_dict(), indent=1, sort_keys=True, default=str))
    monitor.alert("close_leg", {"symbol": args.symbol, "qty": args.qty,
                                "side": args.side, "limit": args.limit,
                                "state": pl.state, "reason": args.reason})
    pend = [r for r in t.pending() if r["tool"] == broker.ORDER_TOOL]
    if pend:
        print("\n%d order request(s) queued for the agent to execute:" % len(pend))
        for r in pend:
            print("  %s %s" % (r["req_id"], json.dumps(r["args"], sort_keys=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
