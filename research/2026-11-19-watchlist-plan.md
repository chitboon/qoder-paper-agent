# Watchlist research and plan — night of 2026-11-19, for the Nov 20 session

Written at 23:10 SGT by the controlling Desktop session, not by the nightly radar.
Sources, in order of authority: the broker's own daily bars through 2026-11-18
(`journal/bars/*.json`, fetched by the 21:15 seal pass), ATR recomputed with the
gate's own `wilder_atr_pct(rows, 14)`, live account reads journaled at 23:00-23:02
SGT, and public newswires for the catalyst dates.

This is a proposal. Nothing here is sealed, nothing here sizes anything, and the
21:15 seal owns `plan/candidates.json` — this file sits in `research/` on purpose.

---

## 1. Why nothing traded tonight was not the radar

Every pass since 21:15 logged `unverified_nav` and `quiescent: false`. The account is
flat and finished: `sim_trade_position_list` returns `[]`, `hold = 0`, and all nine
rows in the order history are terminal (`5` unfilled, `4` filled-and-complete). The
reproduction from the reply the transport itself journaled:

```
_rows({"orders": [9 terminal rows]}) -> [{'orders': [...]}]   # one "row"
order_status(that) -> None
is_quiescent -> False
```

`agent/broker.py` unwrapped `data / list / rows / positions / order_list` but not
`orders`, so the *envelope* was handed to `identity.is_quiescent()` as one order whose
status could not be read. Identity's rule for an unreadable status is "not settled" —
correct and deliberate — so the account was declared permanently mid-flight. The
consequence is total: non-quiescent ⇒ `max_power_long` inexpressible ⇒ `free_bp = None`
⇒ `assert_tradable` raises ⇒ no sizing, no legs, no plan, every night, forever, because
the history endpoint always keeps the day's rows. A candidate file could have been
perfect and still produced nothing.

Fixed in `agent/broker.py` (`ROW_LIST_KEYS` now includes `orders`), and the silent
fallback is now loud: a list nested under an unrecognised name raises instead of
becoming a one-row table. Three regression tests in `TransportRowShapes`; 286 tests OK.
With the parse correct, the buying-power identity is checkable again and holds:
`max_power_long 199,989.80 = balance + NAV`.

Two blockers that are *not* bugs still stand between this and a trade: no attendance
lease, and the 22:30 `HALT_ACK` that only a human can ack (§6).

## 2. Read the caps as arithmetic, not as vocabulary

NAV $99,994.90. Risk per leg `0.5% = $500`; stop distance `1.0 × ATR%`; shares
`floor(min($500/ATR%, 15% NAV) / close)`.

With `shorting_allowed: false`, net equals gross, so the exposure budget is
`net_range_pct[1] = +20%` = **$19,999 for the whole book** — and `gate.py:353`
enforces it per leg. Therefore:

- `max_gross_pct_nav: 80` and `max_concurrent_positions: 4` cannot be reached. One
  leg at the 15% name cap plus one half-size leg fills the book.
- The daily stop budget (`2% = $2,000`) equals four legs at full risk, so a routine
  bad day is a `HALT_NIGHT`. The practical menu is one or two legs.
- `$1/order` against `min_edge_vs_cost_ratio: 10` means a leg has to be worth ~$10 of
  edge before it is interesting; a $1,000 notional minimum already rules out scale.

The honest headline for the demo is that this shell is designed to be flat most
nights, and tonight's flat was over-decided: one reason was real (no admissible
catalyst) and two were mechanical (the parse bug, the missing lease).

## 3. The tape (Nov 18 close, Wilder ATR-14 on 60 broker bars)

| symbol | close | ATR% | 1d | 5d | vs 20d hi | size applied | stop | read |
|---|---|---|---|---|---|---|---|---|
| US.NVDA | 150.96 | 6.43 | -2.9 | -13.1 | -31.4% | 51 sh / $7,699 | 141.25 | waterfall, closed at its 5-day low five days running |
| US.UNH | 349.91 | 4.05 | **-10.2** | -13.2 | -18.0% | 35 sh / $12,247 | 335.75 | two-day regulatory washout, no bounce recorded |
| US.CRS | 271.68 | 6.54 | +0.7 | -10.9 | -17.7% | (outside universe) | — | ADV ~$0.4B/day, below the $500M screen |
| US.GOOGL | 282.44 | 3.46 | +0.8 | -3.8 | -14.8% | 51 sh / $14,404 | 272.68 | basing after the AI de-rate |
| US.XOM | 160.58 | 2.74 | -4.0 | -3.7 | -14.8% | 93 sh / $14,934 | 156.19 | energy broke down this week |
| US.CVX | 205.88 | 2.55 | -4.7 | -3.5 | -12.9% | 72 sh / $14,823 | 200.62 | same |
| US.JPM | 324.11 | 2.28 | -1.8 | -5.6 | -9.9% | 46 sh / $14,909 | 316.74 | drifting, no event |
| US.META | 616.38 | 3.45 | -0.4 | -2.0 | -9.5% | 23 sh / $14,177 | 595.10 | holding up |
| US.MSFT | 508.29 | 2.94 | +0.4 | -2.5 | -9.1% | 29 sh / $14,740 | 493.34 | holding up |
| US.LLY | 1382.75 | 3.14 | -2.3 | -3.8 | -6.3% | (outside universe) | — | the radar can name it, the gate cannot size it |
| US.TSLA | 383.72 | 4.08 | +0.9 | -1.8 | -7.4% | 31 sh / $11,895 | 368.07 | no catalyst inside 48 h |
| US.SPY | 730.20 | 1.54 | -0.3 | -3.9 | -5.9% | 20 sh / $14,604 | 718.92 | **at** its 20-day low (726.79) |
| US.AAPL | 352.45 | 2.18 | +0.2 | -0.9 | -2.3% | 42 sh / $14,803 | 344.77 | the strongest chart on the list |
| US.AMZN | 267.74 | 3.36 | **+3.8** | +0.6 | -2.8% | 55 sh / $14,726 | 258.73 | recovered the whole week in one day |

Ten names in `policy.universe` have never been cached and therefore cannot be sized
at all: `WMT QQQ IWM XLK XLE XLF AVGO AMD NFLX GS`. That list is not cosmetic — WMT is
the only name in this document with a legal trade.

## 4. The catalyst calendar is the whole answer

- **WMT reported this morning.** Q3 FY27 revenue +5.2% to $188.8B, e-commerce +17%, and
  the FY27 outlook was *raised* on Nov 19
  ([mlq.ai](https://mlq.ai/news/walmart-raises-its-full-year-outlook-as-third-quarter-e-commerce-sales-jump-17/));
  the guide it beat was +3.0-3.75% net sales and adj EPS $0.62-0.64
  ([Walmart FY27 Q2 earnings release, 8-K](https://www.sec.gov/Archives/edgar/data/104169/000010416926000145/earningsreleasefy27q2.htm)).
  Dated, in-universe, inside 48 h. This is the only admissible leg of the week.
- **NVDA** — board investigation into Jensen Huang announced Nov 9
  ([CNN](https://edition.cnn.com/2026-11-09/investing/nvidia-stock-huang-investigation),
  [ABC News](https://abcnews.com/Business/nvidia-stock-falls-after-company-opens-probe-ceo/story?id=137970524)),
  sector selloff and "fallout of Nvidia CEO's exit" Nov 12
  ([Reuters](https://www.reuters.com/business/retail-consumer/global-ai-stocks-sink-nvidia-crisis-deepens-sector-selloff-2026-11-12/)),
  $300B of market value gone ([CBS](https://www.cbsnews.com/news/nvidia-jensen-huang-stock-board-investigation-spy/)).
  Three verified catalysts on a name -31% off its high.
- **UNH** — -5.4% Nov 17 on a CMS audit proposal
  ([heygotrade](https://www.heygotrade.com/en/news/unitedhealth-unh-stock-news-november-18-2026/)),
  then -8.4% intraday Nov 18 on the proposed CRUSH rule for Medicare Advantage and
  Medicaid ([Seeking Alpha](https://seekingalpha.com/news/4674301-unitedhealth-group-retreats-8-amid-proposed-medicare-fraud-rule),
  [Trefis](https://www.trefis.com/stock/unh/articles/626290/why-is-unitedhealth-stock-falling/2026-11-18)),
  closing 349.91 ([MarketWatch](https://www.marketwatch.com/investing/stock/unh)).
- **Nov 20 is a macro day, not an earnings day**: revised Q3 GDP and Personal
  Income/Outlays at 08:30 ET ([BEA schedule](https://www.bea.gov/news/schedule)), a
  Fed speaker at 08:25 ET and U. Michigan consumer sentiment at 10:00 ET
  ([MarketWatch calendar](https://www.marketwatch.com/economy-politics/calendar)).
  The watchlist has no reports left after WMT
  ([Yahoo earnings calendar](https://finance.yahoo.com/calendar/earnings/)).

Why that empties the book: `setup_a` (continuation, long) needs a verified catalyst
*and* ≥1.5 ATR of move in the direction of the trade — buying NVDA or UNH here is a
knife-catch against a name at its 5-day low, and buying SPY means buying the 20-day
low. `setup_b` (fade) requires **zero** verified catalysts, and this week every large
move on the list has one — `signals.market_explained_moves_route_to: regime_gate`
says so explicitly. The two names that are technically strong, AAPL (-2.3% off high)
and AMZN (+3.8% on Nov 18), have no dated catalyst, and the 48-hour rule keeps them
out. That is not a bug in the research; it is the shell refusing to pay a fee to hold
a view.

## 5. The plan, in order

1. **WMT, long, one leg** — `research/2026-11-19-candidates.json`. Conditions: entry
   only if it holds above its Nov 18 close and trades in the upper half of the day's
   range; risk $500; stop `1.0 × ATR` from the fill; exit before the Nov 27 half day.
   Two things must happen for it to exist: the seal must run
   `python3 -m agent.cli bars --symbol US.WMT,...` for the ten uncached names (a
   candidate with no measured bars is dropped as *ATR unmeasured*, quietly, into
   `last_decision.json.rejected`), and someone must fix the watchlist mismatch (§6) or
   the radar will never propose WMT again.
2. **Nothing else on equity legs.** Flat nights are the designed output; a forced
   second leg to make the dashboard look busy is the failure mode the rubric punishes.
3. **The put question — yours, not mine to decide.** The policy was amended at 23:05
   to permit long PUTs on in-universe underlyings, premium ≤ $500/order (0.5% NAV),
   expiry ≤ 2026-12-31, `stop_loss: none_available`
   (`policy/risk_policy.yaml`, `options:`). NVDA at -31% with a live investigation and
   UNH down 18% on a named regulatory rule are exactly the two books a defined-risk
   put fits, and they are the only two trades this week's tape actually offers. But
   see §6: **no code reads that block yet**, so tonight the permission is inert. And
   the organisers' T&Cs on derivatives are still not in hand (task #13) — if the rules
   email forbids them, the section should be reverted before it is implemented.
4. **Spend the other five sessions on the 75% that is not returns**: the endpoint
   drills (#11), the credit baseline B₀ (#12), the rules diff (#13), and a brief that
   explains a flat night in one sentence a judge can read.

## 6. Three mismatches sitting in the repo right now

- **Options: permitted by policy, unreachable in code.** `grep` over `gate.py`,
  `executor.py`, `cli.py` finds zero references to `options`, `max_premium_per_order_usd`
  or `contract_type`, and the gate's universe check compares the bare code after the
  last dot — `US.NVDA261218P130000` is not in `universe.stocks`, so every option leg is
  refused as "outside the frozen universe". That is the safe direction by accident, not
  by control. Five of the eight caps in the new block are self-labelled `GATE` —
  written down and not enforced. If options are to be traded this week, that needs its
  own implementation pass, with the premium cap checked *before* the fill and the
  sell-side refused outright (`max_sell_short_qty = 51` says the account will happily
  take a naked short obligation, which is the one thing here that can end the run).
- **The seal hash is now void.** Tonight's seal recorded policy `9e2bbec…`; the amended
  YAML hashes to `cb1bfbd…`. `load_policy(seal=…)` will refuse to revalidate the sealed
  plan, which is AC-11 working as specified: an edit after the seal costs the seal. The
  JSON mirror was regenerated and matches, and 286 tests pass, but tomorrow's 21:15 must
  re-seal against the new bytes — no manual step, it does it itself.
- **The radar's watchlist is not the policy's universe.** The prompt freezes
  `LLY` and `CRS`, which `policy.universe` does not contain, and omits eight names it
  does — including `WMT`, the best setup of the week. As written, the research layer is
  forbidden from proposing the one trade the risk layer would accept, and is invited to
  propose two the gate will refuse. `CRS` additionally fails `min_avg_dollar_volume_usd`
  (measured ADV from the broker's own bars: ~$0.4B against a $500M floor).
- Related, and worth saying out loud at the demo: `min_avg_dollar_volume_usd`,
  `max_spread_bps`, and both `signals.setup_a`/`setup_b` blocks appear **only** in
  `policy.py`'s schema — no code reads them. The gate enforces universe, direction,
  limit offset, minimum notional, per-name/net/gross caps and the budgets. The signal
  definitions are the vocabulary the radar and the human reason with, and are checked
  by neither. A guardrail nothing reads is decoration, which is the exact failure
  `policy.py`'s docstring says it exists to catch — applied here to the signal layer
  rather than the config layer.

## 7. Before the next seal, in this order

1. `python3 -m agent.cli sleephold` — no attendance lease means `execute` refuses every
   entry, and it is human-only by design.
2. `python3 -m agent.cli ack --kind halt --note "..."` — the 22:30 `HALT_ACK` is
   entry-blocking until a human acks it.
3. Confirm quiescence is fixed: `python3 -m agent.cli state` should report
   `quiescent: true` and a real `free_bp` (it queues a broker read, so answer the
   envelope or run it inside a pass).
4. Fix the radar watchlist (§6) and the blind-radar question (#18) before 21:15 — a
   local 20:30 research pass would have broker auth, which the cloud session measured
   as HTTP 401, and would give the gate levels instead of nulls.
5. Decide the options question: implement `options:` enforcement, or revert the
   amendment pending the rules email.

## 8. What would change this plan

- WMT gapping up at the open with the level above its Nov 18 close: the leg becomes
  admissible at size and the seal needs its bars measured, or it drops silently.
- A fresh dated catalyst on a name in a technical uptrend (AAPL, AMZN, MSFT, META) —
  that is the combination this shell is actually built for, and it has not appeared.
- The rules email arriving with derivatives permitted: §5.3 becomes a real design
  task rather than a question, and NVDA/UNH stop being no-trades.
