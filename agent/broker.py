"""The only door to the broker, and the last place a bad request can be stopped.

Why this is a file-envelope transport and not an HTTP client (PRD §5.6B,
architecture correction under `credits.monitoring_transport`): on this machine
the trading API is reachable ONLY through the hosted MCP, and the only thing that
may call an MCP tool is an agent run. So the Python control plane cannot place an
order by itself. It writes a request into `journal/envelope/outbox.jsonl`, an
agent run executes it and writes the raw reply into `inbox/`, and the code picks
the answer up on its next pass.

That inversion is deliberate, and it has one hard consequence the design had to
absorb: a transport that cannot answer is NOT a transport that returns nothing.
`EnvelopeTransport.call` raises `AwaitingExecution` rather than returning `None`
or a cached quote, because the failure mode of a silent default is sizing on data
that does not exist (round-2 item 4's fail-closed rule).

Guards enforced here, at the boundary rather than only in the gate:

  G-1/G-2   `acc_id` must equal the policy string exactly and `market` must be
            the US margin id, on every request that carries them. A wrong
            `acc_id` is a live-capital order, so this is checked again here even
            though the identity module already asserted it — the second check is
            cheap and the thing it protects is not reversible.
  T-2       `order_type` 3 (market) is refused before sending. The broker's
            business layer rejects it with ret_code -5; sending it anyway does not
            fail safe, it spends an exception run and leaves an exit unfilled.
  G-4       the symbol must be in the frozen universe. The single exception is
            `manual_cash` (2026-11-20): a name on that list may be ordered, but
            only marked as coming from the manual path, only within its dollar
            ceiling, and a sell of it must declare CLOSE so the universe
            exception can never be read as permission to go naked.
  G-32      `text` must carry the statistics class, because that marker in the
            order note is the ONLY way to tell plumbing from strategy later —
            the account itself shows nothing.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import identity, ledger, tz

ORDER_TOOL = "sim_trade_input_order"
CANCEL_TOOL = "sim_trade_cancel_order"
CASH_TOOL = "sim_trade_cash_info"
POSITIONS_TOOL = "sim_trade_position_list"
ORDERS_TOOL = "sim_trade_history_order_list"
ACCOUNTS_TOOL = "sim_trade_account_list"
QUOTE_TOOL = "quote_stock_quote"
KLINE_TOOL = "quote_cur_kline"
# The macro calendar (DASHBOARD.md PX-6). `_hot` takes an explicit yyyyMMdd date and
# returns the platform's own importance weighting; `_search` needs a keyword and has no
# date filter, so it cannot answer "what prints in the next five sessions".
CALENDAR_TOOL = "quote_economic_calendar_hot"

READ_TOOLS = (CASH_TOOL, POSITIONS_TOOL, ORDERS_TOOL, ACCOUNTS_TOOL, QUOTE_TOOL,
              KLINE_TOOL, CALENDAR_TOOL)

ENVELOPE_DIR = os.path.join(ledger.JOURNAL_DIR, "envelope")
OUTBOX_FILE = os.path.join(ENVELOPE_DIR, "outbox.jsonl")
INBOX_DIR = os.path.join(ENVELOPE_DIR, "inbox")

LIMIT_ORDER_TYPE = 1
MARKET_ORDER_TYPE = 3          # exists in the schema, refused by the business layer

# The note token that proves a non-universe cash order came from scripts/cash_leg.py
# rather than from a plan. It is a constant, not a string in two files, because a
# drifted copy would make the guard refuse the very path it was written to allow.
MANUAL_CASH_MARKER = "manual-cash"

SIDE_BUY, SIDE_SELL = 1, 2
# 1 = regular hours only. 2 would let a fill happen in pre-market, when the
# sentinel's quote freshness and our own spread assumptions are both worst.
INTRADAY_ONLY = 1

# An equity code is bare and short; an option contract code is the underlying, the
# YYMMDD expiry, the P/C flag and the strike scaled by 1000 (measured: the 2026-12-18
# $130 NVDA put is US.NVDA261218P130000, quoted 1.31). The two are mutually
# exclusive because the equity pattern caps the bare symbol at 15 characters and
# every real contract code is longer — which is exactly why the equity regex alone
# used to refuse options, and why routing an option through it would have been a
# silent no-op rather than a check.
EQUITY_CODE = re.compile(r"US\.[A-Z][A-Z0-9.]{0,14}\Z")
OPTION_CODE = re.compile(r"US\.([A-Z][A-Z0-9.]{0,9}?)(\d{6})([CP])(\d{3,9})\Z")

# The one `options.direction` value that admits a sell-to-open, and the constant the
# guard compares against. Spelled here rather than as a bare string in the check so a
# policy typo produces "direction is X, requires long_or_cash_secured_short" instead of
# a refusal whose reason is a lie.
SHORT_OPEN_DIRECTION = "long_or_cash_secured_short"


class BrokerError(Exception):
    """Something the broker said no to, or a reply we cannot trust."""


class RequestRefused(Exception):
    """Refused locally, before sending. Nothing reached the broker, so there is
    nothing to reconcile and no exception run was spent."""


class AwaitingExecution(BrokerError):
    """The agent has not executed this request yet. Callers must stop, not guess."""

    def __init__(self, req_id: str, tool: str) -> None:
        super().__init__("request %s (%s) is queued and unanswered" % (req_id, tool))
        self.req_id = req_id
        self.tool = tool


def _now() -> dt.datetime:
    return dt.datetime.now(tz.SGT)


# --------------------------------------------------------------------- guards

def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise RequestRefused(msg)


def guard_request(tool: str, args: Dict[str, Any], policy: Dict[str, Any]) -> None:
    """Last-line checks. Every one of these is also enforced upstream; that
    redundancy is the point — upstream is code the model may have steered."""
    acc = policy["account"]
    # The trading surface is a closed set. This is enforced here rather than only
    # in templates/pass_protocol.md because a prompt rule stops working the moment
    # the runner is handed a request that is already sitting in the outbox.
    _require(tool in READ_TOOLS or tool in (ORDER_TOOL, CANCEL_TOOL),
             "G-1/G-15: %s is not an endpoint this control plane may call. The only "
             "permitted surface is sim_trade_* plus quote_*; "
             "account_authorized_trd_accs is refused outright because its payload "
             "carries account card numbers, which may not enter journal/ (PRD §2)"
             % tool)
    if "acc_id" in args:
        _require(isinstance(args["acc_id"], str),
                 "acc_id must be sent as a string (broker id is 64-bit)")
        _require(args["acc_id"] == acc["acc_id"],
                 "G-1: acc_id %r is not the policy paper account %r — refusing to "
                 "address any other account" % (args["acc_id"], acc["acc_id"]))
    if tool in (ORDER_TOOL, CANCEL_TOOL):
        _require(args.get("market") == acc["market_id"],
                 "G-2: market %r is not the policy market %r"
                 % (args.get("market"), acc["market_id"]))
    if tool == ORDER_TOOL:
        _require(args.get("order_type") == LIMIT_ORDER_TYPE,
                 "T-2: only limit orders exist on this endpoint (order_type %r refused)"
                 % args.get("order_type"))
        _require(args.get("order_side") in (SIDE_BUY, SIDE_SELL),
                 "order_side must be 1 (buy) or 2 (sell)")
        sym = str(args.get("symbol", ""))
        opt = OPTION_CODE.fullmatch(sym)
        _require(EQUITY_CODE.fullmatch(sym) is not None or opt is not None,
                 "symbol %r is neither a US.MARKET-form equity code nor a US option "
                 "contract code" % sym)
        qty = str(args.get("qty", ""))
        _require(re.fullmatch(r"\d+", qty) and int(qty) > 0,
                 "qty must be a positive whole-share string, got %r" % qty)
        price = str(args.get("price", ""))
        _require(re.fullmatch(r"\d+\.\d{1,4}|\d+", price) and float(price) > 0,
                 "a limit order must carry a positive price, got %r" % price)
        text = str(args.get("text", ""))
        _require(len(text.encode("utf-8")) <= 100, "order text exceeds 100 bytes")
        _require(any(c in text for c in ledger.CLASSES),
                 "G-32: order text must carry a statistics class (%s) — plumbing "
                 "activity that is unmarked is indistinguishable from a trade"
                 % "/".join(ledger.CLASSES))
        _require("PROBE" not in text.upper() or ledger.PLUMBING in text,
                 "a PROBE-marked order must be classified PLUMBING")
        if opt is None:
            # G-4, with the one exception the operator granted on 2026-11-20. The
            # test moved below the `text` checks because the exception has to read
            # the order note: admitting a non-universe name on the strength of a
            # policy list alone would let a *plan* leg pick it up as soon as the
            # radar mentioned it. Both keys must hold — the name is on the manual
            # list AND the note says manual-cash.
            _guard_cash_symbol(args, policy)
        # Fills outside the regular session are the one thing the sentinel is least
        # able to price: the spread assumption and the quote freshness rule were
        # both measured on the continuous tape.
        _require(int(args.get("order_trade_time_type", INTRADAY_ONLY))
                 == INTRADAY_ONLY,
                 "order_trade_time_type must be %d (regular session only); a "
                 "pre/post-market fill is priced on data nobody is watching"
                 % INTRADAY_ONLY)
        if opt is not None:
            _guard_option_order(opt, args, policy)
    if tool == ACCOUNTS_TOOL:
        # Measured: this endpoint takes no arguments and returns
        # `data.accounts[] = account_id, account_title, account_type, market_id`.
        # It replaced `account_authorized_trd_accs`, whose response carries account
        # card numbers — a payload we may read but must never keep, and under the
        # envelope "never keep" is only true if we never fetch it, because `record`
        # writes the reply to journal/envelope/inbox/ before anything can sanitise it.
        # Being sim-only by definition, membership here is itself the G-1 proof.
        _require(not args,
                 "G-1: %s is an unparameterised list; refusing to send %r"
                 % (tool, sorted(args)))


def is_option_symbol(sym: Any) -> bool:
    """Whether a code is an option contract rather than an equity.

    Called by the exit ladder: an option market is a percentage wide, and pricing an
    exit off the equity tick assumptions leaves a resting limit far inside the book.
    """
    return OPTION_CODE.fullmatch(str(sym or "")) is not None


# The account trades one market, and the codes it returns are bare for it.
ROW_MARKET_PREFIX = "US"


def row_symbol(row: Dict[str, Any]) -> str:
    """A returned row's symbol, in the form this codebase submits and guards.

    Measured, not assumed: `sim_trade_history_order_list` answers `symbol: "IWM"`
    and `"NVDA261218P130000"` for orders we submitted as `US.IWM` and
    `US.NVDA261218P130000` (order 3385842, 2026-11-19). Every read site compared the
    row against the submitted string with `==`, so the account's own resting order was
    invisible to it.

    The two consequences are not symmetric, which is why this is a read-boundary fix
    rather than a helper callers may forget. A missed match in `live_orders()` makes
    the cancel-first rung (G-stop-execution `step_0_cancel_first`) find nothing to
    cancel and submit a *second* exit order. A missed match in `position_qty()` reads
    a held position as flat, and a book that looks flat is one that stops defending.
    """
    sym = str(row.get("code") or row.get("symbol") or "")
    if sym and "." not in sym:
        return "%s.%s" % (ROW_MARKET_PREFIX, sym)
    return sym


def _guard_cash_symbol(args: Dict[str, Any], policy: Dict[str, Any]) -> None:
    """G-4 for a cash leg, plus the one exception the operator granted by name.

    A symbol outside `universe.stocks` is normally an outright refusal, and that is
    still the default: if the policy has no `manual_cash` section, or `enabled` is
    false, or the name is not on the list, nothing here changes. When it *is* on the
    list the guard does not become a pass-through — it applies the two things that
    are true of any single request and need no account state:

      * an OPEN must come from the manual path, proved by `manual-cash` in the order
        note. Without that, a plan leg whose radar happened to name the symbol would
        inherit the exception, and the exception was granted to an awake human, not
        to the nightly model;
      * a CLOSE must say CLOSE, exactly as an option sell must. An unmarked sell of a
        name we do not hold is a naked short, and `sim_trade_max_buy_sell` reported
        `max_sell_short_qty` 1,574 for US.ANT — this account will take it.

    The dollar ceiling is checked here too because it is computable from the request
    alone (qty x limit price). It is a ceiling on the LIMIT notional, so a fill at a
    better price can only come in under it.
    """
    sym = str(args.get("symbol", ""))
    base = sym.split(".", 1)[1].upper()
    if base in identity.universe_symbols(policy):
        return
    mc = policy.get("manual_cash")
    _require(isinstance(mc, dict) and bool(mc.get("enabled")),
             "G-4: %s is outside the frozen universe, and the manual-cash path is "
             "%s. Only names on manual_cash.symbols may be ordered outside the "
             "universe." % (sym, "absent from the policy" if not isinstance(mc, dict)
                            else "switched off"))
    _require(base in [str(s).upper() for s in mc["symbols"]],
             "G-4: %s is outside the frozen universe and not on manual_cash.symbols "
             "%s — the exception is per name, granted on 2026-11-20 for ANT alone, "
             "not a general cash licence" % (sym, mc["symbols"]))
    text = str(args.get("text", "")).upper()
    if int(args.get("order_side", SIDE_BUY)) == SIDE_SELL:
        _require("CLOSE" in text,
                 "a SELL of %s does not say CLOSE in the order text. The universe "
                 "exception was granted for opening one hand-sized leg and for closing "
                 "it; an unmarked sell of a name we do not hold is a naked short, which "
                 "this venue priced at 1,574 shares-worth of capacity" % sym)
        return
    _require(MANUAL_CASH_MARKER.upper() in text,
             "an order in %s must carry %r in the note. The name is allowed outside "
             "the universe ONLY through scripts/cash_leg.py; a plan leg reaching it "
             "would mean the frozen universe had silently stopped being frozen"
             % (sym, MANUAL_CASH_MARKER))
    notional = int(str(args["qty"])) * float(str(args["price"]))
    _require(notional <= float(mc["max_notional_per_order_usd"]) + 1e-9,
             "manual_cash.max_notional_per_order_usd is %s and this leg is %.2f "
             "(%s x %s at its limit). The exception is one hand-sized leg, not an "
             "open bucket" % (mc["max_notional_per_order_usd"], notional,
                              args["qty"], args["price"]))


def _guard_option_order(match, args: Dict[str, Any], policy: Dict[str, Any]) -> None:
    """Every check the last line can make about an option leg without asking the
    account a question.

    The asymmetry this exists to fix: a long put cannot lose more than it cost, so
    the equity machinery (ATR stop distance, gap stress, the two-legged exit ladder)
    has nothing to bite on — and a *short* option, which the account will happily
    let us write, has an obligation the same machinery cannot bound either. So the
    only real controls are which contract, which direction, and how many dollars.
    """
    underlying, ymd, ctype, _strike = match.groups()
    opts = policy.get("options")
    _require(isinstance(opts, dict),
             "no options section in the policy; refusing to guess its caps")
    _require("options" not in [str(x).lower() for x in policy["universe"]["exclusions"]],
             "G-4: universe.exclusions still lists options — this order needs the "
             "amendment that removed it")
    _require(underlying.upper() in identity.universe_symbols(policy),
             "G-4: %s, the underlying of %s, is outside the frozen universe"
             % (underlying, args.get("symbol")))
    # The code carries one letter; the policy carries the whole word. Compare the
    # expanded form, or `contract_type: [PUT]` would refuse every put ever written.
    kind = {"P": "PUT", "C": "CALL"}[ctype.upper()]
    _require(kind in [str(c).upper() for c in opts["contract_type"]],
             "options.contract_type permits %s; %s is not one of them"
             % (list(opts["contract_type"]), kind))
    try:
        expiry = dt.date(int("20" + ymd[:2]), int(ymd[2:4]), int(ymd[4:6]))
    except ValueError:
        raise RequestRefused("option expiry %r is not a calendar date" % ymd)
    _require(expiry <= dt.date.fromisoformat(str(opts["max_expiry"])),
            "G-14: %s expires %s, after options.max_expiry %s — a contract alive "
            "past the window is a mark nothing scores"
            % (args.get("symbol"), expiry, opts["max_expiry"]))
    held = (expiry - _now().date()).days
    _require(held >= int(opts["min_days_to_expiry"]),
             "options.min_days_to_expiry is %s days; %s has %d and would be bought "
             "for its theta alone" % (opts["min_days_to_expiry"],
                                      args.get("symbol"), held))
    # Closing a long put and writing a naked one are both a SELL, so the side alone
    # cannot tell them apart. The order text is the only place the difference can be
    # made legible, and a sell that declares neither is refused.
    text = str(args.get("text", "")).upper()
    closing = "CLOSE" in text
    if int(args["order_side"]) == SIDE_SELL:
        _require(closing or "SHORT" in text,
                 "a SELL of %s says neither CLOSE nor SHORT in the order text. One of "
                 "them is required, because options.direction (%s) and the caps under it "
                 "key off which of the two this is: reducing a held contract is unbounded "
                 "risk coming down, and writing one is an obligation the account measured "
                 "51 contracts of capacity to take on"
                 % (args.get("symbol"), opts["direction"]))
        if not closing:
            _guard_short_open(opts, match, args)
    lot = int(opts["lot_size"])
    if int(args["order_side"]) == SIDE_BUY:
        # The spend cap is a BUY-side rule only. Applying it to a SELL would refuse an
        # exit precisely when the leg had moved furthest against us: closing 20 puts
        # bought at 1.31 costs 20 x 2.71 x 100 = 5,420, more premium than any single
        # order this policy lets anyone open. The flatten path must never be gated on
        # a budget.
        premium = int(str(args["qty"])) * float(str(args["price"])) * lot
        _require(premium <= float(opts["max_premium_per_order_usd"]) + 1e-9,
                 "options.max_premium_per_order_usd is %s; this leg costs %.2f "
                 "(%s contracts x %s x %d). For a long option the premium IS the max "
                 "loss, so this cap is the per-trade risk number, and it is spent "
                 "before the fill rather than after it"
                 % (opts["max_premium_per_order_usd"], premium, args["qty"],
                    args["price"], lot))


def _guard_short_open(opts: Dict[str, Any], match, args: Dict[str, Any]) -> None:
    """Bound a sell-to-open with what a pure function over one request can know.

    The premium is not the exposure, which is the trap this exists for: 1 x UNH 280P
    sold at 1.89 looks like $189 of anything and obligates $28,000. The obligation is
    computable from the contract code alone — strike x lot x qty — so it can be capped
    here, at the last line, with no market data and no account state. What cannot be
    checked from here (aggregate open collateral, the discount against a live print of
    the underlying, open interest) is named in the policy block rather than assumed.

    Only for puts. Widening `contract_type` to admit CALL makes this function reachable
    from a call code, and strike x lot is not a call's obligation — a sold call owes
    shares at the strike into a market that has no ceiling, so the number capped below
    would be a floor on an open-ended loss while reading like a bound on it.
    """
    _require(match.group(3).upper() == "P",
             "a short CALL is refused regardless of the caps below: "
             "options.short_max_collateral_usd bounds a put by the cash needed to take "
             "delivery at the strike, and a call has no such ceiling. contract_type "
             "%s admits CALL for buying and closing, not for writing"
             % list(opts["contract_type"]))
    _require(str(opts["direction"]) == SHORT_OPEN_DIRECTION,
             "options.direction is %r; writing a contract requires %r"
             % (opts["direction"], SHORT_OPEN_DIRECTION))
    qty = int(str(args["qty"]))
    per_order = int(opts["short_contracts_per_order"])
    _require(qty <= per_order,
             "options.short_contracts_per_order is %d; this order writes %d"
             % (per_order, qty))
    strike = int(match.group(4)) / 1000.0
    collateral = strike * int(opts["lot_size"]) * qty
    cap = float(opts["short_max_collateral_usd"])
    _require(collateral <= cap + 1e-9,
             "this leg obligates %.0f USD (strike %.2f x lot %d x %d) against "
             "options.short_max_collateral_usd %.0f. The premium received (%.2f) is not "
             "the exposure, and the cap is the only stop this instrument has — there is "
             "no stop order on it and the synthetic ladder prices off equity ATR"
             % (collateral, strike, int(opts["lot_size"]), qty, cap,
                qty * float(str(args["price"])) * int(opts["lot_size"])))



def order_text(plan_id: str, classification: str, why: str, rung: int = 0) -> str:
    """Build the ≤100-byte note. The class token is what survives into the
    account statement, so it goes first and in the exact ledger spelling."""
    tail = "%s %s" % (plan_id, ("r%d" % rung) if rung else "")
    body = why[:70].replace("\n", " ")
    text = "%s %s %s" % (classification, body, tail)
    while len(text.encode("utf-8")) > 100:
        body = body[:-8]
        text = "%s %s %s" % (classification, body, tail)
    return text


# ------------------------------------------------------------------- transport

class Transport:
    """Interface the executor codes against."""

    def call(self, tool: str, args: Dict[str, Any],
             intent_id: Optional[str] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def has_reply(self, tool: str, args: Dict[str, Any],
                  intent_id: Optional[str] = None) -> bool:
        """Whether an answer to this exact request is already in hand.

        A transport that answers synchronously always has one. The file handoff does
        not, and the difference is what the executor uses to tell "the broker is
        thinking" from "there is nothing waiting, send it"."""
        return True

    # convenience reads, all fail-closed
    def cash(self) -> Dict[str, Any]:
        return self._payload(CASH_TOOL, {"acc_id": self.policy["account"]["acc_id"]})

    def positions(self) -> List[Dict[str, Any]]:
        return self._rows(self._payload(POSITIONS_TOOL,
                                        {"acc_id": self.policy["account"]["acc_id"],
                                         "market": self.policy["account"]["market_id"]}))

    def orders(self) -> List[Dict[str, Any]]:
        return self._rows(self._payload(ORDERS_TOOL,
                                        {"acc_id": self.policy["account"]["acc_id"],
                                         "market": self.policy["account"]["market_id"]}))

    def _payload(self, tool: str, args: Dict[str, Any]) -> Any:
        raise NotImplementedError

    # "orders" is what sim_trade_history_order_list nests its rows under. Omitting
    # it made `is_quiescent()` receive the whole envelope as one row, read no status
    # in it, and declare the account permanently mid-flight — which blocks every new
    # order, because `fail_closed.on_unverified_nav` is exactly "no new orders".
    # A row list that reaches this function under an *unlisted* name now raises
    # rather than becoming a one-row table: an unknown shape is a loud failure,
    # whereas a silently mis-shaped one looks like a state the account is in.
    ROW_LIST_KEYS = ("data", "list", "rows", "positions", "order_list", "orders")

    @staticmethod
    def _rows(data: Any) -> List[Dict[str, Any]]:
        """Brokers return either a list or a {data:[...]} envelope; both are real."""
        if data is None:
            return []
        if isinstance(data, dict):
            for key in Transport.ROW_LIST_KEYS:
                if isinstance(data.get(key), list):
                    return data[key]
            nested = [k for k, v in data.items() if isinstance(v, list)]
            if nested:
                raise BrokerError(
                    "rows payload nests its list under unrecognised key(s) %s; "
                    "add the name to ROW_LIST_KEYS rather than letting one envelope "
                    "masquerade as one row" % nested)
            return [data]
        if isinstance(data, list):
            return data
        raise BrokerError("unreadable rows payload of type %s" % type(data).__name__)


class EnvelopeTransport(Transport):
    """File handoff with an agent-run executor.

    Reads and writes both go through one request/response pair keyed by
    sha256(tool+args+intent). A reply is only accepted once, for writes — so a
    stale answer left in `inbox/` from an earlier night can never authorise a
    second submission of an identical intent.
    """

    def __init__(self, policy: Dict[str, Any], directory: str = ENVELOPE_DIR,
                 now: Optional[dt.datetime] = None) -> None:
        self.policy = policy
        self.dir = directory
        self.outbox = os.path.join(directory, "outbox.jsonl")
        self.inbox = os.path.join(directory, "inbox")
        self._now = now or _now()
        os.makedirs(self.inbox, exist_ok=True)

    def key(self, tool: str, args: Dict[str, Any], iid: Optional[str]) -> str:
        canon = json.dumps({"tool": tool, "args": args, "intent": iid},
                           sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:24]

    def reply_path(self, k: str) -> str:
        return os.path.join(self.inbox, k + ".json")

    def is_answered(self, k: str) -> bool:
        """Whether this request's answer has ever arrived, read or not.

        A write reply is single-use: reading it moves the file to `.consumed`. If
        `pending()` keyed only on the reply path, every consumer of the outbox —
        the wrapper run, `cmd_outbox`, a second drain inside one invocation — would
        see the request come back as unanswered the instant the control plane acted
        on it, and re-execute a submission that already happened. Two orders at the
        broker for one intent is the FR-4 failure, so "answered" covers both files.
        """
        return (os.path.exists(self.reply_path(k))
                or os.path.exists(self.reply_path(k) + ".consumed"))

    def has_reply(self, tool: str, args: Dict[str, Any],
                  intent_id: Optional[str] = None) -> bool:
        return os.path.exists(self.reply_path(self.key(tool, args, intent_id)))

    def reply_age_seconds(self, k: str) -> float:
        """How stale an answer is, measured in the clock this transport writes.

        The stamp inside the reply is the transport's own record of when the broker
        answered, so it is what freshness is defined against; the filesystem mtime
        is only a fallback for a reply written by hand. Keying on mtime alone made
        the two clocks in the system disagree: every component that can be given a
        pinned clock (the CLI, the tests) ages replies against a wall clock it does
        not control, which is how a one-day-old quote still decided a stop.
        """
        path = self.reply_path(k)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                stamp = json.load(fh).get("ts_sgt")
            if stamp:
                return (self._now - dt.datetime.fromisoformat(stamp)).total_seconds()
        except (ValueError, OSError, TypeError):
            pass
        return (self._now - dt.datetime.fromtimestamp(
                os.path.getmtime(path), tz=tz.SGT)).total_seconds()

    def max_read_age_seconds(self) -> float:
        return float(self.policy["credits"]["monitoring_transport"]
                     ["read_reply_max_age_seconds"])

    def expire_reads(self, max_age_seconds: Optional[float] = None) -> int:
        """Drop READ replies older than the policy allows. Returns how many."""
        limit = self.max_read_age_seconds() if max_age_seconds is None \
            else float(max_age_seconds)
        expired = 0
        for k in self.read_reply_keys():
            try:
                if self.reply_age_seconds(k) > limit:
                    os.remove(self.reply_path(k))
                    expired += 1
            except OSError:
                continue
        return expired

    def read_reply_keys(self) -> List[str]:
        keys = []
        for name in sorted(os.listdir(self.inbox)):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.inbox, name), "r", encoding="utf-8") as fh:
                    body = json.load(fh)
            except (ValueError, OSError):
                continue
            if body.get("tool") in READ_TOOLS:
                keys.append(name[:-len(".json")])
        return keys

    def invalidate_reads(self) -> int:
        """Drop cached READ replies so a pass cannot act on a stale account.

        Read replies are reusable *within* a pass — the ladder asks for positions
        more than once — which means the file also survives between passes. A
        sentinel that priced a stop off yesterday's `nominal_price` would be quiet
        and wrong, and the failure looks like a calm night. So every pass starts by
        clearing them: the wrapper run must fetch, and a run that cannot fetch does
        nothing rather than deciding from old data. Write replies are untouched (a
        consumed one stays consumed).
        """
        dropped = 0
        for name in sorted(os.listdir(self.inbox)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(self.inbox, name)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    tool = json.load(fh).get("tool")
            except (ValueError, OSError):
                tool = None
            if tool in READ_TOOLS:
                os.remove(path)
                dropped += 1
        return dropped

    def call(self, tool: str, args: Dict[str, Any],
             intent_id: Optional[str] = None) -> Dict[str, Any]:
        guard_request(tool, args, self.policy)
        k = self.key(tool, args, intent_id)
        path = self.reply_path(k)
        if tool not in READ_TOOLS:
            # Whatever we cached about this account stopped being true the moment
            # we asked to change it, and it is certainly untrue once the broker has
            # answered. Dropping the read replies forces the next invocation to work
            # from a list that contains this order, which is what lets the executor
            # recognise it instead of submitting a second copy.
            self.invalidate_reads()
        if os.path.exists(path):
            if tool not in READ_TOOLS:
                # A write answer is single-use: move it aside FIRST, then read. A
                # crash between the two leaves the reply consumed, which is the
                # safe side — the alternative is a stale confirmation authorising a
                # second submission of an identical intent.
                consumed = path + ".consumed"
                os.replace(path, consumed)
                path = consumed
            with open(path, "r", encoding="utf-8") as fh:
                reply = json.load(fh)
            if not isinstance(reply, dict):
                raise BrokerError("reply %s is not an object" % k)
            if reply.get("tool") != tool:
                raise BrokerError("reply %s is for tool %r, not %r"
                                  % (k, reply.get("tool"), tool))
            if tool == ACCOUNTS_TOOL:
                # G-1 is an assertion about the account *title*, and the title is
                # the field that used to force a sanitise step, so it is checked
                # here — inside the boundary, on the raw rows — and what leaves is
                # the id + market pair. Under the old probe the raw payload also
                # carried card numbers, which is why this branch rebuilds the reply
                # rather than passing it through; with sim_trade_account_list the
                # raw payload is already free of them, and rebuilding is now belt
                # and braces against a future probe that is not.
                data = reply.get("data")
                raw = ((data.get("accounts") if isinstance(data, dict) else data)
                       or reply.get("rows") or [])
                if not isinstance(raw, list):
                    raise BrokerError("%s returned no account list" % tool)
                identity.assert_paper_account(raw, self.policy)
                reply = {"tool": tool, "ret_code": reply.get("ret_code", 0),
                         "rows": identity.sanitise_account_rows(raw)}
            return reply
        self.enqueue(tool, args, intent_id, k)
        raise AwaitingExecution(k, tool)

    def enqueue(self, tool: str, args: Dict[str, Any], iid: Optional[str], k: str) -> None:
        # One unanswered request per key. A pass that asks during its warm-up and
        # then reads for real produces the same key twice, and `pending()` listing
        # both lines makes the runner call one endpoint twice to answer one request.
        if not self.is_answered(k):
            for rec in ledger._read(self.outbox):
                if rec.get("req_id") == k:
                    return
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"req_id": k, "tool": tool, "args": args,
                                 "intent_id": iid, "ts_sgt": self._now.isoformat()},
                                sort_keys=True) + "\n")

    def pending(self) -> List[Dict[str, Any]]:
        """Requests queued and still unanswered — what the wrapper run must execute."""
        out = []
        for rec in ledger._read(self.outbox):
            if not self.is_answered(rec["req_id"]):
                out.append(rec)
        return out

    def _payload(self, tool: str, args: Dict[str, Any]) -> Any:
        reply = self.call(tool, args)
        for key in ("rows", "data", "result", "payload"):
            if key in reply:
                return reply[key]
        return {k: v for k, v in reply.items() if k not in ("tool", "ts_sgt")}

    # -- helper used by the agent wrapper, not by the control plane itself
    def record(self, req_id: str, tool: str, payload: Any) -> str:
        path = os.path.join(self.inbox, req_id + ".json")
        body = {"tool": tool, "ts_sgt": self._now.isoformat()}
        if isinstance(payload, dict):
            body.update(payload)
        else:
            body["data"] = payload
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(body, fh, indent=1, sort_keys=True, default=str)
        os.replace(tmp, path)
        return path


class RefusedByBroker(BrokerError):
    def __init__(self, ret_code: Any, ret_msg: Any) -> None:
        super().__init__("broker refused: ret_code=%s ret_msg=%s" % (ret_code, ret_msg))
        self.ret_code = ret_code
        self.ret_msg = ret_msg


def check_ok(reply: Dict[str, Any]) -> Dict[str, Any]:
    """ret_code 0 means the business layer accepted it; anything else raises.

    Every measured failure (-5 market order, 301000 illegal market, 301010
    wrong-side acc_id) surfaced as a JSON body with HTTP 200. A caller that only
    looked at transport success would have read a rejection as a placement.
    """
    code = reply.get("ret_code", reply.get("code", 0))
    if code not in (0, "0", None):
        raise RefusedByBroker(code, reply.get("ret_msg") or reply.get("msg"))
    return reply
