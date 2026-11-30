# Paper agent brief — US session 2026-11-30

Generated 2026-11-30T23:28:59 SGT · **no sealed plan on disk** · policy `e0f7b9213b4f`

## Status

- NAV — (— on the day, — since the $99,996.19 freeze) · drawdown — · gross — · monitor state —, last heartbeat no reading
- No halt in force.
- Attendance lease: covered (no session is scheduled on this date)
- Credits: **54.06 spent** over 7 cloud session(s), 6 radar pass(es), median 9.43/night · **no B0 on disk** — remaining cannot be printed
- WARNING: monitor heartbeat is no reading — the numbers below are the last recorded reading, not the current one
- WARNING: no gate decision on disk: nothing has been reviewed yet
- WARNING: 19 transaction(s) have no recoverable thesis — they executed, but the journal cannot say why. That is a decision-chain finding, not a display gap (DASHBOARD.md DR-12).
- WARNING: 26 order(s) on the venue match no intent of ours and are journalled as 'no intent on record' — they predate this agent's journal or were placed by hand outside any reviewed plan, and each shows on P1 with the broker's own tag.
- WARNING: 2 holding(s) have no synthetic stop armed (QQQ261218C660000, AMZN261218C265000). Stops are the only exit this account has (T-2), so the book is unguarded however well it is performing.
- WARNING: no upcoming macro events on disk — the calendar producer has never run (`python3 -m agent.cli catalysts`). P6 is blank because of a missing feed, not because the tape is quiet.
- WARNING: no benchmark series on disk (journal/benchmarks.json has no SPY or QQQ row) — the equity curve below is unbenchmarked, so its slope is absolute performance only and says nothing about relative performance yet.

## Transactions

12 order(s) on 2026-11-27: 8 filled, 0 partial, 4 unfilled; 12 strategic, 0 other class; $24.20 deployed.

- 2026-11-27T23:44:13 · 11 sell NVDA261218P130000 @ 3.90 (limit 3.85, slip +1.299%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 11.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `9cd1e0922263` · order `3402010`
- 2026-11-27T23:43:37 · 0 sell NVDA261218P130000 @ 0.00 (limit 3.85, slip —) · 2 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 11.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `9cd1e0922263` · order `3402010`
- 2026-11-27T23:30:22 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.42, slip —) · 5 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 3.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `21e52a6d621d` · order `3385842`
- 2026-11-27T23:30:22 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.60, slip —) · 5 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 3.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `114295f5ad35` · order `3385965`
- 2026-11-27T23:30:22 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.80, slip —) · 5 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 2.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `94bc495a289d` · order `3386014`
- 2026-11-27T23:30:22 · 2 buy NVDA261218P130000 @ 2.11 (limit 2.11, slip +0.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 2.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `4b39e94f32bd` · order `3386072`
- 2026-11-27T23:30:22 · 1 buy AMZN261218C265000 @ 6.20 (limit 6.40, slip -3.125%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - outcome: $-1.10 on 1.0 held (-17.74%)
  - source: `journal/fills.jsonl` · intent `d2e637b24a70` · order `3388747`
- 2026-11-27T23:30:22 · 1 buy QQQ261218C660000 @ 13.78 (limit 13.85, slip -0.505%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - outcome: $-1.01 on 1.0 held (-7.33%)
  - source: `journal/fills.jsonl` · intent `92d4620952c1` · order `3388750`
- 2026-11-27T23:11:34 · 1 sell META261218C600000 @ 19.78 (limit 19.25, slip +2.753%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `92b4019804c7` · order `3399341`
- 2026-11-27T23:11:34 · 1 sell GOOGL261218C310000 @ 0.84 (limit 0.80, slip +5.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `82c20bdb283c` · order `3399343`
- 2026-11-27T23:11:34 · 1 sell GOOGL261218C285000 @ 4.20 (limit 4.20, slip +0.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `0805116f9a69` · order `3399346`
- 2026-11-27T23:11:34 · 1 sell BE261218C200000 @ 2.01 (limit 2.00, slip +0.500%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `83db06fd4fd4` · order `3399348`
- 2026-11-25T23:59:07 · 0 sell BE261218C200000 @ 0.00 (limit 2.00, slip —) · 2 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `83db06fd4fd4` · order `3399348`
- 2026-11-25T23:58:39 · 0 sell GOOGL261218C285000 @ 0.00 (limit 4.20, slip —) · 2 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `0805116f9a69` · order `3399346`
- 2026-11-25T23:58:16 · 0 sell GOOGL261218C310000 @ 0.00 (limit 0.80, slip —) · 2 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `82c20bdb283c` · order `3399343`
- 2026-11-25T23:57:59 · 0 sell META261218C600000 @ 0.00 (limit 19.25, slip —) · 2 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `92b4019804c7` · order `3399341`
- 2026-11-25T23:57:23 · 1 sell TSLA261218C385000 @ 13.60 (limit 13.60, slip +0.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `212552c9ae3f` · order `3399339`
- 2026-11-25T23:51:19 · 1 sell NVDA261218C150000 @ 7.85 (limit 7.85, slip +0.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `d6f9c83c9ded` · order `3399325`
- 2026-11-25T22:47:35 · 100 sell ANT @ 78.03 (limit 78.03, slip +0.000%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC exit-rung2 close monitor r2`. It traded outside any reviewed plan.
  - gate: asked ? → sized 100.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3398791`
- 2026-11-25T22:47:35 · 1 buy AMZN261218P230000 @ 7.85 (limit 12.00, slip -34.583%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC close manual-close`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3398883`
- 2026-11-21T06:34:12 · 1 buy NVDA261218C150000 @ 5.50 (limit 5.90, slip -6.780%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388745`
- 2026-11-21T06:34:12 · 1 buy GOOGL261218C285000 @ 6.95 (limit 6.95, slip +0.000%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388746`
- 2026-11-21T06:34:12 · 1 buy AMZN261218C265000 @ 6.20 (limit 6.40, slip -3.125%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - outcome: $-1.10 on 1.0 held (-17.74%)
  - source: `journal/fills.jsonl` · intent `` · order `3388747`
- 2026-11-21T06:34:12 · 1 buy TSLA261218C385000 @ 14.40 (limit 15.00, slip -4.000%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388748`
- 2026-11-21T06:34:12 · 1 buy META261218C600000 @ 19.45 (limit 21.90, slip -11.187%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388749`
- 2026-11-21T06:34:12 · 1 buy QQQ261218C660000 @ 13.78 (limit 13.85, slip -0.505%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - outcome: $-1.01 on 1.0 held (-7.33%)
  - source: `journal/fills.jsonl` · intent `` · order `3388750`
- 2026-11-21T06:34:12 · 1 buy BE261218C200000 @ 5.25 (limit 8.05, slip -34.783%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388751`
- 2026-11-21T06:34:12 · 100 buy ANT @ 88.00 (limit 88.00, slip +0.000%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC manual-cash manual-cash`. It traded outside any reviewed plan.
  - gate: asked ? → sized 100.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3388812`
- 2026-11-20T16:57:17 · 0 buy IWM @ 0.00 (limit 215.00, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-001 non-executing path test`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382398`
- 2026-11-20T16:57:17 · 1 buy IWM @ 268.29 (limit 268.80, slip -0.190%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-002 fill test 1sh pre`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382409`
- 2026-11-20T16:57:17 · 1 sell IWM @ 268.46 (limit 267.50, slip +0.359%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-003 close of 002 (limit)`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382416`
- 2026-11-20T16:57:17 · 1 sell IWM @ 268.43 (limit 267.50, slip +0.348%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-004 short probe, immediate cover`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382418`
- 2026-11-20T16:57:17 · 1 buy IWM @ 268.43 (limit 269.50, slip -0.397%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-005 cover of 004`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382420`
- 2026-11-20T16:57:17 · 5 buy IWM @ 268.37 (limit 269.00, slip -0.234%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-006 T-1 marks 5sh + T-10 fee`. It traded outside any reviewed plan.
  - gate: asked ? → sized 5.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382474`
- 2026-11-20T16:57:17 · 0 sell IWM @ 0.00 (limit 275.00, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-007 T-9 resting-sell + T-2 unfilled leg1`. It traded outside any reviewed plan.
  - gate: asked ? → sized 5.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382478`
- 2026-11-20T16:57:17 · 5 sell IWM @ 268.51 (limit 267.80, slip +0.265%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `M0-PLUMBING-010 limit exit (market unsupported)`. It traded outside any reviewed plan.
  - gate: asked ? → sized 5.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382480`
- 2026-11-20T16:57:17 · 0 buy IWM @ 0.00 (limit 250.00, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `PROBE identity hold semantics 1of2 (resting buy)`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3382583`
- 2026-11-20T16:57:17 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.42, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 3.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `` · order `3385842`
- 2026-11-20T16:57:17 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.60, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 3.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `` · order `3385965`
- 2026-11-20T16:57:17 · 0 buy NVDA261218P130000 @ 0.00 (limit 1.80, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 2.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `` · order `3386014`
- 2026-11-20T16:57:17 · 2 buy NVDA261218P130000 @ 2.11 (limit 2.11, slip +0.000%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 2.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `` · order `3386072`
- 2026-11-20T16:57:17 · 1 buy GOOGL261218C310000 @ 4.01 (limit 4.60, slip -12.826%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `PLUMBING first CALL leg on this venue manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3386256`
- 2026-11-20T16:57:17 · 0 buy BE261218C175000 @ 0.00 (limit 20.35, slip —) · 5 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `` · order `3386277`
- 2026-11-20T16:57:17 · 1 sell AMZN261218P230000 @ 1.54 (limit 1.40, slip +10.000%) · 4 · STRATEGIC
  - **thesis missing** — nothing in the sealed plan carries `(none)`, so the journal cannot say why this ran (DR-12).
  - gate: asked ? → sized 1.0 · ATR ?%
  - source: `journal/fills.jsonl` · intent `742dcc98d956` · order `3386339`
- 2026-11-20T16:57:17 · 9 buy NVDA261218P130000 @ 2.49 (limit 2.55, slip -2.353%) · 4 · 
  - **no intent on record** — no intent of ours produced this order; the broker's tag is `STRATEGIC OptionHedge manual-option`. It traded outside any reviewed plan.
  - gate: asked ? → sized 9.0 · ATR ?%
  - outcome: unmeasured on 0.0 held (—)
  - source: `journal/fills.jsonl` · intent `` · order `3386560`

## Holdings

Marks as of 2026-11-28T00:00:01.282647+08:00.

| Symbol | Qty | Cost | Mark | Value | % NAV | Unrealized | To stop (ATR) | Rung | Cash at risk |
|---|---|---|---|---|---|---|---|---|---|
| QQQ261218C660000 | 1 | $13.78 | $12.77 | $1,277.00 | 1.3% | $-1.01 (-7.33%) | — | **none armed** | — |
| AMZN261218C265000 | 1 | $6.20 | $5.10 | $510.00 | 0.5% | $-1.10 (-17.74%) | — | **none armed** | — |
| NVDA261218P130000 | 0 | $0.00 | $3.85 | $0.00 | 0.0% | unmeasured | — | **none armed** | — |

- Cash at risk across the book: $0.00 against a G-18 budget of $4,454.72 (4.5% of NAV). Stops are synthetic — there is no server-side stop on this account (T-2).
- Free buying power $194,413.75 against the G-20 floor of $39,597.55 — clear.
- Friction inferred from NAV movement: **$908.66**. Fees never appear in a fill record (G-30, §15.5 F3), so the only honest way to measure them is the shortfall between the NAV change and the P&L we can account for (realised $0.00, change in open P&L $-92.36).

## Trend

| Session | NAV | Session % | Since freeze | Drawdown |
|---|---|---|---|---|
| 2026-11-19 | $100,163.93 | — | +0.17% | +0.00% |
| 2026-11-20 | $106,415.74 | +6.24% | +6.42% | +0.00% |
| 2026-11-24 | $101,711.43 | -4.42% | +1.72% | -4.42% |
| 2026-11-25 | $100,500.10 | -1.19% | +0.50% | -5.56% |
| 2026-11-27 | $98,993.88 | -1.50% | -1.00% | -6.97% |

- Per-name close series: 36 row(s). The hold-only counterfactual is computed in the HTML panel when a name has two sessions and is reported as unavailable until then — never approximated from the account curve.
- Benchmarks: SPY 0 pts, QQQ 0 pts
- Reviews acknowledged: 6 recorded. Skipping a review steps the gross cap down 60% → 40% → 0% on its own (DR-26).
- **Seven sessions cannot establish significance.** These figures are a sample of the whole competition, not evidence of an edge (PRD §9).

## Daily ledger

| Session | NAV | Δ$ | Δ% | Since freeze | Realised | Δ open P&L | Σ open P&L | Gross % | Note |
|---|---|---|---|---|---|---|---|---|---|
| 2026-11-27 | $98,993.88 | $-1,506.22 | -1.50% | -1.00% | — | $-21.49 | $-2.11 | 1.8% | poll |
| 2026-11-25 | $100,500.10 | $-1,211.34 | -1.19% | +0.50% | — | $645.37 | $19.38 | 11.5% | poll |
| 2026-11-24 | $101,711.43 | $-4,704.30 | -4.42% | +1.72% | — | $-716.24 | $-625.99 | 20.3% | poll |
| 2026-11-20 | $106,415.74 | $6,251.81 | +6.24% | +6.42% | — | — | $90.25 | 23.9% | poll |
| 2026-11-19 | $100,163.93 | first session on record | — | +0.17% | — | — | — | — | poll |

- 5 session(s) recorded · 0 US session(s) left before trading closes 2026-11-27 (window list empty), counted with `monitor.trading_calendar` — the same window the watchdog reads (DR-39).
- Realised is `fills.jsonl.realized_pnl_usd`, the open columns are the per-name series, both keyed to the US **session** a stamp belongs to rather than the SGT date it was written on (D-9). Fees are never attributed per session (G-30), so an unexplained slice in a note is where a fee would have to be, not a fee measured.

## Sealed plan

Not yet generated — the plan seals 21:15 SGT. This brief describes the last sealed plan as executed.

Sizes come from the deterministic gate; the model never sizes (PRD D-3). Refusals appear inside the transaction list for the same reason fills do.

## What happens next

**No macro events on record for the sessions ahead.** The producer has never run. The feed is produced by `python3 -m agent.cli catalysts`; until it runs this section says nothing about what is scheduled, which is not the same statement as "nothing is" (DR-42).

Company catalysts are the plan's word, not the platform's: no tool exposes a forward earnings date (D-8), so what follows is the `event` field the research pass wrote on the leg that opened each holding.

| Holding | Catalyst asserted | State | Opened | Citations |
|---|---|---|---|---|
| QQQ261218C660000 | none asserted | no thesis id on this holding | 2026-11-27T23:30:22 | 0 |
| AMZN261218C265000 | none asserted | no thesis id on this holding | 2026-11-27T23:30:22 | 0 |

## Alerts

- 2026-11-25T23:56:59 · close_leg · {"limit": 13.6, "qty": 1, "reason": "Operator-approved fresh Amendment C pair: fixed second bid, leg 3", "side": "sell", "state": "AWAITING_AGENT", "symbol": "US.TSLA261218C385000"}
- 2026-11-25T23:57:23 · close_leg · {"limit": 19.25, "qty": 1, "reason": "Operator-approved fresh Amendment C pair: fixed second bid, leg 4", "side": "sell", "state": "AWAITING_AGENT", "symbol": "US.META261218C600000"}
- 2026-11-25T23:57:59 · close_leg · {"limit": 0.8, "qty": 1, "reason": "Operator-approved fresh Amendment C pair: fixed second bid, leg 5", "side": "sell", "state": "AWAITING_AGENT", "symbol": "US.GOOGL261218C310000"}
- 2026-11-25T23:58:16 · close_leg · {"limit": 4.2, "qty": 1, "reason": "Operator-approved fresh Amendment C pair: fixed second bid, leg 6", "side": "sell", "state": "AWAITING_AGENT", "symbol": "US.GOOGL261218C285000"}
- 2026-11-25T23:58:39 · close_leg · {"limit": 2.0, "qty": 1, "reason": "Operator-approved fresh Amendment C pair: fixed second bid, leg 7", "side": "sell", "state": "AWAITING_AGENT", "symbol": "US.BE261218C200000"}
- 2026-11-27T23:01:38 · breaker · {"state": "REDUCE_GROSS", "why": "drawdown 6.93% >= 6.00%"}
- 2026-11-27T23:07:52 · breaker · {"state": "HALT_ACK", "why": "drawdown 6.64% >= 6.00%"}
- 2026-11-27T23:12:28 · breaker · {"state": "HALT_ACK", "why": "drawdown 6.84% >= 6.00%"}
- 2026-11-27T23:18:26 · breaker · {"state": "HALT_ACK", "why": "drawdown 6.60% >= 6.00%"}
- 2026-11-27T23:45:06 · breaker · {"state": "HALT_ACK", "why": "drawdown 7.15% >= 6.00%"}
- 2026-11-27T23:52:25 · breaker · {"state": "HALT_ACK", "why": "drawdown 7.12% >= 6.00%"}
- 2026-11-28T00:00:01 · breaker · {"state": "HALT_ACK", "why": "drawdown 6.97% >= 6.00%"}

Built by `agent/report.py` from `journal/` and `plan/` only (DR-27). No live quotes, no credentials, no account identifiers beyond the paper account number. Spec: `DASHBOARD.md`.
