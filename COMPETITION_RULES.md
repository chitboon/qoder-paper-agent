# Competition Rules — Moomoo x Qoder AI Agent Paper Trading Challenge

**Compiled:** 2026-11-18 · **Purpose:** single reference for rule-compliance review (external reviewer copy) and for mapping each rule to the guardrails in `PRD.md`
**Review rounds:** 1 dispositioned in §12 · 2 in `PRD.md` §14b · **3 (final) in `PRD.md` §14c**, whose verdict is *"the architecture is now sound enough to implement"*; the reviewer's release checklist is `PRD.md` §16 and is the gate this document answers to. §9's status verbs use the final review's **four-level** taxonomy — **platform behavior probed / specified / implemented / tested** — because round 2 wrongly labelled manual probes as tests of controls that do not exist yet. **Not cleared for size: §8 [UNKNOWN]s, T-1/T-2, and §16 items 4–5.**
**Companion docs:** [PRD.md](file:///Users/chitboon/qwen/qoder/PRD.md) · [review.md](file:///Users/chitboon/qwen/qoder/review.md)

> **How to read this document.** Every line is labelled by provenance:
> **[OFFICIAL]** — taken from the organisers' published post.
> **[VERIFIED]** — confirmed first-hand against the platform via an API call; tool named.
> **[DERIVED]** — arithmetic or logic computed from the two above.
> **[INFERRED]** — assumed; **could be wrong**; needs the organisers' email.
> **[UNKNOWN]** — not stated anywhere we have access to.
> The distinction matters: several guardrail values depend on rules that are currently only [INFERRED] or [UNKNOWN].

---

## 1. Provenance & limitations of this source

- Source is a **Moomoo Community post** by "Moomoo SG" (official account), captured as page text including site navigation and footer. Views ~28K, 13 comments.
- It is **promotional/marketing content, explicitly not the Terms & Conditions.** The post's own footer: *"Moomoo Technologies Inc. is providing this content for information and educational use only."*
- The post states **"*T&Cs apply"**, **"Limited to the first 500 participants"**, and **"Judging criteria are subject to change."**
- **The authoritative rules were distributed by email after registration** ("Further workshop and challenge details will be shared via email") **and at the kickoff workshop.** Neither is reflected here. **This document is therefore incomplete by construction and must not be treated as the compliance baseline.**
- No year is printed anywhere in the post. All dates are read as **2026** **[INFERRED]** — consistent with the site's 2026 copyright and with platform calendar data returning matching 2026 sessions (§4).

---

## 2. Objective, as published [OFFICIAL]

> "Build an AI trading agent. Test your strategy. Compete for over S$8,500* in prizes."
> "…turn your trading idea into a working AI agent. Build and refine your agent with **Qoder Cloud Agents**, then connect it to **Moomoo MCP** to test your strategy in a **paper-trading account** — no live capital required."

Restated from the post body: *"You'll use Qoder, Moomoo MCP, Skills and paper trading to build and test your agent in the challenge environment."*

**Named required/expected building blocks [OFFICIAL]:** Qoder · Qoder Cloud Agents · Moomoo MCP · **Skills** · paper trading.

## 3. Prizes & participant entitlements [OFFICIAL]

| Item | Value |
|---|---|
| Total prize pool | **Over S$8,500\*** — "cash, trading coupons and Qoder credits" |
| Per approved participant | **Free 1-month Qoder Pro Plan + 1,500 credits** |
| Paper capital | **US$100,000 starting balance** |
| Included | Kickoff workshop: platform demos, trading insights, networking, refreshments |
| Cap | First **500** participants; \*T&Cs apply |

Distribution of the S$8,500 across ranks is **[UNKNOWN]**.

## 4. Timeline [OFFICIAL], with session arithmetic [DERIVED]

| Date | Milestone |
|---|---|
| Nov 16, 18:00–21:00 SGT | Kickoff workshop, NUS Hon Sui Sen Auditorium, Singapore 117592 |
| **Nov 17 – Nov 28** | Build **and** paper-trade window |
| **Nov 30** | Entry submission deadline |
| **Dec 8** | Top 10 finalists present |

**Trading days [VERIFIED]** via `quote_trading_days` (US market, Nov 15–Dec 1):
`Nov 16, 17, 18, 19, 20, 23, 24, 25` = full sessions · **`Nov 26` absent = Thanksgiving, closed** · **`Nov 27` = `MORNING` only, 12,600 s = half session, 13:00 ET close** · `Nov 30, Dec 1` full.

**[DERIVED] Consequences, not obvious from the post:**
- From the morning of Nov 18, only **7 US sessions remain** inside the trading window: 18, 19, 20, 23, 24, 25, 27.
- The window's nominal end (Nov 28, a Saturday) means the **last practical trading opportunity is Nov 27's half day**.
- The user is in SGT while the US regular session runs **22:30–05:00 SGT** **[DERIVED]** (US Eastern is on standard time after Nov 1). The window is therefore structurally an *overnight, unattended* one — the basis of the operating model in `PRD.md` §1.
- **Dec 9 = FOMC rate decision** **[VERIFIED]** via `quote_economic_calendar_search` (14:00 ET). Finals are Dec 8, i.e. the day *before* it. Not a rule, but relevant context.

## 5. Judging criteria [OFFICIAL] — the load-bearing section

| Criterion | Weight | Organisers' wording |
|---|---|---|
| **Qoder & Cloud Agent usage** | **30%** | "How effectively you use the tools to build and automate your agent." |
| **Strategy & risk design** | **30%** | "Your trading thesis, risk controls and response to changing conditions." |
| **Risk-adjusted return** | **25%** | "Performance relative to the risks taken." |
| **Reusability & documentation** | **15%** | "How clearly you explain your agent and provide reusable templates, scripts or other materials." |

The post pre-empts the main misreading: *"It's not just about returns."*

**[DERIVED] Reading of the rubric — the reviewer should challenge all of this:**
1. **75% of the score is engineering and communication, not market outcome.** Effort should be allocated accordingly, not proportionally to return-chasing.
2. **"Risk-adjusted" implies a ratio**, so the *denominator* (volatility, drawdown) is as scorable as the numerator. Low-variance results are competitively rational, not conservative.
3. **"Response to changing conditions"** is an explicit sub-criterion — pre-committed regime rules are scored directly, whereas post-hoc adapting reads as improvisation.
4. **"Automate"** in criterion 1 suggests *scheduled, unattended* execution is rewarded over interactive prompting.
5. **"Reusable templates, scripts"** in criterion 4 suggests shippable artifacts, not prose.
6. Weights sum to 100%; sub-criteria, scoring method, judge panel, and tie-breaks are **[UNKNOWN]**, and the whole table is declared subject to change.

## 6. Competition environment [OFFICIAL] + platform state [VERIFIED]

> "Once approved, you'll gain access to a **dedicated paper-trading tab reserved for challenge participants.**"

`sim_trade_account_list` returned 8 paper accounts. Exactly one carries the challenge name:

| Field | Value | Provenance |
|---|---|---|
| `account_id` | **5829933** | [VERIFIED] |
| `account_title` | "Moomoo x Qoder AI Paper Trading Agent Challenge" | [VERIFIED] |
| `account_type` | `2` — distinct from the other seven accounts, which are all `1` | [VERIFIED] |
| `market_id` | **`100` = US** | [VERIFIED] |
| Balance / buying power | **$100,000 cash, $200,000 max long power (2×), $0 market value, 0 positions** | [VERIFIED] via `sim_trade_cash_info` at 2026-11-18 ~18:30 SGT |

**[DERIVED] Rules implied by platform state but stated nowhere in the post:**
- **The challenge account is US-market only.** Every other market (HK 1, SG 14, JP 16, KR 102, US futures 11, SG futures 12) sits in a *different, ordinary* paper account. **Any trade placed in the wrong account is almost certainly unscored.** Enforced as guardrail **G-1/G-2** (hard account+market allowlist). This is the single most consequential silent failure mode we found.
- The other seven paper accounts remain nominally accessible. **[INFERRED]** they are out of scope for scoring; **[UNKNOWN]** whether using them is prohibited, permitted-but-unscored, or a rules violation.
- **$200,000 buying power is capacity, not permission.** No leverage cap appears in the post. **[UNKNOWN]** whether one exists in the emailed rules. Guardrail **G-22** caps gross at 80% NAV regardless.

## 7. Macro/event calendar inside the window [VERIFIED]

From `quote_economic_calendar_search`, converted to US Eastern (SGT = UTC+8):

| When (ET) | Event | Importance |
|---|---|---|
| **Nov 18, 14:00** | **FOMC Meeting Minutes** | ★★★ |
| Nov 18, 12:15 / 16:15 | Daly speaks / Kashkari speaks | ★★ / ★★★ |
| Nov 19, ~08:50–18:30 | Mester, Evans, Barkin, Harker speeches | ★★★ cluster |
| Nov 23, 08:00 | Williams (permanent FOMC voter) speaks | ★★★ |
| Nov 26 | Closed (Thanksgiving) | — |
| Nov 27 | Half session 13:00 ET close | — |
| **Dec 9, 14:00** | **FOMC statement + press conference** | ★★★ (day after finals) |

Regime context [VERIFIED] from `quote_cur_kline` (40 daily closes) + `news_search`: QQQ **−13.5%** and SPY **−6.0%** from their Oct 6 highs; SPY −4.4% and QQQ −6.5% in the single session Nov 5; the decline is accelerating into the holiday (last 2 sessions SPY −2.9%, QQQ −3.4%). News flow describes a **hawkish** Fed cycle — hot October CPI, calls for further hikes, 10Y above 5.29%, December **hike** expectations. **[DERIVED]** The window opens in a live risk-off tape, which is why the PRD rejects a structurally-long strategy and why the *first* event is the highest-importance one.

## 8. Eligibility & conduct [OFFICIAL where quoted, else UNKNOWN]

| Question | Status |
|---|---|
| Who may enter | "Whether you're an algo trader, developer, AI builder or simply curious about AI-powered trading, you're welcome to join." [OFFICIAL] |
| Participant cap | First 500 [OFFICIAL] |
| Registration | Via Luma event page (link in post) [OFFICIAL] |
| Approval required | Yes — "for every **approved** participant"; access granted "once **approved**" [OFFICIAL] |
| Team size / solo | **[UNKNOWN]** |
| Moomoo account prerequisite | **[UNKNOWN]** (approval is evidently granted independently of a funded live account) |
| Residency / jurisdiction | **[UNKNOWN]**. Post footer notes Moomoo Financial Singapore does not solicit in jurisdictions "such as China or others where its services are not permitted; accessing this platform from such locations is at your own risk" [OFFICIAL] — **an outside reviewer should treat this as a live compliance question, not boilerplate** |
| Manual intervention permitted | **[UNKNOWN]** — no rule found. The PRD's auto-approval design assumes yes |
| Prohibited instruments (options/futures/shorting) | **[UNKNOWN]** as a rule — the account exposes no derivatives. **Updated 21:45 SGT by platform test: the paper account DOES fill a sell with no position** (1 share IWM, filled 268.43, covered 13 s later, `PRD.md` §15.5 F8). But short-state accounting is **not reproducible** from any named-field formula, so `shorting_allowed` stays `false` on *measurement* grounds and the emailed rules can no longer unblock it alone. Symbol-level option strings are accepted by the API (`US.AAPL261120C275000` appears in the schema) but **were not tested** |
| Minimum trade count / activity requirement | **[UNKNOWN]** |
| **How final P&L is measured — timestamp, valuation basis, benchmark** | **[UNKNOWN]** — **highest-impact gap in this document.** `PRD.md` Q-4 (Nov 27 endgame) and guardrail G-14 (window guard) both depend on it |
| Submission format / length / repo / video / language | **[UNKNOWN]** |
| Use of external (non-Moomoo, non-Qoder) data sources | **[UNKNOWN]** |
| Code originality / pre-built strategies / AI-written code | **[UNKNOWN]** |
| Disqualification conditions | **[UNKNOWN]** |

## 9. Rule → guardrail traceability

**Status legend (corrected twice: round-1 issue 7, then final-review item 6).** Nothing in this project is built yet. Round 1 correctly rejected "implemented"; round 2 then over-corrected by labelling *probes* as *tests*, which the final review caught: **hand-running an MCP call proves what the platform does, not that our guardrail would reject the wrong thing.** Those are different claims with different evidentiary value, so four levels, used strictly:

- **platform behavior probed** — we sent a real request or read a real record through MCP tools by hand and observed the response. *This is the only kind of live evidence that exists so far, and it covers order acceptance, fills, fees, latency, NAV fields, and short acceptance (`PRD.md` §15).*
- **specified** — written down in the PRD. **This is where every guardrail sits, without exception.**
- **implemented** — code exists and runs. **Nothing.**
- **tested** — **our** guardrail executed and was observed to behave as specified, **including negative tests that prove a wrong `acc_id`, wrong `market`, stale NAV, or unarmed trigger is rejected.** No guardrail qualifies, because there is no guardrail code yet. The M0 probes are inputs *to* the eventual tests, not the tests.

A reviewer should therefore validate **design and platform facts** from this document, and treat any compliance claim as unproven until `PRD.md` AC-14's failure-path suite runs.

**Platform constraints discovered by probing, which no rule states and which the earlier version of this document did not know** — each is [VERIFIED] and each removes a design option:

| Constraint | Evidence | Consequence |
|---|---|---|
| **The paper API has no stop orders.** `sim_trade_input_order` accepts only `order_type` 1 (Limit) / 3 (Market); `aux_price` returns null on every record; conditional/trailing types exist only on the live endpoint | Request schema + 9 order records | **G-6 cannot be a resting stop.** Stops are synthetic (code polls → marketable limit exit), so the loss bound is *detection latency + slippage*, and an MCP outage removes protection entirely. This is why G-19's modelled gap scenario, not the stop, is the overnight risk |
| **≈$1.00 fixed fee per order**, charged to cash only — absent from `avg_fill_price`, `cost_price`, `mv`, `profit` | Two full round trips reconcile to the cent: −$1.82 and −$1.99 against a −$3.81 NAV delta | Any P&L derived from fill prices **overstates** performance. Sets a minimum economic order size (**2bp per order at $5k, ≈4bp per round trip; 37bp at $268**) → G-29, which must compare edge against **total expected round-trip cost including stop-exit and flatten tickets**, not one ticket |
| **Order/ledger state appears 13–16 s after placement**, and the two feeds disagree on timing | 003 read `status 2` while `cash_info` already showed `mv 0` | Never confirm a flatten from order status; no auto-resubmit on timeout (an order may exist and simply not be visible yet) |
| **`total_asset` may exclude live marks.** With 1 share held, `cash_info.long_mv` = cost basis 268.29 while `position_list.cur_price×qty` = 268.33 | §15.5 F4 | **Unresolved, and load-bearing for every NAV-based breaker.** If NAV is cost-basis, intraday drawdown limits cannot see an open loss. Must be settled in a regular session; until then risk NAV uses the conservative of the two |
| **`max_power_long = balance + total_asset`** (3 states) and resting-buy `hold = limit×qty + fee` | §15.5 F5 | G-20's free-buying-power floor is computable rather than assumed — except in the short state, where the formula breaks |
| **Closed positions persist as `qty 0` rows; `pstn_id` changes between round trips** | §15.5 F6 | `FLAT ≠ "empty list"`; never key a position on `pstn_id` |

| Constraint | Where enforced | Provenance | Status |
|---|---|---|---|
| Paper only, no live capital | **G-1** account allowlist `5829933` + runtime assertions; live trading endpoints absent from config | [OFFICIAL] rule | **implemented + tested** — `identity.assert_paper_account` (exact-string id AND title) runs inside `broker.py:373` on every account read, and `broker.guard_request` (`broker.py:335`) refuses a mismatched `acc_id` before the request is built. Negative tests in `tests/test_identity.py` (title-only, id-only, int-typed id, absent account) and `tests/test_executor.py` (live id `999999999999999999`). **Second, stronger layer:** `sim_trade_*` is the only order family the code uses, and `sim_trade_account_list` returns paper accounts exclusively — the live account is not addressable through it at all. Still not [probed]: whether an order to a *different* paper account is silently accepted (§15.6, and it must not be probed) |
| US market only | **G-2** `market_id` 100 asserted on every order call | [PLATFORM] verified | **implemented + tested** — `guard_request` (`broker.py:106`) asserts `market == 100` on the request, and because the *record* encoding is `2` for the same market the read calls must pass `record_market_value: 2` explicitly (`broker.py:144`) rather than let each call site guess which of the two encodings it is looking at. Tests: wrong market refused (`tests/test_executor.py:58`), record encoding required (`tests/test_executor.py:388`), and the emulator answers a bad market with the measured `301000 illegal market`. A request carrying `market: 2` was never sent to the real endpoint, so that direction is inferred, not [probed] |
| Right account, else unscored | **G-1** fixed ID allowlist **and** runtime verification of title/type/market; mismatch halts and needs a deliberate human edit | [DERIVED] from platform state | **specified**, blocked on E-1. `sim_trade_account_list` is the only runtime check available; whether an order to a *different* paper account is silently accepted was **not** probed and must not be |
| Trading window ends Nov 28 | **G-14** no new positions after Nov 27 12:00 ET | [DERIVED] — *not* from the Nov 30 deadline | **specified**, blocked on E-1 |
| Submission Nov 30 | Milestone **M6** | [OFFICIAL] | scheduled |
| Judging 1 — tool usage 30% | 4 scheduled Cloud Agent deployments (`radar`, `executor`, `journal`, dashboard builder) **plus an independent `watchdog`**; `sentinel`/risk-gate as code; session-log export as evidence | rubric reading | **partly implemented, and the split is now a platform fact rather than a choice**: `radar` exists as scheduled cloud deployment `dep_00vvw23nmhjpcaprnhao` (agent v4, cron 20:30 Mon–Fri SGT, order/live-account tools disabled at config level). **`executor`/`journal`/dashboard builder cannot be cloud deployments** — a cloud session cannot authenticate to the moomoo MCP (HTTP 401 at `initialize`, `PRD.md` §15.8 C-1), so anything that touches the account must run where the credential is: this machine. `sentinel`/`risk-gate`/`watchdog` are code, [implemented] and [tested] against a broker emulator that replays the measured rejections, not [probed] live (§15.6 T-3/T-4/T-5/T-8 still open) |
| Judging 2 — strategy & risk 30% | **G-3…G-32**, regime gate **G-11** (two-sided, §5.7), breakers **G-7/G-8/G-9**, gap stress **G-19**, sector cap **G-4a**; fail-closed validation rule | mix of [PREFERENCE] and [DERIVED] | **specified** — and **G-6 redefined**: no server-side stop exists (§9), so stops are synthetic two-leg exits and polling is a first-order control |
| Judging 3 — risk-adjusted return 25% | §6 metric definitions; SPY **and** QQQ; counterfactual-cash + counterfactual-hold; fees from cash deltas, not fill prices; account↔strategy reconciliation (G-32) | rubric reading | **specified** — *platform behavior probed*: `total_asset = balance + hold + long_mv − \|short_mv\|` held to the cent in flat, long, and resting-order states, **and `total_asset` carries live marks** (§15.7 T-1, closed 22:32 SGT — `long_mv` moved with `position_list.cur_price`), so NAV-dependent breakers do see an open loss. What is still unprobed is the **strategy's** return over a real session at size (§15.6 T-8), which is the thing the rubric actually scores |
| Judging 4 — reusability & docs 15% | Static dashboard, `PRECOMMITMENT.md`, `templates/`, bootstrap scripts | rubric reading | **specified** |
| 1,500 credit / 1-month quota | **G-15, G-24…G-27, G-31**: code-not-model monitoring, 25% locked reserve, no auto-retry, documentation-mode fallback, **credit ledger with manual starting balance + per-run `usage`** | [OFFICIAL] entitlement | **partly measured** — `price_factor` gives an 80× model-cost lever (G-15a) and a real cloud `radar` pass costs **1.4 credits** (`get_session.usage.total_credits`; 0.62 with no tools), i.e. **two orders of magnitude below** the 200/pass planning figure, so the nightly loop is not what threatens the quota. `journal/credits.json` holds the measured rows. **B₀ is still blank**: no credits API exists, so the starting balance is a human read of the app UI (G-31) and the runway arithmetic cannot close until it is entered |
| **Shorting permitted?** | **G-28** `shorting_allowed: false` | **[PLATFORM] tested + [RULE]-pending** | **specified, disabled — now on measurement grounds** (short-state NAV/buying power unreproducible; §9). The emailed rules alone can no longer enable it |
| "Judging criteria subject to change" | Docs kept diffable; policy in one file; rubric self-check panel | [OFFICIAL] caveat | accepted risk |
| First 500 cap | Participant status [INFERRED] — the challenge account exists and is named for the user | — | **needs verification** |

## 10. Specific questions for the external reviewer

1. **§6's wrong-account risk is the most dangerous line here.** Is hard-coding one `account_id` the right enforcement, or should the agent re-derive "the account whose title contains 'Challenge'" at runtime each session? Which fails worse if the organisers issue a new tab mid-competition?
2. **Is any [DERIVED] rule over-reading the post?** Particularly the claim that trades in the seven ordinary paper accounts are unscored — if they *are* scored, the whole risk posture changes.
3. **§5's rubric reading** — is allocating 75% of effort to non-return criteria sound given "risk-adjusted return" is 25% and judging criteria may change?
4. **7 sessions is a very small sample.** Is publishing a pre-commitment document with a git timestamp a credible mitigation, or does it invite scrutiny we cannot survive on such *n*? Should we instead de-emphasise return entirely?
5. **The gap-stress guardrail (G-19)** is the one thing protecting an unsupervised overnight account. Is 1.5× ATR adverse-gap at a 3.5% NAV loss threshold too tight (the agent will rarely hold overnight) or too loose?
6. **Which [UNKNOWN] in §8 is actually load-bearing** — i.e. which would force a redesign if the emailed rules answered it unfavourably? We have flagged valuation timestamp; are we missing others?
7. **Jurisdiction line in §8** — should we be asking the organisers a direct eligibility question rather than reasoning about a footer disclaimer?
8. Anything in `PRD.md` §5.2/§5.6 that is a *preference* dressed up as a *compliance requirement*. Those should be relabelled, since a reviewer will otherwise assume the rules mandate them.

## 11. Actions before any order is placed at size

1. **Obtain the challenge email + workshop materials** and diff them against §6 and §8. (Blocks `PRD.md` Q-4, G-14.)
2. **Confirm participant approval and account ownership** — the account exists and is named for the challenge, but approval status itself is **[INFERRED]**.
3. **Ask the organisers, in writing:** valuation snapshot time and basis; whether the other seven paper accounts are in scope; permitted instruments and any leverage cap; team size and submission format.
4. **Freeze `risk_policy.yaml` and commit `PRECOMMITMENT.md`** *before* the first **strategic** fill, so the timestamp is evidence rather than decoration. **Disclosure, updated after M0: the account is no longer virgin.** Nine plumbing orders were placed on Nov 18 (§9 table above), four of which filled, at a total documented cost of **−$3.81**, all tagged `PLUMBING` and excluded from every statistic. This weakens the "nothing traded before the commitment" claim and must be stated in the document rather than discovered by anyone comparing a $99,996.19 NAV to a $100,000 starting balance. What the commitment still genuinely pins is *strategy*: universe, signals, sizing, and every limit, none of which had been exercised when those orders went in, and whose fees are small enough to be disclosed in one line.

## 12. Review round 1 — dispositions of §10 questions

Answered by the external review (`review.md`, Kimi, 2026-11-18). Recorded so a second reviewer can see which questions are already closed.

| Q | Question | Outcome |
|---|---|---|
| 1 | Fixed ID allowlist vs runtime title derivation | **Closed — the review's answer beat mine.** Use **both**: fixed `acc_id` allowlist *and* runtime verification of title/`account_type`/`market_id`. **Never** select by title alone — if the organisers rename or add a tab, title-matching silently migrates the strategy into an unscored account, which fails worse than a halt. Mismatch → halt + deliberate human edit. Now in **G-1** |
| 2 | Is any [DERIVED] rule over-reading the post? | **Partly closed.** The review did not dispute the wrong-account reasoning but reclassified "scope of the other seven accounts" as a **critical unknown to be confirmed in writing**, not a settled rule. Correct — a [DERIVED] claim about scoring semantics should not be load-bearing without organiser confirmation. Retained as a §5.8 release blocker |
| 3 | Is allocating 75% of effort to non-return criteria sound? | **Closed — endorsed.** The review states the rubric alignment is good and calls it "unusually well aligned". No change |
| 4 | Is pre-commitment credible mitigation on *n* = 7, or does it invite scrutiny? | **Partly closed.** Mandatory evidence, rejection logging, append-only journals, explicit small-sample warnings and benchmark-relative reporting were all named among the design's strengths. The narrower question — whether to *de-emphasise* return entirely rather than report it with caveats — was **not answered**. Still open |
| 5 | Is G-19 (1.5× ATR adverse gap at 3.5% NAV) too tight or too loose? | **Not answered.** The review instead identified a *different* and more important gap: that G-18/G-19 are the honest bound while the loss limits only bound detection latency. The specific calibration remains **open**, and should be set from observed ATR values in the universe rather than argued in the abstract |
| 6 | Which [UNKNOWN] would force a redesign? | **Closed, and it expanded the list beyond mine.** I had flagged only the valuation timestamp. The review adds **permitted shorting** — which I under-weighted, since the whole strategy was designed risk-off and short-leaning — plus minimum activity, account scope, submission format, eligibility/jurisdiction and disqualification conditions. All now hard **release blockers** (`PRD.md` §5.8), not notes |
| 7 | Should the jurisdiction line be a direct question to organisers? | **Closed — yes.** Stop reasoning from a footer disclaimer; ask. Added to §11 action 3 |
| 8 | Preferences dressed as compliance requirements? | **Closed.** Provenance column added to every guardrail (`[RULE]`/`[PLATFORM]`/`[DERIVED]`/`[PREFERENCE]`); the great majority are `[PREFERENCE]`, which is the honest label. **G-14** specifically relabelled as derived from the **Nov 17–28 trading window**, not the Nov 30 submission deadline, which never mandated it. §9 status verbs corrected from "implemented" to "specified" |

**Net change to this document's standing.** Two items moved from [DERIVED] to explicitly blocked pending written confirmation — account scope and shorting permission. Shorting is the significant one: it is not a tuning parameter but a design axis, and the review is right that a disqualification forfeits all four criteria rather than the 25% weighted on returns. Until resolved, the strategy runs **long/flat with a high cash floor**, which lowers the return ceiling and, ironically, strengthens the risk-adjusted denominator.

---

## 13. Review round 2 — the reviewer's questions, answered by the platform

Kimi reviewed v2 (`review.md:118-213`) and found seven defects introduced *by* the round-1 fixes; all are dispositioned in `PRD.md` §14b. What matters for this document is that round-1 §10 asked me to test four things I could not answer from the rules — and the platform has now answered three of them, in ways that changed the design rather than confirmed it.

| Round-1 question | What the platform said |
|---|---|
| §10-5: *Is G-19's 1.5× ATR gap threshold too tight or too loose?* | **The question was premature and the review's reframing was right.** G-18/G-19 are budgets/scenarios, not bounds — and since the paper API holds no stop orders at all, the *only* thing standing between an unsupervised night and an unbounded loss is the sentinel's polling interval plus a marketable exit. That makes polling frequency and MCP availability first-order risk controls, not implementation details, and it argues for keeping G-19 loose enough to be satisfiable while cutting gross instead |
| §10-1: *Fixed account ID allowlist vs runtime derivation — which fails worse?* | **Neither failure was reached; a worse one was found instead.** The API accepts `market` in two encodings (100 on request, 2 in records). A G-2 assertion written against the record form fails to match *every* US order, and "nothing matches" presents as a silent no-op rather than an error. Allowlist design stands, but the assertion must normalise encodings and be unit-tested in both directions |
| §10-2 / §10-6: *Are other accounts in scope? Which [UNKNOWN] forces a redesign?* | **Valuation timestamp still unknown and still highest-impact.** Shorting, however, was resolved off the rules axis entirely: permitted by the account, blocked by unverifiable accounting (§8). No remaining [UNKNOWN] in §8 can be closed by probing — E-1 (the emailed rules) is now the single hard dependency |
| §10-4: *Is pre-commitment credible at n = 7?* | **Still unanswered by the reviewer**, and the M0 work strengthened the *other* half of the answer: the pre-commitment document now has to include minimum order size (G-29) and the fee model, because a strategy whose tiny trades are eaten by ~$1/order friction is not a strategy whose statistics are meaningful |

**One correction to this document's own status verbs.** §9 previously read "specified, blocked on E-1" for G-14 and "specified, cost/run unmeasured" for the credit guardrails. The first is still true. The second is now half-resolved by measurement rather than by rules: `price_factor` gives an 80× model-cost lever (`PRD.md` §15.4, G-15a) and a credit ledger mechanism exists on paper as G-31 — but **no `radar` run has been executed, so cost per run remains [UNKNOWN]** and the 1,500-credit budget is still arithmetic, not observation.
