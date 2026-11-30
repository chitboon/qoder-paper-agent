# Qoder Cloud Agents deployment — what is live and what the platform refused (2026-11-19)

Everything here was measured this session, not read from documentation. IDs are live
resources in the personal workspace (`ws_00vuynyegy0ow14drwe2`), created for the
Moomoo x Qoder paper-trading agent.

## Deployed

| Resource | ID | State |
| --- | --- | --- |
| Environment | `env_00vvv460e6old66o2kb3` (`paper-radar`) | cloud, `networking.type: limited` |
| Agent | `agent_00vvv881shwqogdid1bs` (`qoder-paper-radar`) | version 4; prompt source `templates/radar_prompt.md` |
| Deployment | `dep_00vvw23nmhjpcaprnhao` (`paper-nightly-radar`) | cron `30 20 * * 1-5` Asia/Singapore, status **active**, pinned to agent v4, first run 2026-11-19 20:30 SGT |
| Sessions | `sess_00vvv95443xfka0rhetv` (probe), `sess_00vvvusy3vzeo848hcxq` (hands-fed pass) | idle, completed |

The agent binds the moomoo connector as a URL MCP server (`https://mcp.qoder.com/api/v1/mcp/servers/mcp_srv_d64477a3…`,
the Qoder gateway address the desktop connector reports; the full value is in the App's
connector settings — the path identifies the connector and carries no credential), and it
has these **disabled at configuration level**:
`sim_trade_input_order`, `sim_trade_cancel_order`, `sim_trade_modify_order`, every
`trading_order_*`, every `crypto_account_*`, every live `account_*` including
`account_authorized_trd_accs`, and `quote_modify_user_security`. A cloud run therefore
has no path to any order and no path to the live account — which is a stronger
guarantee than the prompt-level rule, because it does not depend on the model agreeing.

## Measured facts, in order of consequence

1. **A cloud session cannot authenticate to the moomoo MCP.** Session creation emitted
   `session.error`: `MCP server 'moomoo' tool discovery failed: mcp connect moomoo
   (https://mcp.qoder.com/…): mcp auth failed (HTTP 401): calling "initialize":
   Unauthorized`, `retry_status: exhausted`. The connector is
   `authorizationKind: managed-gateway` with App-held credentials; a QCA session has
   none, the workspace has no vault (`list_vaults` → empty), and this connector
   version exposes no vault-creation tool. **Consequence: the cloud cannot be the
   hands.** PRD option A ("only an agent run may call the MCP") assumed a cloud agent
   run and a desktop agent run were equivalent. They are not: only the desktop holds
   the broker credential, so the nightly sentinel and every order submission stay on
   this machine.

2. **Environment networking also denies MCP by default.** The created environment
   reports `networking: {type: limited, allow_mcp_servers: false, allowed_hosts: []}`,
   and both `create_environment` and `update_environment` reject a `networking` block
   (the skill's own rule: "Never send networking"). So even with credentials, the
   sandbox policy is a second gate.

3. **The App's local→cloud connector sync has nothing to offer.**
   `cloud.configuration / listSources (kind=mcp)` returns `items: []` — no eligible
   candidates at all, filtered by search or not — with
   `syncSemantics.authorizesConnectors: false`. So this is not a "click the toggle"
   gap on our side.

4. **Cost per cloud pass: 0.62 credits (probe, no tools ran) and 1.4 credits (real
   research pass, 2 web searches).** `get_session.usage.total_credits`. §5.6's honest
   caveat had guessed "30 or 150 credits" for one `radar` run and §5.6B capped the night
   at ~140, so the measured pass costs roughly 1/100 of the allowance. That does **not**
   reopen monitoring-by-model: facts 1 and 2 make the cloud path structurally unable to
   watch the account, and the other run types (exception escalations, `journal`
   narrative) are still unmeasured. Recorded in `journal/credits.json`.

5. **`5829933` is a sim account, and the sim family is the whole door.**
   `sim_trade_account_list` returns 8 paper accounts; `5829933` is
   "Moomoo x Qoder AI Paper Trading Agent Challenge", `market_id 100`,
   `account_type 2`. The live account `999999999999999999` does not appear in that
   list, and no `sim_trade_*` call accepts it. `broker.py` already uses `sim_trade_*`
   for everything except the identity probe, which still calls
   `account_authorized_trd_accs` (the card-number payload, sanitised at the boundary in
   `broker.py:361`). Switching the identity probe to `sim_trade_account_list` would
   remove the card numbers from the design entirely rather than filtering them; deferred
   past the first seal deliberately — it touches `identity.py`, `cli.py` and three
   tests, and the guard it replaces works.

6. **`order_type` limit is 1 and the code already sends 1.** `sim_trade_input_order`
   documents `order_type: 1=Limit 3=Market`; the nine account rows all carry
   `order_type: 1`. `broker.LIMIT_ORDER_TYPE = 1` and `guard_request` refuses anything
   else, so the earlier note that "the cloud MCP expects 2" was wrong and no code path
   ever used it. `order_trade_time_type: 2` (pre/post-market) exists for US margin
   accounts and is refused by our own guard with reason — a pre-market fill is priced
   on data nobody is watching.

7. **Order rows report `market: 2` while requests must send `market: 100`.** Two
   different encodings for the same market on the same API (the account list says
   `market_id: 100`). Nothing in the code filters rows by market, which is why this has
   not bitten; anyone adding such a filter would silently match zero rows.

8. **The status-code table in `identity.py` was wrong and would have stalled the first
   strategic night.** See commit `d3fd93d`: 4 is a completed fill, 5 died unfilled, and
   because the history endpoint keeps today's filled rows, `is_quiescent()` would have
   returned False for the rest of every session after the first fill.

## What the cloud pass actually produced

`sess_00vvvusy3vzeo848hcxq` was fed the live tape locally (6 quotes + 2 SEC 8-K rows,
read 2026-11-19 00:43 SGT) and asked for candidates. It returned an empty list and
cited its reason: NVIDIA's FY27 Q3 report had already printed 2026-11-17 17:00 EST, so
the −2.5% tape was digestion rather than a forward catalyst, and the two 8-Ks in the
feed (Lowe's, Target) are off-watchlist. It also declined to emit `entry_zone` levels,
listing "no kline history, no ATR cross-check" in `data_gaps` rather than inventing a
level. That is the behaviour the prompt's anti-fabrication rules are for, and it is the
first piece of evidence for the "LLM names events, the gate sets prices and sizes"
division of labour actually holding under a model that could have padded.

## Reproduce

```
mcp__qca__create_environment / create_agent / create_session / create_deployment
mcp__qca__get_session                       -> usage.total_credits
mcp__qca__list_session_events types=[session.error]   -> the 401
mcp__qoder-settings__manage_app_setting invoke cloud.configuration listSources {kind:"mcp"}
mcp__moomoo__sim_trade_account_list         -> the paper accounts
mcp__moomoo__sim_trade_history_order_list {acc_id:"5829933", market:100}
```
