# Competition Rules Digest and PRD Review

## Competition rules digest

The important takeaway is that `COMPETITION_RULES.md` is **not yet an authoritative compliance baseline**. It is based on a promotional post; the binding email and workshop materials are still missing (`COMPETITION_RULES.md:16-22`).

- **Deliverable:** an AI paper-trading agent built with Qoder Cloud Agents, Moomoo MCP, Skills, and paper trading.
- **Capital:** US$100,000; the account exposes US$200,000 buying power, but no leverage permission is stated.
- **Environment:** the dedicated challenge account is `5829933`, US market only. Other paper accounts should be treated as out of scope until confirmed.
- **Schedule:** build/trade Nov 17–28; submit Nov 30; finalists present Dec 8. Only seven US sessions remain, ending with Nov 27’s half-day.
- **Judging:** Qoder/Cloud Agent usage 30%, strategy and risk 30%, risk-adjusted return 25%, reusability/documentation 15%. Thus 75% is not directly dependent on investment return.
- **Critical unknowns:** final valuation timestamp and basis, permitted shorting/instruments, minimum activity, other-account scope, submission format, eligibility/jurisdiction, and disqualification conditions.
- **Required pre-trading action:** obtain the official materials, confirm participation/account ownership, and freeze the risk policy and pre-commitment before the first fill (`COMPETITION_RULES.md:169-174`).

## PRD assessment

This is a strong product and engineering draft. Its best decisions are:

- Deterministic sizing and risk controls, with no LLM sizing authority (`PRD.md:92`).
- Mandatory evidence, rejection logging, append-only journals, and reproducible dashboards.
- No-trade as a valid outcome, explicit small-sample warnings, and benchmark-relative reporting.
- Moving sentinel and risk processing out of model runs to preserve credits (`PRD.md:203-216`).
- Bounded auto-approval, veto, halt visibility, and a manual flatten path.
- Good alignment between deliverables and all four judging categories.

However, it is **not execution-ready yet**. The following issues should be corrected before live paper trading at size.

### 1. The approval timeline contradicts itself

At 08:00, tonight’s plan does not yet exist: radar runs at 20:30 and the plan is sealed at 21:15. Nevertheless, the PRD says the morning user approves tonight’s plan, and AC-5 requires that confirmation (`PRD.md:18-25`, `PRD.md:250`, `PRD.md:291`).

Clarify the model:

- **Morning:** review yesterday, acknowledge incidents/halts, and set persistent constraints.
- **21:15–22:30:** review or veto the actual sealed plan.
- **After 22:30:** flatten only.

Otherwise “morning review is a forward veto” is not literally true.

### 2. Official-rule unknowns must block the relevant milestones

The PRD identifies the missing email but does not make it a firm release gate. Meanwhile, the strategy has a short bias and Q-4 recommends holding positions into an unknown valuation snapshot (`PRD.md:332-349`).

Recommended defaults until written confirmation:

- Disable shorting until both the rules and paper API behavior permit it.
- Prefer **fully flat before the final Nov 27 close**, rather than holding 30% into an unknown snapshot.
- Make final valuation, permitted instruments, minimum activity, and account scope explicit M2 release blockers.
- Ask the organisers directly about eligibility/jurisdiction rather than inferring it from a footer.

Holding the remainder may ultimately be reasonable, but it is currently an unverified performance bet.

### 3. Setup B’s signal definition appears logically reversed

FR-2 defines non-event overreaction as “residual return ~0 vs SPY/QQQ beta … → fade” (`PRD.md:91`). A near-zero residual means the move is largely explained by the benchmark model; it does not identify an idiosyncratic overreaction.

A coherent Setup B would instead require:

- A sufficiently large **absolute residual return** after beta adjustment.
- No verified idiosyncratic catalyst.
- A defined liquidity/price threshold.
- A fade direction, target, invalidation, and expiry.

This needs correction before any candidate-generation code is written.

### 4. Several execution guardrails need tighter definitions

- **G-16 conflicts with mandatory stops.** Four entries plus four resting stops already require eight placements, exceeding the six-order cap. Count only risk-increasing orders toward the churn cap; never restrict stops, cancellations, covers, or flattening (`PRD.md:93-118`).
- **Client order-key support is assumed.** Confirm that `sim_trade_input_order` actually accepts one. If not, use a local intent ID plus mandatory order reconciliation (`PRD.md:93`).
- **“Cache everything once per night” is too broad.** Research inputs can be cached, but quotes, positions, orders, NAV, stops, and buying power must be freshly retrieved for risk checks (`PRD.md:212`).
- **A 30-minute sentinel interval is detection latency, not a hard loss limit.** Either poll more frequently in deterministic code or document that daily/drawdown thresholds can be exceeded between checks.
- **A failed sentinel cannot de-risk itself.** Add an independent heartbeat/watchdog and explicitly cover expired plans, missed cron runs, and API outages.

### 5. The metric section needs mathematical cleanup

`NAV = total_asset ... plus realized+unrealized` risks double-counting if `total_asset` already includes position value (`PRD.md:222`). Define NAV from verified API fields and reconcile it against cash plus market value.

Also:

- Choose either simple returns or log returns; “simple log returns” is ambiguous.
- Define ATR timeframe, lookback, and sizing formula.
- Distinguish the **cash-only benchmark** from a true “do nothing” counterfactual that retains existing positions.
- Specify the sampling method used for MFE/MAE.

### 6. Consolidate the risk rules into one precise state machine

Several rules overlap without explicit precedence:

- G-9’s 6% drawdown from peak is not equivalent to G-23’s fixed $94,000 threshold once NAV moves away from $100,000.
- G-11 restricts longs, while the risk table claims it blocks shorts after reversal confirmation; that short-exit rule is not actually specified (`PRD.md:113`, `PRD.md:306`).
- The risk table mentions a sector cap “inside G-4,” but G-4 contains no sector limit (`PRD.md:314`).
- Gross exposure, cash floors, free buying power, and short-cover reserves need exact formulas based on named API fields.

Specify which index drives the regime gate, what “rising” means, when it is evaluated, which threshold wins when several trip, and exactly how each HALT state can be exited.

### 7. Separate requirements, preferences, and implementation status

Most guardrails are internal design choices, not competition rules. Label each as **official rule**, **verified platform constraint**, **derived safeguard**, or **internal preference**. In particular, G-14 is not mandated by the Nov 30 submission deadline.

Likewise, `COMPETITION_RULES.md:143-156` repeatedly says controls are “implemented,” although the PRD is still a draft and milestones have not been completed. Use **specified**, **implemented**, and **tested** separately to avoid overstating readiness.

There is also a smaller milestone contradiction: M0 requires a filled smoke-test order while simultaneously saying “Shadow mode only” (`PRD.md:274`). Define whether the smoke test is a real paper order or a simulated executor test.

## Recommended priority

1. Obtain the official email/workshop rules and resolve the release-blocking unknowns.
2. Fix the approval timeline, Setup B, NAV definition, and churn-cap exemption.
3. Specify the risk state machine and test order API behavior, partial fills, restarts, stops, and reconciliation.
4. Deliver the smallest end-to-end autonomous loop with journal, flatten, and dashboard first.
5. Add advanced metrics and all nine dashboard panels only after that loop passes its acceptance tests.

On account enforcement, use **both** the fixed ID allowlist and runtime verification of account title, type, and market. Do not dynamically select an account solely by title; any mismatch should halt trading and require a deliberate human update.

Overall, the concept is strong and unusually well aligned with the rubric. The main remaining work is to make the specification internally consistent, operationally testable, and honest about which constraints are verified versus assumed.

---

# Second Review: PRD v2

Qoder has addressed nearly all of the first review thoughtfully. The approval flow, Setup B direction, shorting gate, churn exemption, local intent IDs, research-only caching, watchdog, metric definitions, provenance labels, and phased dashboard scope are all substantial improvements.

The remaining **“not execution-ready”** status is appropriate. V2 introduces several new correctness and fail-safety issues that should be fixed before implementation.

## Critical corrections

### 1. The timezone explanation is wrong

`PRD.md:19` says ET dates run one day behind SGT and that the session opening at 22:30 SGT on Nov 19 is the Nov 19 US session. In November:

- 22:30 SGT Nov 19 = **09:30 ET Nov 19**, the same calendar date.
- Only early-morning SGT rows belong to the previous ET date.

Rename the table column from “ET (prev day)” to “ET” and indicate date rollover only where applicable. This matters because the error could propagate into cron dates, journal filenames, and benchmark alignment.

### 2. G-18/G-19 are stress tests, not loss bounds

`PRD.md:117` calls them the “honest bound” that caps what positions can do. They do not. Stocks can gap more than 1.5× ATR, trading can halt, and stops can fill far below their trigger.

Rename G-18 to a **stop-loss budget** and describe G-19 as a **modelled gap scenario**. State explicitly that neither guarantees a maximum loss.

G-19’s formula also has inconsistent units at `PRD.md:286`:

```text
quantity × 1.5 × ATR
```

or:

```text
notional × 1.5 × ATR / price
```

is valid; `notional × ATR` is not. Setup A/B must likewise compare residual returns with **ATR%**, not dollar ATR (`PRD.md:100-103`).

### 3. The risk-state precedence suppresses the weekly breaker

At `PRD.md:255-266`, daily loss and amber rank above weekly loss, while lower-ranked triggers are not evaluated for action.

Consequently, when a weekly 4% loss occurs:

- Daily loss will usually suppress it.
- NAV below $97,000 will also suppress it through the higher-ranked amber state.

Weekly loss should rank above daily loss and amber. Continue evaluating and logging every triggered rule; only the resulting action should follow precedence.

Also, G-23 specifies a $94,000 halt at `PRD.md:218`, but the state machine contains only the $97,000 amber and $90,000 permanent stop. Add the $94,000 transition explicitly.

### 4. Formula-validation failure currently fails open

`PRD.md:288` says an unreconciled formula causes the dependent guardrail to be disabled. That removes protection precisely when the system cannot measure risk.

Reverse the behavior:

- Unverified buying-power formula → **no dependent trading**.
- Unverified NAV → no new orders, because NAV-based breakers cannot be trusted; merely withholding published metrics is insufficient.
- Keep the guardrail enabled as a fail-closed rejection.

### 5. The watchdog’s NAV freshness check will falsely trip

The watchdog requires a NAV snapshot less than 12 hours old (`PRD.md:118`). At the 22:30 open, the previous post-close snapshot from 05:30 is approximately 17 hours old.

Require a fresh NAV read at plan sealing or immediately before the open, then apply a short in-session freshness threshold. Also distinguish:

- `FLATTEN_REQUESTED`
- `FLAT_CONFIRMED`

During an MCP outage, the watchdog cannot truthfully claim to have flattened the account. It should block new orders, attempt risk reduction, and report unconfirmed exposure.

### 6. Timeout reconciliation still permits a duplicate

FR-4 says “No match → resubmit once” (`PRD.md:112`). After a timeout, an accepted order may simply not yet appear in the order query. Attribute matching within ±60 seconds also cannot reliably distinguish identical legitimate orders.

For risk-increasing orders, an unresolved result should mean **no automatic resubmission**. Re-read orders and positions, allow for propagation, and skip the entry if ambiguity remains. Missing one entry is safer than doubling it.

### 7. Manual plan edits can bypass the deterministic risk gate

The veto section and decision queue permit direct editing of `tonight_plan.yaml` (`PRD.md:180`, `PRD.md:197`). Unless the edited plan is revalidated and resealed, this bypasses the central safety guarantee.

Prefer editing standing constraints followed by regeneration. If direct plan editing remains supported, require deterministic revalidation, a new seal/hash, and rejection of the executable plan until validation passes.

## Remaining specification inconsistencies

- **Morning dashboard still references a nonexistent plan.** At 06:30, tonight’s radar and plan have not run. The header’s plan status, event map, and decision-queue editing instructions need to show “pending,” display the previous plan, or trigger another dashboard regeneration after the 21:15 seal (`PRD.md:169-180`).
- **M2’s fallback is too broad.** Long-only reduced size resolves only the shorting blocker; it does not resolve permitted instruments, leverage, activity, account scope, or submission requirements (`PRD.md:290-301`, `PRD.md:392`). Make the fallback specific to G-28.
- **Do not relax signal quality to meet minimum activity.** If the official rules require trades, define a compliant minimal-activity approach rather than weakening FR-2’s evidence or silence rules (`PRD.md:299`).
- **“Zero trades is a passing outcome” remains unverified** while the activity rule is unknown (`PRD.md:382`). Call it a valid risk outcome, not a confirmed competition outcome.
- **Setup A’s “±1 session” citation window includes future evidence.** At decision time, only past evidence is available unless the catalyst was already scheduled (`PRD.md:102`).
- **Stale text remains:** the risk table still promises “Client order keys” despite FR-4 proving they do not exist (`PRD.md:428`), and D-5 still says Nov 18 is shadow-only without noting the real plumbing order (`PRD.md:458`).
- **Credit reserve enforcement needs an input mechanism.** Since there is no balance API, G-26 should specify a manually entered starting balance plus a per-run usage ledger and periodic manual reconciliation.

## Verdict

V2 is substantially stronger and correctly adopts the first review’s major recommendations. Before approving implementation, I would require corrections to the **timezone model, stress-test claims and units, breaker precedence, fail-closed validation, watchdog freshness, timeout resubmission, and plan-edit revalidation**. These are foundational correctness issues rather than optional polish.

---

# Final Review: PRD v3

V3 resolves the major architectural findings from round 2 and adds valuable platform evidence. The synthetic-stop design, fail-closed behavior, order reconciliation, dashboard timing, and explicit M0 evidence are materially stronger. No further conceptual redesign is needed.

The specification is **conditionally acceptable after the corrections below**, but actual trading at size remains blocked by the official-rule unknowns, T-1/T-2, incomplete implementation, and incomplete acceptance tests.

## Corrections required

### 1. The credit ledger equation is reversed

G-31 defines `spent = starting_balance − Σ ledger` (`PRD.md:263`). If ledger entries are positive credit consumption, that expression is estimated remaining balance, not spent.

Use:

```text
total_spent = Σ usage
estimated_remaining = starting_balance − total_spent
projected_remaining = estimated_remaining − projected_nightly_burn
```

Seal only when `projected_remaining ≥ 375`. Manual reconciliation should replace or correct the estimated current balance.

### 2. Plumbing and minimum-activity trades cannot disappear from account-level performance

The M0 log says plumbing orders are excluded from every performance statistic, while also reconciling their −$3.81 effect on NAV (`PRD.md:553`, `PRD.md:602-611`). The proposed `ACTIVITY-MIN` ticket has a similar exclusion (`PRD.md:326`).

All real orders and fees must remain in **account-level NAV, cumulative return, drawdown, and benchmark comparisons**. They may be excluded from setup-level signal-efficacy statistics, provided the report shows a reconciliation from account performance to adjusted strategy performance. Otherwise the published results will not reconcile to the challenge account.

AC-6 also still requires the pre-commitment to precede the first fill (`PRD.md:441`), which is already false. Change this to the first **strategic** fill and disclose the earlier plumbing fills.

### 3. Correct the fee arithmetic and expected-edge comparison

At `PRD.md:156` and `PRD.md:618`, a $1 fee on a $5,000 order is called 4bp. It is **2bp per order**, or approximately **4bp for a $2 round trip**.

G-29 should compare expected edge against **total expected round-trip cost**, including entry, exit, and any expected stop/flatten order—not just one $1 order fee. The $1,000 minimum is an internal policy threshold, while the observed fee mechanism is the platform fact.

### 4. Define one synthetic-stop exit mechanism and remove stale behavior

G-6 and FR-4 specify a marketable-limit exit (`PRD.md:118`, `PRD.md:143`), while F9 says synthetic stops need market orders (`PRD.md:630`). Choose the actual emergency-exit policy, specify limit-protection behavior if applicable, and test that exact path.

Section 8 still contains pre-M0 behavior (`PRD.md:400-411`):

- Replace “stop not confirmed resting” with synthetic-trigger verification.
- Remove “before resubmitting” for unknown risk-increasing orders.
- Replace the obsolete 12-hour NAV rule with FR-7’s two thresholds.
- Change “zero trades is a passing outcome” to “a valid risk outcome.”
- Reflect watchdog handling of missed cron rather than relying only on a morning gap.

AC-11 must also require T-1 and a validated `NAV_risk`; withholding metrics alone is not the fail-closed trading behavior now specified (`PRD.md:446`).

### 5. One ATR unit error remains

Setup B still compares `|rᵣ| ≥ 1.5 ATR(14)` at `PRD.md:107`. A residual return is dimensionless, so this must be **ATR%**. Check its reversion and extension thresholds as well: residual-return comparisons use ATR%, while dollar price targets may use dollar ATR.

### 6. Do not label unimplemented guardrails as tested

`COMPETITION_RULES.md:142-168` correctly says no implementation exists, but then marks account/market guardrails tested. The manual probes tested **platform behavior**, not the runtime assertions or rejection paths.

Keep the evidence, but distinguish:

- **Platform behavior probed**
- **Guardrail specified**
- **Guardrail implemented**
- **Guardrail tested**, including negative tests proving wrong account/market inputs are rejected

This preserves the value of the M0 evidence without overstating delivery.

## Final release checklist

Before live strategic trading at size:

1. Resolve the official email/workshop rule blockers.
2. Pass T-1 live-mark validation and T-2 emergency-exit testing.
3. Freeze and commit the strategic pre-commitment, disclosing prior plumbing activity.
4. Implement the deterministic gate, executor, synthetic stops, sentinel, watchdog, journal, flatten, and Phase-1 dashboard.
5. Pass negative and failure-path tests, especially wrong-account rejection, stale NAV, timeout ambiguity, synthetic-stop triggering, watchdog failure, and confirmed flatten.

**Final verdict:** the architecture is now sound enough to implement. The remaining document fixes are localized; execution approval should be based on measured platform behavior and passing failure-path tests, not on further additions to the PRD.
