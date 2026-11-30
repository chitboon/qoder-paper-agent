"""Command surface for the nightly cycle.

One process, one pass: under the agent-as-transport architecture every invocation
is itself an agent run with a credit cost, so each subcommand does exactly one
thing and returns a number a scheduler can act on.

    python3 -m agent.cli state
    python3 -m agent.cli plan     --in candidates.json [--seal]
    python3 -m agent.cli execute  [--classification STRATEGIC] [--dry-run]
    python3 -m agent.cli monitor
    python3 -m agent.cli watchdog
    python3 -m agent.cli sleephold [--check]   # human-only attendance lease
    python3 -m agent.cli notify --job NAME --state OK|ESCALATE|BLOCKED [--line t]
    python3 -m agent.cli report
    python3 -m agent.cli outbox
    python3 -m agent.cli ingest --req ID --tool T --json '{"ret_code":0,...}'

Exit codes are part of the contract:

    0  the pass completed and there is nothing a human must look at
    1  the pass completed and escalated (halt state, breaker, rejected plan)
    2  the pass could not happen — no broker reading, or no reply to a request
       we queued

The difference between "no trades tonight" and "the account could not be read" is
the whole reason for two codes: a scheduled run that reports the first like the
second trains you to ignore it, and the night it matters is the night the tape is
falling.

Two invocations per pass
------------------------
`state`, `plan`, `execute` and `monitor` all start with `begin_pass`, which clears
the cached account readings. Under the file handoff there is no way to ask the
broker a question, only to leave a request for the agent run to answer — so a pass
goes:

    1. `python3 -m agent.cli monitor`     -> queues cash/positions/orders reads,
                                             prints BLOCKED, exits 2
    2. the agent run reads `outbox`, calls those MCP tools, and `ingest`s each
       reply keyed by its `req_id`
    3. `python3 -m agent.cli monitor`     -> now has current data and acts

Step 1 costs a python call, not a credit: the agent run happens once either way.
What it buys is the guarantee that no stop, size or breaker was evaluated against
a quote from an earlier pass.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from . import (attendance, broker, credits, executor, gate, identity, ledger,
               monitor, notify, report, tz)
from . import policy as policy_mod

def _p(name: str) -> str:
    """Plan artefact, through the one owner (`ledger.plan_path`)."""
    return ledger.plan_path(name)


OK, ESCALATE, BLOCKED = 0, 1, 2

# What the research layer may hand us. `qty` and `limit_price` are accepted
# because the gate's own dicts round-trip through this file (execute re-reads an
# approved plan). `qty` is carried for the audit trail and then overwritten:
# `run_gate` sizes every entry from policy, so a candidate that supplies a number
# keeps none of it (DASHBOARD.md D-5, closed).
CANDIDATE_REQUIRED = ("symbol", "side", "price", "atr_pct")
# Substrings the broker's own order tag uses when the trade was not a plan decision:
# the M0 bring-up probes, the identity probes, and the option legs the operator placed
# by hand. `cmd_fills` excuses an unmatched order only if it carries one of these;
# every unmatched order is journalled and labelled either way.
SELF_DECLARED_PROVENANCE = ("M0-PLUMBING-", "PROBE ", "manual-option")
# The thesis keys are admitted so the research layer's reasoning survives to the seal
# (DASHBOARD.md PX-1). They are display-and-audit only — no sizing path reads them — and
# `validate_candidates` checks their SHAPE, because the producer is an LLM and a
# `refs` that is a list of strings would otherwise fail at render time in the morning.
CANDIDATE_KEYS = set(CANDIDATE_REQUIRED) | {
    "qty", "limit_price", "setup", "expected_move_atr_pct", "is_exit", "reason",
    "rung_forecast", "sector", "stop_trigger",
    "why", "event", "refs", "confidence", "entry_zone", "mode", "thesis_id",
    # The radar proposes a stop width; the gate derives one from policy and ignores
    # this. Admitted rather than refused so the brief's own object can be handed over
    # unedited — the same treatment `qty` gets, and for the same reason.
    "stop_atr_mult"}

# The radar's output contract (`templates/radar_prompt.md`) speaks in words —
# `"side": "buy"` — and the broker, the gate and the seal speak in the platform's
# numbers. Translating that at 21:15 is an LLM's task tonight, and a missed one costs
# the whole file at `int("buy")`. Normalising here is cheaper than being right there.
SIDES = {"buy": 1, "sell": 2, "cover": 1}


def normalise_candidates(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Canonicalise what the research layer handed us, before validation and before
    `thesis_id` is hashed, so the id is computed over what was actually sealed."""
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        side = cand.get("side")
        if isinstance(side, str):
            cand["side"] = SIDES.get(side.strip().lower(), side)
    return candidates


# ------------------------------------------------------------------ plumbing

def _sha_file(path: str) -> str:
    with open(path, "rb") as fh:
        return policy_mod.sha256_bytes(fh.read())


def _write_json(path: str, data: Any) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True, default=str)
    os.replace(tmp, path)


_MISSING = object()


def _read_json(path: str, default: Any = _MISSING) -> Any:
    if not os.path.exists(path):
        if default is _MISSING:
            raise SystemExit("%s does not exist; run `plan` before `%s`"
                             % (path, sys.argv[1] if len(sys.argv) > 1 else "this"))
        return default
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _now() -> dt.datetime:
    """The ledger's clock, not a second one.

    Every journal stamp goes through `ledger._now_sgt`, and halt resumption,
    acknowledgement order and heartbeat staleness are all comparisons between those
    stamps and the pass's instant. Two clocks make that comparison a coin toss: the
    ack would be "before" the halt it cleared whenever the simulated instant was
    ahead of the wall clock. Pinning one function is what makes a pass replayable."""
    return ledger._now_sgt()


def envelope_dir(args: argparse.Namespace) -> str:
    # Resolved per call: the journal directory is a module global a relocated
    # deployment or a test reassigns after import, and the default envelope lives
    # inside it.
    return args.envelope or os.path.join(ledger.JOURNAL_DIR, "envelope")


def transport_for(pol: Dict[str, Any], args: argparse.Namespace) -> broker.EnvelopeTransport:
    """One clock for the whole pass. The transport decides reply freshness from
    `now`, so it must read the same pinned clock the commands do — a transport on
    its own wall clock would call last night's quote fresh at 03:00."""
    return broker.EnvelopeTransport(pol, directory=envelope_dir(args), now=_now())


def assert_trading_account(t: broker.Transport, pol: Dict[str, Any]) -> Dict[str, Any]:
    """Read the authorised-account list once per pass and assert the policy's
    account is in it and is paper.

    The per-order G-1 guard in `broker.guard_request` already refuses any other
    acc_id, so this is defence in depth with a different failure mode: it catches
    a policy file pointing at an account that is not ours at all (or a live one)
    before we have queued anything, rather than on the first submission."""
    reply = broker.check_ok(t.call(broker.ACCOUNTS_TOOL, {}))
    rows = reply.get("rows") or reply.get("data") or []
    # The transport ran the full G-1 assertion (id AND title AND status) on the raw
    # rows before sanitising them; what survives here cannot carry a title, so the
    # only thing left to prove is that our account was in the answer at all.
    for row in rows:
        if str(row.get("account_id", row.get("acc_id", ""))) == pol["account"]["acc_id"]:
            return row
    raise identity.IdentityError(
        "account %s was not in the authorised list this pass"
        % pol["account"]["acc_id"])


def load_seal() -> Optional[gate.Seal]:
    raw = _read_json(_p("seal.json"), None)
    if not raw:
        return None

    def _ts(v):
        if not v:
            return None
        try:
            moment = dt.datetime.fromisoformat(v)
        except (TypeError, ValueError):
            return None
        # An unaware seal timestamp cannot be aged against an aware clock: the
        # subtraction raises, and a crash in the pre-execution path is how a night
        # gets lost. Read it as no seal, which blocks execution.
        return moment if moment.tzinfo is not None else None

    sealed_at = _ts(raw.get("sealed_at"))
    if sealed_at is None:
        return None
    return gate.Seal(plan_sha=raw.get("plan_sha", ""),
                     policy_sha=raw.get("policy_sha", ""),
                     sealed_at=sealed_at,
                     revalidated_at=_ts(raw.get("revalidated_at")),
                     world_at_seal=raw.get("world_at_seal") or {})


def read_state(t: broker.Transport, pol: Dict[str, Any]) -> identity.AccountState:
    return identity.build_state(t.cash(), t.positions(), t.orders(), pol)


def begin_pass(t: broker.Transport) -> None:
    """Refuse account readings older than the policy allows.

    By age, not by invocation: the wrapper run is expected to answer a pass's
    requests and re-invoke the same command, and clearing everything on entry would
    delete the replies it just fetched — the handshake would never terminate. A
    reading that is 3 s old is exactly the fresh data we asked for; a reading from
    the previous session is not, and pricing a stop off one would look like a calm
    night.

    So a pass is still two invocations: ask (exit 2), answer, act. The extra python
    call costs no credit — the agent run happens once either way."""
    if not isinstance(t, broker.EnvelopeTransport):
        return
    t.expire_reads()
    prefetch_reads(t)


def prefetch_reads(t: broker.EnvelopeTransport) -> None:
    """Queue every reading this pass is going to want, then let the caller ask.

    Under the handoff an unanswered question costs an invocation, so discovering the
    needs one at a time would spend four round trips — four model calls — to learn
    what one batch could have asked for. Failures here are expected and ignored: the
    real reads happen later and raise the way they should."""
    acc = t.policy["account"]
    asks = [lambda: t.call(broker.ACCOUNTS_TOOL, {}),
            lambda: t.call(broker.CASH_TOOL, {"acc_id": acc["acc_id"]}),
            lambda: t.call(broker.POSITIONS_TOOL, {"acc_id": acc["acc_id"],
                                                   "market": acc["market_id"]}),
            lambda: t.call(broker.ORDERS_TOOL, {"acc_id": acc["acc_id"],
                                                "market": acc["market_id"]})]
    for ask in asks:
        try:
            ask()
        except broker.BrokerError:
            continue


def stop_specs(legs: List[Dict[str, Any]], pol: Dict[str, Any],
               candidates: Optional[List[Dict[str, Any]]] = None
               ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Trigger levels for the synthetic stops the monitor will defend.

    The distance is the gate's own number (`risk.stop_atr_mult` x ATR), never the
    model's: sizing used exactly that distance, so a wider trigger would mean the
    position is bigger than the risk budget allows. A tighter one is allowed and
    noted — it can only lose less than planned, and a research layer that knows a
    level is sitting just under price should be able to say so.
    """
    mult = float(pol["risk"]["stop_atr_mult"])
    # The requested trigger lives in the candidate file, not in the gate's Leg: the
    # leg carries what we pay, the candidate carries what the setup is defended at.
    asked = {c.get("symbol"): c for c in (candidates or [])}
    out: Dict[str, Dict[str, Any]] = {}
    notes: List[str] = []
    for leg in legs:
        if leg.get("is_exit"):
            continue
        price, atr = float(leg["price"]), float(leg["atr_pct"])
        side = int(leg["side"])
        if side != broker.SIDE_BUY:
            notes.append("%s: short entry leg; G-28 keeps shorting disabled"
                         % leg["symbol"])
            continue
        distance = mult * atr / 100.0 * price
        wanted = (asked.get(leg["symbol"]) or {}).get("stop_trigger")
        trigger = price - distance
        if wanted is not None:
            wanted = float(wanted)
            if price - wanted > distance + 1e-9:
                notes.append("%s: requested trigger %.2f is wider than %.1f ATR; "
                             "using %.2f so the size still matches the risk budget"
                             % (leg["symbol"], wanted, mult, trigger))
            else:
                trigger = wanted
        out[leg["symbol"]] = {"trigger": round(trigger, 4), "atr_pct": atr,
                              "side": broker.SIDE_SELL, "entry": price,
                              "qty": int(leg["qty"])}
    return out, notes


# ------------------------------------------------------------------- commands

def arm_stops(specs: Dict[str, Dict[str, Any]]) -> None:
    """Merge a plan's stop levels into the live stop book.

    The book at `journal/stops.json` is the only live stop state — it also holds
    the rung counter and the dollars already charged against G-18 — so this is an
    update, not a rewrite. The one thing that must reset is the rung, and only
    when the trigger moved: a different stop distance means a different position,
    and a rung-2 ladder left running against a brand-new entry starts three price
    steps below where it should. Re-running the same plan keeps the rung, which is
    what makes an aborted night replayable."""
    book = monitor.StopBook()
    for sym, spec in specs.items():
        prior = book.get(sym)
        changed = (prior.get("trigger") is not None
                   and abs(float(prior["trigger"]) - spec["trigger"]) > 1e-9)
        if changed:
            if prior.get("live_order"):
                monitor.alert("stop_replaced", {
                    "symbol": sym, "old_trigger": prior["trigger"],
                    "new_trigger": spec["trigger"],
                    "resting_order": prior["live_order"],
                    "note": "the previous rung is still at the broker; the monitor "
                            "cancels it on the next pass if the position is live"})
            book.set(sym, rung=0, charged_usd=0.0, live_order=None, placed_at=None,
                     rearmed_sgt=_now().isoformat(), **spec)
        else:
            book.set(sym, **spec)


def validate_candidates(candidates: Any) -> List[str]:
    """Refuse a candidate file we cannot read exactly.

    The research layer is an LLM, so the likeliest failures are a key spelled
    almost right (`stop_triger`, which would silently widen a stop to the derived
    default) and a quantity the model helped us with (`qty` is ignored by the gate
    but `limit_price` is not). An unknown key is an error, not a hint."""
    problems: List[str] = []
    if not isinstance(candidates, list):
        return ["candidate file must be a JSON array of legs"]
    for i, cand in enumerate(candidates):
        if not isinstance(cand, dict):
            problems.append("candidate %d is not an object" % i)
            continue
        missing = [k for k in CANDIDATE_REQUIRED if k not in cand]
        if missing:
            problems.append("candidate %s missing %s"
                            % (cand.get("symbol", "#%d" % i), ", ".join(missing)))
        unknown = sorted(set(cand) - CANDIDATE_KEYS)
        if unknown:
            problems.append("candidate %s has unknown key(s) %s"
                            % (cand.get("symbol", "#%d" % i), ", ".join(unknown)))
        # Thesis fields: shape only, never value. A bad citation list is refused here
        # rather than crashing the 06:30 render, and nothing below this line lets any
        # of it influence a size.
        if "refs" in cand and (not isinstance(cand["refs"], list)
                               or any(not isinstance(r, dict) for r in cand["refs"])):
            problems.append("candidate %s refs must be a list of objects"
                            % cand.get("symbol", "#%d" % i))
        zone = cand.get("entry_zone")
        if zone is not None and (not isinstance(zone, list) or len(zone) != 2
                                 or any(not isinstance(x, (int, float)) for x in zone)):
            problems.append("candidate %s entry_zone must be null or [low, high]"
                            % cand.get("symbol", "#%d" % i))
        conf = cand.get("confidence")
        if conf is not None and (isinstance(conf, bool)
                                 or not isinstance(conf, (int, float))
                                 or not 0.0 <= float(conf) <= 1.0):
            problems.append("candidate %s confidence must be a number in 0..1"
                            % cand.get("symbol", "#%d" % i))
        if "mode" in cand and cand["mode"] not in ("instrumented", "blind"):
            problems.append("candidate %s mode must be instrumented or blind"
                            % cand.get("symbol", "#%d" % i))
    return problems


def cmd_state(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    t = transport_for(pol, args)
    begin_pass(t)
    try:
        assert_trading_account(t, pol)
        st = read_state(t, pol)
    except broker.AwaitingExecution as exc:
        print("BLOCKED: %s" % exc)
        return BLOCKED
    except (identity.IdentityError, broker.BrokerError) as exc:
        print("BLOCKED: %s" % exc)
        return BLOCKED
    print(json.dumps(st.as_dict(), indent=1, sort_keys=True, default=str))
    book = monitor.StopBook()
    if book.data:
        print(json.dumps(book.data, indent=1, sort_keys=True, default=str))
    return 0


def cmd_bars(args: argparse.Namespace) -> int:
    """Fetch the daily bars ATR is measured from, and print what they say.

    The research layer names a setup; it must not name the volatility that turns
    that setup into a share count. Two things follow: the bars have to come from
    the platform, and the numbers the candidate file needs have to be read off
    this output rather than typed from memory.
    """
    pol = policy_mod.load_policy(args.policy)
    symbols = [s.strip() for s in " ".join(args.symbol).split(",") if s.strip()]
    if not symbols:
        print("BLOCKED: bars needs at least one --symbol")
        return BLOCKED
    period = int(pol["risk"]["atr_period"])
    # The seed of Wilder's mean is the first `period` TRs, so a file with exactly
    # period+1 bars computes an ATR from one day of real information. 4x leaves
    # the smoothing room to matter.
    num = max(60, 4 * period + 1)
    t = transport_for(pol, args)
    begin_pass(t)
    # Ask for every symbol before reading any: the envelope queues all of them, so
    # one agent round answers the batch. A serial loop would spend one round per
    # candidate on a 22-name universe.
    for sym in symbols:
        try:
            t.call(broker.KLINE_TOOL,
                   {"symbol": sym, "ktype": 2, "num": num, "autype": 1})
        except broker.BrokerError:
            continue
    out = []
    by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    for sym in symbols:
        try:
            reply = broker.check_ok(t.call(
                broker.KLINE_TOOL,
                {"symbol": sym, "ktype": 2, "num": num, "autype": 1}))
        except broker.AwaitingExecution as exc:
            print("BLOCKED: %s" % exc)
            return BLOCKED
        rows = ((reply.get("data") or {}).get("kline_list")
                if isinstance(reply.get("data"), dict) else reply.get("rows")) or []
        rows = [r for r in rows if isinstance(r, dict)]
        rows.sort(key=lambda r: r.get("time_key") or r.get("date") or 0)
        try:
            atr = gate.wilder_atr_pct(rows, period)
        except gate.GateError as exc:
            print("BLOCKED: %s: %s" % (sym, exc))
            return BLOCKED
        _write_json(ledger.bars_path(sym), rows)
        by_symbol[sym] = rows
        out.append({"symbol": sym, "bars": len(rows),
                    "price": float(rows[-1]["close_price"]),
                    "bar_date": rows[-1].get("date"), "atr_pct": round(atr, 4)})
    # The indexes ATR was measured for are the same request the benchmark needs, so
    # this pass is the only producer `journal/benchmarks.json` has (D-6). A pass over
    # candidates that excludes SPY leaves the previous series in place rather than
    # rewriting the file with a hole in it.
    bench = monitor.record_benchmarks(by_symbol)
    if bench:
        out.append({"benchmark_series": bench})
    print(json.dumps(out, indent=1, sort_keys=True))
    return OK


def cmd_plan(args: argparse.Namespace) -> int:
    """Size and filter candidates against the live account, then write the plan.

    The candidates file is the research layer's opinion about *which names and
    which setups*; it is never taken as authority over quantity, ATR or price.
    `run_gate` re-derives the size from policy numbers and re-checks each leg
    against the state read here.
    """
    pol = policy_mod.load_policy(args.policy)
    raw = _read_json(args.infile)
    # Accept the research layer's envelope as well as a bare array. The radar emits
    # `mode`, `no_trade_reason` and `data_gaps` BESIDE `candidates`
    # (templates/radar_prompt.md:80), and those three are the difference between an
    # empty night that is explained and one that is merely blank (DR-9/DR-11). A bare
    # array still works, so no existing candidate file breaks.
    # `observations` rides along for the same reason but goes no further than
    # radar.json: it is the read-only list (templates/radar_prompt.md:25), and only
    # `candidates` is ever handed to the gate. A name on both lists is a bug in the
    # brief, not something this function reconciles.
    radar = None
    if isinstance(raw, dict) and isinstance(raw.get("candidates"), list):
        radar = {k: raw.get(k) for k in ("schema", "mode", "as_of_sgt", "market_state",
                                         "no_trade_reason", "data_gaps",
                                         "observations")}
        radar["n_candidates"] = len(raw["candidates"])
        candidates = raw["candidates"]
    else:
        candidates = raw
    if isinstance(candidates, list):
        candidates = normalise_candidates(candidates)
    # The file is checked before the account is read: a malformed candidate list is
    # our own bug, and answering it should not cost a broker round-trip.
    bad = validate_candidates(candidates)
    if bad:
        print("BLOCKED: candidate file refused: %s" % "; ".join(bad))
        return BLOCKED
    if radar is not None:
        # Written after validation and before the account is read, so a refused
        # envelope cannot leave a briefing claiming a research pass that never landed.
        _write_json(_p("radar.json"), dict(radar, recorded_sgt=_now().isoformat()))

    t = transport_for(pol, args)
    begin_pass(t)
    now = _now()
    try:
        assert_trading_account(t, pol)
        st = read_state(t, pol)
    except broker.AwaitingExecution as exc:
        print("BLOCKED: cannot plan without a fresh account reading: %s" % exc)
        return BLOCKED
    except identity.IdentityError as exc:
        print("BLOCKED: account arithmetic does not reconcile: %s" % exc)
        return BLOCKED

    # A halt that fired in an earlier poll has to be visible to the pass that
    # decides tonight's size, or `HALT_ACK` lasts one poll and the next plan trades
    # straight through it.
    halt = gate.halt_active(pol, now)

    # ATR is a measurement, not an opinion: when we hold the bars, recompute from
    # them and overwrite whatever the candidate file claimed. A candidate we
    # cannot measure is dropped instead of sized from that claim — an ATR nobody
    # read is the one input that turns a wrong number straight into a position.
    sized, unmeasured = [], []
    for cand in candidates:
        bars = _read_json(ledger.bars_path(cand["symbol"]), None)
        try:
            if bars:
                cand["atr_pct"] = gate.wilder_atr_pct(bars, pol["risk"]["atr_period"])
                sized.append(cand)
                continue
        except gate.GateError as exc:
            unmeasured.append((cand["symbol"], str(exc)))
            continue
        unmeasured.append((cand["symbol"], "no %s" % ledger.bars_path(cand["symbol"])))
    candidates = sized
    # Stamped here, after ATR is re-measured and before the gate sees it, so the
    # candidate file on disk carries the same id the leg carries. Without this the
    # page can show what was sized but not what was asked for, and "asked 60 → sized
    # 40" is the single most legible proof that the model had no sizing authority.
    for cand in candidates:
        cand.setdefault("thesis_id", gate.thesis_id_of(cand))

    decision = gate.run_gate(candidates, st, pol, now,
                             current_policy_sha=policy_mod.policy_sha(args.policy),
                             halt=halt)
    if halt is not None:
        print("halt in force: %s since %s (%s)%s"
              % (halt["state"], str(halt.get("since", ""))[:19], halt.get("why", ""),
                 " — entries blocked" if halt.get("blocks")
                 else " — entries at x%.2f" % float(halt.get("size_scale", 1.0))))
    body = decision.as_dict()
    for sym, why in unmeasured:
        body["rejected"].append({"leg": {"symbol": sym, "qty": 0},
                                 "reason": "ATR unmeasured: %s" % why})
        body["notes"].append("dropped %s before sizing: %s" % (sym, why))
    specs, spec_notes = stop_specs(body["approved"], pol, candidates)
    body["notes"].extend(spec_notes)
    plan_body = {"created_sgt": now.isoformat(),
                 "trading_date": str(tz.trading_date_of(now)),
                 "nav_at_build": st.nav, "candidates": candidates,
                 "halt": halt,
                 "approved": body["approved"], "stops": specs}
    _write_json(_p("last_plan.json"), plan_body)
    # The plan id IS the plan's hash, so `execute` can prove the bytes it is
    # running are the bytes that were frozen, and the dashboard label cannot
    # drift away from the seal it came from.
    plan_sha = _sha_file(_p("last_plan.json"))
    plan_id = plan_sha[:12]
    body["plan_id"] = plan_id
    _write_json(_p("last_decision.json"), body)

    arm_stops(specs)
    ledger._append(ledger.PLANS_FILE, {"plan_id": plan_id, "state": decision.state,
                                       "approved": len(decision.approved),
                                       "rejected": len(body["rejected"])})
    if body["rejected"]:
        ledger.log_reject([r["leg"] for r in body["rejected"]],
                          [r["reason"] for r in body["rejected"]], plan_id)

    if args.seal:
        sealed = {"plan_sha": plan_sha,
                  "policy_sha": policy_mod.policy_sha(args.policy),
                  "sealed_at": _now().isoformat(timespec="seconds"),
                  # The decision file is what `execute` actually submits, and the
                  # plan hash cannot cover it. Binding its bytes into the seal is
                  # the difference between "the reviewed legs ran" and "a reviewed
                  # plan exists next to an edited order list" (AC-11).
                  "world_at_seal": {"nav": st.nav,
                                    "decision_sha": _sha_file(_p("last_decision.json"))},
                  "revalidated_at": None}
        _write_json(_p("seal.json"), sealed)
        print("sealed %s at %s (cannot execute for another %d s)"
              % (plan_id, sealed["sealed_at"], gate.SEAL_MIN_AGE_SECONDS))

    print(json.dumps(body, indent=1, sort_keys=True, default=str))
    return OK if decision.state in ("OK", "REDUCED", "NO_TRADES") else ESCALATE


def cmd_execute(args: argparse.Namespace) -> int:
    """Revalidate, then submit. The plan on disk is a proposal, not permission."""
    pol = policy_mod.load_policy(args.policy)
    cls = args.classification.upper()
    if cls not in ledger.CLASSES:
        print("BLOCKED: --classification %r is not one of %s. The class decides how "
              "the fill is counted against the activity minimum and the strategic "
              "budget, so an unrecognised value is refused rather than rounded."
              % (args.classification, list(ledger.CLASSES)))
        return BLOCKED
    t = transport_for(pol, args)
    now = _now()
    decision = _read_json(_p("last_decision.json"))
    if not decision.get("approved"):
        print("nothing approved on disk (state %s)" % decision.get("state"))
        return OK

    seal = load_seal()
    if seal is None and cls == ledger.STRATEGIC:
        print("BLOCKED: no %s on disk. Strategic fills execute only from a sealed "
              "plan (PRECOMMITMENT.md §1)." % _p("seal.json"))
        return BLOCKED

    bound_to = (seal.world_at_seal or {}).get("decision_sha") if seal else None
    if seal is not None and bound_to != _sha_file(_p("last_decision.json")):
        print("BLOCKED: %s does not match the sealed decision (seal records %s). "
              "The approved path is edit-the-constraint-and-reseal, never a raw edit."
              % (_p("last_decision.json"), str(bound_to)[:12] or "nothing"))
        return BLOCKED

    legs = decision["approved"]
    plan_id = str(decision.get("plan_id", ""))
    if args.dry_run:
        print(json.dumps({"would_send": legs, "seal": seal.as_dict() if seal else None,
                          "classification": cls}, indent=1, sort_keys=True, default=str))
        return OK

    ex = executor.Executor(t, pol, now=now)
    sealed_legs = [gate._as_leg(l, pol) for l in legs]
    if sealed_legs and all(ex.has_intent(l, plan_id, cls) for l in sealed_legs):
        # This pass is the continuation of a submission the same sealed plan already
        # made, not a new decision. Re-gating here would refuse on OUR OWN in-flight
        # order — a resting buy makes the account non-quiescent, so G-20 has no
        # expressible value and the fail-closed rule blocks "new orders" — and every
        # two-invocation handshake would therefore end in a false escalation. Nothing
        # new is being asked for: the quantities are the sealed ones, and `place`
        # answers from the intent ledger without reaching the broker.
        placements = ex.place_batch(sealed_legs, plan_id, cls)
        print(json.dumps([p.as_dict() for p in placements], indent=1, sort_keys=True,
                         default=str))
        print("\ncontinuation of plan %s: every leg was already journaled, so this "
              "pass re-sent nothing" % plan_id[:12])
        failed = [p for p in placements if p.state in ("REJECTED", "AWAITING_REPLY")]
        return ESCALATE if failed else OK

    # A new entry needs a promise that the watcher outlives the session; a
    # continuation above does not, because that promise was made when the first pass
    # ran and refusing it now would strand an order already in the intent ledger.
    entering = [l for l in legs if int(l["side"]) == broker.SIDE_BUY]
    att = attendance.covers(pol, now=now)
    if entering and not att["covered"]:
        # Journaled as well as printed: a night that ends empty has to say WHY in
        # the file the brief reads, or an unwatched refusal and a gate that found
        # nothing look identical from the dashboard (FR-4).
        ledger.log_reject(entering, ["no attendance lease: %s" % att["why"]]
                          * len(entering), plan_id)
        print("BLOCKED: %s. Nothing is opened while the process that IS the stop "
              "cannot be promised to survive the close (§15.5 F1 — this account "
              "holds no stop orders). Exits and flatten are never refused for this. "
              "A human makes the promise with `python3 -m agent.cli sleephold`; this "
              "command will not grant its own permission to trade." % att["why"])
        return BLOCKED

    begin_pass(t)
    try:
        assert_trading_account(t, pol)
        st = read_state(t, pol)
    except broker.AwaitingExecution as exc:
        print("BLOCKED: %s" % exc)
        return BLOCKED

    fresh = gate.run_gate(legs, st, pol, now, plan_id=plan_id,
                          seal=seal,
                          current_policy_sha=policy_mod.policy_sha(args.policy),
                          # A decision without its plan file cannot be seal-checked:
                          # validate_seal compares the seal against these bytes.
                          current_plan_sha=(_sha_file(_p("last_plan.json"))
                                            if os.path.exists(_p("last_plan.json"))
                                            else None),
                          world_now={"nav": st.nav},
                          # Re-read, not carried over from the plan pass: a sentinel
                          # can halt between the seal and the execution, and the
                          # execution is the last place that can still refuse.
                          halt=gate.halt_active(pol, now))
    _write_json(_p("execution_decision.json"), fresh.as_dict())
    if not fresh.approved:
        print("ESCALATE: the gate refused the sealed plan on live state: %s"
              % "; ".join(fresh.notes or [r[1] for r in fresh.rejected]))
        monitor.alert("execute_refused", {"plan_id": decision.get("plan_id"),
                                          "notes": fresh.notes,
                                          "state": fresh.state})
        return ESCALATE

    placements = ex.place_batch(fresh.approved, plan_id, cls)
    print(json.dumps([p.as_dict() for p in placements], indent=1, sort_keys=True,
                     default=str))
    queued = [p for p in placements if p.state == "AWAITING_AGENT"]
    if queued:
        print("\n%d request(s) queued; run `outbox`, execute the tools, then "
              "`ingest` each reply and re-run execute." % len(queued))
        return BLOCKED
    failed = [p for p in placements if p.state == "REJECTED"]
    return ESCALATE if failed else OK


def cmd_monitor(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    now = _now()
    if not monitor.session_is_live(pol, now):
        # Quotes outside the regular session are old, so every trigger comparison
        # would be made against a price the market no longer holds — and an
        # escalation would submit into a closed tape. Not an incident: say so and
        # leave no halt behind.
        print(json.dumps({"state": monitor.NOT_MONITORING,
                          "why": "no regular session is open on this date"},
                         indent=1, sort_keys=True))
        return OK
    t = transport_for(pol, args)
    begin_pass(t)
    ex = executor.Executor(t, pol, now=now)
    # No `stops=` argument: the book at journal/stops.json is the single live
    # source (trigger, rung, G-18 charge) and `plan` already wrote the triggers
    # into it. Passing a second copy from the plan file would mean two files that
    # can disagree about the same position.
    mon = monitor.Monitor(ex, pol)
    try:
        # The pass's clock, not the poll's: which US session a heartbeat belongs to,
        # how long a rung has been resting, and how old a reply is must all be the
        # same moment, or the reconcile window is measured against two clocks.
        out = mon.poll(now=now)
    except broker.AwaitingExecution as exc:
        # No heartbeat this pass, which the watchdog will read as staleness. That
        # is the correct outcome: the sentinel is not watching, whatever it thinks.
        print("BLOCKED: %s" % exc)
        return BLOCKED
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    # Refresh the page from the journal the pass just wrote. Without this the only
    # render is the 06:30 brief, so during a live session the dashboard sat on
    # yesterday's marks while `journal/` was five minutes old — and the fix costs no
    # broker call, because `collect()` reads the journal alone.
    #
    # A refusal here must not change what the sentinel reports about the book: the page
    # not writing is a display incident (the secret guard has fired twice this week),
    # while this command's exit code is what wakes a human about a position. So the
    # failure is a line of output, deliberately not a status.
    try:
        report.write(report.collect(pol, now=now), pol, out_dir=args.out)
    except Exception as exc:                     # noqa: BLE001 - see above
        print("NOTE: dashboard not refreshed: %s: %s"
              % (type(exc).__name__, exc))
    return OK if out["state"] == "OK" else ESCALATE


def cmd_watchdog(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    v = monitor.watchdog_halt(pol, now=_now())
    print(json.dumps(v, indent=1, sort_keys=True))
    return OK if v["state"] in ("OK", monitor.NOT_MONITORING) else ESCALATE


def cmd_catalysts(args: argparse.Namespace) -> int:
    """Fetch the macro calendar for the sessions still ahead (DASHBOARD.md PX-6).

    The panel this feeds is the only forward-looking thing on the page, and the whole
    reason it exists is that the importance weighting, the consensus and the prior are
    numbers the platform returns. A research pass naming tomorrow's prints from memory
    would be unverifiable in exactly the column where verifiability is the point, so the
    journal stores the reply's fields untouched and the page only ever formats them.
    """
    pol = policy_mod.load_policy(args.policy)
    # The pass clock, three times over: which sessions are ahead, when the reply was
    # journalled and when the fetch record was written. `monitor` defaults to the wall
    # clock because the sentinel calls it with an instant it was handed, and a feed
    # stamped on a different clock from the fills beside it is the two-clock bug this
    # module already refuses everywhere else.
    days = monitor.upcoming_sessions(pol, now=_now())[:max(0, int(args.days))]
    if args.date:
        # An explicit date list is not truncated by `--days`: asking for six named dates
        # and silently getting five would make the panel's "nothing ahead" a fetch artefact.
        days = [dt.date.fromisoformat(d.strip())
                for d in " ".join(args.date).split(",") if d.strip()]
    if not days:
        print(json.dumps({"catalyst_dates": [], "note":
                          "no date to ask for — every session in "
                          "policy.window.trading_days_remaining is at or before the pass "
                          "clock (the window is closed), or --days 0 was passed"},
                         indent=1, sort_keys=True))
        return OK
    t = transport_for(pol, args)
    begin_pass(t)
    for d in days:
        try:
            t.call(broker.CALENDAR_TOOL, {"date": d.strftime("%Y%m%d"), "limit": 20})
        except broker.BrokerError:
            continue
    counts: Dict[str, int] = {}
    for d in days:
        day = d.isoformat()
        try:
            reply = broker.check_ok(t.call(
                broker.CALENDAR_TOOL,
                {"date": d.strftime("%Y%m%d"), "limit": 20}))
        except broker.AwaitingExecution as exc:
            print("BLOCKED: %s" % exc)
            return BLOCKED
        except broker.BrokerError as exc:
            print("BLOCKED: calendar reply for %s failed its check: %s" % (day, exc))
            return BLOCKED
        rows = monitor.calendar_rows(reply)
        counts[day] = monitor.record_catalysts(rows, day, now=_now())
    # Written before the escalation branch, not after it: a pass that asked and got
    # nothing is the evidence that separates "the producer has never run" from "it ran
    # and the tape is quiet" (DR-42), and that is exactly the case being reported.
    meta = monitor.record_catalyst_run([d.isoformat() for d in days], counts, now=_now())
    print(json.dumps(meta, indent=1, sort_keys=True, default=str))
    if any(counts[d] == 0 for d in counts) and meta["events_total"] == 0:
        print("ESCALATE: %d date(s) fetched, 0 events journaled — either the tape is "
              "quiet or %s's reply shape is not what monitor.calendar_rows() assumes. "
              "Check one raw reply before trusting the panel."
              % (len(counts), broker.CALENDAR_TOOL))
        return ESCALATE
    return OK


def cmd_fills(args: argparse.Namespace) -> int:
    """Join the broker's order book onto our intent ledger (DASHBOARD.md PX-2).

    This is the only place the account's transaction history becomes a record we
    own. It is idempotent per `order_id`, so re-running after an interrupted pass is
    always the right response — never a hand-edit of the journal.
    """
    pol = policy_mod.load_policy(args.policy)
    t = transport_for(pol, args)
    begin_pass(t)
    try:
        order_rows = t.orders()
    except broker.AwaitingExecution as exc:
        print("BLOCKED: %s" % exc)
        return BLOCKED
    except (broker.BrokerError, identity.IdentityError) as exc:
        print("BLOCKED: cannot read the order book: %s" % exc)
        return BLOCKED
    terminal = _read_json(ledger.INTENT_TERMINAL_FILE, {}) or {}
    res = ledger.reconcile_fills(order_rows, terminal)
    journaled = ledger.fills()
    print(json.dumps({"seen": len(order_rows), "new_fills": len(res["rows"]),
                      "journaled_fills": len(journaled),
                      # The standing count, not this pass's delta: on a quiet re-run
                      # `new_fills` is 0 and the 16 pre-agent orders would otherwise
                      # vanish from the output while still filling P1.
                      "unattributed_journaled": sum(1 for r in journaled
                                                    if not r.get("intent_id")),
                      "unclaimed": res["unclaimed"]},
                     indent=1, sort_keys=True, default=str))
    unattributed = [r for r in res["rows"] if not r.get("intent_id")]

    def self_declared(r):
        # Bring-up left orders on the venue that were never meant to carry a plan: the
        # plumbing probes and the option legs the operator authorised directly. Each
        # names its own provenance in the tag the broker returns, so the exemption
        # reads what the venue already holds rather than a list of order ids this file
        # could quietly grow. That is weaker than an intent by construction — a tag is
        # free text — which is why the row stays journalled, stays labelled, and still
        # shows on the page.
        text = str(r.get("broker_text") or "")
        return any(t in text for t in SELF_DECLARED_PROVENANCE)

    declared = [r for r in unattributed if self_declared(r)]
    unexplained = [r for r in unattributed if not self_declared(r)]
    if unexplained:
        # An order at the broker that is not ours and says nothing about its own
        # provenance is either a manual trade or a pass that died after submitting but
        # before journaling. Both mean the account no longer matches any reviewed plan,
        # which is the AC-15 failure. They are journalled and labelled regardless, so
        # the page shows the trade and names the missing paperwork instead of rendering
        # an empty table over a full account.
        monitor.alert("unclaimed_order",
                      {"n": len(unexplained),
                       "orders": [{"order_id": r.get("order_id"),
                                   "symbol": r.get("symbol"),
                                   "qty_filled": r.get("qty_filled"),
                                   "broker_text": r.get("broker_text")}
                                  for r in unexplained[:5]]})
        print("ESCALATE: %d order(s) at the broker match no intent of ours and carry "
              "no self-declared provenance — the account contains something no "
              "reviewed plan proposed (%d row(s) journaled and labelled 'no intent on "
              "record')" % (len(unexplained), len(res["rows"])))
        return ESCALATE
    if declared:
        print("NOTE: %d order(s) carry no intent of ours and are journalled as "
              "'no intent on record'; all of them name their own provenance (%s), so "
              "the pass does not escalate. Every one is still on the page."
              % (len(declared), "/".join(SELF_DECLARED_PROVENANCE)))
    return OK


def cmd_report(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    data = report.collect(pol)
    try:
        paths = report.write(data, pol, out_dir=args.out)
    except report.SecretInOutput as exc:
        # The page is the artefact a judge opens and the one that is now committed,
        # so a leak is an incident, not a warning line inside the thing that leaked.
        print("ESCALATE: dashboard not written. %s" % exc)
        return ESCALATE
    print(json.dumps(paths, indent=1, sort_keys=True))
    warnings = data.get("warnings") or []
    return OK if not warnings else ESCALATE


def cmd_ack(args: argparse.Namespace) -> int:
    """Record that a human read the incident. This is the 08:00 touchpoint, and the
    only way out of a `HALT_ACK`.

    Nothing here verifies who typed it — the control plane has no identity of its
    own. What it does is make the resume an *action with a name and a timestamp on
    disk* instead of a flag the agent could set itself, so a halt cannot decay
    silently and the dashboard can show who ended it (PRD §5.5 halt decay;
    DASHBOARD.md DR-26).
    """
    pol = policy_mod.load_policy(args.policy)
    now = _now()
    kind = (args.kind or "halt").strip().upper()
    note = (args.note or "").strip()
    by = (args.by or "").strip()
    if not note or not by:
        print("BLOCKED: an acknowledgement needs --note and --by. A bare resume is "
              "indistinguishable from the agent deciding to restart itself.")
        return BLOCKED
    ledger.record_ack(kind, "%s: %s" % (by, note))
    halt = gate.halt_active(pol, now)
    if halt is None:
        print("ack recorded; no halt remains in force")
        return OK
    print("ack recorded; %s still in force since %s (%s)"
          % (halt["state"], str(halt.get("since", ""))[:19], halt.get("why", "")))
    return ESCALATE


SCREEN_AMENDMENT = "## 8. Amendment C — R6 second valid quote"
FRIDAY_AMENDMENT = "## 9. Amendment D — Nov 27 paper exit batch"
FRIDAY_SESSION = dt.date(2026, 11, 27)
FRIDAY_EXIT_LEGS = tuple(range(4, 10)) + (25,)
SCREEN_LEGS = tuple(range(2, 10)) + tuple(range(18, 25))
SCREEN_FIELDS = ("code", "bid_price", "ask_price", "bid_volume", "ask_volume",
                 "open_interest")


def _strategy_legs(text: str, numbers: Tuple[int, ...] = SCREEN_LEGS) -> List[Dict[str, Any]]:
    legs = []
    for line in text.splitlines():
        match = re.match(r"\|\s*(\d+)\s*\|", line)
        if not match or int(match.group(1)) not in numbers:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        number, _, action, symbol, qty, _ = cells
        number = int(number)
        side, cap = ("buy" if 18 <= number <= 24 else "sell"), (11 if number == 25 else 1)
        if (qty != str(cap) or not broker.is_option_symbol(symbol) or side.upper() not in action
                or (number == 25 and symbol != "US.NVDA261218P130000")):
            raise ValueError("invalid locked leg %d" % number)
        legs.append({"leg": number, "symbol": symbol, "side": side, "qty": cap})
    if tuple(leg["leg"] for leg in legs) != numbers:
        raise ValueError("lock must contain legs %s exactly once" % (numbers,))
    return legs


def _screen_pair(first: Dict[str, Any], second: Dict[str, Any],
                 symbol: str, entering: bool, now: dt.datetime,
                 max_age: float, min_oi: int) -> Tuple[Decimal, Decimal]:
    t1 = dt.datetime.fromisoformat(first["ts_sgt"])
    t2 = dt.datetime.fromisoformat(second["ts_sgt"])
    if not 60 <= (t2 - t1).total_seconds() <= 120:
        raise ValueError("R6: receipts must be 60–120 seconds apart")
    if not 0 <= (now - t2).total_seconds() <= max_age:
        raise ValueError("R6: second receipt is expired or future-dated")
    prices = []
    for read in (first, second):
        rows = [row for row in read["rows"] if row.get("code") == symbol]
        if len(rows) != 1:
            raise ValueError("R6: contract missing or duplicated in a read")
        row = rows[0]
        fields = SCREEN_FIELDS[1:] if entering else SCREEN_FIELDS[1:-1]
        values = {}
        for field in fields:
            try:
                value = Decimal(str(row.get(field)))
            except InvalidOperation:
                raise ValueError("R6: missing or invalid %s" % field)
            if not value.is_finite() or value <= 0:
                raise ValueError("R6: non-positive or non-finite %s" % field)
            values[field] = value
        if values["bid_price"] > values["ask_price"]:
            raise ValueError("R6: crossed bid/ask")
        if entering and values["open_interest"] < min_oi:
            raise ValueError("R6: OI below %d in a read" % min_oi)
        prices.append((values["bid_price"], values["ask_price"]))
    return prices[1]


def cmd_strategy(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    if pol["account"]["acc_id"] != "5829933" or pol["account"]["market_id"] != 100:
        raise ValueError("strategy repricing is paper-US only")
    path = monitor._j("strategy.jsonl")
    now = _now()
    if args.action == "screen-read":
        raw = sys.stdin.read() if args.json == "-" else args.json
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None
        data = payload.get("data") if isinstance(payload, dict) else None
        rows = data.get("option_list") if isinstance(data, dict) else None
        if (not isinstance(payload, dict) or payload.get("ret_code") != 0
                or not isinstance(rows, list)
                or any(not isinstance(row, dict) for row in rows)):
            record = {"event": "option_screen_read", "source": "quote_option_screen",
                      "state": "FAILED", "rows": [], "ts_sgt": now.isoformat()}
        else:
            record = {"event": "option_screen_read", "source": "quote_option_screen",
                      "state": "READ", "ts_sgt": now.isoformat(),
                      "rows": [{key: row.get(key) for key in SCREEN_FIELDS} for row in rows]}
        record["read_id"] = policy_mod.sha256_bytes(json.dumps(
            record, sort_keys=True).encode())[:16]
        ledger._append(path, record)
        print(json.dumps({key: record[key] for key in
                          ("read_id", "state", "ts_sgt")}, sort_keys=True))
        return OK if record["state"] == "READ" else BLOCKED

    with open(args.file, encoding="utf-8") as fh:
        text = fh.read()
    if SCREEN_AMENDMENT not in text.splitlines():
        raise ValueError("R6 screen amendment is absent from the lock")
    friday = FRIDAY_AMENDMENT in text.splitlines()
    heading = FRIDAY_AMENDMENT if friday else SCREEN_AMENDMENT
    _, section = text.split(heading, 1)
    document_sha = _sha_file(args.file)
    policy_sha = policy_mod.policy_sha(args.policy)
    records = ledger._read(path)
    if args.action == "amend":
        if not args.note.strip():
            raise ValueError("amendment needs the operator's reason")
        matching = [r for r in records if r.get("event") == "strategy_amendment"
                    and r.get("document_sha") == document_sha
                    and r.get("policy_sha") == policy_sha]
        if matching:
            print("amendment already journaled: %s" % matching[-1]["amendment_id"])
            return OK
        amendment_id = policy_mod.sha256_bytes((document_sha + policy_sha).encode())[:16]
        ledger._append(path, {"event": "strategy_amendment", "amendment_id": amendment_id,
                              "source": os.path.abspath(args.file), "section": heading,
                              "document_sha": document_sha, "policy_sha": policy_sha,
                              "text": heading + section, "note": args.note,
                              "ts_sgt": now.isoformat()})
        print("amendment journaled: %s" % amendment_id)
        return OK

    amendments = [r for r in records if r.get("event") == "strategy_amendment"]
    if not amendments:
        raise ValueError("R6 amendment has not been journaled")
    amendment = amendments[-1]
    halt = gate.halt_active(pol, now)
    ack_times = [dt.datetime.fromisoformat(r["ts_sgt"]) for r in ledger.acks()
                 if str(r.get("kind", "")).upper() == "HALT"]
    halt_times = [dt.datetime.fromisoformat(r["ts_sgt"]) for r in ledger.breaker_rows()
                  if r.get("state") in ("HALT_ACK", "HALT_ACK_WEEKLY",
                                        "CIRCUIT_HALT_PLATFORM")]
    reason = None
    if amendment["document_sha"] != document_sha or amendment["policy_sha"] != policy_sha:
        reason = "amendment or policy changed since journaling"
    elif halt is not None and halt["blocks"]:
        reason = "halt still in force: %s" % halt["state"]
    elif (not ack_times or max(ack_times) > now
          or (halt_times and max(ack_times) <= max(halt_times))):
        reason = "human HALT acknowledgement missing or older than the halt"
    elif friday and tz.et_date_of(now) != FRIDAY_SESSION:
        reason = "Amendment D applies only to the Nov 27 US session"
    elif not monitor.session_is_live(pol, now):
        reason = "regular US session is not open"
    elif now >= dt.datetime.combine(tz.trading_date_of(now) + dt.timedelta(days=1),
                                   dt.time(2), tzinfo=tz.SGT):
        reason = "02:00 SGT entry cutoff reached"
    reads = [r for r in records if r.get("event") == "option_screen_read"][-2:]
    if friday:
        session_open, session_close = tz.session_bounds(FRIDAY_SESSION, tz.half_session_close(
            FRIDAY_SESSION, pol["window"].get("half_sessions")))
    if reason is None:
        after = max(max(ack_times), dt.datetime.fromisoformat(amendment["ts_sgt"]))
        stamps = [dt.datetime.fromisoformat(r["ts_sgt"]) for r in reads]
        if len(reads) != 2 or any(r.get("state") != "READ" for r in reads):
            reason = "two successful screen reads missing"
        elif any(stamp <= after for stamp in stamps):
            reason = "both screen reads must follow the ack and amendment"
        elif friday and any(not session_open <= stamp < session_close for stamp in stamps):
            reason = "both screen reads must be during the Nov 27 US session"
    result = {"event": "screen_reprice", "amendment_id": amendment["amendment_id"],
              "document_sha": document_sha, "policy_sha": policy_sha,
              "size_scale": halt["size_scale"] if halt is not None else 1.0,
              "price_only": True, "upstream_freshness": "unverified",
              "read_ids": [r["read_id"] for r in reads], "priced": [], "skipped": []}
    if reason is not None:
        result.update(state="BLOCKED", reason=reason)
        ledger._append(path, result)
        print(json.dumps(result, indent=1, sort_keys=True))
        return BLOCKED
    total = Decimal("0")
    cap = min(Decimal("2400"), Decimal(str(pol["options"]["max_premium_per_order_usd"])))
    budget = Decimal("8400")
    max_age = float(pol["credits"]["monitoring_transport"]["read_reply_max_age_seconds"])
    if friday:
        result["valid_until_sgt"] = min(session_close, stamps[-1] + dt.timedelta(seconds=max_age)).isoformat()
    for leg in _strategy_legs(text, FRIDAY_EXIT_LEGS if friday else SCREEN_LEGS):
        try:
            bid, ask = _screen_pair(reads[0], reads[1], leg["symbol"],
                                    leg["side"] == "buy", now, max_age,
                                    max(1000, int(pol["options"]["min_open_interest"])))
            limit = bid if leg["side"] == "sell" else ask
            if friday and Decimal(executor.money(limit)) != limit:
                raise ValueError("R6: bid cannot be submitted exactly at cent precision")
            premium = limit * leg["qty"] * int(pol["options"]["lot_size"])
            if leg["side"] == "buy":
                if premium > cap:
                    raise ValueError("A1: premium above per-leg cap")
                if total + premium > budget:
                    raise ValueError("A4: running new-premium budget exceeded")
                total += premium
            result["priced"].append(dict(leg, limit_price=float(limit),
                                         premium_usd=float(premium)))
        except ValueError as exc:
            result["skipped"].append(dict(leg, reason=str(exc)))
    result.update(state="PRICED" if result["priced"] else "NO_PRICES",
                  new_premium_usd=float(total))
    ledger._append(path, result)
    print(json.dumps(result, indent=1, sort_keys=True))
    return OK if result["priced"] else ESCALATE


def cmd_credits(args: argparse.Namespace) -> int:
    """Count what this project has spent. `status` prints the three G-31 quantities;
    `ingest` appends a harvested `list_sessions` result (deduped by session id);
    `set-b0` records the balance a human read in the Qoder app — there is no API
    for it, so this repo may not invent it."""
    action = args.action
    led_file = monitor._j("credits.jsonl")
    head_file = monitor._j("credits.json")
    if action == "status":
        b = credits.book(led_file, head_file)
        print(json.dumps(b, indent=1, sort_keys=True))
        return OK
    if action == "ingest":
        if args.file == "-":
            raw = sys.stdin.read()
        else:
            with open(args.file, encoding="utf-8") as fh:
                raw = fh.read()
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            print("BLOCKED: harvest is not JSON: %s" % exc)
            return BLOCKED
        items = payload.get("items") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            print("BLOCKED: harvest must be a list of sessions or {\"items\": [...]}")
            return BLOCKED
        recs = []
        for it in items:
            if not isinstance(it, dict) or "usage" not in it:
                continue
            # QCA stamps created_at in UTC; the ledger is keyed to SGT like the rest.
            ts = str(it.get("created_at") or "")
            try:
                stamp = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
                ts_sgt = stamp.astimezone(dt.timezone(dt.timedelta(hours=8))).isoformat()
            except ValueError:
                ts_sgt = ts
            recs.append({"session_id": it.get("id"),
                         "credits": (it.get("usage") or {}).get("total_credits"),
                         "kind": "cloud-agent-radar",
                         "ts_sgt": ts_sgt,
                         "title": it.get("title"),
                         "agent": ((it.get("agent") or {}).get("name")),
                         "note": "harvested from list_sessions usage.total_credits"})
        added, skipped, why = credits.append(recs, led_file)
        print("credits: %d added, %d skipped" % (added, skipped))
        for w in why[:10]:
            print("  skipped: %s" % w)
        # Re-ingesting a harvest is idempotent, so "already counted" is success, and a
        # zero-credit session is a session that cost nothing, not a broken row. A row
        # with no id or no number is a shape change: that session's spend would be
        # missing silently, so it blocks.
        refused = [w for w in why if w.startswith("no ")]
        return OK if not refused else BLOCKED
    if action == "set-b0":
        try:
            credits.set_balance(float(args.value), args.asof, args.note or "", head_file)
        except ValueError as exc:
            print("BLOCKED: %s" % exc)
            return BLOCKED
        print("B0 recorded: %.2f as of %s (the remaining figure is now printed)"
              % (float(args.value), args.asof))
        return OK
    print("BLOCKED: unknown credits action %r" % action)
    return BLOCKED


def cmd_outbox(args: argparse.Namespace) -> int:
    pol = policy_mod.load_policy(args.policy)
    t = transport_for(pol, args)
    pend = t.pending()
    print(json.dumps(pend, indent=1, sort_keys=True))
    return OK


def cmd_ingest(args: argparse.Namespace) -> int:
    """Record one agent-obtained tool reply into the envelope inbox."""
    pol = policy_mod.load_policy(args.policy)
    t = broker.EnvelopeTransport(pol, directory=envelope_dir(args))
    raw = sys.stdin.read() if args.json == "-" else args.json
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        print("BLOCKED: reply is not JSON: %s" % exc)
        return BLOCKED
    path = t.record(args.req, args.tool, payload)
    print("recorded %s" % path)
    return OK


def cmd_sleephold(args: argparse.Namespace) -> int:
    """Promise that this machine stays awake through the session, and make it true.

    Human-only by design: `execute` refuses entries without the lease, so if a
    scheduled run could grant one, the guard would be a formality.
    """
    pol = policy_mod.load_policy(args.policy)
    now = _now()
    if args.check:
        v = attendance.covers(pol, now=now)
        print(json.dumps(dict(v, lease=attendance.read()), indent=1, sort_keys=True,
                         default=str))
        return OK if v["covered"] else ESCALATE
    try:
        rec = attendance.grant(pol, minutes=args.minutes, reason=args.note,
                               spawn=not args.no_hold, now=now)
    except ValueError as exc:
        print("BLOCKED: %s" % exc)
        return BLOCKED
    v = attendance.covers(pol, now=now)
    print(json.dumps(dict(rec, covered=v["covered"], why=v["why"],
                          power=attendance.power_note()), indent=1, sort_keys=True,
                     default=str))
    print("\nThe lease is a promise about a machine, not a risk control. "
          "`caffeinate -i` refuses IDLE sleep; nothing unprivileged refuses a "
          "closed lid. Plug it in and leave the lid open until at least %s SGT, "
          "or do not run entries tonight." % str(rec["covers_until"])[11:16])
    return OK


def cmd_notify(args: argparse.Namespace) -> int:
    """Tell a human, off this machine, what just happened.

    Composed from the journal by code, not dictated by the pass that calls it: a
    run that is reporting its own health is not allowed to write the numbers. The
    credential lives in `$QODER_NOTIFY_CONFIG` or `~/.config/qoder-paper/`, outside
    the repo, so nothing here can put it in a commit or a dashboard.

    A ping that did not go out ends ESCALATE rather than 0. "It ran and nobody was
    told" is precisely the state this command exists to prevent, so a silent
    failure to be loud about has to be loud about.
    """
    pol = policy_mod.load_policy(args.policy)
    out = notify.send(pol, job=args.job, state=args.state, line=args.line,
                      dry=args.check, path=args.config)
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    if out["sent"] or args.check:
        return OK
    print("ESCALATE: the notification did not go out (%s). The dashboard at 06:30 "
          "is still there; an incident in the night is not." % out["why"])
    return ESCALATE


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="agent.cli")
    ap.add_argument("--policy", default=policy_mod.POLICY_PATH)
    ap.add_argument("--envelope", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("state", help="what the account and the stop book look like now"
                   ).set_defaults(fn=cmd_state)

    p = sub.add_parser("plan", help="gate a candidate file into an approved plan")
    p.add_argument("--in", dest="infile", required=True)
    p.add_argument("--seal", action="store_true",
                   help="freeze the plan so a later execute may run it")
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("execute", help="revalidate the sealed plan and submit")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--classification", default=ledger.STRATEGIC)
    p.set_defaults(fn=cmd_execute)

    p = sub.add_parser("bars", help="fetch the daily bars ATR is measured from, "
                                    "and print the price/atr_pct a candidate needs")
    p.add_argument("--symbol", action="append", required=True,
                   help="repeatable, or one comma-separated list")
    p.set_defaults(fn=cmd_bars)

    p = sub.add_parser("monitor", help="one sentinel pass: stops, ladders, breakers,"
                                          " then a page refresh")
    p.add_argument("--out", default=report.OUT_DIR,
                   help="where the pass writes the refreshed dashboard")
    p.set_defaults(fn=cmd_monitor)
    sub.add_parser("watchdog", help="is the sentinel still alive?"
                   ).set_defaults(fn=cmd_watchdog)

    p = sub.add_parser("sleephold", help="human-only: promise this machine stays "
                                         "awake past the close; entries are refused "
                                         "without that promise")
    p.add_argument("--minutes", type=int, default=None,
                   help="shorten the promise — it can never extend past this session")
    p.add_argument("--note", default="", help="why, for the journal")
    p.add_argument("--no-hold", dest="no_hold", action="store_true",
                   help="write the lease without starting caffeinate")
    p.add_argument("--check", action="store_true",
                   help="read the lease and grant nothing")
    p.set_defaults(fn=cmd_sleephold)

    p = sub.add_parser("notify", help="push the journal-derived status line to the "
                                      "operator's phone; the credential and the "
                                      "account payload both stay home")
    p.add_argument("--job", required=True, help="which automation is speaking")
    p.add_argument("--state", default="OK", choices=("OK", "ESCALATE", "BLOCKED"))
    p.add_argument("--line", default="", help="one short human line, max %d chars "
                                              "and dropped if it looks account-shaped"
                                              % notify.LINE_MAX)
    p.add_argument("--config", default=None,
                   help="notify config file (default: $QODER_NOTIFY_CONFIG, then %s)"
                        % notify.CONFIG_PATH)
    p.add_argument("--check", action="store_true",
                   help="compose and show the exact text; send nothing")
    p.set_defaults(fn=cmd_notify)

    p = sub.add_parser("fills", help="reconcile the broker order book into "
                                     "journal/fills.jsonl (idempotent per order_id;"
                                     " escalates any order that is not ours)")
    p.set_defaults(fn=cmd_fills)

    p = sub.add_parser("catalysts", help="journal the macro calendar for the sessions "
                                         "still ahead (the dashboard's forward panel; "
                                         "read-only, and the importance/consensus "
                                         "numbers are the platform's, never the model's)")
    p.add_argument("--date", action="append",
                   help="ISO date(s) to ask for instead of the remaining window; "
                        "repeatable or comma-separated")
    p.add_argument("--days", type=int, default=5,
                   help="how many upcoming sessions to fetch (default 5)")
    p.set_defaults(fn=cmd_catalysts)

    p = sub.add_parser("report", help="rebuild the morning dashboard")
    p.add_argument("--out", default=report.OUT_DIR)
    p.set_defaults(fn=cmd_report)

    sub.add_parser("outbox", help="queued requests the agent run must execute"
                   ).set_defaults(fn=cmd_outbox)

    p = sub.add_parser("ingest", help="return one tool reply to the control plane")
    p.add_argument("--req", required=True)
    p.add_argument("--tool", required=True)
    p.add_argument("--json", default="-")
    p.set_defaults(fn=cmd_ingest)

    p = sub.add_parser("strategy", help="journal R6 and produce a price-only screen table")
    p.add_argument("action", choices=("amend", "screen-read", "reprice"))
    p.add_argument("--file", default="STRATEGY_LOCK.md")
    p.add_argument("--json", default="-")
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_strategy)

    p = sub.add_parser("credits", help="the credit ledger: what this project has "
                                       "spent (G-31) and the reserve it protects")
    p.add_argument("action", choices=["status", "ingest", "set-b0"])
    p.add_argument("--file", default="-",
                   help="harvest JSON from `list_sessions` (ingest)")
    p.add_argument("--value", default=None, help="B0 as read in the Qoder app (set-b0)")
    p.add_argument("--asof", default=None, help="the date B0 was read (set-b0)")
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_credits)

    p = sub.add_parser("ack", help="record that a human read a halt (the only way "
                                   "out of HALT_ACK)")
    p.add_argument("--kind", default="halt")
    p.add_argument("--note", default="")
    p.add_argument("--by", default="")
    p.set_defaults(fn=cmd_ack)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rc = args.fn(args)
    except policy_mod.PolicyError as exc:
        # A policy that does not load is not a soft failure: nothing may be sized
        # or submitted from a half-read rulebook.
        print("BLOCKED: policy refused to load: %s" % exc)
        return BLOCKED
    except Exception as exc:                       # noqa: BLE001 - the last guard
        # Anything else — a KeyError in a fixture, an unreadable file — must read
        # as "this pass did not happen", because the scheduler's only signal is the
        # exit code and a traceback that falls off the end exits 0.
        print("BLOCKED: %s raised %s: %s" % (args.cmd, type(exc).__name__, exc))
        return BLOCKED
    return BLOCKED if rc is None else int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
