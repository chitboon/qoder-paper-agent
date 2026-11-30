"""A stand-in broker that replays the behaviours we MEASURED, for failure tests.

This file is evidence about our code, not about Moomoo. Every quirk it imitates is
one that §15.5/§15.7 recorded from the real paper endpoint, and each is cited at
its definition. The point of building it is AC-14: the paths that must work are
the ones where the platform says no, and there are only seven trading sessions
left — a cancel-race or a locked-position bug discovered live on Nov 25 is not a
test failure, it is a lost night.

Emulated, because each one changed a design decision:
  * limit-only: `order_type 3` -> ret_code -5, with or without a price (T-2)
  * `acc_id` for the US sim account is the 64-bit id, market 2 -> 301000/301010 (G-2)
  * 13-16 s between a call and the state it causes (F2)
  * a resting SELL reserves the whole position: qty 5, qty_avbl 0 (T-9)
  * an unfilled, cancelled order costs nothing (T-10 / F3)
  * the per-order fee appears ONLY in `balance`, never in fills or positions (F3)
  * order status lags the fill ledger, so confirmation must come from positions
    (F7)
  * no client order id — the only join key is (symbol, side, qty, price) (F6)
"""

from __future__ import annotations

import copy
import datetime as dt
from typing import Any, Dict, List, Optional

from agent import broker, tz

LATENCY_SECONDS = 14.0                # measured 13-16 s
START_NAV = 99994.90
FEE_USD = 1.00                        # measured 0.99-1.00 per order


class Event:
    def __init__(self, at: dt.datetime, kind: str, **kw: Any) -> None:
        self.at, self.kind, self.kw = at, kind, kw


def _on_wire(rows) -> List[Dict[str, Any]]:
    """Account rows as the platform answers them: symbol prefix stripped.

    Measured 2026-11-19 on order 3385842 — submitted `US.NVDA261218P130000`, the
    history list stored `NVDA261218P130000` (and `US.IWM` as `IWM`). This applies at
    the reply boundary, not to the fake's own state, because the account still has to
    find the position when a fill reduces it. A fixture that strips internally instead
    fails for the wrong reason, and a fixture that never strips at all flatters the
    code: it makes every `==` symbol match look right whatever the platform answers.
    Stripping is the safe direction either way, since `broker.row_symbol` accepts both
    forms — if the position list turns out to keep the prefix, these tests still hold.
    """
    out = []
    for row in rows:
        row = copy.deepcopy(row)
        if row.get("code"):
            row["code"] = str(row["code"]).split(".", 1)[-1]
        out.append(row)
    return out


class FakeBroker(broker.Transport):
    """An in-memory paper account with the measured latency and rejections."""

    def __init__(self, policy: Dict[str, Any], now: Optional[dt.datetime] = None,
                 acc_id: Optional[str] = None, latency: float = LATENCY_SECONDS) -> None:
        self.pol = self.policy = policy
        self.now = now or dt.datetime(2026, 11, 19, 23, 0, tzinfo=tz.SGT)
        self.acc_id = acc_id if acc_id is not None else policy["account"]["acc_id"]
        self.latency = latency
        self.positions_raw: List[Dict[str, Any]] = []
        self.orders_raw: List[Dict[str, Any]] = []
        self.fills: List[Dict[str, Any]] = []
        self.events: List[Event] = []
        self.calls: List[Dict[str, Any]] = []
        self.rejected: List[Dict[str, Any]] = []
        self._next_id = 1000
        self.balance = START_NAV
        self.hold = 0.0
        self.long_mv = 0.0
        self.short_mv = 0.0
        self.last_price: Dict[str, float] = {}
        self.partial_fill_qty: Optional[int] = None    # T-3 is unmeasured; test both
        self.auto_fill = True
        self.klines: Dict[str, List[Dict[str, Any]]] = {}   # seeded bars per symbol
        self.kline_symbols_seen: List[str] = []
        self.calendar: Dict[str, List[Dict[str, Any]]] = {}  # events per yyyyMMdd
        self.break_reconciliation = False          # test hook: bad account math
        self.drop_next_reply = False                   # emulate a lost/timeout reply

    # ------------------------------------------------------------------ clock
    def advance(self, seconds: float) -> None:
        """Move time and apply whatever the latency has now made visible."""
        target = self.now + dt.timedelta(seconds=seconds)
        while True:
            due = [e for e in self.events if e.at <= target]
            if not due:
                break
            self.events.remove(min(due, key=lambda e: e.at))
            e = min(due, key=lambda x: x.at)
            self.now = e.at
            getattr(self, "_do_" + e.kind)(**e.kw)
        self.now = target

    # -------------------------------------------------------------- transport
    def pending(self) -> List[Dict[str, Any]]:
        """Nothing is ever queued here: the fake answers each call inline, which
        is the one way it is unlike the envelope transport a script really runs
        against. `scripts/*.py` print their queued request ids from this, so it
        has to exist rather than be reached only on the file-handoff path."""
        return []

    def call(self, tool: str, args: Dict[str, Any],
             intent_id: Optional[str] = None) -> Dict[str, Any]:
        # The real Transport refuses a bad request *before* it goes on the wire
        # (broker.Transport.call). The fake skipping this made the local guard
        # untestable through `place`, which is how the 2026-11-20 stop arm was
        # submitted with a note the real endpoint would have refused.
        broker.guard_request(tool, args, self.policy)
        self.calls.append({"tool": tool, "args": copy.deepcopy(args),
                           "intent_id": intent_id, "at": self.now.isoformat()})
        if tool == broker.ORDER_TOOL:
            return self._order(args)
        if tool == broker.CANCEL_TOOL:
            return self._cancel(args)
        if tool == broker.CASH_TOOL:
            return self._cash()
        if tool == broker.POSITIONS_TOOL:
            return {"data": _on_wire(self.positions_raw)}
        if tool == broker.ORDERS_TOOL:
            return {"data": _on_wire(self.orders_raw)}
        if tool == broker.KLINE_TOOL:
            return self._kline(args)
        if tool == broker.CALENDAR_TOOL:
            return self._calendar(args)
        if tool == broker.ACCOUNTS_TOOL:
            # Measured shape of sim_trade_account_list (2026-11-19): data.accounts[],
            # seven sim accounts, ours the only account_type 2. No card number
            # anywhere — that is the whole reason the G-1 probe moved here.
            return {"ret_code": 0, "data": {"accounts": [
                {"account_id": "5824836", "account_title": "US Margin Account [Paper Trading]",
                 "account_type": 1, "broker_id": 0, "intra_account_id": 0, "market_id": 100},
                {"account_id": "5824838", "account_title": "HK Stock Paper Trading",
                 "account_type": 1, "broker_id": 0, "intra_account_id": 0, "market_id": 1},
                {"account_id": str(self.acc_id),
                 "account_title": "Moomoo x Qoder AI Paper Trading Agent Challenge",
                 "account_type": 2, "broker_id": 0, "intra_account_id": 0,
                 "market_id": 100}]}}
        raise AssertionError("control plane asked for unknown tool %s" % tool)

    def _payload(self, tool: str, args: Dict[str, Any]) -> Any:
        reply = self.call(tool, args)
        broker.check_ok(reply)
        return reply.get("data", reply)

    # ------------------------------------------------------------------- bars
    def seed_klines(self, symbol: str, rows: List[Dict[str, Any]]) -> None:
        """Install an exact bar series, for a test that asserts an ATR number."""
        self.klines[symbol] = rows

    def kline_rows(self, symbol: str, n: int = 60) -> List[Dict[str, Any]]:
        """The series this fake would serve, without counting as a transport call —
        a fixture that seeds `journal/bars/` must not show up in `fake.calls`."""
        return copy.deepcopy(self.klines.get(symbol) or self._default_kline(symbol, n))

    def _kline(self, args: Dict[str, Any]) -> Dict[str, Any]:
        sym = str(args.get("symbol"))
        num = int(args.get("num", 60))
        self.kline_symbols_seen.append(sym)
        rows = self.klines.get(sym)
        if rows is None:
            rows = self._default_kline(sym, max(num, 60))
        return {"ret_code": 0, "ret_msg": "success",
                "data": {"kline_list": copy.deepcopy(rows[-num:])}}

    # --------------------------------------------------------------- calendar
    def seed_calendar(self, date: str, rows: List[Dict[str, Any]]) -> None:
        """Install an exact reply for one yyyyMMdd date."""
        self.calendar[date] = rows

    def _calendar(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """A reply in the shape the tool was MEASURED in, on 2026-11-20.

        The envelope asked for the five sessions still ahead and got `data` as a flat
        list of event rows — not the `data.list` nesting this fake used to model from
        the documentation, and not what PX-6's field list assumed. Two other claims
        died with it: `unique_id` came back null on every row, so the dedup key is the
        hash branch rather than the platform's id, and `country`/`currency` carry full
        names ("United States") where the docs imply codes ("US"). `event_time` is
        epoch seconds, which is the one thing that held.

        Kept as a nested-free list on purpose: `monitor.calendar_rows` searches for a
        list of dicts carrying `event_text` rather than following a hardcoded path, and
        that is what let the measured shape work the first time it was tried.
        """
        day = str(args.get("date"))
        rows = self.calendar.get(day)
        if rows is None:
            rows = [{"unique_id": "ev-%s-1" % day, "event_text": "CPI y/y",
                     "country": "US", "currency": "USD", "star": 3,
                     # Values arrive wearing their unit, as measured; `unit` is a
                     # property of the event, not of one field.
                     "predictive": "2.6%", "previous": "2.5%", "announce": "",
                     "unit": "%",
                     "event_time": int(dt.datetime.strptime(day, "%Y%m%d")
                                       .replace(hour=20, minute=30)
                                       .timestamp())}]
        return {"ret_code": 0, "ret_msg": "success",
                "data": copy.deepcopy(rows),
                "pagination": {"has_more": False, "next_key": "-1"}}

    def _default_kline(self, sym: str, n: int) -> List[Dict[str, Any]]:
        """A flat-but-oscillating series with a 2% daily range, so ATR% comes out
        near 2.0 for any symbol nobody seeded. Deliberately NOT the candidate's
        1.9: a test that reads a measured ATR must not pass because the fixture
        echoed the input."""
        base = float(self.last_price.get(sym, 100.0))
        day0 = dt.date(2026, 8, 1)
        rows = []
        for i in range(n):
            close = round(base * (1 + 0.002 * ((i % 5) - 2)), 4)
            rows.append({"code": sym,
                "date": int((day0 + dt.timedelta(days=i)).strftime("%Y%m%d")),
                "time_key": 1785542400000 + i * 86400000,
                "open_price": close, "high_price": round(close * 1.01, 4),
                "low_price": round(close * 0.99, 4), "close_price": close,
                "volume": 1000000})
        return rows

    def _fail(self, code: int, msg: str) -> Dict[str, Any]:
        self.rejected.append({"ret_code": code, "ret_msg": msg})
        return {"ret_code": code, "ret_msg": msg}

    # ----------------------------------------------------------------- orders
    def _order(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if int(args.get("market", -1)) != 100:
            return self._fail(301000, "illegal market")
        if int(args.get("order_type", -1)) == broker.MARKET_ORDER_TYPE:
            return self._fail(-5, "order_type not support")     # T-2, measured
        oid = str(self._next_id)
        self._next_id += 1
        side, qty = int(args["order_side"]), int(args["qty"])
        price = float(args["price"])
        sym = args["symbol"]
        self.orders_raw.append({"order_id": oid, "code": sym, "order_side": side,
                                "qty": qty, "price": price, "order_status": 2,  # submitted
                                "text": args.get("text", ""),
                                "create_time": self.now.isoformat()})
        if side == broker.SIDE_SELL:
            # T-9: a resting sell reserves the position, not cash.
            for p in self.positions_raw:
                if p["code"] == sym:
                    p["qty_avbl"] = 0
        else:
            # Measured (id1/id2 in journal/fixtures): a resting buy MOVES cash out of
            # `balance` into `hold`, and hold is notional + the estimated commission
            # (5 x 50.19 = 250.95 against hold 250.99). NAV does not move.
            reserve = round(qty * price + FEE_USD, 2)
            self.balance = round(self.balance - reserve, 2)
            self.hold = round(self.hold + reserve, 2)
            self._order_row(oid)["_reserve"] = reserve
        if self.drop_next_reply:
            self.drop_next_reply = False
            raise broker.BrokerError("connection reset after submit")
        if self.auto_fill:
            self.events.append(Event(self.now + dt.timedelta(seconds=self.latency),
                                     "fill", oid=oid, sym=sym, side=side, qty=qty,
                                     price=price))
        return {"ret_code": 0, "order_id": oid}

    def force_fill(self, oid: str) -> None:
        """Fill an order now — used by the tests that need an order to stay alive
        through a cancel round trip, which `auto_fill` cannot express."""
        o = self._order_row(str(oid))
        self._do_fill(o["order_id"], o["code"], o["order_side"], o["qty"],
                      float(o["price"]))

    def _do_fill(self, oid: str, sym: str, side: int, qty: int, price: float) -> None:
        o = self._order_row(oid)
        if o is None or o["order_status"] == 9:          # cancelled before it filled
            return
        if o.get("did_fill"):
            return
        o["did_fill"] = True
        filled = qty if self.partial_fill_qty is None else min(qty, self.partial_fill_qty)
        px = self.last_price.get(sym, price)
        cash = filled * px
        fee = FEE_USD
        o = self._order_row(oid)
        if side == broker.SIDE_BUY:
            reserve = float(o.get("_reserve", cash + fee))
            self.hold = round(max(0.0, self.hold - reserve), 2)
            self.balance = round(self.balance + reserve - cash - fee, 2)
            self._add_position(sym, filled, px)
        else:
            self.balance = round(self.balance + cash - fee, 2)
            self._reduce_position(sym, filled)
        o["order_status"] = 5 if filled == qty else 4        # 5 completed / 4 partial
        o["filled_qty"] = filled
        self.fills.append({"order_id": oid, "code": sym, "side": side,
                           "qty": filled, "price": px,
                           "timestamp": self.now.isoformat()})
        # F3: the fee is deliberately absent from the fill record above.

    def _add_position(self, sym: str, qty: int, px: float) -> None:
        for p in self.positions_raw:
            if p["code"] == sym:
                p["qty"] = int(p["qty"]) + qty
                p["qty_avbl"] = int(p["qty"])
                p["nominal_price"] = px
                break
        else:
            self.positions_raw.append({"code": sym, "qty": qty, "qty_avbl": qty,
                                       "nominal_price": px, "cur_price": px})
        self.long_mv = round(sum(abs(float(p["qty"])) * float(p["nominal_price"])
                                 for p in self.positions_raw), 2)

    def _reduce_position(self, sym: str, qty: int) -> None:
        for p in list(self.positions_raw):
            if p["code"] == sym:
                p["qty"] = int(p["qty"]) - qty
                p["qty_avbl"] = p["qty"]
                if p["qty"] <= 0:
                    self.positions_raw.remove(p)
        self.long_mv = round(sum(abs(float(p["qty"])) * float(p["nominal_price"])
                                 for p in self.positions_raw), 2)

    def _order_row(self, oid: str) -> Optional[Dict[str, Any]]:
        for o in self.orders_raw:
            if o["order_id"] == oid:
                return o
        return None

    def _cancel(self, args: Dict[str, Any]) -> Dict[str, Any]:
        o = self._order_row(str(args["order_id"]))
        if o is None:
            return self._fail(301020, "unknown order_id")
        oid, sym, side = o["order_id"], o["code"], o["order_side"]
        self.events.append(Event(self.now + dt.timedelta(seconds=self.latency),
                                 "cancelled", oid=oid, sym=sym))
        return {"ret_code": 0, "data": True}

    def _do_cancelled(self, oid: str, sym: str) -> None:
        """T-10 + F2: the unlock is not instantaneous, and an unfilled cancel is free."""
        o = self._order_row(oid)
        if o is None or o["order_status"] not in (1, 2, 4):
            return                    # already filled or already gone: nothing to release
        if int(o["order_side"]) == broker.SIDE_BUY:
            reserve = float(o.get("_reserve", 0))
            self.balance = round(self.balance + reserve, 2)
            self.hold = round(max(0.0, self.hold - reserve), 2)
        o["order_status"] = 9                                  # 9 cancelled
        for p in self.positions_raw:
            if p["code"] == sym:
                p["qty_avbl"] = p["qty"]

    # ------------------------------------------------------------------- cash
    def _cash(self) -> Dict[str, Any]:
        total = round(self.balance + self.hold + self.long_mv - abs(self.short_mv), 2)
        if self.break_reconciliation:
            total = round(total + 500.0, 2)
        return {"ret_code": 0, "data": {
            "balance": "%.2f" % self.balance, "hold": "%.2f" % self.hold,
            "long_mv": "%.2f" % self.long_mv, "short_mv": "%.2f" % self.short_mv,
            "total_asset": "%.2f" % total,
            # 2 x balance, measured against the real account three times (flat,
            # resting, and holding a long). The old `balance + total_asset` mirrored
            # what identity.py asserted instead of what Moomoo returns, so the two
            # agreed only while the book was flat -- see identity.py identity 2.
            "max_power_long": "%.2f" % (2.0 * self.balance)}}

    # ------------------------------------------------------------- test hooks
    def mark(self, sym: str, price: float) -> None:
        """Move the tape, re-marking NAV like the live marks the API does (T-1)."""
        self.last_price[sym] = price
        for p in self.positions_raw:
            if p["code"] == sym:
                p["nominal_price"] = price
                p["cur_price"] = price
        self.long_mv = round(sum(abs(float(p["qty"])) * float(p["nominal_price"])
                                 for p in self.positions_raw), 2)

    def seed_position(self, sym: str, qty: int, price: float) -> None:
        self.last_price.setdefault(sym, price)
        self.positions_raw.append({"code": sym, "qty": qty, "qty_avbl": qty,
                                   "nominal_price": price, "cur_price": price})
        self.long_mv = round(sum(abs(float(p["qty"])) * float(p["nominal_price"])
                                 for p in self.positions_raw), 2)
        self.balance = round(START_NAV - qty * price, 2)

    def external_fill(self, rec: Dict[str, Any]) -> None:
        """An order somebody else placed — the unexplained-action test."""
        self.orders_raw.append(rec)


def make_executor(policy: Dict[str, Any], now: Optional[dt.datetime] = None,
                  tmpdir: Optional[str] = None, **kw: Any):
    """(Executor, FakeBroker) wired to throwaway journal paths."""
    import os
    import tempfile

    from agent import executor as ex_mod
    from agent import ledger as led

    d = tmpdir or tempfile.mkdtemp(prefix="qoder-fake-")
    led.INTENTS_FILE = os.path.join(d, "intents.jsonl")
    led.INTENT_TERMINAL_FILE = os.path.join(d, "intent_terminal.json")
    led.CASH_FILE = os.path.join(d, "cash.jsonl")
    led.FILLS_FILE = os.path.join(d, "fills.jsonl")
    led.REJECTS_FILE = os.path.join(d, "rejects.jsonl")
    led.BREAKER_FILE = os.path.join(d, "breakers.jsonl")
    led.ACKS_FILE = os.path.join(d, "acks.jsonl")
    led.HEARTBEAT_FILE = os.path.join(d, "heartbeat.json")
    led.FLATTEN_FILE = os.path.join(d, "flatten.json")
    led.PLANS_FILE = os.path.join(d, "plans.jsonl")
    led.POSITION_SNAPSHOT_FILE = os.path.join(d, "positions.json")
    led.POSITION_HISTORY_FILE = os.path.join(d, "position_history.jsonl")
    led.ATTENDANCE_FILE = os.path.join(d, "attendance.json")
    led.ATTENDANCE_LOG = os.path.join(d, "attendance.jsonl")
    led.BARS_DIR = os.path.join(d, "bars")     # `plan` measures ATR from here, and a
                                               # test must not size from the repo's
                                               # bars nor write into the real journal
    from agent import monitor as mon
    mon._j = lambda name: os.path.join(d, name)      # journal goes to the tmp dir
    fake = FakeBroker(policy, now=now, **kw)
    log = led.IntentLog(led.INTENTS_FILE, led.INTENT_TERMINAL_FILE)
    return ex_mod.Executor(fake, policy, log=log), fake, d
