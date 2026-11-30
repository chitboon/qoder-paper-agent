# Submission — an overnight paper-trading agent, and what it taught us

Moomoo x Qoder AI Agent Paper Trading Challenge, 2026. Paper account `5829933`
(US market). Operator in Singapore (SGT), market open 22:30–05:00 SGT.

All figures below come from the broker or from `journal/`. Where a figure is
missing it says so instead of being estimated. Seven US sessions are far too few to
show that a strategy works, so the results are offered as evidence about the
process, not as a track record.

## 1. Summary

We built a deterministic trading control plane: one risk-policy file, a gate, an
executor, synthetic stops, loss breakers and an append-only journal. Qoder ran
around it: a Cloud Agent did research and Desktop automations ran a nightly
schedule. Ending NAV was **$99,168.88 (−0.83%)** after a peak of **$106,415.74**.

The biggest lesson is not about stock picking. **The US market trades while the
operator sleeps, and an LLM agent in the loop is too slow, and too dependent on a
human answer, to act inside that window.** Two failures followed directly:

- **Nov 23:** a whole session went unwatched. NAV fell 4.4%.
- **Nov 27:** an approved trade was never placed because a question waited 4 h 44 min
  for a sleeping operator.

| Measure | Value | Source |
|---|---|---|
| Starting allocation | $100,000.00 | challenge allocation; first journaled NAV $99,994.90 after the Nov 18 plumbing probes |
| Ending NAV (after the Nov 27 close) | **$99,168.88**: cash $97,206.88, two calls marked at $1,962 | `sim_trade_cash_info`, 2026-11-28 04:5x SGT, reconciled by `cli state` |
| Return | **−0.83%** (−$831.12, of which about −$67 is fees) | NAV |
| Peak / largest drawdown | $106,415.74 (Nov 20 close) / about 7.0% from peak | `journal/nav_history.jsonl`, `cash.jsonl` |
| Orders / filled | 34 orders (9 of them IWM plumbing probes), 27 filled | `sim_trade_history_order_list` |
| Breaker rows / human acknowledgements | 34 / 8 | `journal/breakers.jsonl`, `acks.jsonl` |
| Orders refused by our own gate | 1 (an unmarked ANT sell that would have been a naked short) | `journal/rejects.jsonl` |
| Measured Cloud Agent spend | 52.04 credits over 5 harvested radar runs, Nov 19–25 (7.25–13.13 each) | `journal/credits.jsonl` |
| Tests | 484 run on the packaged commit b68ed4b, 482 pass, 1 skipped; 1 fails because its fixture's event date (Nov 20) is now in the past | `python3 -m unittest discover -s tests`, run 2026-11-28 |

## 2. What was built

```
 Qoder Cloud Agent "radar" (20:30 SGT)  ──►  research brief (JSON)
                                               │
 paper-seal 21:15 ─► cli plan --seal ─► plan/  (sized, hashed, frozen)
 paper-execute 22:30 ─► cli execute ─┐
 paper-sentinel-* (5/15 min) ─► cli monitor ─┤  deterministic: policy/risk_policy.yaml,
 paper-watchdog (15 min) ─► cli watchdog     │  agent/gate.py, executor, stop ladder,
 paper-report 06:30 ─► cli report ─► dashboard  breakers, journal/
                                             │
               envelope: CLI queues a request ─► agent calls moomoo MCP ─► cli ingest
```

- **The code decides and the agent carries messages.** Every limit lives in
  [policy/risk_policy.yaml](policy/risk_policy.yaml), and [agent/gate.py](agent/gate.py)
  sizes and refuses deterministically. The LLM never chooses a number. It moves
  requests and replies between the CLI and the broker, as set out in
  [templates/pass_protocol.md](templates/pass_protocol.md).
- **Audit trail.** [PRECOMMITMENT.md](PRECOMMITMENT.md) was committed before the
  first strategic fill. Strategy amendments are journaled with document and policy
  hashes ([STRATEGY_LOCK.md](STRATEGY_LOCK.md)). Every order intent is journaled
  *before* it is sent.
- **Safety rails.**
  - Trading is allowed on the paper account only, by ID.
  - The account-authorisation endpoint, whose output carries card numbers, is
    refused by name.
  - Equity shorting is disabled.
  - Notifications are sanitised before they leave the machine.
  - Only a human may acknowledge a halt or grant the attendance lease, i.e. the
    promise that the machine stays awake.

## 3. Results, as evidence about the process

Per-position P&L from broker fill prices, before fees (options × 100):

| Position | P&L | Note |
|---|---:|---|
| NVDA Dec-18 P130, long 11 | +$1,627 | hedge; closed in 3½ min from instruction on Nov 27 |
| ANT, 100 shares | −$997 | bought 88.00; stop 78.50 gapped through, filled 78.03 |
| AMZN Dec-18 P230, short 1 | −$631 | cash-secured short put, bought back at 7.85 |
| Six Dec-18 calls closed Nov 25 | −$728 | NVDA +235, META +33, TSLA −80, GOOGL C285 −275, GOOGL C310 −317, BE −324 |
| QQQ / AMZN Dec-18 calls (still open) | +$79 / −$115 | marked at the Nov 27 close |
| IWM plumbing probes | +$0.87 | platform tests, not strategy |
| **Total before fees** | **−$764** | NAV change −$831.12, so fees were about −$67 |

The NAV path tells the story better than the total:

- **Nov 20:** the book ran up to $106.4k at the close. No profit-protection rule
  existed.
- **Nov 23:** an unwatched session followed (see L2).
- **Nov 24:** NAV opened at $101.7k.
- **From then on:** drawdown from that peak sat above the 6% breaker, and entries
  stayed halted for the rest of the window.

## 4. Learning points

### L1. An LLM agent is too slow to be the trading hand, and the market runs while we sleep

The operator's own words: *"there are times when I wanted to execute a trade, but it
takes minutes for the agent to execute."* The journal agrees.

| Measured | Value |
|---|---|
| Broker round trip through the agent (queue → MCP call → ingest), 32 samples | median **41 s** |
| Order intent → broker acknowledgement, attended and batched (Nov 25–27) | 12–25 s |
| Duration of the last recorded run of each automation | open-session sentinel **330 s on a 5-min grid**; execute 593 s; seal 51 min; watchdog **32 min and failed**, though it reads only local files |
| Automations auto-paused by repeated failures | 3 of 7 (sentinel, sentinel-close, watchdog) |
| Freshness limit on any read used for an order | 120 s, so one slow turn expires the quote and the pass starts over |

The machine latency was only part of it. The human round trips cost far more:

- **Nov 25:** "execute plan for tonight" at 23:04 SGT. The orders went out
  23:47–23:58, 43–54 min later. In between came a halt, an acknowledgement, a failed
  quote screen, a diagnosis, an amendment and a commit. The operator wrote *"do it
  without authorization"* and *"it's impossible to get exact price agreement due to
  time lag, just do it"*. The guardrails held, correctly, and the cost was time.
- **Nov 27, the good case:** "close the NVDA put at current value" at 23:39:31,
  filled 23:43:06. That path had been prepared and pre-approved the evening before
  (commit `a9dd098`, Nov 26 22:32 SGT), so nothing was left to ask.
- **Nov 27, the bad case:** "buy NVDA, GOOGL and ANT" at 23:45. Seven exchanges
  settled quantity, stop and acknowledgement, and the last "execute now" came at
  00:04:36. The agent then asked one more question. It was answered at **04:48**,
  after the 01:00 no-new-entries cutoff and the 02:00 half-day close. Nothing was
  bought. The agent also failed to notice how much time had passed; it only learned
  the time when it next read the clock.

**What we would change**

1. **Take the LLM out of the execution path.** A small deterministic daemon should
   talk to the broker directly and run the existing gate and stop code. The LLM
   stays in research and planning, where minutes do not matter.
2. **Standing orders sealed before bed.** Each order carries a price band, an exact
   quantity, a stop and an expiry, approved once before 22:30 SGT. The code may
   then execute it without asking anyone. Pre-approval is what made the NVDA close
   take 3½ minutes.
3. **Every in-session question gets a deadline and a safe default**, which is
   normally "do nothing and say so". It also gets a push notification to the phone,
   not just a chat message.
4. **One approval message per request**: quantity, price rule, stop and halt
   scope together, not seven separate turns.
5. **Read the clock after every wait for a human.**

### L2. An unwatched session cost more than any single decision

The Nov 23 US session ran from 22:30 Nov 23 to 05:00 Nov 24 SGT.

- No attendance lease was granted, so nobody had promised the machine would stay
  awake.
- The macOS power log shows the laptop asleep on battery all night, waking only for
  brief system-maintenance checks.
- The watchdog had already paused itself after three consecutive failures; its last
  run, at 23:49 SGT Nov 21, failed. The sentinel's 01:06 SGT Nov 24 run failed and
  paused it in the middle of the session. (sentinel-close tripped later, at 04:16
  Nov 25.) Nothing told anyone.
- `journal/` has no account snapshot between 05:00 Nov 21 and 22:52 Nov 24.

Across that gap NAV went from $106,415.74 to $101,711.44, about −4.4%, with a $26k
book that nothing was watching. The watchdog was designed to catch exactly this,
but it ran on the same machine that was asleep.

**Change:** monitoring has to run somewhere other than the laptop it protects, for
example a cloud scheduler or an external dead-man alarm. A paused automation must
itself send a page.

### L3. A synthetic stop is not a stop, and gains were not protected

This paper account accepts limit orders only (`order_type` 1). Resting stop
orders exist only on live-account endpoints. So every "stop" was code that had to
be awake and polling.

- **ANT:** bought at 88.00 with a stop at 78.50. The first monitor pass after the
  Nov 25 open found it already below the trigger. It filled at **78.03** on exit
  rung 2 (order text `exit-rung2`), below the stop.
- **Open gains:** the Nov 20 run-up to +6.4% had no rule to lock any of it in, and it
  was all given back.

**Change:**

- Size every overnight hold for the gap, not for the stop: G-19, the modelled
  gap-stress limit, is the honest bound.
- Add a trailing or partial profit-lock rule.
- Never hold an entry into a session nobody has promised to watch.

### L4. A breaker that re-fires on every pass wears out the human

While drawdown stayed above 6%, every monitor pass wrote a new halt row, and each
row needed a human acknowledgement. That produced 28 halt rows and 8
acknowledgements, 5 of them within 51 minutes on Nov 27. Each acknowledgement
cleared only the halt already written, so the next pass re-blocked entries the
operator had just approved.

**Change:** latch one halt per condition. Fire again only when it worsens by a
step (say another 1%). Let an acknowledgement name its scope and an expiry.

### L5. Fail closed is right, but measure the platform first

There were 47 "NAV unverified" alerts and 19 "breakers cannot be computed" alerts.
The buying-power check did not account for how a short option is marked, and
`total_asset` may sit at cost basis rather than live marks (still unresolved). Each time, the system
halted instead of guessing, which is correct. It was also noisy, and the noise made
the next halt easier to dismiss.

The Nov 18 plumbing probes, nine tiny IWM orders, found most of these quirks:

- a flat fee of about $1 per order;
- order state visible only 13–16 s after placement;
- the market encoded as `100` on requests but `2` in records;
- no market orders.

They were worth every cent of their $0.87.

### L6. Never resend a write whose result you do not know

7 of the 28 journaled order intents (25%) ended in an "unknown result" state. The
cause was ingesting a wrapped acknowledgement reply instead of its inner data. Each
was resolved later by reading the broker's order history, never by sending it
again. Separately, 20 of 34 broker orders carry no journaled intent. Nine of those
are the IWM plumbing probes, so 11 strategy orders went out without one.

**Change:** one write path, with the reply shape checked at ingest.

### L7. Quotes lag, so test that a quote is valid rather than that it agrees

The first repricing rule required two option-screen reads, 60 s apart, to agree.
They never did, because the market moves. Amendment C replaced the rule: take the
second *valid* read (bid, ask, sizes and open interest all present) within a 120 s
freshness limit. The upstream freshness of a screen quote remains unknown, and we
never describe it as real-time.

### L8. The guardrails held where it mattered

- The gate refused an unmarked ANT sell that would have opened a naked short.
- The operator asked for exactly 50 GOOGL. The only available paths either resized
  the order or bypassed the sizing gate, and the agent used neither.
- The live account was never touched, and the card-number endpoint was never
  called.
- Every policy change shipped as a dated, committed amendment, before any fill that
  depended on it.

The cost of these rails was time (L1). The fix is pre-approval, not weaker rails.

## 5. Qoder and Cloud Agent usage

- **Cloud Agent radar** (`qoder-paper-radar`): a nightly 20:30 SGT research pass
  that returns a JSON brief ([templates/radar_prompt.md](templates/radar_prompt.md)).
  Measured cost: 7.25–13.13 credits per run, 52.04 over five runs, plus 2.02 for two
  setup probes ([evidence/cloud_agents_2026-11-19.md](evidence/cloud_agents_2026-11-19.md)).
  It cannot see a live tape, so it often proposed nothing. That is task #18, still
  open.
- **Qoder Desktop automations:** seven local jobs (seal, execute, sentinel-open,
  sentinel, sentinel-close, watchdog, report). Each run follows one shared protocol
  file, and the morning report also posts back into the controlling session as an
  informational message.
- **Credit balance:** the starting balance B0 must be read from the Qoder app by the
  operator. `journal/credits.json` leaves it unset on purpose, so no remaining-credit
  figure is claimed. Local Desktop session usage is not metered here.

## 6. Reusing this

- `python3 -m agent.cli --help` lists the commands: `state`, `plan`, `execute`,
  `monitor`, `watchdog`, `fills`, `report`, `ack`, `sleephold`, `notify`,
  `strategy`, `credits`, `outbox` / `ingest`.
- Hand-placed legs go through [scripts/](scripts/): `cash_leg.py`, `option_leg.py`
  and `close_leg.py`. All three keep the same journaling and caps.
- To adapt it: change [policy/risk_policy.yaml](policy/risk_policy.yaml) and the
  universe, and keep the protocol. Run `python3 -m unittest discover -s tests`
  (484 tests, standard library only).
- Background docs: [PRD.md](PRD.md) is the design;
  [COMPETITION_RULES.md](COMPETITION_RULES.md) holds rules and platform facts;
  [DASHBOARD.md](DASHBOARD.md) explains the dashboard; [review.md](review.md)
  records the external reviews.

## 7. Limitations, stated plainly

- Seven sessions. Nothing here is statistically meaningful about returns.
- The organisers' emailed rules (valuation timestamp, scope, submission format) were
  never diffed against [COMPETITION_RULES.md](COMPETITION_RULES.md) (task #13).
- Ending NAV is the broker's `total_asset` after the Nov 27 close. The organisers'
  valuation basis may differ.
- The benchmark series in `journal/benchmarks.json` stops at Nov 20, so no
  benchmark-relative figure is claimed.
- Per-trade P&L above excludes fees; NAV includes them.
- The two Dec-18 calls (QQQ, AMZN) remain open past the trading window.
- One test (`test_cli.Cycle.test_the_panel_stops_reporting_a_missing_feed_once_the_producer_ran`)
  hard-codes a Nov 20 event. The panel correctly hides past events, so the test now
  fails. The fixture should be dated relative to the run, and that has not been done.
