# Strategy lock — US session 2026-11-25 (locked 2026-11-25 10:40 SGT)

**Status: LOCKED.** This document is the strategy for tonight's session. Any change
is a new dated section, committed, with the reason — never an edit in place. The
execution at 22:30 SGT must match the leg table below; if the tape makes a leg
impossible, the leg is **skipped**, not substituted.

Provenance of the numbers: underlyings are the 2026-11-24 snapshot
(`quote_market_snapshot`, taken 10:26 SGT 2026-11-25: last, prior close, 5/20/60-day
means, and the after-hours print). Position marks and P&L are the broker's own
position rows read at 10:05 SGT today. **No option quote is valid right now** —
option snapshots return `permission_denied` and the moomoo MCP server disconnected
mid-session at 10:35 — so no limit in this document is a number to type; every
limit is a *rule* that reads the live quote at 22:35.

## 1. Regime read — the book is long calls into a falling tape

| Name | Last (11-24) | Prev close | vs 5-day | vs 20-day | vs 60-day | After hours |
|---|---|---|---|---|---|---|
| NVDA | 155.38 | 165.05 (−5.9%) | −0.1% | **−28.7%** | −29.5% | 151.95 |
| BE | 156.41 | 168.15 (−7.0%) | −9.8% | **−28.4%** | −24.2% | 154.45 |
| GOOGL | 279.05 | 282.10 (−1.1%) | −0.4% | **−13.0%** | −17.7% | 278.88 |
| QQQ | 638.10 | 651.03 (−2.0%) | −2.9% | **−11.5%** | −10.9% | 635.06 |
| TSLA | 384.68 | 385.46 (−0.2%) | +1.2% | −5.6% | +4.5% | 383.60 |
| META | 589.82 | 597.60 (−1.3%) | −4.7% | −4.9% | +3.1% | 586.88 |
| AMZN | 252.29 | 255.39 (−1.2%) | −2.2% | −0.3% | −2.9% | 251.46 |
| ANT | 81.905 | 87.64 (−6.5%) | — | — | — | 80.04 |

Every non-ANT name is below its 20-day mean; five are below their 5-day too. The
after-hours tape is softer still, led by NVDA. The one position that is working is
the long NVDA put. The book must stop paying theta for a bounce that the tape has
not shown.

## 2. Rules (applied in this order, no discretion left)

- **R1 — Profit lock (unconditional).** Any long **call** at ≥ **+20%** unrealised is
  sold at the bid tonight. Applies to NVDA C150 (+146%), TSLA C385 (+53%), META C600
  (+20%). The price is whatever the bid is; locking below yesterday's mark is the
  cost of the lock, not a reason to wait.
- **R2 — The hedge is exempt.** The long NVDA P130 (11 lots, +24%) is not sold: it is
  the regime's own position, and selling it would sell the insurance the regime
  bought.
- **R3 — One leg per name, bought.** After R1/R4, each name is represented by exactly
  one long Dec-18 option, chosen by trend: **spot ≥ 5-day mean → CALL, else PUT**
  (no margin on the filter; a margin would be a number chosen to produce a shape).
  One lot, premium ≤ **$1,200**, OI ≥ **1,000** at order time, limit = live ask,
  never above the cap.
- **R4 — The decaying tail is cut.** A call more than 10% out of the money with the
  underlying below its 20-day mean is sold, not held: GOOGL C310 (11.1% OTM, −56%),
  BE C200 (27.9% OTM, −15%). The short AMZN P230 is bought back (−$181) because with
  the C265 gone there is nothing left for it to hedge and it is in the money against
  a falling name.
- **R5 — Caps are per order and per night.** 1 lot per order; ≤ $1,200 premium per
  new leg; ≤ $4,800 new premium in total (40% of `options.max_open_premium_usd`
  12,000, which the guard does not enforce — #20). A leg above its cap is **skipped**;
  the strike is never moved to fit.
- **R6 — Stale data is a refusal.** If a leg's quote is missing, `permission_denied`,
  or older than 5 minutes at 22:35, that leg is skipped and the skip is journaled.
  No leg is priced off a mark, a model, or yesterday's close.

## 3. Leg table (the lock)

| # | Name | Action | Contract | Qty | Limit rule |
|---|---|---|---|---|---|
| 1 | ANT | SELL (cash leg) | US.ANT | 100 sh | bid at 22:35 |
| 2 | NVDA | SELL — R1 | US.NVDA261218C150000 | 1 | bid |
| 3 | TSLA | SELL — R1 | US.TSLA261218C385000 | 1 | bid |
| 4 | META | SELL — R1 | US.META261218C600000 | 1 | bid |
| 5 | GOOGL | SELL — R4/R3 | US.GOOGL261218C310000 | 1 | bid |
| 6 | GOOGL | SELL — R3 | US.GOOGL261218C285000 | 1 | bid |
| 7 | BE | SELL — R4 | US.BE261218C200000 | 1 | bid |
| 8 | QQQ | SELL — R3 | US.QQQ261218C660000 | 1 | bid |
| 9 | AMZN | SELL — R3 | US.AMZN261218C265000 | 1 | bid |
| 10 | AMZN | BUY to close the short — R4 | US.AMZN261218P230000 | 1 | ask |
| 11 | NVDA | HOLD — R2 | US.NVDA261218P130000 | 11 | — |
| 12 | TSLA | BUY — R3 (call: above 5-day) | US.TSLA261218C400000 | 1 | ask, ≤ $1,200 |
| 13 | META | BUY — R3 (put) | US.META261218P570000 | 1 | ask, ≤ $1,200 |
| 14 | GOOGL | BUY — R3 (put) | US.GOOGL261218P270000 | 1 | ask, ≤ $1,200 |
| 15 | QQQ | BUY — R3 (put) | US.QQQ261218P615000 | 1 | ask, ≤ $1,200 |
| 16 | AMZN | BUY — R3 (put) | US.AMZN261218P240000 | 1 | ask, ≤ $1,200 |
| 17 | BE | BUY — R3 (put), capped | US.BE261218P150000 | 1 | ask, ≤ $1,200 else skip |

Legs 12–17 are **new strikes** and must pass the R6 quote test or be skipped. The
strikes are ~2–4% out of the money by the 11-24 close; at the open the *distance* is
what matters, so a gap larger than 3% moves the strike to the same distance from the
new spot — that re-derivation is part of the rule, not a substitution, and is
journaled.

Expected cash: ~$15.6k raised from legs 1–10 (at yesterday's marks), ≤ $6.0k spent on
legs 12–17 (5 × ≤$1,200), so the book ends roughly 88% cash with six long Dec-18
legs and one long put.

## 4. Execution order and abort conditions

1. **ANT first** (leg 1), before any monitor pass — the armed 78.50 stop would lock
   the position and block the sale. The stop book drops the spec by itself after two
   passes with the position gone.
2. Legs 2–10 are sells/buy-to-close: they reduce risk and are placed even if the
   account is non-quiescent, one at a time, each confirmed by `cli fills`.
3. Legs 12–17 only after 1–10 are terminal and the book is quiescent.
4. **Abort all buys** (12–17) if: NAV < $94,000 (the daily/weekly breaker fires), the
   account will not reconcile (`IdentityError`), a halt is outstanding, or the open
   gaps more than 5% against the 11-24 close on QQQ (a regime break, not a tape).
   The sells stand in every abort case — they are the de-risking half.
5. No new entry after 02:00 SGT; legs not filled by then are cancelled, not chased.

## 5. What this strategy is not

- It is not a re-entry into the three winners. NVDA is 29% below its 20-day mean;
  buying it back because it "worked" is the trade this lock exists to prevent.
- It is not a bearish flip of the whole book: the caps put at most $4,800 at risk, and
  the NVDA put is the only leg sized meaningfully.
- It does not touch `policy/`, `plan/`, or `journal/`. The contracts are placed through
  `scripts/close_leg.py` and `scripts/option_leg.py`, so every leg carries an intent
  (#27 stays open only for orders placed before this document).

## 6. Amendment A — 2026-11-25 11:25 SGT: aggression pass (supersedes R3/R5 sizes)

**Why.** The operator said "be more aggressive tonight" and the moomoo MCP was
re-authorized, so the lock could finally be read against the account. Nothing in the
*regime read* changed; what changes is how much of the permitted budget is used.

**What the re-read and the test showed (read 11:05–11:20 SGT):**

- Account: NAV **$101,207.24**, cash $81,098.74, `hold` 0 — the book is quiescent and
  above the $94,000 halt. Long MV $20,443.50, short MV −$335.
- Positions are the same 11 rows as the 10:05 read; no fills since. Marks: NVDA C150
  13.55, TSLA C385 22.00, META C600 23.30, GOOGL C285 8.26, GOOGL C310 1.77, BE C200
  4.46, QQQ C660 11.20, AMZN C265 4.99, NVDA P130 3.00 (×11), AMZN P230 3.35 (short).
- ANT closed 81.905 against a 87.64 prior and a 75.61 low: the armed 78.50 stop sits
  *inside* the day's range. Leg 1 before the first monitor pass is unchanged and now
  matters more, not less.
- Regime unchanged: every non-ANT name is below its 20-day mean. TSLA is still the only
  one above its 5-day (+1.2%); BE is the weakest momentum (−9.8% vs 5-day); AMZN is the
  strongest trend (−0.3% vs 20-day).
- **Chain check passed.** All 17 codes in §3 and all seven new strikes resolve on the
  live Dec-18 chain to STANDARD contracts, lot size 100, expiry 2026-12-18. Exact codes
  at 22:35 are the ones in the table below — no code has to be constructed by hand.
- **Option quotes are still delayed-permission** (`permission_denied` on
  `quote_market_snapshot`), so open interest and the ask still cannot be read before the
  open. R6 is unchanged: OI ≥ 1,000 and a quote younger than 5 minutes at 22:35, or the
  leg is skipped. No limit below is a price to type.

**A1 — per-leg cap $1,200 → $2,400.** Still under `max_premium_per_order_usd` 2,500, so
`scripts/option_leg.py` accepts it; it is the policy ceiling, not a new number.

**A2 — total new premium $4,800 → $8,400.** The book after legs 2–9 is $3,357 at cost
(GOOGL C285 695 + NVDA P130 2,662); $8,400 new puts the whole long book at **$11,757**,
inside `max_open_premium_usd` 12,000. The old total left 60% of the allowance unused.

**A3 — a seventh leg: NVDA P140 ×1 (leg 18).** NVDA is −28.7% against its 20-day mean,
the most broken trend in the book, and the long put is the only position that has
worked. This is the one deliberate break of R3's one-leg-per-name rule: same
underlying, same direction, the cheapest way to add size.

**A4 — buys run in conviction order against a running budget.** NVDA (broken trend,
cheap) → BE (weakest momentum) → QQQ (index vehicle) → META (steepest 10-day fall) →
TSLA (only strength, the one call) → GOOGL → AMZN (strongest trend, weakest put case).
A leg that would take the running total past $8,400 is **skipped, never resized**.

**A5 — still one lot per leg.** The rehearsal below totals $8,130, only $270 inside the
budget: a second lot anywhere would breach A2, so aggression is spent on the caps and the
seventh leg, not on 2-lot orders.

**A6 — everything else stands.** R1 profit locks, R2 NVDA P130 exemption, R4 tail cuts,
R6 refusals, the 3% strike re-derivation, the abort list and the 02:00 cutoff are
unchanged. Being aggressive is not permission to give the winners back.

| # | Name | Action | Contract | Qty | Cap |
|---|---|---|---|---|---|
| 18 | NVDA | BUY — A3 (put) | US.NVDA261218P140000 | 1 | ask ≤ $2,400 |
| 19 | BE | BUY — R3 (put) | US.BE261218P150000 | 1 | ask ≤ $2,400 |
| 20 | QQQ | BUY — R3 (put) | US.QQQ261218P615000 | 1 | ask ≤ $2,400 |
| 21 | META | BUY — R3 (put) | US.META261218P570000 | 1 | ask ≤ $2,400 |
| 22 | TSLA | BUY — R3 (call: above 5-day) | US.TSLA261218C400000 | 1 | ask ≤ $2,400 |
| 23 | GOOGL | BUY — R3 (put) | US.GOOGL261218P270000 | 1 | ask ≤ $2,400 |
| 24 | AMZN | BUY — R3 (put) | US.AMZN261218P240000 | 1 | ask ≤ $2,400 |

Legs 18–24 replace legs 12–17; legs 1–11 are unchanged. Rehearsal, priced at the 11-24
close mark as a stand-in ask (every one printed "dry run: nothing queued"; this proves
the caps and the addition, **not** the prices):

| Contract | Stand-in ask | Premium |
|---|---|---|
| NVDA P140 | 4.20 | 420.00 |
| BE P150 | 10.50 | 1,050.00 |
| QQQ P615 | 12.00 | 1,200.00 |
| META P570 | 23.00 | 2,300.00 |
| TSLA C400 | 17.50 | 1,750.00 |
| GOOGL P270 | 8.80 | 880.00 |
| AMZN P240 | 5.30 | 530.00 |
| **total** | | **8,130.00** |

Max loss if all seven expire worthless: $8,130 new + $3,357 already held = **$11,487, 11.4%
of NAV**. Under the old lock the same measure was $8,157 (8.1%). `tests/test_strategy_lock.py`
pins both arithmetic checks against `policy/risk_policy.yaml`.

## 7. Amendment B — R6 screen agreement

**Dated 2026-11-25 22:48 SGT, after leg 10 filled.** The operator requested:
"Define the R6 test as two screen reads 60 s apart agreeing, journal it as an
amendment, and reprice legs 2–9 and 18–24 off the screen once the halt ack is in."
This supersedes R6's timestamp test for these option legs only; the original text
and Amendment A remain unchanged.

**B1 — source and agreement.** Use two successful `quote_option_screen` replies,
recorded through `python3 -m agent.cli strategy screen-read`. Their local receipt
times must be **60–120 seconds apart**, and the second must be no older than the
policy's read-reply fuse (currently 120 seconds) when repriced. Both must contain
exactly one row for the same resolved contract, with finite, positive,
non-crossed `bid_price` / `ask_price`; **both prices must be identical across the
two reads**, with no percentage tolerance. Each read must show positive bid and
ask volume. For new buys, both must also show OI ≥ 1,000. Changed prices, missing
rows or fields, failed replies, or missed timing mean **skip and journal the
reason**. One pair per attempt; no repeat-until-pass loop without a new go-ahead.

**B2 — what this does not prove.** The screen returns no exchange quote timestamp.
Local receipt times measure retrieval, not upstream data age. Two identical
reads can be two copies of the same stale quote. The operator accepts this
unverified upstream freshness in place of R6's five-minute timestamp proof;
this is an agreement test, **not a real-time entitlement or freshness claim**.
Earlier assertions of a one-minute or fifteen-minute lag were not measured, and
an unfilled order does not prove where the ask is. Leg 10's 7.85 fill under a
12.00 limit is not evidence for B1 and is not permission to widen future limits.

**B3 — repricing is conditional and is not an order.** Wait for a human HALT ack
newer than the outstanding halt and recheck `gate.halt_active`. Acquire both
screen reads after that ack and this amendment. `strategy reprice` records a
price-only table for legs 2–9 (second read's bid) and 18–24 (second read's ask),
plus refusals and the two read IDs. It never queues, modifies or submits an order.
The amendment and policy hashes must still match the journaled record.

**B4 — all other controls stand.** One contract per leg; new buys ≤ $2,400 each
and ≤ $8,400 in conviction order, skipping rather than resizing. R2's eleven
NVDA P130 contracts remain untouched. Existing 3% gap strike re-derivation,
chain verification, quiescence, NAV/QQQ aborts, attendance, aggregate-premium
checks and the 02:00 entry cutoff remain prerequisites before any new order.
A repriced table is not evidence those checks passed. Price only at the observed
bid/ask; do not chase, widen a cap, or substitute a market order. The human ack
is never supplied by an agent, and repricing does not authorise strategic fills.

**Resumption correction — 2026-11-25.** The operator requested continuation and
approved the narrow R6 correction. `HALT_NIGHT_RESUMING` is non-blocking, not a
new halt to acknowledge: price-only repricing may proceed and records the
existing `size_scale` of 0.5. Blocking halts still stop repricing. Actual entries
must retain the half-size execution rule; an indivisible contract is skipped,
never rounded up to erase that rule. No halt or acknowledgement record is removed.

## 8. Amendment C — R6 second valid quote

**Dated 2026-11-25, after the 23:32 SGT screen pair.** The operator requested
removal of exact price agreement and explicitly selected "Amend, commit, execute".
All fifteen contracts changed bid or ask across a correctly timed pair. This
amendment supersedes B1's equality requirement, not its validation or timing;
Amendments A and B remain preserved above.

**C1 — two valid reads, second quote.** Record one successful pair using the same
`quote_option_screen` query through `strategy screen-read`, after the human HALT
ack and this journaled amendment. Receipts remain 60–120 seconds apart; the
second remains subject to the policy's 120-second read-reply fuse. Each contract
must appear exactly once in both replies, with finite, positive, non-crossed
bid/ask and positive displayed sizes. New buys still require OI ≥ 1,000 in both.
Prices may change without a percentage tolerance. Reprice sells at the second
bid and buys at the second ask, never at the first quote, a mark or a model.
Missing or invalid data, failed replies and missed timing still skip and journal.
One pair per attempt; no automatic repeat-until-pass loop.

**C2 — retrieval is not freshness.** Upstream quote age remains unverified; this
is not a real-time entitlement or freshness proof. Removing equality accepts
normal price movement but also removes that comparison as a rejection test.
The observed limit is fixed for one submission, with no chasing, widening or
market order. A resting order is not a fill.

**C3 — execution scope and retained controls.** The operator authorises only
qualifying one-contract call exits in legs 2–9 after this amendment is committed,
journaled and all remaining exit checks pass. Record each actual order through
the existing executor/envelope path and confirm it with `cli fills` before the
next leg. Eleven NVDA P130 puts remain untouched; no new buys are authorised.
Price-only repricing may still cover legs 18–24, but is not their execution.
Paper-account identity, human-only acknowledgement, blocking halts, half-size
resumption, caps, account checks and all other applicable controls remain.
No policy, halt, acknowledgement or sealed-plan record is rewritten.

## 9. Amendment D — Nov 27 paper exit batch

**Approved 2026-11-26.** Applies only to Friday's regular US half session:
22:30 SGT Nov 27 to 02:00 SGT Nov 28. Supersedes C3's per-leg fill wait and R2's
NVDA put exemption for that session only. No new positions, cancellations,
price changes, or automatic retries are authorised.

| # | Name | Action | Contract | Qty cap | Limit rule |
|---|---|---|---|---|---|
| 25 | NVDA | SELL TO CLOSE | US.NVDA261218P130000 | 11 | second valid bid |

**D1 — reconcile before pricing.** Verify the US paper account, fresh NAV,
positions and complete order history, and confirm breakers, halt status and a
human-granted attendance lease covering the half session. Reconcile Wednesday's
four resting exits; never duplicate or cancel them. The candidates are legs
4–9 and 25, only where the confirmed long quantity is available to close and
there is no working or unresolved order for the contract. Close the verified
remaining NVDA put quantity up to 11, not an assumed 11. Do not route opening
orders or trade while another writer can touch these positions.

**D2 — one pair, no fill wait between submissions.** Use one identical screen
query per read, covering both option types and both GOOGL strikes. Both reads
must be during Friday's regular session and meet C1/C2; use only the second bid.
Stage at most one sell-to-close limit per eligible symbol against the same fresh
pretrade snapshot with `Executor.queue_long_close_batch`, using the amendment
ID as the batch ID and `strategy reprice`'s `valid_until_sgt` as the deadline.
Only queue in an attended pass with the broker connected and ready to receive
orders immediately. Recheck the deadline before dispatch; use only this batch's
requests. Submit the eligible paper orders in parallel and consume each broker
reply before a shared `cli fills` reconciliation. An accepted, missing, or partial
reply is not a confirmed full fill. Do not retry an uncertain order, send late,
or chase an unfilled remainder.

**D3 — fail closed.** No writes if account, attendance, market, or halt checks
fail or if the broker cannot be reached. Skip unpriced, flat or reserved legs.
Leave risk policy, halt/ack records, and sealed plans as they are. This amendment
is not a schedule, an attendance lease, or a broker write.

## 10. Amendment E — Nov 27 operator-directed common-stock requests

**Approved 2026-11-27, after the NVDA put exit filled.** The operator requested
NVDA, Google and ANT stock at current prices, explicitly confirmed **100 shares
each**, and approved a committed amendment. For these requests only, this
supersedes D's no-new-positions instruction and the earlier instruction to express
NVDA and Google through options. Existing QQQ and AMZN calls are unchanged.

| Name | Action | Security | Requested quantity | Price rule |
|---|---|---|---|---|
| NVDA | BUY | US.NVDA common stock | 100 shares | fresh regular-session ask, limit only |
| Google | BUY | US.GOOGL Class A common stock | 100 shares | fresh regular-session ask, limit only |
| ANT | BUY | US.ANT common stock | 100 shares | fresh regular-session ask, limit only |

**E1 — authority is conditional, not a risk override.** Commit this amendment
before any new strategic fill. Retain every existing risk-policy limit, including
15% NAV single-name exposure, ATR risk sizing, gross/net and cash constraints,
stop and gap budgets, the entry cutoff, and close/valuation obligations. Do not
raise a cap or silently reduce a requested quantity to make a leg pass. A failed
check leaves that leg unsubmitted; report the blocker before any further attempt.
Do not reinterpret stock requests as option orders or change the remaining calls.

**E2 — fresh evidence and protection before submission.** Verify the US paper
account, reconciled NAV, complete order history, available buying power, current
breakers, a human-granted attendance lease, and exclusion of competing writers.
A human must acknowledge any active halt through the sanctioned acknowledgement
command; the operator's message here is not a journal acknowledgement. Use fresh
regular-session bid/ask evidence with positive displayed sizes and a noncrossed
book, within the existing 120-second receipt fuse. Buy only at an exactly
submittable ask and within the entry-offset rule; never use a market order, invent
or restamp a quote, or round a price to manufacture eligibility.

NVDA and GOOGL retain the ordinary deterministic ATR risk and stop requirements.
ANT retains the existing manual-cash exception, $10,000 per-order ceiling, and
operator-specified stop with its existing dollar-risk and distance checks. Do not
invent an ANT stop or transfer the previous position's stop without approval.
Register required protection through sanctioned paths before queueing an order.

**E3 — exact requests, no chasing.** Submit at most one eligible buy per security
through the sanctioned paper executor, for exactly 100 shares. Preserve exact
queued envelopes, consume each actual acknowledgement before fill reconciliation,
and verify cumulative fills, positions and cash. An acknowledgement is not a fill.
No automatic retries, uncertain-order resubmissions, cancellations, price changes,
or unrequested risk-policy, halt, attendance, or sealed-plan edits are authorised.
C and D continue to govern their option exits; this amendment neither schedules
execution nor promises that any of these stock requests can pass the gates.

## 11. Amendment F — Nov 27 US session, revised paper-stock entries

**Approved 2026-11-28 SGT.** The operator reduced GOOGL to **50 shares**, confirmed
ANT at **100 shares** with a stop **10% below entry**, and approved committing
these revisions and proceeding subject to the existing gates. This supersedes
E's 100-share GOOGL request and supplies ANT's previously missing stop instruction.
The current execution instruction covers these two entries only; do not submit
NVDA or change the remaining QQQ and AMZN calls under this instruction.

| Name | Action | Security | Exact quantity | Entry and protection |
|---|---|---|---|---|
| Google | BUY | US.GOOGL Class A common stock | 50 shares | fresh eligible ask, limit only; ordinary ATR risk and stop requirements |
| ANT | BUY | US.ANT common stock | 100 shares | fresh eligible ask, limit only; stop 10% below the entry limit |

Derive ANT's absolute stop as 90% of the fresh eligible entry limit, rounded up to
cents so its distance is never wider than the authorised 10%. Register it through
the existing sanctioned stop path before queueing the buy. Its $10,000 order cap,
1% NAV stop-risk budget, 15% maximum stop distance and all other limits remain
unchanged. A stop trigger is not a guaranteed execution price or loss ceiling.

Commit this revision before any resulting strategic fill. Retain E's fresh account,
quote, breaker, attendance and competing-writer checks, GOOGL's ordinary ATR risk
and protection requirements, and the existing entry cutoff. The human buy-scope
acknowledgement recorded at 00:04:20 SGT does not clear a later halt. Submit at
most one eligible buy per security for the exact revised quantities, without
chasing, automatic retries, substitutions, or unrequested policy or plan edits.
