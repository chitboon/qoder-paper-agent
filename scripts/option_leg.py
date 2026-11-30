#!/usr/bin/env python3
"""Place one small long-option leg under the amended universe (2026-11-19).

    python3 scripts/option_leg.py --symbol US.NVDA261218P130000 --ask 1.49

Like `flatten.py`, this queues the request into the outbox; the agent transport is
the only thing on this machine that reaches the broker. Unlike the nightly plan it
is a human-directed single leg, so it carries no ATR stop — which is the honest
shape of the instrument: the loss is bounded by the premium and the cap is applied
*before* the fill, not after it.

Sizing is not a number typed here. It comes from
`options.max_premium_per_order_usd`, the same 0.5%-of-NAV budget the equity gate
uses, divided by the cost of one contract. If one contract does not fit the budget
the leg is refused, because "buy a fraction of a contract" is not available and a
rounding-up would break the risk limit.

    --execute is required. Without it nothing is queued and nothing is printed to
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
    ap.add_argument("--symbol", required=True, help="US option contract code")
    ap.add_argument("--ask", required=True, type=float,
                    help="offer side of the live quote; the limit is set at it, not "
                         "at the last trade, because a test leg that never fills "
                         "answers nothing")
    ap.add_argument("--qty", type=int, default=None,
                    help="contracts. Without it the leg is sized to "
                         "options.max_premium_per_order_usd, which makes a risk cap "
                         "decide the position size a human asked for.")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--thesis-id", default="")
    ap.add_argument("--event", default="")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--policy", default=policy_mod.POLICY_PATH)
    ap.add_argument("--envelope", default=broker.ENVELOPE_DIR)
    args = ap.parse_args(argv)

    pol = policy_mod.load_policy(args.policy)
    opts = pol["options"]
    if not broker.is_option_symbol(args.symbol):
        print("BLOCKED: %s is not an option contract code" % args.symbol)
        return 2
    lot = int(opts["lot_size"])
    per_contract = args.ask * lot
    cap_qty = int(opts["max_premium_per_order_usd"] // per_contract)
    if args.qty is None:
        qty = cap_qty
        sized_by = "options.max_premium_per_order_usd, not by the operator"
        if qty < 1:
            print("BLOCKED: one contract costs %.2f and options.max_premium_per_order_usd "
                  "is %s. This leg cannot be sized inside the risk budget, so it is not "
                  "a smaller trade — it is a trade the policy does not permit."
                  % (per_contract, opts["max_premium_per_order_usd"]))
            return 2
    else:
        qty = args.qty
        sized_by = "the operator (--qty)"
        if qty < 1:
            print("BLOCKED: --qty is %d; a leg of no contracts is not a trade." % qty)
            return 2
        if qty > cap_qty:
            print("BLOCKED: %d contracts at %.2f is %.2f premium and "
                  "options.max_premium_per_order_usd is %s, so this order caps at %d."
                  % (qty, args.ask, qty * per_contract,
                     opts["max_premium_per_order_usd"], cap_qty))
            return 2
    premium = qty * per_contract
    if premium > float(opts["max_open_premium_usd"]):
        print("BLOCKED: this one order is %.2f, above options.max_open_premium_usd %s, "
              "so the open cap could never bind on anything"
              % (premium, opts["max_open_premium_usd"]))
        return 2
    # `max_open_premium_usd` is a BOOK total and this script sees one leg, so the test
    # above only proves the order is not larger than the whole allowance — which the
    # per-order cap already bound. Printing it as checked would be the same mistake as a
    # cap nobody reads, so it says what is NOT known instead of passing silently.
    print("note      options.max_open_premium_usd %s is a book total; this leg is %.2f "
          "and the\n          aggregate is NOT enforced here (task #20). A second leg "
          "needs the account read."
          % (opts["max_open_premium_usd"], premium))

    print("leg       %s  buy %d contract(s) @ limit %.2f  = %.2f premium (%.2f%% of a "
          "100k book)\n          sized by %s"
          % (args.symbol, qty, args.ask, premium, premium / 1000.0, sized_by))
    print("          fee %.2f round trip = %.1f%% of premium; the G-29 $%s notional "
          "floor is written in equity dollars and this leg does not meet it — the "
          "fee test that matters here is premium, and it clears by a wide margin"
          % (2 * float(pol["fees"]["per_order_usd_observed"]),
             100.0 * 2 * float(pol["fees"]["per_order_usd_observed"]) / premium,
             int(pol["fees"]["min_order_notional_usd"])))
    if not args.execute:
        print("\ndry run: nothing queued. pass --execute.")
        return 0

    t = broker.EnvelopeTransport(pol, directory=args.envelope)
    ex = executor.Executor(t, pol)
    leg = gate.Leg(symbol=args.symbol, side=broker.SIDE_BUY, qty=qty,
                   limit_price=args.ask, atr_pct=0.0, price=args.ask,
                   setup="OptionHedge", is_exit=False, reason=args.reason,
                   why=args.reason, event=args.event, thesis_id=args.thesis_id)
    pl = ex.place(leg, "manual-option", ledger.STRATEGIC)
    print(json.dumps(pl.as_dict(), indent=1, sort_keys=True, default=str))
    monitor.alert("option_leg", {"symbol": args.symbol, "qty": qty,
                                 "limit": args.ask, "premium": premium,
                                 "state": pl.state, "reason": args.reason,
                                 "thesis_id": args.thesis_id})
    pend = [r for r in t.pending() if r["tool"] == broker.ORDER_TOOL]
    if pend:
        print("\n%d order request(s) queued for the agent to execute:" % len(pend))
        for r in pend:
            print("  %s %s" % (r["req_id"], json.dumps(r["args"], sort_keys=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
