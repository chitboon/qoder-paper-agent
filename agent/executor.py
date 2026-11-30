"""Order placement, exit ladder and flatten — the code that touches money.

Everything upstream decides *whether*; this decides *how*, and the how is where
the measured platform bites:

  * No client order id. Orders can only be matched back to an intent by
    (symbol, side, qty, price), so `place` records that tuple and reconciliation
    refuses to invent an order id from a response field it cannot tie to a leg.
  * A submitted order whose reply never arrived is UNKNOWN, not failed. The
    response is to read today's orders (FR-4), never to re-submit — re-submitting
    a filled buy doubles the position, and the gate that sized it has no idea.
  * A resting SELL locks the whole position (`qty 5 / qty_avbl 0`), so an exit
    cannot be amended. Every rung is cancel -> verify-free -> re-place. The
    verify step reads POSITION state, because order status lags by 13-16 s.
  * There is no stop order and no market order. The stop is a price we watch and
    an order we send afterwards, with a price bound so a fast tape cannot fill us
    arbitrarily far through the trigger.

The executor never computes a size. `qty` arrives from the gate; if a caller
hands it a leg with no qty it raises instead of picking one.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import broker, gate, identity, ledger, tz

LIMIT = broker.LIMIT_ORDER_TYPE
BUY, SELL = broker.SIDE_BUY, broker.SIDE_SELL

# How many times a REJECTED intent may be re-sent before it is treated as dead.
# Three is enough for a corrected note or a transient refusal to get through, and
# small enough that a permanently invalid order cannot ride the sentinel loop.
MAX_REJECT_RETRIES = 3

# Liveness comes from identity's single table, not a second copy here. The probe
# that produced it left one code ambiguous, and the safe reading of ambiguous is
# "still live" (see identity.order_is_live).


def money(x: float) -> str:
    """Broker prices are strings, 2dp for US equities. Normalising here keeps the
    intent hash stable between what we asked and what the broker echoes back."""
    return "%.2f" % float(x)


def _parse_offset(expr: str, atr_pct: float) -> float:
    """Evaluate the policy's offset expression ("max(0.15%, 0.25 * ATR%)").

    The numbers live in the YAML, so they are read from there rather than being
    re-typed here — a second copy of a risk number is a second number to forget
    to change (PRD FR-3).
    """
    m = re.fullmatch(r"\s*max\(\s*([0-9.]+)%\s*,\s*([0-9.]+)\s*\*\s*ATR%\s*\)\s*", str(expr))
    if not m:
        raise gate.GateError("cannot parse offset %r" % expr)
    floor_pct, atr_mult = float(m.group(1)), float(m.group(2))
    if not 0 <= atr_pct <= 100:
        raise gate.GateError("offset needs a sane ATR%%, got %s" % atr_pct)
    # atr_pct == 0 is legal and means "floor only": used where the position record
    # carries no volatility (a flatten), so the rung comes from the policy floor
    # instead of a number re-typed into this file.
    return max(floor_pct, atr_mult * atr_pct) / 100.0


# ------------------------------------------------------------------- placements

@dataclass
class Placement:
    intent_id: str
    symbol: str
    side: int
    qty: int
    price: float
    state: str                       # SENT | ALREADY_LIVE | AWAITING_AGENT | REJECTED
    order_id: str = ""
    note: str = ""
    rung: int = 0
    leg: Any = None

    def as_dict(self) -> Dict[str, Any]:
        return {"intent_id": self.intent_id, "symbol": self.symbol, "side": self.side,
                "qty": self.qty, "price": self.price, "state": self.state,
                "order_id": self.order_id, "note": self.note, "rung": self.rung}


class Executor:
    """Places approved legs and drives exits. Sizing is not its business."""

    def __init__(self, transport: broker.Transport, pol: Dict[str, Any],
                 log: Optional[ledger.IntentLog] = None,
                 now: Optional[dt.datetime] = None) -> None:
        self.t = transport
        self.pol = pol
        self.log = log or ledger.IntentLog()
        self._now = now or dt.datetime.now(tz.SGT)

    # -- clock: one place, so a test can advance time without monkeypatching
    def now(self) -> dt.datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + dt.timedelta(seconds=seconds)

    # ------------------------------------------------------------- primitives
    def state(self) -> identity.AccountState:
        return identity.build_state(self.t.cash(), self.t.positions(),
                                    self.t.orders(), self.pol)

    def args_for(self, symbol: str, side: int, qty: int, price: float,
                 text: str) -> Dict[str, Any]:
        acc = self.pol["account"]
        return {"acc_id": acc["acc_id"], "market": acc["market_id"],
                "symbol": symbol, "order_type": LIMIT, "order_side": side,
                "qty": str(int(qty)), "price": money(price),
                "order_trade_time_type": broker.INTRADAY_ONLY, "text": text}

    def live_orders(self) -> List[Dict[str, Any]]:
        return [o for o in self.t.orders() if identity.order_is_live(o)]

    def match_order(self, symbol: str, side: int, qty: int, price: float
                    ) -> Optional[Dict[str, Any]]:
        """Find the broker's own record of what we placed (no client id exists).

        Deliberately exact on price: a rung-2 sell at a different limit is a
        different order, and matching loosely here would credit a cancelled rung
        to the one now live.
        """
        for o in self.live_orders():
            if (broker.row_symbol(o) == symbol
                    and int(o.get("order_side", o.get("side", -1))) == int(side)
                    and int(float(o.get("qty", 0))) == int(qty)
                    and money(o.get("price", -1)) == money(price)):
                return o
        return None

    def payload_for(self, leg: gate.Leg, plan_id: str, classification: str,
                    rung: int = 0) -> Dict[str, Any]:
        """The exact request bytes, and therefore the exact intent id.

        `place` and `has_intent` must derive the same id, so neither may build the
        note itself: a drifted field here silently defeats every duplicate check,
        because the ledger would call the same order two different intents.
        """
        return self.args_for(leg.symbol, leg.side, leg.qty, leg.limit_price,
                             broker.order_text(plan_id, classification,
                                               leg.setup or leg.reason or "leg", rung))

    def reject_retryable(self, iid: str, prior: Optional[Dict[str, Any]]) -> bool:
        """Whether a terminal intent may be re-sent.

        Only REJECTED qualifies, and only a bounded number of times. Accepting a
        corrected order after a refusal is legitimate; accepting it forever is a
        15-second loop hammering a guard that will never pass, and — before this
        existed — a stop arm refused on 2026-11-20 was latched forever, so the
        position sat through its trigger with nothing working.
        """
        if prior is None or prior.get("state") != "REJECTED":
            return False
        return self.log.reject_count(iid) < MAX_REJECT_RETRIES

    def has_intent(self, leg: gate.Leg, plan_id: str,
                   classification: str = ledger.STRATEGIC) -> bool:
        """Whether this leg is already ours on the ledger: submitted or outstanding.

        The one question a continuation pass can answer without the broker, which
        is what makes it safe to re-run `execute` after a handshake was interrupted.
        A rejection is not "ours": nothing was placed, and the leg is still owed a
        submission until the retry bound is spent.
        """
        iid = ledger.intent_id(self.payload_for(leg, plan_id, classification))
        prior = self.log.already_terminal(iid)
        if prior is None:
            return self.log.request_open(iid)
        return not self.reject_retryable(iid, prior)

    # ------------------------------------------------------------------- entry
    def place(self, leg: gate.Leg, plan_id: str, classification: str = ledger.STRATEGIC,
              rung: int = 0) -> Placement:
        if not leg.qty:
            raise gate.GateError("executor received an unsized leg; the gate is the "
                                 "only thing allowed to choose a quantity")
        payload = self.payload_for(leg, plan_id, classification, rung)
        iid = ledger.intent_id(payload)
        prior = self.log.already_terminal(iid)
        if prior is not None and not self.reject_retryable(iid, prior):
            # FR-4: an identical intent that already finished is never re-sent.
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "ALREADY_TERMINAL", order_id=str(prior["detail"].get("order_id", "")),
                             note="intent was %s; refusing to re-submit" % prior["state"],
                             rung=rung, leg=leg)
        if prior is not None:
            # A REJECTED intent provably never reached the broker (local guard or an
            # explicit business refusal), so re-sending it cannot duplicate anything.
            # Skipping straight to the send is deliberate: the intent line already
            # exists, and a *live* copy would have made the state something else.
            return self._send(iid, payload, leg, rung)
        # Three states, in the order they can be proven. A queued write is resolved
        # from OUR ledger and the reply file, never from a broker read: reading the
        # order list costs the very request whose answer is already waiting, and an
        # `AwaitingExecution` raised there would abandon a reply that, once consumed,
        # is the proof the order exists at the broker.
        #
        # Only the ledger decides whether the intent is new. `has_reply` is trivially
        # true on a transport that answers synchronously, so keying the write-ahead
        # line or the broker-side dedupe on it would silently skip both — which is
        # how a test transport hides the one record FR-4 depends on.
        open_request = self.log.request_open(iid)
        if open_request and not self.t.has_reply(broker.ORDER_TOOL, payload, iid):
            # Queued on an earlier invocation and not yet answered. The order may
            # already exist at the broker even though we cannot see it; re-sending
            # is the one error this ledger exists to prevent.
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "AWAITING_REPLY",
                             note="submission already queued and unanswered",
                             rung=rung, leg=leg)
        if not open_request:
            # Nothing of ours is outstanding, so the remaining duplicate risk is an
            # order placed by another pass or by hand — which the intent ledger
            # cannot know about. The broker's only join key is the tuple below.
            existing = self.match_order(leg.symbol, leg.side, leg.qty, leg.limit_price)
            if existing is not None:
                return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                                 "ALREADY_LIVE", order_id=str(existing.get("order_id", "")),
                                 note="identical order already at the broker",
                                 rung=rung, leg=leg)
            self.log.write_intent(payload, plan_id, classification,
                                  thesis_id=getattr(leg, "thesis_id", ""))
        return self._send(iid, payload, leg, rung)

    def _send(self, iid: str, payload: Dict[str, Any], leg: gate.Leg,
              rung: int) -> Placement:
        try:
            reply = broker.check_ok(self.t.call(broker.ORDER_TOOL, payload, iid))
        except broker.AwaitingExecution:
            # The write-ahead line is the record; nothing more may happen until
            # the reply exists. Marking it terminal here would be the bug.
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "AWAITING_AGENT", note="queued for the agent run",
                             rung=rung, leg=leg)
        except broker.RequestRefused as exc:
            self.log.mark_terminal(iid, "REJECTED", {"stage": "local_guard", "why": str(exc)})
            ledger.log_reject([{"symbol": leg.symbol, "qty": leg.qty}], [str(exc)], "")
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "REJECTED", note=str(exc), rung=rung, leg=leg)
        except broker.RefusedByBroker as exc:
            # The business layer said no: nothing was placed, so re-sending a
            # corrected order is legitimate.
            self.log.mark_terminal(iid, "REJECTED", {"stage": "broker", "why": str(exc)})
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "REJECTED", note=str(exc), rung=rung, leg=leg)
        except broker.BrokerError as exc:
            # A transport failure AFTER submission is not a rejection: the order may
            # be live. UNKNOWN_RESULT memoises the intent so the next pass reads
            # today's orders instead of submitting again (D4 / FR-4).
            self.log.mark_terminal(iid, "UNKNOWN_RESULT",
                                   {"stage": "transport", "why": str(exc)})
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "REJECTED", note="unknown result: %s" % exc, rung=rung, leg=leg)
        oid = str(reply.get("order_id", ""))
        if not oid:
            # ret_code 0 with no id is not a placement we can ever reconcile.
            self.log.mark_terminal(iid, "UNKNOWN_RESULT",
                                   {"why": "accepted without order_id", "reply": reply})
            return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                             "REJECTED", note="no order_id in reply", rung=rung, leg=leg)
        # SUBMITTED is terminal for dedupe purposes even though the fill is unknown:
        # on restart this intent must be reconciled against today's orders, never
        # re-sent. Without it, an intent that filled while no code was running looks
        # brand new and we buy the position twice.
        self.log.mark_terminal(iid, "SUBMITTED", {"order_id": oid, "stage": "submitted"})
        return Placement(iid, leg.symbol, leg.side, leg.qty, leg.limit_price,
                         "SENT", order_id=oid, rung=rung, leg=leg)

    def place_batch(self, legs: Sequence[gate.Leg], plan_id: str,
                    classification: str = ledger.STRATEGIC) -> List[Placement]:
        """Entries first, exits after — an exit is not queued behind an entry.

        Actually the reverse: exits go FIRST. If the account runs out of buying
        power or the agent run dies mid-batch, the legs we want already resting
        are the ones that reduce risk.
        """
        ordered = sorted(legs, key=lambda l: 0 if l.is_exit else 1)
        return [self.place(l, plan_id, classification) for l in ordered]

    def queue_long_close_batch(self, legs: Sequence[gate.Leg], plan_id: str,
                               valid_until: dt.datetime) -> List[Placement]:
        if not isinstance(self.t, broker.EnvelopeTransport):
            raise gate.GateError("parallel closes require the paper envelope transport")
        acc = self.pol["account"]
        if (acc["acc_id"], acc["market_id"]) != ("5829933", 100):
            raise gate.GateError("parallel closes are paper-US only")
        if ledger._now_sgt() >= valid_until:
            raise gate.GateError("close batch has expired")
        if any(r["tool"] in (broker.ORDER_TOOL, broker.CANCEL_TOOL) for r in self.t.pending()):
            raise gate.GateError("resolve outstanding paper writes before queuing closes")
        symbols = {leg.symbol for leg in legs}
        if len(symbols) != len(legs) or any(
            not leg.is_exit or leg.side != SELL or leg.setup != "close"
            or not broker.is_option_symbol(leg.symbol)
            or type(leg.qty) is not int or leg.qty < 1
            for leg in legs
        ):
            raise gate.GateError("expected distinct, sized sell-to-close option legs")

        # Queueing the first write invalidates the account replies shared by all legs.
        self.t.expire_reads()
        positions = self.t.positions()
        locked = {broker.row_symbol(o) for o in self.live_orders()}
        for intent in self.log.all_intents():
            terminal = self.log.already_terminal(intent["intent_id"])
            if (intent["plan_id"] == plan_id or terminal is None
                    or terminal["state"] == "UNKNOWN_RESULT"):
                locked.add(broker.row_symbol(intent["payload"]))

        batch = []
        for leg in legs:
            rows = [p for p in positions if broker.row_symbol(p) == leg.symbol]
            if leg.symbol in locked or len(rows) != 1 or not (
                float(rows[0].get("qty") or 0) >= float(rows[0].get("qty_avbl") or 0) >= leg.qty
            ):
                continue
            payload = self.payload_for(leg, plan_id, ledger.STRATEGIC)
            broker.guard_request(broker.ORDER_TOOL, payload, self.pol)
            batch.append((leg, payload))

        placements = []
        for leg, payload in batch:
            if ledger._now_sgt() >= valid_until:
                break
            iid = self.log.write_intent(payload, plan_id, ledger.STRATEGIC)
            placements.append(self._send(iid, payload, leg, 0))
        return placements

    # ------------------------------------------------------------------ cancel
    def cancel(self, order_id: str, plan_id: str = "") -> bool:
        acc = self.pol["account"]
        payload = {"acc_id": acc["acc_id"], "market": acc["market_id"],
                   "order_id": str(order_id)}
        iid = ledger.intent_id({"cancel": payload, "plan": plan_id})
        try:
            broker.check_ok(self.t.call(broker.CANCEL_TOOL, payload, iid))
        except broker.AwaitingExecution:
            return False
        except broker.BrokerError as exc:
            ledger.log_reject([{"order_id": order_id}], [str(exc)], plan_id)
            return False
        return True

    def cancel_all(self, plan_id: str = "") -> List[str]:
        return [str(o.get("order_id")) for o in self.live_orders()
                if self.cancel(str(o.get("order_id")), plan_id)]

    # ------------------------------------------------------------- exit ladder
    def position_qty(self, symbol: str) -> Tuple[float, float]:
        """(qty, qty_avbl). qty_avbl < qty means a resting order owns the shares."""
        for p in self.t.positions():
            if broker.row_symbol(p) == symbol:
                return (abs(float(p.get("qty", 0) or 0)),
                        abs(float(p.get("qty_avbl", p.get("qty", 0)) or 0)))
        return 0.0, 0.0

    def rung_price(self, trigger: float, side: int, atr_pct: float, rung: int,
                   symbol: Optional[str] = None) -> float:
        """Limit price for rung `rung` (1-based), widening away from the trigger.

        A sell stop is placed BELOW the trigger so it is marketable; the widening
        is what gets it filled in a fast tape. The protection bound is what stops
        "widening" from becoming "sold it 4% low", because no market order exists
        to fall back on (T-2).
        """
        st = self.pol["stop_execution"]
        if symbol is not None and broker.is_option_symbol(symbol):
            # Not the equity ladder. A contract's touch is a percentage away, so a
            # 0.15% first attempt would rest inside the book and the 0.5% protection
            # bound would forbid pricing it through — the flatten lever would then
            # report an order placed and never a position closed, which is the worst
            # possible failure for the one command a human is meant to be able to run.
            off = (float(self.pol["options"]["exit_offset_pct"]) / 100.0
                   * max(1, int(rung)))
            return trigger * (1 - off) if side == SELL else trigger * (1 + off)
        expr = st["leg_1_offset"] if rung <= 1 else st["escalation_offset"]
        off = _parse_offset(expr, atr_pct)
        if rung > 1:
            off = off * rung          # cumulative widening per escalation rung
        price = trigger * (1 - off) if side == SELL else trigger * (1 + off)
        if rung == 1:
            # The key is named leg_1_protection_price_pct, and it has to mean that:
            # rung 1 is the first attempt, inside the touch, and the bound keeps a
            # fast tape from filling us far through the trigger. Applying it to the
            # escalation rungs as well would cap the whole ladder at 0.5% and make
            # rungs 2-3 identical — the ceiling would be decoration, and the real
            # loss bound would silently become "whatever the trigger plus 0.5%".
            prot = float(st["leg_1_protection_price_pct"]) / 100.0
            bound = trigger * (1 - prot) if side == SELL else trigger * (1 + prot)
            if price < bound if side == SELL else price > bound:
                price = bound
        return price

    def step_exit(self, symbol: str, side: int, trigger: float, atr_pct: float,
                  rung: int, plan_id: str,
                  classification: str = ledger.STRATEGIC) -> Placement:
        """Cancel-first, verify, then place one widened exit limit.

        The verify is the whole point (T-9): placing rung 2 while rung 1 still
        rests would either be rejected for insufficient `qty_avbl` — leaving us
        with a stop that looks armed and is not — or, worse, sit alongside it.
        """
        st = self.pol["stop_execution"]
        if not st["step_0_cancel_first"]:
            raise gate.GateError("stop ladder requires cancel-first; the policy says "
                                 "otherwise and that combination is unsupported")
        resting = [o for o in self.live_orders()
                   if broker.row_symbol(o) == symbol
                   and int(o.get("order_side", o.get("side", -1))) == int(side)]
        for o in resting:
            if not self.cancel(str(o.get("order_id")), plan_id):
                return Placement("", symbol, side, 0, 0.0, "AWAITING_AGENT",
                                 note="cancel of %s queued; rung %d not placed"
                                      % (o.get("order_id"), rung), rung=rung)
        qty, avbl = self.position_qty(symbol)
        if qty == 0:
            return Placement("", symbol, side, 0, 0.0, "REJECTED",
                             note="no position to exit", rung=rung)
        if avbl < qty:
            # The cancel has not propagated yet (13-16 s measured). Retry later;
            # do NOT re-cancel, and do not place into a locked position.
            return Placement("", symbol, side, int(avbl), 0.0, "AWAITING_AGENT",
                             note="position still locked after cancel (qty %s avbl %s)"
                                  % (qty, avbl), rung=rung)
        price = self.rung_price(trigger, side, atr_pct, rung, symbol=symbol)
        # The guard reads a SELL of a contract as writing a naked option unless the
        # note says CLOSE, so every exit path has to carry the word. It now carries it
        # for equities too: a cash name outside the frozen universe (manual_cash,
        # 2026-11-20) is refused by that same rule unless its exit declares itself,
        # and an exit that cannot be submitted is a stop that does not exist.
        leg = gate.Leg(symbol=symbol, side=side, qty=int(avbl), limit_price=price,
                       atr_pct=atr_pct, price=trigger,
                       setup="exit-rung%d close" % rung if side == SELL
                       else "exit-rung%d" % rung,
                       is_exit=True, reason="synthetic stop rung %d" % rung)
        pl = self.place(leg, plan_id, classification, rung=rung)
        return pl

    def ladder_exhausted(self, rung: int) -> bool:
        return rung >= int(self.pol["stop_execution"]["escalation_max_rungs"])

    # ---------------------------------------------------------------- flatten
    def flatten(self, reason: str, plan_id: str = "",
                atr_pct_by_symbol: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
        """AC-8 / §8: get to flat and stay there. Idempotent by construction.

        FLATTEN_REQUESTED is journaled before the first cancel so a crash
        mid-flatten restarts into "keep flattening", never into "assume flat".
        """
        ledger.set_flatten_state(ledger.FLATTEN_REQUESTED, {"reason": reason,
                                                            "plan_id": plan_id})
        cancelled = self.cancel_all(plan_id)
        out: List[Placement] = []
        stalled: List[str] = []
        for p in self.t.positions():
            sym = broker.row_symbol(p)
            qty = abs(float(p.get("qty", 0) or 0))
            avbl = abs(float(p.get("qty_avbl", p.get("qty", 0)) or 0))
            if qty == 0:
                continue
            if avbl < qty:
                stalled.append("%s locked (%s/%s)" % (sym, avbl, qty))
                continue
            last = float(p.get("nominal_price", p.get("cur_price", 0)) or 0)
            if last <= 0:
                stalled.append("%s has no price to sell against" % sym)
                continue
            atr_pct = float((atr_pct_by_symbol or {}).get(sym, p.get("atr_pct", 0)) or 0.0)
            leg = gate.Leg(symbol=sym, side=SELL, qty=int(avbl),
                           limit_price=self.rung_price(last, SELL, atr_pct, 1,
                                                       symbol=sym),
                           atr_pct=atr_pct, price=last,
                           setup="flatten close",
                           is_exit=True, reason="flatten: %s" % reason)
            pl = self.place(leg, plan_id or "flatten", ledger.PLUMBING
                            if reason.startswith("plumbing") else ledger.STRATEGIC)
            out.append(pl)
            if pl.state == "AWAITING_AGENT":
                stalled.append("%s queued" % sym)
        return {"state": ledger.flatten_state(), "cancelled": cancelled,
                "placements": [p.as_dict() for p in out], "stalled": stalled,
                "flat": not stalled and not out}

    def confirm_flat(self) -> Tuple[bool, str]:
        ok, note = ledger.confirm_flat(self.t.positions(), self.live_orders(),
                                       self.t.cash(), self.pol)
        if ok:
            ledger.set_flatten_state(ledger.FLAT_CONFIRMED, {"note": note})
        return ok, note
