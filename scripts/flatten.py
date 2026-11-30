#!/usr/bin/env python3
"""AC-8: the one command a human is supposed to be able to run at any hour.

    python3 scripts/flatten.py --reason "hand test" [--execute]

Default is dry: it prints the state, the orders it would cancel and the exits it
would place. `--execute` writes those requests into the outbox for the agent
transport, which is the only way code on this machine reaches the broker.

Two things it deliberately does not do: it never asks for approval per leg (a
flatten that needs a reply is not an emergency lever), and it never reports FLAT
from order status — only from position_list + cash_info (§15.5 F7).
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import broker, executor, identity, ledger, monitor, policy as policy_mod, tz  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reason", default="manual flatten")
    ap.add_argument("--execute", action="store_true",
                    help="queue the cancels and sells in the outbox")
    ap.add_argument("--envelope", default=broker.ENVELOPE_DIR)
    ap.add_argument("--policy", default=policy_mod.POLICY_PATH)
    args = ap.parse_args(argv)

    pol = policy_mod.load_policy(args.policy)
    transport = (broker.EnvelopeTransport(pol, directory=args.envelope)
                 if args.execute else None)
    if transport is None:
        # Dry run needs account state, and the only source of state is the same
        # envelope. Refuse to guess rather than printing a plan over stale numbers.
        try:
            transport = broker.EnvelopeTransport(pol, directory=args.envelope)
            transport.cash()
        except broker.AwaitingExecution as exc:
            print("cannot flatten blind: no fresh account reply queued (%s)" % exc)
            print("run the monitor first, or pass --execute to queue the requests.")
            return 2

    ex = executor.Executor(transport, pol)
    st = ex.state()
    print("NAV %.2f  gross %.2f (%.1f%%)  positions %d  live orders %d"
          % (st.nav, st.gross, 100.0 * st.gross / st.nav if st.nav else 0.0,
             len(st.positions), len(ex.live_orders())))
    out = ex.flatten(args.reason, plan_id="manual")
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    if out["flat"]:
        ok, note = ex.confirm_flat()
        print("flat confirmed" if ok else "NOT flat: %s" % note)
    else:
        print("stalled: %s" % "; ".join(out["stalled"]))
    pend = transport.pending()
    if pend:
        print("\n%d request(s) queued for the agent to execute:" % len(pend))
        for r in pend:
            print("  %s %s" % (r["tool"], json.dumps(r["args"], sort_keys=True)))
    monitor.alert("manual_flatten", {"reason": args.reason, "executed": args.execute,
                                     "placements": out["placements"]})
    return 0 if out["flat"] or args.execute else 1


if __name__ == "__main__":
    raise SystemExit(main())
