# Pre-Commitment — Moomoo × Qoder AI Paper Trading Agent

**Committed:** 2026-11-18 22:05 SGT (09:05 ET) · **git:** `47b5505` + this commit
**Rule:** everything below was fixed **before the first strategic fill.**
**Machine-readable twin:** [`policy/risk_policy.yaml`](file:///Users/chitboon/qwen/qoder/policy/risk_policy.yaml) — that file is the source of truth; this document is its human-readable statement. If they ever disagree, the YAML wins and this page is wrong.

---

## 1. What we are committing to, in one paragraph

An event-driven agent that trades **only** when it can cite machine-fetched evidence, sized **only** by a deterministic gate that the language model cannot overrule, held **only** in the US-market challenge account, and **only** inside a risk policy written while the market was closed and the account was flat. Overnight it runs unattended, because the US session is 22:30–05:00 SGT and the author is asleep for it. The product is not "a bot that made money in 7 sessions" — with *n* = 7 that claim would be noise. The product is an auditable decision trail: a morning dashboard that reconciles to the real account balance, a journal that records every rejection with the rule ID that caused it, and a risk policy that was frozen before it could be tuned to fit the results.

## 2. Thesis and regime

- **Market state at commit time, measured not remembered:** SPY −6.0% and QQQ −13.5% from their Oct 6 highs; SPY −4.4% / QQQ −6.5% in the single session of Nov 5; the last two sessions inside the window accelerated (SPY −2.9%, QQQ −3.4%). News flow describes a **hawkish** repricing — hot October CPI, 10Y above 5.29%, December **hike** expectations. [Source: `quote_cur_kline` 40 daily closes + `news_search`, 2026-11-18.]
- **Therefore the design is long/flat with a high cash floor, not structurally long.** A strategy that must be long in a tape like this loses on the denominator even when it is right about a name.
- **The regime gate is two-sided** and driven by **SPY vs its 20-day SMA, slope over 5 sessions**, evaluated at seal and re-tested in-session. It can reduce permitted entries to zero. Zero entries is a designed outcome, not a malfunction.
- **The largest scheduled event in the window (FOMC Minutes, Nov 18 14:00 ET) arrived before any agent existed.** We do not pretend to have predicted anything; we record what the agent *would* have done on Nov 18–19 as shadow output, and first real strategic risk is taken on Nov 20 at 25% size.

## 3. Two setups, and the definitions we froze before seeing results

| | **Setup A — catalyst reaction** | **Setup B — unexplained idiosyncratic move** |
|---|---|---|
| Needs | a **verified** idiosyncratic catalyst inside a **strictly causal** window `[−1 session, decision timestamp]` | a **large** beta-adjusted residual **with zero verified catalysts** |
| Signal | move ≥ 1.5 ATR%, `\|rᵣ\|` ≥ 1.5 **ATR%**, directional `quote_capital_flow_history` | `\|rᵣ\|` ≥ 1.5 **ATR%**, ADV ≥ $500M, spread ≤ 2bp |
| Direction | with the move | against the move (fade) |
| Exit | target 1.0× dollar ATR beyond entry; invalidation at pre-catalyst level; 3 sessions | reversion to within 0.5 ATR%; invalidation if `\|rᵣ\|` extends 1.0 ATR% beyond the extreme; 2 sessions |

`rᵣ = rᵢ − βᵢ·rₘ`, βᵢ on 60 daily returns vs SPY. **Dimension rule, frozen:** residual-return thresholds are compared to **ATR%** because `rᵣ` is dimensionless; price-level targets may use dollar ATR. Nothing compares a return to dollars.

**A correction we are stating rather than burying.** Setup B was originally written as *"residual ≈ 0 → fade"*, which is logically inverted: a near-zero residual means the move is already explained by the market. A large total move with a near-zero residual is a **market move**, and it is routed to the regime gate — never to Setup B. That error would have produced wrong trades on real orders. It was caught by external review on Nov 18, before the first strategic fill.

**Every candidate must carry ≥1 machine-fetched citation with source and timestamp.** No citation → dropped, not flagged. Rejections are journaled with the rule ID that caused them, and the dashboard shows refusals next to fills, so what the agent *declined* is as visible as what it did.

## 4. Universe — frozen at 16 names + 6 ETFs

`SPY QQQ IWM XLK XLE XLF` · `AAPL MSFT NVDA GOOGL AMZN META TSLA AVGO AMD NFLX JPM GS XOM CVX UNH WMT`

All US-market, all ≥$500M ADV, all spread ≤2bp. Excluded by rule: options, futures, crypto, derivatives, penny names, IPOs under 60 sessions. Benchmarks reported as **both SPY and QQQ**, never one.

## 5. Risk limits committed

Gross ≤80% NAV (the $200,000 buying power is capacity, not permission) · ≤4 concurrent positions · ≤15% NAV single name · ≤35% NAV per sector · 30–50% cash target, 50% on Nov 25 PM and Nov 27 · no averaging down · risk-per-trade 0.5% NAV, stop 1× ATR · **stop-loss budget** Σ(notional × stop distance) ≤ 2.0% NAV · **modelled gap scenario** 1.5× ATR% adverse ≤ 3.5% NAV · free buying power floor ≥40% NAV · ≤3 new positions/session · ≤6 risk-increasing placements/day (exits, cancels, covers, flattens never rate-limited).

Breakers, with precedence: **2%** daily → flat + halt the night · **4%** weekly → halt to Monday (ranked above daily, or it could never fire) · **6%** from peak → halt + CRITICAL · **$97,000** amber (sizes ×0.5) · **$94,000** halt · **$90,000** permanent competition stop. Total drawdown budget for the whole competition is **10% ($10,000)**, allocated across the window, not per night.

**What these limits do *not* do, stated plainly because overclaiming here is the easiest way to be wrong in front of a judge:** they bound our *response*, not our *loss*. Stops are synthetic — see §7 — so a gap, a halt, or a fast tape can exceed the daily limit before we act. The gap figure is a modelled scenario over one distribution, not a maximum.

> ### Amendment D — 2026-11-20, ~07:30 SGT (**after** the first strategic fills)
>
> The operator's instruction was "the strategy doesn't work in a broad sell off like this, and we are sitting on a pile of cash, not doing anything" → **85–90% deployed tonight, basket hand-named, breakers amended to match.** Commit `e5e9623`. This supersedes §2's "long/flat with a high cash floor, not structurally long", §2's "first real strategic risk is taken on Nov 20 at 25% size", and the numbers in this section. The text above is left exactly as it was written on Nov 18, because the point of this document is that the numbers existed before the results.
>
> | key | frozen | now | what it cost to move |
> |---|---|---|---|
> | `net_range_pct` ceiling | +20% | **+90%** | The real exposure limit: with shorting off (G-28) net == gross, so 20% capped the book no matter what gross said. |
> | `cash_target_pct` | 80–100% | **10–100%** | Derived, not chosen — the validator requires `cash_lo == 100 − net_hi`. |
> | `max_gross_pct_nav` | 80% | **90%** | Its own comment ("capacity is NOT permission") is the sentence this weakens. |
> | `max_concurrent_positions` | 4 | **8** | 4 × the 15% name cap = 60% < 90%, so the old value made the new ceiling unreachable. |
> | `max_new_positions_per_session` | 3 | **8** | Three a night cannot build a book in the four sessions left; the size would have been decided by the calendar, not the gate. |
> | `stop_loss_budget_max_pct_nav` | 2.0% | **4.5%** | At 2.0% the monitor runs out of arm budget after four legs and stops defending the rest. |
> | `gap_stress_max_pct_nav` | 3.5% | **5.0%** | A 90% sleeve gaps more than 3.5% of NAV on a 3.9% move; the batch would have been rejected for exceeding a ceiling the exposure change made impossible to satisfy. |
> | `daily_loss_pct_nav` | 2.0% | **4.0%** | 2.0% of NAV is a 2.2% market move. NVDA/GOOGL/AMZN moved 3.3%/3.5%/3.9% on Nov 19, so the frozen breaker halted entries on the first ordinary session of a 90% book. |
> | `weekly_loss_pct_nav` | 4.0% | **5.5%** | Had to follow the daily or it trips first. Not 7.0% as agreed: the $94,000 floor outranks the weekly rung and 7.0% lands under it, which makes the rung unreachable — found by `test_the_shipped_ladder_is_reachable_in_order`. |
> | `drawdown_from_peak_pct`, $97k, $94k, $90k | — | **unchanged** | Deliberate. Those four end the run; moving them converts a sizing decision into deleting the backstop. |
>
> **The honest arithmetic of what was bought.** Loss budget to the halt floor was already 6.4% of NAV, not 10% — §5's "total drawdown budget for the whole competition is 10%" counts the $90,000 permanent floor, and the run is *halted* (entries blocked) from $94,000. A 90% sleeve loses 4.0% of NAV on a 4.4% move, so the warning ladder is now amber −3.4% / daily −4.0% / weekly −5.5% / halt −6.4% / permanent −10.4%: four levels inside 3.2% of NAV. Each rung is reachable in order; they are no longer far apart.
>
> **Two things this section states that the code does not do, noticed while writing the above.** (i) "2% daily → **flat** + halt the night" is wrong in the frozen text as well as amended: `flatten_states` is `[CIRCUIT_HALT_PLATFORM, STOP_COMPETITION]`, and a nightly halt deliberately does *not* liquidate (see the comment on that key). (ii) §2 promises a two-sided regime gate on SPY vs its 20-day SMA that "can reduce permitted entries to zero" — **it is not implemented.** `spy_regime` exists only as a revalidation key at `agent/gate.py:683`; nothing computes it and nothing blocks entries on it. So no part of tonight's 90% book is being withheld by a regime view, and the phrase "long/flat" above was always an intention rather than a control. Task #21 covers enforcing or retiring both.
>
> **What this does for the submission.** The risk-design half of the rubric is exactly about caps being raised to fit a trade, and this is four risk numbers plus an exposure ceiling raised to fit a decision made on day three of seven, after one session's tape. It is recorded here rather than smoothed over, with the counter-argument in the commit message and in §9's discipline: the alternative — a 2.5% option bucket and a +0.43% result that no market can make move — was also recorded, and rejected on instruction.

> ### Amendment D.1 — same day, ~15:55 SGT, correcting D rather than extending it
>
> **(i) D's header is false and is left standing only because it is dated.** It reads "after the first strategic fills". There have been none. No equity order this control plane built has ever reached the venue: the account's own order history holds 17 rows and none is ours, the position list holds three option rows, and the cash balance equals what the options alone spent to the dollar. The fills D was written after were a narration, not a record — full evidence and the failure mode in **PRD §15.14**. Every other number in D is unaffected: it was sized against a NAV the venue did report (+0.43% is real, and so is the 2.5% option bucket).
>
> **(ii) `max_concurrent_positions` moved again: 8 → 9.** D's own reasoning ("4 × the 15% name cap = 60% < 90%") was incomplete, because `reduce_batch` counts names from `state.positions` **rows**, and §7.5 records that a closed position survives as a `qty 0` row. Three option rows already occupy three of the eight slots, which leaves 5 × 15% = 75% — so D's headline ceiling was still fifteen points unreachable the day it was written. 9 = 3 held + 6 entries × 15%. Nothing else moved; in particular the four floors in D's last table row are still untouched, and tonight's dry gate puts the book at **89.88% gross** with **2.88%** of gap-stress against a 5.0% budget.


> ### Amendment E — 2026-11-20, ~20:00 SGT, written into the record late
>
> **`max_concurrent_positions` 9 → 12.** §15.16 of the PRD cites this amendment and this section did not contain it until tonight's option work went looking; the policy carried the number and the mirror was regenerated without the note. Recorded now, dated to when it was made (the evening rework to eight hand-named names), not to when it was written down.
>
> **Why 12.** The row count is `state.positions` rows per D.1 — three option rows already occupy three slots, and the reworked basket wants eight equity entries (NVDA GOOGL AMZN TSLA META QQQ BE + ANT's cash path checks the count too). 3 + 8 = 11, and 12 keeps one row spare so a closing row cannot itself block an entry. 12 × the 15% name cap = 180%, so the count stops being the binding ceiling long before the gross cap does — which is the point: the 5.0% gap-stress budget is what decides the size, as §15.16 shows (7 approved, 0 rejected, 4.99% of 5.00%).
>
> **What it costs to be honest about after the fact.** The number that mattered is not 12. By 21:20 the operator had replaced the equity entries with seven Dec-18 calls, and option legs never reach `apply_leg_filters`, so `max_concurrent_positions` now bounds a path the book no longer uses. It is left at 12 rather than reverted because the equity path is still the nightly default and a revert would make tonight's note disagree with the file for no gain. The genuinely load-bearing number for the option book is `max_open_premium_usd`, raised 2,500 → 12,000 at 21:55 with its arithmetic in the YAML — and it is **unenforced** (task #20). That is the cap this amendment's counterpart adds risk through, and the reason it is written down twice, here and in the policy comments.

## 6. Metrics committed in advance

`NAV_report = total_asset`; risk NAV = `min(total_asset, balance + Σ position marks)` pending T-1 (§8). **Log returns** for anything aggregated or annualised; arithmetic returns shown alongside for humans. NAV snapshotted at 05:00 SGT, identical time each session. **Per-trade P&L is measured from cash deltas, not fill prices**, because the broker charges ≈$1.00 per order that appears in no fill or position field. Sharpe/Sortino/Calmar/IR/beta/max-DD, win rate, profit factor, avg win ÷ avg loss, MFE/MAE from 5-minute closes, **plus two counterfactuals**: cash-only (nothing bought) and hold-only (yesterday's book unchanged).

**Small-*n* declaration, printed on the dashboard rather than buried here:** 7 US sessions cannot establish statistical significance. Annualised Sharpe over 7 sessions is reported but labelled **non-inferential**; per-session raw statistics are shown beside it. We are not claiming an edge; we are claiming an auditable process.

**Account-to-strategy reconciliation:** all real orders — `PLUMBING`, `ACTIVITY-MIN`, `STRATEGIC` — remain inside account-level NAV, cumulative return, drawdown and benchmark deltas. Exclusion applies only to setup-level signal efficacy, and every adjusted number is published next to the line tying it back to the actual account balance, which must reconcile to the cent.

## 7. Platform facts verified before committing (this is not preference)

Established by 9 real orders in `5829933` on Nov 18, all `PLUMBING`, evidence in `PRD.md` §15.

1. **The paper API has no stop orders.** `order_type ∈ {Limit, Market}` only; `aux_price` null on every record; conditional/trailing types exist solely on the live endpoint. **Consequence:** every stop is synthetic, armed in our own monitor and executed as a **marketable limit, escalating to a market order after two unfilled 30-second reconcile passes**. Protection therefore equals poll interval + reconcile latency + slippage, and an API outage removes it entirely. This is the most consequential constraint in the project and it was discovered, not assumed.
2. **≈$1.00 fixed fee per order**, charged to cash and absent from every fill/position field. 2bp on a $5,000 order, 37bp on a $268 one. Hence a $1,000 minimum ticket.
3. **Order and ledger state appear 13–16 s after placement, and the two feeds disagree on timing.** A flatten is confirmed from positions and cash, never from order status.
4. **`max_power_long = balance + total_asset`** (verified across three states) and a resting buy freezes `limit × qty + fee`.
5. **Closed positions persist as `qty 0` rows and `pstn_id` changes between round trips**, so "flat" means *every row has qty 0*, not *the list is empty*.
6. **The account will sell without a position** — but short-state NAV and buying power reproduce no named-field formula we can derive. **Shorting is therefore off on measurement grounds, not merely on rules grounds:** the emailed rules cannot enable it by themselves.
7. **`total_asset` may be cost-basis rather than marked.** Unresolved, and it is the one open question that can make the NAV-based breakers blind. **No strategic size is taken until it is settled in a regular session (T-1).**

## 8. Activity already on the account, disclosed

Nine plumbing orders ran **before** this commit: 4 fills, 2 complete round trips, 1 short probe covered 13 seconds later, 1 cancel. Net effect **−$3.81**, all of it fees; NAV at freeze **$99,996.19**; account verified flat (`balance = total_asset`, all marks 0).

This weakens the claim "the account had never traded before the commitment", and the honest statement is narrower: **what was frozen before any strategic capital was committed is the thesis, the universe, both setups, the sizing formula, and every limit.** None of those had been exercised when the plumbing orders went in, they were not sized by this policy, and their entire cost is disclosed in one line and stays in the account-level numbers. A reader who finds $99,996.19 where they expected $100,000 should find this paragraph, not have to ask.

## 9. What changes our mind, and what does not

**Blocked on written rules (the post-registration email + Nov 16 workshop materials), none of which we have:** the final valuation timestamp and basis · minimum activity requirement · permitted instruments and any leverage cap · whether the other seven paper accounts are in scope · submission format · team size · eligibility/jurisdiction · disqualification conditions. Until the valuation basis is confirmed, **the last session ends flat**, because flat is safe under every candidate snapshot time and holding 30% is a bet placed on an unknown.

**Not up for revision, whatever the results:** the two setup definitions · the evidence-or-drop rule · the deterministic sizing monopoly · the cash floor · shorting off · the $90,000 permanent stop. If a result tempts a change to one of these, the change is made in a **new** commit with a stated reason, appended after this document — never inside it. `risk_policy.yaml` is versioned, the journal is append-only, and corrections are correction entries.

## 10. How to check this is real

`git log --follow PRECOMMITMENT.md` shows this file appearing **before** any `STRATEGIC` journal entry. Every number here exists in `risk_policy.yaml`. Every order exists in `journal/` as raw API JSON with its `order_id`, and the dashboard links each claim to that file. The Qoder Cloud Agent session logs are exported as evidence of what ran and when. The four review rounds by an external model are preserved verbatim in `review.md` with our dispositions in `PRD.md` §14a/§14b/§14c — including the seven defects we accepted and the one claim we pushed back on.

**Nothing in this document asserts that a guardrail has worked.** As of this commit every control is *specified*; none is implemented or tested. The live evidence in §7 is about Moomoo's behaviour, not about our code's, and the failure-path tests that convert one into the other are release item 5 in `PRD.md` §16.

---

## Amendment A — same day, 22:32 SGT, still before the first strategic fill

Committed 18 minutes after §1–§10 above, following five more plumbing orders (`PRD.md` §15.7). It corrects two factual claims in §7 and updates §8. **Stated as an amendment rather than a silent edit, because §9 promised exactly that, and because a pre-commitment that gets quietly rewritten after being wrong is worth less than one that shows its corrections.** None of what follows was knowable at freeze time, and all of it was found by testing rather than by arguing.

1. **§7 item 1 is now wrong about the mechanism.** It said stops escalate "to a market order after two unfilled reconcile passes". **`order_type 3` (Market) is rejected by the platform** — `ret_code -5`, no order created, both without a price and with one supplied. Market orders do not exist for this paper account, so the escalation leg just specified under external pressure was unimplementable. **Replacement, single mechanism:** limit-only **cancel-then-widen ladder** — cancel and verify quiescence, marketable limit through the touch, and if unfilled, cancel again and re-issue at double the offset, three rungs maximum, each journaled. Slippage remains bounded by the protection price; **distance-to-touch no longer is**, so the ladder's ceiling is charged against the 2.0% stop-loss budget instead of being trusted to a market order.
2. **The exit order of operations acquires a hazard that was not suspected.** A resting sell reserves **the entire position** (`qty 5`, `qty_avbl 0`) at any distance from the market. Therefore an unfilled protective limit **blocks every other exit** — stop, daily-loss breaker, manual flatten, watchdog — until it is cancelled. This is a deadlock rather than a loss, and it fails precisely when risk reduction is needed. **Every exit path now begins with cancel-and-verify**, and AC-14 must include inducing this deadlock and proving the recovery.
3. **§7 item 7 is resolved, favourably.** `total_asset` **does** carry live marks: holding 5 @ 268.37 cost, `long_mv` read 1,341.80 then 1,342.55 as the quote ticked — current price × quantity, not cost. The verified identity is `total_asset = balance + hold + long_mv − |short_mv|`, with `hold` an **asset**, not a deduction. **The daily, weekly and drawdown breakers can see an open loss, so the question that blocked strategic size is closed.** Two riders: `max_power_long` is *not* expressible from named fields while an order rests, so the buying-power floor is evaluated only at a quiescent moment and a non-quiescent reading counts as unverified (⇒ no new orders); and the ≈$1.00 charge is confirmed **fixed** per order — $0.99 at 5× the notional, 7.4bp — so the minimum-ticket rule matters at small size and disappears at real size.
4. **§8 figure updated.** Five further orders: one 5-share IWM round trip (+$0.70 price, −$1.99 fees) and two rejected market orders. NAV is now **99,994.90**; cumulative plumbing cost **−$5.10** of friction, reconciled to the cent. Still no strategic capital, shorting still off, flat with nothing resting.

**What did not change in this amendment:** the thesis, the regime read, the universe, both setup definitions, the evidence-or-drop rule, the sizing monopoly, the cash floor, the shorting ban, the breaker ladder, the drawdown budget, and the $90,000 stop. **The two items the review rounds treated as open — the market-order dependency and the NAV basis — turned out to be platform facts rather than design opinions, which is why they were closed by placing orders and not by more drafting.**

## Amendment F — 2026-11-27, after the NVDA put exit

The operator requested current-price purchases of NVDA, Google and ANT common
stock, confirmed 100 shares each, and approved a new commit. STRATEGY_LOCK.md
Amendment E records that request before any resulting strategic fill. This is an
operator-directed reversal of the close-only instruction, not a new measured
catalyst, an acknowledgement of the active halt, or an assertion that the entries
are eligible.

The risk policy remains unchanged. In particular, the 15% NAV single-name cap,
deterministic risk sizing, cash and exposure constraints, shorting ban, breaker
ladder, entry cutoff, and close/valuation obligations are not relaxed. ANT still
requires an operator-specified stop and its existing manual-cash checks; the
previous position's stop is not automatically authorised for a new position.
Quantities may not be silently reduced, and a rejected or uncertain order may not
be retried to make the basket appear complete.

At the pre-amendment observation, GOOGL's last trade was $272.50, so 100 shares
would cost $27,250. The latest reconciled NAV was $98,811.877, whose 15% cap is
$14,821.78155. That requested size does not fit the unchanged cap. These are dated
observations, not execution quotes; a later attempt must fetch fresh evidence.
The new HALT_ACK since 23:45:06 SGT also remains subject to human-only
acknowledgement. No stock buy had been submitted when this amendment was written.

## Amendment G — 2026-11-28 SGT, revised paper-stock requests

The operator reduced GOOGL to 50 shares, confirmed ANT at 100 shares with a stop
10% below entry, and approved committing the revision and proceeding through the
existing gates. STRATEGY_LOCK.md Amendment F records these exact instructions.
This attended execution instruction does not include NVDA or changes to the
remaining QQQ and AMZN calls.

ANT's trigger is 90% of its fresh eligible entry limit, rounded up to cents rather
than widening the authorised stop distance. The existing manual-cash notional and
stop-risk ceilings still apply. GOOGL retains ordinary ATR sizing and protection;
50 shares is a requested quantity, not a claim that those checks pass.

No risk-policy limit, entry cutoff, close/valuation obligation or human-only
acknowledgement requirement is relaxed. The buy-scope acknowledgement recorded
at 00:04:20 SGT is evidence of that human action, not clearance of future halts.
No stock buy had been submitted when this revision was written.
