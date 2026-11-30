# Nightly pass protocol

Read this once per scheduled run. It is the whole contract between the control
plane (`agent/cli.py`, deterministic, refuses what policy forbids) and the run
that carries broker replies (you). The protocol lives here rather than inside
each automation prompt for the same reason the risk numbers live in
`policy/risk_policy.yaml`: two copies of an instruction drift, and the drift is
invisible until one of them is wrong at 03:00.

Working directory for every command: `/Users/chitboon/qwen/qoder`.

## The loop

1. Run the command your job names, e.g. `python3 -m agent.cli monitor`.
2. Read the exit code: `0` OK · `1` ESCALATE (a decision needs a human) · `2`
   BLOCKED (this pass did not happen).
3. If the output is `BLOCKED: ... request <req_id> (<tool>) is queued and
   unanswered`, the control plane needs a broker reply it cannot fetch itself:
   - `python3 -m agent.cli outbox` → JSON lines with `req_id`, `tool`, `args`.
   - Call each `tool` over the moomoo MCP with exactly those `args` (the tool
     names arrive bare: `sim_trade_cash_info` is `moomoo` → `sim_trade_cash_info`).
   - Return each reply unchanged:
     `python3 -m agent.cli ingest --req <req_id> --tool <tool> --json '<reply>'`
   - Re-run step 1. Repeat at most 4 rounds, then stop and report.
4. Report in three lines: the command, the state, what a human must do next.
5. Then say it out loud, on the phone: `python3 -m agent.cli notify --job <job>
   --state OK|ESCALATE|BLOCKED [--line "<one short line>"]`. The 06:30 page is a
   record; it is not an alarm, and the night is spent while nobody is looking at
   this machine.

## The notification

`notify` builds the message itself from `journal/` and `plan/` — the halt in force,
whether an attendance lease covered the session, the sealed plan's leg count,
refusals in the last 12 hours, the last NAV. **It does not take those numbers from
you**, so there is nothing to get right and no reason to restate them.

- `--line` is the only text you may contribute, it is capped at 200 characters, and
  anything with 12 digits running together in it is withheld before it leaves. If
  your line comes back withheld, that is not a formatting problem: it means you
  copied a broker payload into a status message, and you should stop and say so.
- Never put an account id, a card number, or raw tool output in it, and never
  compose your own HTTP call to a push service instead of using this command. The
  credential lives outside the repo precisely so that no pass can read it, and a
  message that skips the sanitising step is the one leak still available here.
- A non-zero `notify` means the push did **not** go out (no key installed, bad key,
  no route). Report that as the finding. Do not retry it in a loop — a channel
  hammered five times by a sentinel grid is a channel that stops answering.
- `python3 -m agent.cli notify --job x --state OK --check` shows the exact text and
  the masked route without sending. Use it when rehearsing; nothing about `--check`
  leaves the machine.
- `no notify config at ~/.config/qoder-paper/notify.json` is a setup gap owned by a
  human (`templates/notify.example.json` is the shape; the key never goes in the
  repo). Say it once, in the report, and move on — it is not a reason to send the
  status by another route, and least of all by an ad-hoc HTTP call of your own.

## What you may never do

- **Never supply a number the broker did not return.** No invented price, quote,
  ATR, position, quantity, fee or NAV — and no remembered one from an earlier
  pass either. A missing value is reported as missing.
- **Never edit `policy/risk_policy.yaml`, `plan/`, or `journal/` by hand**, and
  never delete or truncate a journal file. Those are the audit trail.
- **Never grant your own attendance lease.** `journal/attendance.json` is a human
  promise that this machine stays awake past the session close, and `execute`
  refuses to open anything without it: this account holds no resting stop (§15.5
  F1), so an unwatched entry is an undefended one. If a pass prints
  `BLOCKED: ... attendance lease ...`, the answer is to escalate — never to run
  `sleephold` from here. A job that can extend its own permission to trade has no
  guardrail, and the promise is exactly the thing the job cannot make for itself.
- **Never work around a BLOCKED.** A refusal is the guardrail working; the fix is
  upstream (a different candidate, a human `ack`), not a reworded command. The
  one BLOCKED with a sanctioned retry is a halt awaiting an acknowledgement, and
  only a human may record that.
- **Never re-send a write whose result is unknown.** `input_order` and
  `cancel_order` are journaled by intent before they are sent; the control plane
  will refuse a second copy, and it is right to. Recovery is to read
  `sim_trade_history_order_list`, not to submit again.
- **Never call `account_authorized_trd_accs`, and never quote its output
  anywhere.** The identity probe is `sim_trade_account_list`, which returns the
  paper accounts with no card numbers; the authorisation endpoint's payload does
  carry account card numbers, so it may not enter `journal/`, the dashboard, a
  commit message or this conversation. `broker.guard_request` refuses it by name,
  so if one of its requests is ever sitting in the outbox it is left unanswered
  and reported — it is not a thing to fetch.
- **Nothing here may reach a live account.** Every tool the envelope asks for is
  `sim_trade_*` (paper-only) or `quote_*`. If a request names any other trading
  endpoint, refuse it and report `BLOCKED` — the competition paper account is
  `5829933` and that is the only thing traded.

## Where state lives

`journal/` is the memory (intents, cash, fills, rejects, breakers, acks, the
heartbeat, `stops.json`, `attendance.json`, `nav_history.jsonl`) and `plan/`
holds the sealed artefacts. If a pass dies mid-way, the next one reads those
files — so the correct response to an unexpected state is to run the command
again, not to reconstruct it by hand. Of those, `attendance.json` is the only
one a job may never write: it records what a human promised about this machine.

## R6 screen repricing — Nov 25, Amendment C

The operator authorised second-valid-quote repricing and qualifying call exits
in legs 2–9 after a human HALT ack and the committed amendment. New buys and
automatic retries are not authorised. Read `STRATEGY_LOCK.md` §8 before proceeding.

1. Journal the dated amendment through `python3 -m agent.cli strategy amend
   --file STRATEGY_LOCK.md --note '<operator instruction>'`. This appends the
   amendment text and document/policy hashes to `journal/strategy.jsonl`.
2. Wait for a human HALT ack newer than the outstanding halt. Never run `ack`.
   Recheck the current halt; a blocking halt means stop. A non-blocking resumption
   permits price-only repricing and retains its `size_scale` for later execution.
3. Fetch `quote_option_screen` for the resolved contracts with `bid_price`,
   `ask_price`, `bid_volume`, `ask_volume` and `open_interest` explicitly requested.
   Immediately record each actual reply with `python3 -m agent.cli strategy
   screen-read --json '<reply>'`. The CLI stamps local receipt time and strips
   unrelated fields; it does not accept a supplied receipt timestamp.
4. Take the second read 60 seconds after the first receipt, using the same query.
   One pair only. Failed reads are recorded as failures, not omitted. Missing
   contracts, invalid bid/ask, absent sizes or insufficient OI mean skip.
   Valid prices may change; the second quote supplies the limit.
5. Run `python3 -m agent.cli strategy reprice --file STRATEGY_LOCK.md` within the
   second read's 120-second fuse. It journals and prints a price-only table plus
   skip reasons, and never queues an order. Do not reuse a pre-ack pair.
6. Before any later execution, re-derive strikes under the unchanged 3% gap rule
   and repeat the quote test for those resolved contracts if necessary. Recheck
   account, caps, aborts, terminal exits, quiescence and attendance. No widening,
   chasing or market orders; a price-only table is not permission to trade.

Two valid screen reads do not establish upstream freshness. Do not describe
this source as real-time, infer lag from fills, or describe a limit as guaranteed
to fill at an observed ask. A larger limit exposes more capital even if a
particular fill receives price improvement. Confirm each authorised call exit
through `cli fills` before the next leg; do not touch the eleven NVDA P130 puts.
