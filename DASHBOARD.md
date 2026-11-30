# PRD — Morning Dashboard (the human control surface)

**Status:** authoritative for the dashboard. Supersedes `PRD.md` §5.4, which this file
replaces in full. §5.4 in `PRD.md` is now a pointer here.
**Owner:** Chit Boon. **Written:** 2026-11-19. **Extended:** 2026-11-20 (§7A P5, §7B P6,
PX-6, D-8, D-9, DAC-14…DAC-20) and built the same day; the build added D-9 and DAC-19/20 and
changed no requirement that had already been met.
**Applies to:** `agent/report.py`, and — because §3 requires producers, not just panels —
`agent/monitor.py`, `agent/cli.py`, `agent/broker.py`. Output: `dashboard/`.
**Why this is a separate file and not an edit:** the dashboard is the artefact a judge
reads first and the one the Dec 8 demo costs zero credits to show. It needs to be
handable as a document. Requirement IDs here are `DR-n` / `DAC-n` / `PX-n` so they never
collide with `FR-`/`AC-`/`G-`/`T-` in `PRD.md`.

---

## 1. What the page is for

Six questions. The first four are the ones asked at 07:00 SGT; 5 and 6 were added on
2026-11-20 when the ask widened to "daily stats, the P&L, and highlight important upcoming
news" — which turned out to be one panel of arithmetic over data already on disk and one
that needed a feed nobody had asked the platform for.

1. **What happened?** — every transaction, at a glance, without opening a terminal.
2. **Why did it happen?** — the chain from catalyst to fill, with the evidence attached.
3. **How are my holdings doing?** — per-name, with the risk number next to the P&L number.
4. **Where is it going?** — the trend, benchmark-relative, honest about *n*.
5. **What did each session cost?** — one row per session, and the day's number split into
   the book moving versus trades closing (P5, §7A).
6. **What happens next?** — the dated events inside the remaining window, from the platform's
   calendar where it has one and from the plan's own word where it does not (P6, §7B).

Everything else on the page (halt, guardrails, credits) exists to answer the
question underneath those: **"should I let this run again tonight?"**

**The load-bearing framing.** 75% of the rubric is Qoder/Cloud-Agent usage, strategy &
risk design, and reusability — none of which is the return number
(`PRD.md` §2, `COMPETITION_RULES.md`). So this page is **not a trading terminal, it is
the evidence surface for a control system.** A panel that looks impressive and cannot be
traced to a journal line is worse than no panel, because it is the thing that makes a
judge stop trusting the rest. Every requirement below is written to the standard
**"could I defend this row to a skeptical reviewer using only files in this repo?"**

That is also why the page ships the *refusals* next to the *fills*. What the agent
declined to do is the most legible evidence of judgement available, and it is free.

---

## 2. Current state: built, specified, and broken

`report.py` is the only dashboard builder: `collect()` assembles from journal →
`render()` emits inline HTML → `write()` puts `index.html` + `data.json` in `dashboard/`.

| §5.4 panel | State today | Evidence |
|---|---|---|
| Header "am I okay" (NAV, day, since-freeze, drawdown, gross, state) | **built** | `report.render` kpi grid, [agent/report.py:210](file:///Users/chitboon/qwen/qoder/agent/report.py#L210) |
| Halt banner + warnings | **built** | [agent/report.py:226](file:///Users/chitboon/qwen/qoder/agent/report.py#L226) |
| Panel 1 return curve | **built, empty** — needs 2 sessions | `_sparkline`, [agent/report.py:159](file:///Users/chitboon/qwen/qoder/agent/report.py#L159) |
| Panel 4 trade table | **not built** | no fills source exists, see PX-2 |
| Panel 5 position ledger | **not built** | positions never read by `collect()`, see PX-3 |
| Panel 2 risk stats | **not built** — and mostly cut, see §7 | — |
| Panel 3 overnight narrative | **not built** — cut to `no_trade_reason` + thesis, see §7 | — |
| Panel 6 guardrail telemetry | **partly built** (4 rows, no used-vs-cap bars) | [agent/report.py:265](file:///Users/chitboon/qwen/qoder/agent/report.py#L265) |
| Panel 7 event map | **not built** | — |
| Panel 8 decision queue | **not built** (acks are collected but never rendered) | `collect` gathers `acks`, [agent/report.py:121](file:///Users/chitboon/qwen/qoder/agent/report.py#L121) |
| Panel 9 rubric self-check | **not built** | — |
| `dashboard/briefing.md` deliverable | **not built** — `write()` emits two files only | [agent/report.py:345](file:///Users/chitboon/qwen/qoder/agent/report.py#L345) |

### 2.1 The defects this PRD exists to fix

D-1…D-4 were found by reading the code against §5.4; D-5…D-8 were found by building it,
which is the difference between a spec review and a test; **D-9 and D-10 were found by running
it against the venue**, which is a third category again — neither surfaced anywhere a fixture
could reach, because both are shapes of real reply bytes. All of these are verified, not
inferred.
Each one silently defeats a §5.4 requirement, and none of them is a layout problem.

**D-1 · The "why" is dropped at the gate boundary.**
`CANDIDATE_KEYS` explicitly admits a `why` field ([agent/cli.py:72](file:///Users/chitboon/qwen/qoder/agent/cli.py#L72)),
so a candidate carrying a thesis validates and proceeds — then
`_as_leg` maps only `setup` and `reason` and never reads `why`
([agent/gate.py:797](file:///Users/chitboon/qwen/qoder/agent/gate.py#L797)), and
`_leg_dict` does not emit it ([agent/gate.py:91](file:///Users/chitboon/qwen/qoder/agent/gate.py#L91)).
The radar's `why`, `event`, `refs`, `confidence` and `mode`
([templates/radar_prompt.md:63](file:///Users/chitboon/qwen/qoder/templates/radar_prompt.md#L63))
therefore never reach `plan/last_decision.json`, which is the *only* plan artefact
`collect()` reads. **A field that is accepted and then discarded is worse than a field
that is rejected**, because the producer believes it was recorded. Consequence: §5.4's
trade table ("thesis, invalidation") and its affordance ("every claim links to the raw
JSON") are both unimplementable until this is fixed. → **PX-1**

**D-2 · There is no transaction record.**
`FILLS_FILE` is declared ([agent/ledger.py:32](file:///Users/chitboon/qwen/qoder/agent/ledger.py#L32))
and rebound in `tests/fake_broker.py:332`, but **no production code writes it.** What
executed orders actually leave behind is `journal/intents.jsonl` (write-ahead, full
payload) and `journal/intent_terminal.json` — and the terminal detail for a successful
send is `{"order_id": …, "stage": "submitted"}`
([agent/executor.py:246](file:///Users/chitboon/qwen/qoder/agent/executor.py#L246)).
**No fill price, no cumulative qty, no fee, no realized P&L.** The truth lives only at the
broker (`ORDERS_TOOL = "sim_trade_history_order_list"`,
[agent/broker.py:48](file:///Users/chitboon/qwen/qoder/agent/broker.py#L48)). So "quick
glance on the transaction" currently has no source table. → **PX-2**

**D-3 · Holdings are read for risk and never written for display.**
`AccountState.positions` is populated from `t.positions()`
([agent/identity.py:96](file:///Users/chitboon/qwen/qoder/agent/identity.py#L96)) and
`monitor` already builds a held-map keyed by symbol
([agent/monitor.py:286](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L286)) — but
`collect()` persists no position list, only `stops.json`. So the page can say gross is
12.4% and cannot say of what. The data is one already-made call away; only persistence
is missing. → **PX-3**

**D-4 · The trend has no per-name series, and the diff it promises is gitignored.**
`nav_history.jsonl` tracks aggregate NAV per session
([agent/monitor.py:95](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L95)), so the
curve can only ever be account-level; "how is *each holding* doing over time" has no
series at all. Separately, `.gitignore` contains `dashboard/` **and** `plan/`, which
directly contradicts §5.4's "day-over-day diff" affordance and the stated design reason
for choosing static HTML ("git-diffable"). You cannot diff an ignored directory. → **PX-4**, **PX-5**

**D-5 · The gate honours a candidate's `qty` — found by writing DAC-2, 2026-11-19.**
`run_gate` re-sizes only when the arrived quantity is absent:
`if not leg.is_exit and leg.qty in (0, None)`
([agent/gate.py:748](file:///Users/chitboon/qwen/qoder/agent/gate.py#L748)). A candidate
that *supplies* `qty` keeps it. The caps in `apply_leg_filters`/`reduce_batch` still trim
the leg, so this cannot breach gross or the per-name limit — but the specific share count
can be the research layer's, which is the one thing the architecture promises it is not
(PRD D-3; [agent/gate.py:1](file:///Users/chitboon/qwen/qoder/agent/gate.py#L1) claims
"it does not size"). This is **not** a dashboard defect; it is listed here because it is
what an acceptance test is for. DAC-2 was written to prove the promise and the promise
does not currently hold, so **DAC-2 is specified against the intended behaviour and is
deliberately left RED** rather than softened — a test that asserts less than the design
promise is worse than no test. The fix is one condition in the sizing path and is left to
a human decision, not bundled into a UI build.

*How the RED is parked (2026-11-19):* `tests/test_gate.py::CandidateFileCannotSize` asserts
the full promise and carries `@unittest.expectedFailure`, so the suite stays green while the
behaviour stays false and a fix turns it into a loud *unexpected success*. An ordinary failing
test in a suite nobody re-runs between sessions is indistinguishable from a broken build, and
inside a seven-session window that ambiguity costs mornings.

*Partially closed the same evening:* the comment in `agent/cli.py` that asserted "the gate
ignores a candidate `qty` and sizes from policy" was a claim about code that did not hold,
and now states the actual behaviour with a pointer here. The comment was the defect's
cover, not its fix — `run_gate` still honours a supplied `qty`.

*Closed 2026-11-20, on the user's go-ahead:* the sizing branch is now unconditional for
entries ([agent/gate.py:748](file:///Users/chitboon/qwen/qoder/agent/gate.py#L748)). An
arriving `qty` is overwritten and the substitution is journalled as a note —
`US.IWM: candidate asked 40, gate sized 55 (net_cap)` — so the research layer's opinion is
visible as an opinion instead of travelling disguised as a decision. Exits keep their
quantity, which is the position actually held rather than a sizing claim. `@unittest.
expectedFailure` came off `DAC-2` and the test now runs; the two fee-floor tests in
`tests/test_seal_and_policy_dependence.py` had to be rebuilt too, because they had reached
a sub-minimum notional by *supplying* `qty: 2` — a floor proved through the sizing hole was
not proved, and they now force the same tiny leg with `risk_per_trade_pct_nav`.

**D-6 · `journal/benchmarks.json` has no producer — found while wiring P4, 2026-11-19.**
`report.collect()` reads it and `_sparkline()` draws SPY and QQQ from it, but nothing in
`agent/` or `scripts/` ever writes the file, so DR-20's benchmark comparison has silently
had no data. A chart with one line does not look broken; it looks like a decision. Now
fixed at the display layer first: the warning strip states that the curve is unbenchmarked
whenever neither index has two rows. The data half is not a dashboard change — it needs
one `quote_cur_kline` call per index folded into the pass that already fetches candidate
bars, and the credits for it are already inside the monitoring budget (§15.5 F1). Left as a
scheduled pass to write, not a nightly render to invent.

*Closed the same evening:* `monitor.record_benchmarks()` folds the index closes into
`journal/benchmarks.json`, and `cli bars` calls it on every ATR pass. No new request and no
new credits — an index is the same `quote_cur_kline` call as a candidate, with a different
symbol — so the dashboard still asks for nothing of its own. Bar dates are normalised to ISO
(`20260801` → `2026-08-01`) because the benchmark is *joined* to the NAV rows and the per-name
series on date equality, and a mismatched key draws a chart that is merely wrong instead of
one that is visibly missing. A pass over candidates that names no index leaves the existing
series in place rather than rewriting the file with a hole in it.

**D-7 · "Friction inferred from NAV" is a residual, not a fee — found while wiring the
guardrail row, 2026-11-19.**
The broker never prices a fill (G-30: fees land only in the balance), so the only fee number
available is what the balance lost beyond the P&L it can account for. `report` feeds
`ledger.cash_flow()` the realised P&L from fills and the change in open P&L from the per-name
series; whatever is left over is labelled friction. That residual also moves with any other
balance change — and until the series has two sessions it is the *whole* NAV change, which is
how the row came to attribute a rising account's gain to invisible fees. Two guards, both at
the display layer: `cash["computable"]` requires two snapshots *and* a measurable open-P&L
delta, and the row says "not computable yet" instead of printing a number. The alternative is
to price legs from the schedule in `policy.fees`, which would be a number the broker did not
return for that fill — defensible as an *estimate* only if the label changes with it. Not done
here: the label is honest, the window is short, and a mis-attributed cost basis is worse than
an unknown one.

**D-8 · No forward per-name earnings-date source — found while specifying P6, 2026-11-20, open.**
Asked for "important upcoming news", the obvious build is a calendar of upcoming catalysts.
The platform answers half of it: `quote_economic_calendar_hot` returns a dated day's macro
prints with importance, consensus and prior (PX-6). For a *single name*, the earnings tools
on offer
return history — the move that already happened, the price history around it — and nothing in
the toolset exposes a company's next report date. So P6 does not show a firm date for company
catalysts. It shows what the sealed plan asserted, joined to the holding that opened on it,
with the timestamp of the assertion (DR-41), and says "no catalyst on record" where there is
none.

This is a display-layer gap with no data-layer fix available inside the envelope, and it is
the one that actually matters for the remaining window: **a name reporting on a date the plan
did not know is a gap the stops are not sized for** (G-19 measures an overnight move against
ATR, not against a print). The honest mitigations are the ones already in force — the
candidate's `event` field is where a human or a research pass puts a date it found elsewhere,
and P6 makes the absence of one visible instead of assuming none.

**D-9 · The transaction strip buckets by SGT calendar day while a session is an ET night —
found while specifying P5's date rule, 2026-11-20, fixed.**
`session_summary()` groups fills with `str(ts_sgt)[:10]`
([agent/report.py:181](file:///Users/chitboon/qwen/qoder/agent/report.py#L181)) and `_p1()`
then presents `sessions[0]` as *this* session's counters (DR-1). But the regular session runs
22:30→05:00 SGT, so every night straddles two SGT dates: the 22:30–23:59 slice lands in bucket
D and everything after midnight lands in D+1. At the 06:30 render — the one whose entire job is
describing the night that just ended — `sessions[0]` is D+1, and the headline reports only the
post-midnight part of the night while the orders sealed at 22:30 sit in the row below it.
Meanwhile `nav_history`, G-9 and P5 all key the same trades to the trading date that *opened*
that afternoon ET, so the page held two answers to "which night was this?" and the
disagreement was invisible unless you already knew where to look.

Fixed at the data layer, one rule for the whole page: `session_summary` attributes with
`tz.trading_date_of`, the function the risk gates already use, so the bucket key is a session
date rather than a SGT date. **A page whose first question is "what happened yesterday" cannot
bucket yesterday by a clock that rolled over at eight in the evening.** [DAC-19](#9-acceptance-criteria)
pins the rule for *every* session-bucketing surface, because the fix is only real if nothing
else is allowed to reach for `[:10]`.

**D-10 · P1 showed one transaction for an account with ten fills — found on the first
real render, 2026-11-20, fixed.**
`ledger.fills()` joined the broker's order list to our intents and returned only what it
matched. Sixteen of seventeen real orders were discarded, so the page rendered a single row
and the empty space read as a quiet account. That is the worst possible failure for the one
panel whose whole job is "quick glance on the transaction": it was not missing data, it was
*confident wrong data*, and nothing on the page said so. The cause was ours as much as the
broker's — the account carries orders from before this agent existed, and a journal that can
only describe trades it personally authorised cannot describe the account.

Every order the venue returns is now journalled. A row that joins to an intent keeps
`thesis_id` and `classification`; a row that does not is written with
`attribution: "no intent on record"`, an empty `classification`, and its `broker_text`
carried verbatim, and renders as its own row with the reason panel open.
**DR-12's two kinds of join failure are now distinguishable on the page**: a filled leg whose
thesis id cannot be resolved is a governance finding, an order from before the journal is a
fact about the account. [DAC-4](#9-acceptance-criteria) is stated against that difference.

The same pass surfaced a second, quieter bug: `slip_pct` divided by a `None` average on a
resting order, and `_num()` did not exist — six call sites, `NameError` on the first real
run. Both were invisible to the fixture-based suite because the producer had never once run
against a live reply. `tests/test_ledger.py::FillReconciliation` is transcribed from that
reply so the shape is pinned by the venue's bytes, not by our memory of them.

*Escalation, and the one exemption:* unattributed fills made `cli fills` return ESCALATE on
every run, because the pre-existing orders are unattributed *permanently* — a warning that
fires every night is a warning that gets ignored, which would have cost AC-15 its teeth.
[agent/cli.py](file:///Users/chitboon/qwen/qoder/agent/cli.py) now suppresses the alert only
for orders the venue itself tags as self-declared (`M0-PLUMBING-`, `PROBE `,
`manual-option` — the provenance strings this build writes when a human places a trade
outside the plan), and still escalates on any order that carries no tag we can point at. The
weakness is stated rather than hidden: a free-text tag is a *claim*, so an order whose text
merely resembles one of these strings is exempt. Every exempt row still renders on P1 with
`no intent on record`, so the exemption can silence an alert but not the page.

---

## 3. Data layer — required changes

`PX-n` changes are the price of admission for panels P1–P4. All are additive to an
append-only journal; none rewrites history. **Rule for every one: a value the broker did
not return is never written.** Missing is recorded as missing, not as zero —
`unrealized_profit` comes back `null` on a flat account and coerces to `NaN` metrics if
trusted blindly (`PRD.md` §15.3).

### PX-1 · Carry the thesis through the gate (small, blocking, do first)

Add to `Leg` ([agent/gate.py:47](file:///Users/chitboon/qwen/qoder/agent/gate.py#L47)):

```python
why: str = ""            # the radar's one-sentence catalyst rationale
event: str = ""          # the dated catalyst, e.g. "2026-11-19 FY Q3 report"
refs: List[Dict] = []    # [{"tool","title","when"}] — the citations
confidence: float = 0.0  # the model's own number; display only, never a size input
radar_mode: str = ""     # "instrumented" | "blind" — how strong the evidence was
thesis_id: str = ""      # sha256(candidate)[:12], the join key fills point at
```

Map them in `_as_leg`, emit them in `_leg_dict`, admit the four new names in
`CANDIDATE_KEYS`. `thesis_id` is computed, not supplied.

**The ordering constraint that makes this cheap and safe:** `thesis_id` is a hash of the
candidate *as received*, so it is stable across the gate and cannot be used to smuggle a
number — every sizing field is still re-derived. This preserves the invariant the whole
architecture exists for (`PRD.md` D-3, [agent/gate.py:1](file:///Users/chitboon/qwen/qoder/agent/gate.py#L1):
the LLM researches, it does not size). **Acceptance: mutating `qty` in the candidate file
changes no approved number and changes `thesis_id`.**

Do **not** try to carry `why` in the broker order `text`. `order_text` truncates to 70
chars of a 100-byte field ([agent/broker.py:166](file:///Users/chitboon/qwen/qoder/agent/broker.py#L166)),
and its documented value is as a *correlation label* (`PRD.md` §15.3: `sim_trade_input_order`
has no client order id). So: `text` carries `plan_id`/`intent_id`; the thesis lives in
the journal and is joined by id.

### PX-2 · Write a fills journal

`journal/fills.jsonl`, one row per order the broker confirms it received, appended by a
new reconcile step in the nightly pass that reads `ORDERS_TOOL` and joins on `order_id`
from `intent_terminal.json`.

```json
{"ts_sgt": "...", "intent_id": "…", "order_id": "…", "plan_id": "…",
 "thesis_id": "…", "symbol": "NVDA", "side": 1,
 "qty_asked": 40, "qty_filled": 40, "limit_price": 178.4,
 "avg_fill_price": 178.11, "slip_pct": -0.163,
 "broker_status": 4, "classification": "STRATEGIC",
 "setup": "earnings-runup", "is_exit": false,
 "realized_pnl_usd": null, "fee_usd": null,
 "source": "sim_trade_history_order_list", "reconciled_at_sgt": "..."}
```

Hard requirements, each tracing to a measured trap:

- **Normalise symbols before joining.** Sent `US.NVDA`, stored `NVDA` (`PRD.md` §15.3).
- **Never assert `market == 100` on an order record.** Requests use `market: 100`,
  records return `market: 2`. An equality check fails on every US order *silently*.
- **`realized_pnl_usd` is null unless the broker actually returned it**, and `fee_usd` is
  **always null**: the ≈$1.00/order fee appears only in `balance`/`total_asset`, never in
  fill or position records (`PRD.md` §15.5 F3, G-30). Fees are therefore reported at
  account level as *inferred friction* — `ledger.cash_flow()` already computes
  `inferred_fees_usd` ([agent/ledger.py:204](file:///Users/chitboon/qwen/qoder/agent/ledger.py#L204))
  — and the per-row fee cell renders as `~$1.00 (inferred)` or better: the panel shows
  friction per session, not per ticket, and says so.
- **Timestamps are microseconds**, not seconds or millis.
- **Status codes:** 4 = completed fill, 5 = cancelled, 2 = live
  ([agent/identity.py:31](file:///Users/chitboon/qwen/qoder/agent/identity.py#L31)).
  An unrecognised code is written as `unknown`, never coerced.
- **No re-sending on ambiguity.** A reconcile that cannot answer is `BLOCKED`, and
  recovery is to read the order list again, not to submit (`templates/pass_protocol.md:45`).

### PX-3 · Persist the position snapshot

`journal/positions.json`, overwritten each monitor pass, written from the `held` map that
`monitor` already builds:

```json
{"as_of_sgt": "...", "nav": 99812.4, "source": "sim_trade_position_list",
 "rows": [{"symbol": "NVDA", "qty": 40, "qty_avbl": 40, "cost_price": 176.1,
           "cur_price": 178.11, "mv": 7124.4, "unrealized_usd": 80.4,
           "unrealized_pct": 1.14, "opened_plan_id": "…", "held_sessions": 2}],
 "cash": {"balance": …, "hold": …, "long_mv": …, "total_asset": …, "max_power_long": …}}
```

`unrealized_usd`/`_pct` are **computed from `cost_price` × `cur_price`**, not taken from
the broker's `profit` field, precisely because that field is `null`-on-flat and its
marking basis was only partially resolved (`PRD.md` §15.7 T-1). Recomputing it is honest
and cheap. If `cost_price` or `cur_price` is absent, the row is `unmeasured` — it must not
render as `0.00`.

`held_sessions` and `opened_plan_id` require a small new derivation: first appearance in
`position_history.jsonl` (PX-4) and the thesis join (PX-1). **These two fields are the
difference between a holdings table and an explanation of a holdings table.**

### PX-4 · Append a per-name session series

`journal/position_history.jsonl` — one row per held symbol per **trading date**,
idempotent per `(trading_date, symbol)` exactly like `append_nav`
([agent/monitor.py:95](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L95)). Without
the dedupe, a sentinel polling every few minutes turns a peak into "highest since last
poll" — the same bug class that would have silently defeated G-9.

Row: `{"trading_date", "symbol", "close", "mv", "weight_pct", "unrealized_usd"}`.
This is what makes a per-holding trend line and "which name has been dragging" possible.

### PX-5 · Resolve the two structural contradictions

- **`.gitignore` must stop ignoring `dashboard/`.** §5.4 promises a day-over-day diff and
  the static-HTML decision was justified by "git-diffable"; neither is true while the
  directory is ignored. Keep `journal/` and `plan/` ignored (they hold broker replies and
  can carry identifiers); track the rendered page and `data.json`. **Before the first
  commit, run a secret check on `data.json`** — `account_authorized_trd_accs` exposes
  account card numbers and is banned from the dashboard outright
  ([templates/pass_protocol.md:49](file:///Users/chitboon/qwen/qoder/templates/pass_protocol.md#L49)).
- **Emit `briefing.md`** alongside the HTML from the same `data`, so the judge package and
  the cross-day diff have a text form. One `collect()`, two renderers — never two sources.
- **Amend §5.4's "vendored chart lib" to "hand-rolled inline SVG."** Already built that
  way and it is the better call: no build step, offline, diffable, and it keeps the demo
  at zero credits.

### PX-6 · Record the macro calendar (added 2026-11-20, unblocks DR-40, **code done the same day; the reply shape is still unobserved**)

`journal/catalysts.jsonl` — the forward macro events, from
`quote_economic_calendar_hot` called once per upcoming session date. `_hot` is the tool that
takes a `date`; its sibling `_search` requires a keyword and offers no date filter, so it
cannot answer "what prints in the next five sessions". The tool is read-only
and belongs in `broker.READ_TOOLS` beside `KLINE_TOOL`
([agent/broker.py:57](file:///Users/chitboon/qwen/qoder/agent/broker.py#L57)); the envelope
is self-describing, so no policy edit is needed and none is made.

Row, verbatim fields where they exist: `{"event_day", "source", "unique_id", "event_text",
"country", "currency", "event_time", "event_sgt", "star", "predictive", "previous",
"announce", "fetched_sgt"}`. Idempotent per `unique_id` with the newest reply winning, same
shape as `record_benchmarks`; where a reply carries no id the key is a digest of
(day, event_text, country) so a consensus revision overwrites its own event instead of
appearing beside it as a second one.

Two formats are fixed by rule, not by habit (**DAC-20**). `event_day` is stored **ISO** even
though the request is `yyyyMMdd`, because P6 decides "still ahead" with a string compare
against the ISO trading date and a compact date sorts above every ISO one — a feed written
in the request's format would list last month's prints as upcoming, forever, with nothing
broken in the code. `fetched_sgt` and the meta stamp come from the **pass** clock
([agent/cli.py:136](file:///Users/chitboon/qwen/qoder/agent/cli.py#L136)), not
`datetime.now()` — the rule that file states for every other journal write, and the one this
producer initially missed.

*Why the platform and not a model.* `star` (1–3), `predictive` (consensus) and `previous` are
the only numbers here that matter for judging how much a print can move the book, and all
three are returned by the platform. A research pass could name tomorrow's prints from memory
and would be wrong in a way nobody notices; a `WebSearch` gives text with no importance
weighting. So the calendar is a platform feed and the LLM keeps the job it is good at —
deciding what a given print means for a given name.

*What this cannot cover.* There is no platform source for **forward** per-name earnings
dates: the earnings tools return history (**D-8**). P6 therefore
shows company catalysts as the plan's own assertion (DR-41) and does not pretend to be a
complete calendar of single-name risk.

*Second file, for the same reason:* `journal/catalysts_meta.json` records that the fetch
**ran** — `{source, last_fetch_sgt, dates, events_by_date, events_total}`. Without it, a
quiet week and a producer nobody has ever invoked are both an absent `catalysts.jsonl`, and
DR-42 has to tell those apart. It also carries the failure mode this section is honest about:
dates asked, `events_total: 0`, no error is the signature of a parser written against the
wrong reply shape, so `cli catalysts` **escalates** on it rather than letting the panel print
a clean, empty, wrong calendar.

*Status of the field list above.* **Measured on 2026-11-20**, when `cli catalysts` first
ran through the envelope for the five sessions still ahead. The tool promised more than it
delivered in three places, and each is now the shape the code and the fake use:

* `data` is a **flat list of event rows**, not `data.list`. The nesting the documentation
  implied would have returned nothing had `calendar_rows()` followed a hardcoded path;
  because it searches for the first list of dicts carrying `event_text`, the measured shape
  worked on the first try and no code changed.
* `unique_id` came back **`null` on every row**, so the dedup key is the
  `sha1(day|text|country)` fallback rather than the platform's own id. An event the platform
  re-quotes under a different id therefore still lands as one row per day per event text.
* `country` and `currency` carry **full names** (`"United States"`) where the field list
  implied codes (`"US"`, `"USD"`). They are journalled verbatim and displayed verbatim;
  nothing filters on them, so no equality assertion was waiting there to fail.

The measured shape also broke P6 twice in the display, which is where a verbatim field
bites: `currency` carries the *country* name rather than a currency code, so joining the two
printed `United States United States` (`_where()` now dedupes them), and every value already
arrives wearing its unit (`predictive: "3.2%"` beside `unit: "%"`), so concatenating them
printed `3.2% %` — and a row with no consensus printed `— K`, a placeholder dressed as a
measurement. Both rules live in `report._where`/`report._num_cell` and are pinned against
these exact bytes.

`event_time` is epoch **seconds**, which is the one documented claim that held, and
`detail_url` arrives on every row and is deliberately not in `CATALYST_FIELDS` — it is a
link into the vendor's site, not a datum about the trade.

Four of the five dates returned an empty list, which the journal records as a run with
`events_by_date` counts of zero rather than as a missing file — the distinction DR-42 exists
to keep, and the panel renders "asked and quiet" for those nights instead of the gap box.

---

## 4. Panel P1 — Transactions at a glance

*Answers: "what happened?" The single thing I read first.*

**DR-1 · A one-line session summary sits above the fold and is the first thing under the
header.** Format: `2 filled · 1 cancelled · 0 rejected by gate · $1.98 friction · gross
12.4% → 9.1%`. It must be readable in under two seconds and must be true even when the
session is empty — an empty night prints `no tickets · no candidates · <no_trade_reason>`.

**DR-2 · One row per order, newest session first, ordered by `ts_sgt` descending.**
Columns: time (SGT **and** ET, because the session is overnight and the broker stamps ET)
· symbol · side · `qty_filled/qty_asked` · limit → avg fill · slip in % · status ·
setup · **thesis (one line)** · classification badge.

**DR-3 · Gate rejections and human vetoes are interleaved into the same table**, styled as
non-events rather than moved to a separate section. §5.4's principle holds: *what it
refused to do is as visible as what it did.* `journal/rejects.jsonl` already carries
`{plan_id, symbol, requested_qty, reason}`
([agent/ledger.py:264](file:///Users/chitboon/qwen/qoder/agent/ledger.py#L264)) — that is
the source, and it needs no new plumbing.

**DR-4 · Every row is traceable.** The row links to the journal file and the line/`intent_id`
that produced it (`../journal/fills.jsonl`, `../journal/intents.jsonl`). Clicking must not
require a terminal. This is §5.4's affordance and it is what makes the page *evidence*
rather than a screenshot.

**DR-5 · Plumbing is visible but never silent-merged.** `PLUMBING` and `ACTIVITY_MIN`
fills are shown, badged, and excluded from the strategy subtotal
(`ledger.split_by_class`, [agent/ledger.py:298](file:///Users/chitboon/qwen/qoder/agent/ledger.py#L298),
G-32). **A test order quietly counted as a strategy trade would corrupt every return
statistic on the page** — and it is exactly the kind of error that is invisible until the
last day.

**DR-6 · An intent with no matching fill is the loudest thing in the table.** That is the
`UNKNOWN_RESULT` state, and it means the agent does not know whether it holds a position.
Render as a red row: *"submitted, outcome unconfirmed — do not size the next leg off
this."* Hiding it to keep the table clean is the failure mode D-2 exists to prevent.

---

## 5. Panel P2 — Why this transaction happened

*Answers: "why?" — the request that the current build cannot satisfy at all until PX-1 lands.*

**DR-7 · Expand a P1 row into the full decision chain, one step per line, oldest first:**

```
catalyst    2026-11-19 FY Q3 report                         (event)
evidence    "NVDA confirms Q3 guide", news_search 2026-11-18  (refs[], every citation)
research    earnings-runup · zone 176.2–178.9 · conf 0.62 · mode INSTRUMENTED  (candidate)
gate        asked 60 → sized 40 · bound by risk-budget 0.5% NAV · G-4 clear     (Leg + reason)
order       limit 178.40 · intent 3fa1c9… · text "PLUMBING…"                    (fills)
fill        40 @ 178.11 · slip −0.163%                                          (fills)
outcome     +$80.4 open · 1.2 ATR from stop · rung 1 armed                       (positions + stops)
```

**DR-8 · Citations render, they do not summarise.** `refs` items show headline, tool and
date verbatim. The radar's own rule is "no citation, no candidate"
([templates/radar_prompt.md:79](file:///Users/chitboon/qwen/qoder/templates/radar_prompt.md#L79));
if the page shows the assertion without the evidence, it has thrown away the one thing
that makes an LLM-authored thesis reviewable by a human in the morning.

**DR-9 · `mode` is a first-class visual, not metadata.** A candidate produced in
**blind** mode had no broker tools and therefore no price of its own
([templates/radar_prompt.md:27](file:///Users/chitboon/qwen/qoder/templates/radar_prompt.md#L27)).
Blind-mode legs get an amber tag: *"researched without market data — catalysts only;
levels came from the local tape."* The strength of the evidence varies by mode and the
reader has to see that, or the page overstates how much was known.

**DR-10 · Sizing is attributed to the constraint that bound it, per leg.** Not "qty 40"
but "qty 40 because 0.5%-NAV risk budget / G-4 per-name cap was the binding one". The
gate already computes this into `reason`; it is the clearest available proof that the
model had no sizing authority, which is 30% of the score.

**DR-11 · An empty night gets the same treatment as a full one.** `no_trade_reason` from
the radar, plus the gate's `data_gaps`, plus "3 candidates → 0 approved because X".
Silence must be reviewable rather than mysterious (FR-4) — and *declining to trade is a
decision this entry will make more often than any other*, so it needs a display surface
proportionate to how often it happens.

**DR-12 · The chain is reconstructed from ids, never from remembered text.** Join
`fills.thesis_id → last_decision.approved[].thesis_id`. If the join fails, the row shows
**"thesis missing"** as a defect flag — unless the venue's order never came from one of our
intents at all, which is a different fact and says **"no intent on record"** (D-10): a
trade this agent did not make still has to appear, and it must not be accused of being an
unexplained trade of ours. **A transaction with no recoverable why is a
governance finding, not a display gap** — and the page should say so rather than leave a
blank cell that a judge reads as an omission in the story.

---

## 6. Panel P3 — How the holdings are doing

*Answers: "how am I doing, per thing I own?" Source: PX-3 + PX-4 + `stops.json`.*

**DR-13 · One row per position:** symbol · qty · avg cost · last mark **+ as-of time** ·
market value · **weight % of NAV** · unrealized $ **and** % · **distance to stop in ATR%**
· stop rung armed · **cash at risk $** · sector · sessions held · **since-entry vs SPY**.

**DR-14 · The risk number sits next to the P&L number, always.** An unrealized gain that
is 2.9 ATR from its stop is a different fact than the same gain at 0.3 ATR. Showing P&L
alone invites reading luck as skill in a 7-session sample — the exact misreading the
entry pre-registers against (§5.4 small-*n* warning).

**DR-15 · Footer totals, each shown as used-vs-cap rather than as a bare number:**
gross vs the 80% ceiling (G-22) · Σ cash-at-risk vs the 2.0% pre-trade stop budget (G-18)
· free buying power vs the 40% floor (G-20) · cash vs the floor. **This is the §5.4 panel-6
gauge requirement, and it belongs in P3 because that is where the positions that create
the exposure are.** Two figures that are the whole point of the risk shell — G-18 and
G-19 are *budgets, not bounds*, because stops are synthetic and the exit is a marketable
order sent after detection — carry that wording on the page.

**DR-16 · Concentration is stated, not left to be inferred.** Top-name weight and top-2
same-sector weight, with the relevant G-cap as the denominator.

**DR-17 · Per-name sparkline from PX-4** in the row, indexed to entry. If fewer than two
sessions exist, the cell reads `no trend yet — 1 session`, and does not draw a line.

**DR-18 · `unmeasured` is a rendered state.** No mark → `— (no reading)`, never `$0.00`
and never a stale prior. Same rule already governs the header's heartbeat staleness
([agent/report.py:144](file:///Users/chitboon/qwen/qoder/agent/report.py#L144)).

**DR-19 · A position with no stop spec is a red row.** `stops.json` empty for a held name
means it is *defended by nothing*, which on this account is the single most dangerous
state the book can be in (no server-side stop exists, T-2). It must be louder than any
P&L figure on the page.

---

## 7. Panel P4 — Trend

*Answers: "where is it going?" Builds on the existing `_sparkline`; keeps it inline SVG.*

**DR-20 · NAV indexed to 100 at freeze, vs SPY **and** QQQ, identical dates.** Both
benchmarks because a tech-concentrated book flatters against SPY alone (§6). Drawdown
shaded beneath.

**DR-21 · Two counterfactual lines (§6), with the hold-only one first:** *cash-only* (NAV
frozen, "was being in the market better than not?") and *hold-only* (entry weights, never
acted — "**did the active decisions add or destroy value?**"). Cheap, and the most
credible thing on the page.

**DR-22 · Benchmark-relative is the default view, not an option.** A +2% day in a −4% tape
must read correctly without the user asking for it (§5.4 affordance).

**DR-23 · The session-return table renders beside the curve, always.** Per-session
arithmetic return, NAV, gross, tickets, and what the gate refused. With ≤6 points the
curve is decorative; the table is the evidence.

**DR-24 · The small-*n* warning is rendered on the panel, not only in the spec.** "7
sessions cannot establish significance. Annualised Sharpe over this sample is
non-inferential." Pre-registering it is a feature (§5.4).

**DR-25 · Day-over-day diff** of summary counters (P1 line, footer totals, halt/ack state),
enabled by PX-5. So behavioural drift is *seen*, not inferred.

**DR-26 · Acknowledgement state is visible next to the trend.** Unacknowledged reviews step
the caps down (80%→60%→40%→flat, §5.5) and `collect()` already gathers `acks` but never
renders them. **A ladder that silently shrinks tonight's sizes is the mechanism; a reader
who cannot see it has no way to explain a quiet night.**

---

## 7A. Panel P5 — The daily ledger (added 2026-11-20, with P6, on the user's ask for
"daily stats, the P&L")

P4 answers *where the curve is going*. It does not answer the question a morning read
actually starts with: **what did yesterday cost, and which part of it was the book moving
versus the trades closing.** So P5 is a table with one row per US session, oldest-to-newest
down the left, and it is arithmetic over files the build already writes — no new producer,
nothing to wait for.

**DR-36 · One row per session, from `journal/nav_history.jsonl`**, newest first: session
date · NAV · Δ$ and Δ% against the prior session row · % since the freeze · realised P&L
booked in fills attributed to that session · change in open P&L from the per-name series ·
Σ open P&L · gross % · the `note` the sentinel wrote for that row.

**DR-37 · A session with no prior row has no daily change and says `first session on
record`.** The freeze NAV in `policy.meta.account_nav_at_freeze` is the only permitted
origin, and the column that uses it is labelled *since freeze* so it cannot be misread as a
day's move. Printing `+0.00%` for the first row would be inventing a prior close — the same
class of error as the friction residual in D-7, one column earlier.

**DR-38 · Realised per session comes only from `fills.jsonl.realized_pnl_usd`**, attributed
by `tz.trading_date_of(ts_sgt)` — the same date rule G-9 and the NAV rows use, because a
23:30 SGT poll belongs to the session that opened that afternoon ET. **Every panel that says
"session" uses that one function**: P1's counters used the SGT calendar date instead, which
split one night across two rows (D-9). A null stays out of the sum and the cell reads `—`; a
session whose fills are all plumbing shows `0.00` *labelled plumbing*, which is a fact about
the night, not an absence of one. Fees are never attributed per session (G-30: they land only
in the balance) and P5 says so **once**, in the table's caption, not in every row.

**DR-39 · The deadline sits next to the curve.** A trend without a window is decoration: the
header of P5 prints sessions recorded and **US sessions left before trading closes
2026-11-27**, counted with `monitor.trading_calendar` — `policy.window` minus its `closed`
days, the same set the watchdog checks and the catalyst fetch reads — so no panel may hold a
private weekday count (DR-30).

---

## 7B. Panel P6 — What happens next (added with P5, on the same ask to "highlight important
upcoming news")

The brief currently *reacts*. Every dated fact on it is in the past except the seal time.
For a book with roughly six sessions left, the thing that actually moves it is the tape's
next scheduled shock, and the agent's own theses are already written against catalysts —
so an unread calendar is not a missing nice-to-have, it is the risk layer arriving late.

**DR-40 · Macro events render from `journal/catalysts.jsonl`** (producer: **PX-6**): the next
five sessions, ordered by event time, each with the platform's own importance `star`, the
consensus (`predictive`), the prior, and the country/currency. Announced events keep their row
and show `announce`, dimmed — a print that already happened is history the reader needs, not
a gap. Values are verbatim from the reply; the panel formats, it never fills in.

**DR-41 · Company catalysts come only from the plan, and are labelled as the plan's word.**
`entry_context()` already joins a holding to the `thesis_id` that opened it, and a leg carries
`event` ("earnings 2026-11-19 after the close") plus the citation that produced it. P6 lists
those against the holdings with the stamp *asserted by the research pass at `<ts>`, cited in
the plan* — and **"no catalyst on record"** for a holding whose entry carried none. The
platform has no forward per-name earnings date (D-8), so anything more specific would be a
date the broker did not return, which is the one thing this build does not print.

**DR-42 · An empty calendar is a named gap, not an empty table.** With no
`catalysts.jsonl`, P6 prints the command that produces it (`cli catalysts`) and the strip
counts it. A panel that quietly renders nothing when its feed is missing teaches the reader
that nothing is scheduled.

---

## 7C. Two panes — Counters and Diagnosis (added 2026-11-25, on the ask to "show the
trend" and to "capture the decision, and alerts, for diagnosis")

The single column had grown to eleven sections and the reader's two questions had
different audiences: *what does the book look like right now* and *why does the page say
that*. They now sit behind two tabs on one file — still static, still offline, still a
hash (`#book` / `#diag`) so a reload keeps the tab and the 60-second refresh does not
throw the reader back to the top.

**DR-44 · The Book pane opens with one card per counter.** After the four-number strip
(DR-47), each holding is a card:
contract, mark, P&L as a percentage of **cost × qty × lot**, the underlying's daily
closes as a sparkline with the distance from its 5- and 20-day means, and the exit that
protects it. `NO STOP` is rendered on the card, not only in the warning strip, and a card
without a stop never reads green. A holding with no bar series (ANT — the cash leg) says
so instead of drawing a flat line.

**DR-45 · Trend is the underlying's own closes, and it says how old they are.** The series
is `journal/bars/`, the radar's download — labelled `daily closes to <date>` on every
card and on the table under it. It is never presented as a live quote; the locks and
stops still read the 22:35 quote, and this panel states the separation rather than
letting a reader assume the two agree.

**DR-46 · The Diagnosis pane is the page explaining itself.** The decision on disk, one
row per intent with its terminal state folded in, every gate refusal, every alert on
record with a count by kind, the stop book, the breakers, the halt acknowledgements, and
a freshness table naming the as-of clock of each reading. Nothing on that tab is an
instruction; it exists so a stale number or a refused arm can be traced without opening
`journal/` by hand.

*Known limitation, printed on the page:* `positions.json` carries option P&L per share,
not per contract (#28). The cards correct for it and the holdings table says which number
it is showing, rather than the two panels disagreeing in silence.

**DR-47 · The header is four numbers in one sticky strip.** NAV, Day, Since freeze and
Drawdown stay pinned under the tabs while the page scrolls; the seals, the plan sha, the
policy sha and the session date moved to the footer, where provenance belongs and where
they cannot push the counters off the first screen. The old six cards also showed Gross
and State, both of which the body already states — Gross by the exposure bars, State by
the `NO STOP` badges — so the cards were repeating the page rather than summarising it.
Health survives as a single badge at the right end of the strip (`b-ok` only when every
holding is armed *and* the monitor state is `OK`); the halt banner and the warnings strip
are untouched and still come before the counters. Test:
`test_the_header_is_four_numbers_and_the_provenance_sits_in_the_footer`.

**DR-48 · Spend is printed; the balance is printed only once a human entered it.** A
"Credits — what this project has spent" panel lists every counted cloud session
(`journal/credits.jsonl`, one row per `session_id`, deduped so a harvest may be re-run),
the per-kind split, the median radar night and the last run. There is no balance API, so
`remaining` appears only after `python3 -m agent.cli credits set-b0` records B0 from the
Qoder app; until then the page prints **spent** and says in so many words that the
remaining figure is absent by rule (G-31), never that it is zero. The guardrail row is
the same numbers, not a second source.

---

## 8. Rules that bind every panel

- **DR-27 · Journal-only.** Everything renders from `journal/` + `plan/`, never a live
  call — already true of `collect()` and it is why the demo costs zero credits.
- **DR-28 · Staleness is explicit.** Age of the heartbeat gates whether a number is
  labelled "current" or "last recorded". Built; keep.
- **DR-29 · No secrets, ever.** No account card numbers, no `account_authorized_trd_accs`
  output, no identifiers beyond paper account `5829933`. **Blocking CI check, not a
  convention.**
- **DR-30 · Single source of truth for every risk number** is `policy/risk_policy.yaml`,
  and its sha is already in the footer. No panel may hard-code a limit.
- **DR-31 · Never fabricate to fill a cell.** Absent → `— (no reading)` / `unmeasured`.
  Extends the pass protocol's "no number the broker did not return"
  ([templates/pass_protocol.md:29](file:///Users/chitboon/qwen/qoder/templates/pass_protocol.md#L29)).
- **DR-32 · Self-contained and offline.** No CDN, no build step, no server.
- **DR-33 · The page may not be a bypass.** It surfaces the veto and the standing-
  constraint edits §5.5 permits; it must never offer to edit a sealed plan, which would
  sidestep G-1…G-28.
- **DR-34 · The page is rendered twice a day, and the two renders answer different
  questions.** At **06:30** — *yesterday's* plan as executed: what was sealed, what ran,
  what was refused — with tonight marked **"not yet generated · seals 21:15"**, because
  `radar` runs 20:30 and sealing is 21:15. At **21:15, post-seal** — the live plan, and the
  only render in which a veto affordance is honest, since before the seal there is nothing
  to veto. Carried over from the old §5.4 and kept because it is load-bearing: a single
  06:30 render promised "tonight's plan approval status" over an empty table, and a judge
  reads a blank plan panel as sloppiness rather than as a timing artefact. The 21:15 pass
  is a second render of the same artifact, so the veto window has something real to act on.
  *Corrected 2026-11-21:* the schedule never grew a 21:15 render, so between the 06:30 brief
  and the next one the page went on showing yesterday's marks all through a live session —
  the journal moved every five minutes and the file the operator looks at did not. See
  **DR-43**, which is the rule that actually holds.
- **DR-43 · The pass that writes the journal refreshes the page.** `cli monitor` renders
  from `journal/` at the end of every tick, and the artefact carries
  `<meta http-equiv="refresh">` so an open tab follows it. Both halves are needed: the
  render is what makes the numbers current, the reload is what makes the *glance* current,
  and a page that is only correct after a manual reload is a page that is read wrong.
  Two deliberate limits. The render is a side effect, so it may not change the pass's exit
  code — a page that refuses to write because the secret guard tripped is a display
  incident, while that code is what wakes a human about a position. And the reload costs
  an expanded transaction row its open state every minute, which is the price of the ask
  ("quick glance") and was taken knowingly rather than discovered later.
- **DR-35 · No panel may render "nothing" where the true state is "not yet".** An empty
  approved-legs table needs a reason string — `not yet generated`, `sealed and empty
  because <no_trade_reason>`, or `sealed with 0 legs because <gate reason>` — and those are
  three different facts about the night.

---

## 9. Acceptance criteria

- **DAC-1** A `STRATEGIC` buy appears in P1 with fill price, qty, slip and a one-line
  thesis, after one simulated pass against a fixture order list.
- **DAC-2** Mutating `qty` in a candidate file changes no approved quantity and changes
  `thesis_id` (the PX-1 no-smuggling proof).
- **DAC-3** Expanding that row shows the radar's `refs` verbatim and its `mode`.
- **DAC-4** A fill whose `thesis_id` has no match renders **"thesis missing"**, and the
  page's warning strip counts it. An order the venue returns that matches no intent of ours
  renders as **"no intent on record"** and is *not* counted as a missing thesis (D-10).
- **DAC-5** P3 totals reconcile to the header KPIs from the *same* `collect()` pass —
  Σ mv + cash = NAV to the tolerance in `ledger.reconcile` (AC-15).
- **DAC-6** A held name absent from `stops.json` renders red and blocks a green header.
- **DAC-7** An empty night renders a complete page: `no tickets`, `no_trade_reason`,
  caps, halt state. No `None`, no `NaN`, no blank table.
- **DAC-8** Every numeric cell derived from a missing broker field shows `—`, proven by a
  fixture with `unrealized_profit: null` (the §15.3 coercion trap).
- **DAC-9** `fills.jsonl` joins real records whose `market` is `2` while the request said
  `100`, and whose symbols were normalised — asserted by test, since a naive equality
  check fails silently on every US order.
- **DAC-10** `briefing.md` and `index.html` derive from one `collect()`; a test fails if
  the two disagree on any KPI.
- **DAC-11** A secret scan on the artefacts in `dashboard/` finds no digit run of 12 or more
  that cannot be attributed to one of our own identifiers (intent / plan / thesis ids, which
  the page prints on purpose, are masked before the look) and no `account_authorized_trd_accs`
  string. The scan runs *before* the write and blocks all three files if it trips.
- **DAC-12** `python3 -m unittest discover -s tests -t .` stays green (this deployment has no
  pytest); the panels get negative-path tests (null profit, unconfirmed intent, unmeasured
  stop, missing stop spec, empty night) as well as happy paths.
- **DAC-13** At a 06:30 render with no sealed plan, the plan panel reads `not yet generated
  · seals 21:15` — never an empty table (DR-34/DR-35). At a 21:15 render with a sealed
  empty plan, it reads the gate's `no_trade_reason` instead. Same fixture, two asserts.
- **DAC-14** P5's first row shows `first session on record` and prints no Δ$ or Δ%, with a
  fixture containing exactly one NAV row. A second row then shows a Δ that equals the
  difference of those two numbers and nothing else.
- **DAC-15** A fill stamped 23:30 SGT lands in the session that opened that afternoon ET,
  not the calendar day it was polled in — asserted with two fills either side of the date
  line, because the fixture can be built to pass a naive `ts_sgt[:10]` group-by.
- **DAC-16** Δ$ = realised + Δopen P&L for every session where all three are measurable, and
  the row that does not balance prints its own `note` instead of being forced to balance. A
  session with a plumbing-only fill shows `0.00` marked plumbing, never `—`.
- **DAC-17** P6 with no `catalysts.jsonl` renders the producing command and the strip counts
  it as a gap; with the file present it shows ≤5 sessions ahead, star-ranked, with
  consensus and prior verbatim — a fixture whose `predictive` is `null` still shows the event.
- **DAC-18** A holding whose entry leg carried an `event` shows that text *and* its
  assertion timestamp; one that carried none shows `no catalyst on record`. Neither may show
  a date the platform did not return (D-8), which the test asserts by feeding a fixture with
  no macro rows and checking no date appears in the company section.
- **DAC-19** Every surface that buckets a stamp by *session* — P5's realised column, the
  trend table, the morning brief's own per-session summary — calls `tz.trading_date_of` and
  nothing else (D-9). The fixture is two fills either side of SGT midnight inside one real
  night: the brief must report one session holding both orders, which a `ts_sgt[:10]`
  group-by fails by splitting the night in two and calling one half "today".
- **DAC-20** The calendar producer journals `event_day` in ISO whatever format the request
  used, and stamps `fetched_sgt` and the fetch record with the *pass* clock rather than the
  machine's wall clock. Asserted by asking with `20261120` and re-fetching with `2026-11-20`
  and getting one row rather than two, and by pinning `ledger._now_sgt` to an instant the
  wall clock does not share and reading the stamp back.

---

## 10. Build order, sized against what is left

Trading closes **2026-11-27**; submit **11-30**; present **12-08**. Roughly 6 US sessions
remain. The order below is by *blocking-ness*, then rubric value per credit.

| # | Work | Depends on | Why this slot | Status |
|---|---|---|---|---|
| 1 | **PX-1** thesis through the gate + DAC-2/3 | — | ~30 lines. Unblocks all of P2. Do before anything renders, or every historical leg is permanently unexplainable | **done** (`4d4a6fc`); DAC-3 covered, DAC-2 parked as `expectedFailure` against D-5 — **D-5 closed 2026-11-20**, so DAC-2 runs |
| 2 | **PX-2** fills journal + reconcile | — | P1 has no source otherwise. Carries all four §15.3 traps; each is cheaper to hit here than in a judge's hands | **done** (`69f21ca`) |
| 3 | **P1** + **P2** render + tests | 1, 2 | The two asks nothing else can answer | **done** (`74753a4`, tests in `tests/test_report.py`): DAC-1/3/4, plus the approved-leg-wins-a-collision case the fixture found |
| 4 | **PX-3** → **P3** render | — | Independent; positions already in hand | **done** (snapshot + `74753a4`); DAC-5/6/8/9 covered — DAC-6 needed the header rule, so an unguarded name now blocks a green State card |
| 5 | **PX-5** gitignore/`briefing.md`/secret check | 3 | Must land before any commit of `dashboard/` | **done** (`e9297a9`); DAC-7/10/11/13 covered |
| 6 | **PX-4** → **P4** per-name trend + counterfactuals | 4 | Only panel needing a new accumulating series, so it needs the most calendar | **code done**; D-6 closed, so both halves now have a producer and only need the calendar — the next `cli bars` pass writes the indexes, the next sentinel pass extends the per-name series |
| 7 | Polish: caps-as-bars, ack ladder, diff view | 6 | Explicitly phase 2 — cut first | caps-as-bars and the ack ladder shipped inside 3/4; diff view still cut |
| 8 | **P5** daily ledger + DAC-14/15/16 | 4, 6 | The user's "daily stats / P&L" ask, and the only new surface needing **no producer**: `nav_history` + `fills` + `position_history` already hold every column. Pure `collect()` arithmetic, so it can be built today | **done**; DAC-14/16 covered, and building it found **D-9**, so DAC-19 now pins the attribution one function deeper than P5 |
| 9 | **PX-6** → **P6** catalysts + DAC-17/18 | — | The "upcoming news" ask. Needs one read tool in `broker.READ_TOOLS`, one `record_catalysts()` and one subcommand — the same shape as the `fills` feed, ~1 pass of envelope traffic per day | **code done** (tool + `monitor.record_catalysts` + `cli catalysts` + P6); DAC-17/18/20 covered. The **reply shape is still unobserved** — the first real `cli catalysts` pass confirms or amends PX-6, and DAC-20's date-format rule exists because that pass is the one that would otherwise fail quietly |

**Step 6 has a hard calendar dependency and no amount of coding fixes it:** the per-name
series accrues one point per session, so starting it on 11-25 yields two points at close.
**Start PX-4 before it is pretty.** If only one thing moves up the list, move that.

**P5 is buildable today and P6 is not,** which is why 8 precedes 9 despite 9 being the
flashier ask. P5's dependency is the same calendar one as step 6 — its Δ columns need two
sessions of `nav_history` — so the table will render its `first session on record` state for
a day and only then start balancing. That is the honest sequence, and it is exactly the case
DAC-14 pins down so nobody mistakes the empty Δ for a broken renderer.

**Not in scope** (and stated so a reviewer sees a decision, not an oversight): auth,
real-time push, intraday trading from the page, server, publish-to-Qoder-Sites (keep as
the optional demo upgrade), portfolio editing, and any control not already supported by a
CLI command. Nothing on the page may imply an authority the agent does not have.

---

## 11. Cut from §5.4, with reasons

Three §5.4 promises are withdrawn. Each is a scope decision against 6 sessions, not a
disagreement about value.

| §5.4 asked | Verdict | Why |
|---|---|---|
| Panel 2: Sharpe, Sortino, **beta**, information ratio, profit factor | **Cut β/IR/annualised Sharpe; keep max DD, win rate, avg win/loss, per-session log returns** | β and IR on ≤7 observations are noise dressed as risk management, and a skeptical judge will probe exactly that. Raw per-session stats answer the same question honestly. §5.4's own `non-inferential` caveat concedes the point |
| Panel 4: **MFE/MAE on 5-minute closes** | **Cut → replaced by distance-to-stop in ATR%** | Needs an intraday bar store that does not exist — `cmd_bars` fetches daily only (`ktype: 2`, [agent/cli.py:369](file:///Users/chitboon/qwen/qoder/agent/cli.py#L369)). Building 5-min sampling inside 6 sessions costs the sessions. `StopBook` already holds trigger and rung, giving the same *decision* — "how much room is left" — from data in hand |
| Panel 3: 3–5 bullet LLM overnight narrative | **Cut as prose → DR-11 structured `no_trade_reason` + `data_gaps`** | Free-text model narration is the least verifiable item on a page whose entire value is verifiability. If wanted later, it must cite journal lines; until then the structured fields carry it without a new credit spend |
| Panel 9: rubric self-check | **Keep, phase 2** | Genuinely high value for 15% of the score and near-zero engineering cost; simply lower priority than P1–P4 existing at all |

---

## 12. Open questions

1. **Is `avg_fill_price` populated for a partial fill, or only at status 4?** Decides whether
   P1 shows partial fills as first-class or as one intent with `qty_filled < qty_asked`.
   Unverified — needs one real partial fill (`PRD.md` §15.6).
2. **Does `position_list` carry an open date?** If not, `held_sessions` comes from
   `position_history.jsonl` first-appearance, which means it is wrong for anything opened
   before PX-4 started. Acceptable for a 7-session window; say so on the page.
3. **`fee_usd` per ticket stays `null` by design** (fees are only in balance, G-30). If a
   per-order fee ever is reported, `cash_flow`'s `unexplained_usd` residual should flip to
   the direct figure — and the panel label must change from *inferred* to *measured*.
4. **Panel 7 event map** — the radar already returns `event` and the economic calendar is a
   real tool. Cheap to add once PX-1 carries `event`. Currently unfunded; propose for
   phase 2 rather than dropping it.
   **Asked and answered 2026-11-20:** this is P6 (§7B) with PX-6 as its producer. `event`
   does reach the plan (D-3's thesis work carried it), so the single-name half needs no new
   field; the macro half needed a tool nobody had called. What is still open is only the
   per-name *date* (D-8), which no amount of phase-2 work fixes from the platform side.

---

## 13. Provenance

Every claim in §2.1 was read out of this repo on 2026-11-19, not inferred from §5.4:
`CANDIDATE_KEYS` at [agent/cli.py:72](file:///Users/chitboon/qwen/qoder/agent/cli.py#L72) ·
`_as_leg` at [agent/gate.py:797](file:///Users/chitboon/qwen/qoder/agent/gate.py#L797) ·
`_leg_dict` at [agent/gate.py:91](file:///Users/chitboon/qwen/qoder/agent/gate.py#L91) ·
`FILLS_FILE` declared at [agent/ledger.py:32](file:///Users/chitboon/qwen/qoder/agent/ledger.py#L32)
with no production writer · terminal detail at
[agent/executor.py:246](file:///Users/chitboon/qwen/qoder/agent/executor.py#L246) ·
`AccountState.positions` at [agent/identity.py:96](file:///Users/chitboon/qwen/qoder/agent/identity.py#L96) ·
held-map at [agent/monitor.py:286](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L286) ·
`collect()` at [agent/report.py:85](file:///Users/chitboon/qwen/qoder/agent/report.py#L85) ·
`.gitignore` lines `dashboard/` and `plan/`.
Broker behaviours (dual `market` encoding, symbol normalisation, null profit fields,
microsecond stamps, no client order id, fee-in-balance-only) are the measured results in
`PRD.md` §15.3, §15.5 and §15.7 — each cost a live round-trip to learn and is repeated
here so no panel re-derives them.

**§7A, §7B, PX-6 and D-8 (2026-11-20)** were written to the same standard, with one
difference worth stating rather than hiding. P5's columns all trace to writers already in
this repo — `monitor.append_nav`
([agent/monitor.py:95](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L95)),
`monitor.position_history`
([agent/monitor.py:224](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L224)),
`monitor.entry_context`
([agent/monitor.py:176](file:///Users/chitboon/qwen/qoder/agent/monitor.py#L176)),
`tz.trading_date_of`
([agent/tz.py:94](file:///Users/chitboon/qwen/qoder/agent/tz.py#L94)) and
`policy.window.trading_days_remaining` — so it needs no new data and can be exercised today.
P6's macro half rests on a tool this build has **never called**
(`quote_economic_calendar_hot`; its parameters and reply shape above are quoted from the tool
schema and are marked unverified in PX-6), and its per-name half rests on `leg.event`, which
reaches the plan but has not yet been populated by a live research pass. Both panels are
specified from code that exists; only one of them can currently be verified from data that
exists, and the test for the other half runs against a fixture reply, clearly labelled as
one.

**Two rules arrived during the build rather than before it, and both are findings.** D-9 was
found while writing DR-38's date rule, and DAC-19 exists because the fix is worthless if a
second surface is free to bucket by string slice. DAC-20 exists because `cli catalysts`
initially stamped its journal from the machine clock and journalled the request's own
`yyyyMMdd`, which sorts above every ISO date — so the forward calendar would have shown last
month's prints as "still ahead". Both are in the spec because the spec is what the next
reader gets; the code alone would only show the symptom.
