"""Push a short, sanitized status line to the operator's phone.

Two facts shape this file. First, the nightly chain runs while the operator is
asleep, so a run that ends in an escalation is worth nothing unless someone is
told — the dashboard at 06:30 is a record, not an alarm. Second, everything that
leaves this machine to a third-party push service is a leak risk: the account
identifiers and the raw broker payloads have already been kept out of `journal/`
for exactly that reason, so they may not leave either.

So the message is composed HERE, from the journal, by deterministic code. The
model may supply one short line of free text (`--line`), and even that is dropped
if it looks account-shaped. The credential lives outside the repo, in a file this
repository cannot commit, and is never echoed: `--check` prints the channel with
the key masked and the exact text that would be sent.

Failure is reported, never swallowed: a promised ping that did not happen ends
ESCALATE, because "the agent ran and nobody knew" is the state this exists to
prevent.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from . import attendance, gate, ledger, tz

# Home-dir config, deliberately not a repo path: a credential in the working tree
# is one `git add -A` away from being published, and the audit trail is public.
CONFIG_ENV = "QODER_NOTIFY_CONFIG"
CONFIG_PATH = os.path.expanduser("~/.config/qoder-paper/notify.json")

TITLE_MAX = 60
BODY_MAX = 3000
LINE_MAX = 200

# 12+ consecutive digits is the shape of an account/card number on this platform
# (§15.5: the authorisation endpoint's payload carries card numbers). Nothing
# legitimate in a status line has that shape, so a line that does is dropped
# rather than "cleaned". The live account id is caught by this rule and is NOT
# repeated here as a literal: policy says no live acc_id may appear in the file
# the gate reads, and a leak-blocklist that leaks the thing it blocks is worse.
ACCOUNT_LIKE = re.compile(r"\d{12,}")
SECRETS = ("card_no", "authorized_trd_accs")


def config_path() -> Optional[str]:
    for p in (os.environ.get(CONFIG_ENV), CONFIG_PATH):
        if p and os.path.exists(p):
            return p
    return None


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Read the credential file, or return {} for "there is nothing configured".

    A file that exists but is unusable raises instead of returning {}: a typo in a
    channel name is not the same fact as "the operator never set this up", and the
    escalation message has to say which one happened.
    """
    p = path or config_path()
    if not p or not os.path.exists(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except ValueError as exc:
        raise ValueError("notify config at %s is not readable JSON: %s" % (p, exc))
    except OSError as exc:
        raise ValueError("notify config at %s could not be read: %s" % (p, exc))
    if (not isinstance(cfg, dict) or cfg.get("channel") not in ("serverchan", "wecom")
            or not cfg.get("key")):
        raise ValueError('notify config at %s needs {"channel": "serverchan"|"wecom", '
                         '"key": "..."}' % p)
    return cfg


def mask(cfg: Dict[str, Any]) -> str:
    """Identify the credential without reproducing it."""
    key = str(cfg.get("key", ""))
    if len(key) < 8:
        return "***"
    return "%s…%s (%d chars)" % (key[:4], key[-2:], len(key))


def endpoints() -> Dict[str, str]:
    """Channel -> push URL. Both are documented public endpoints of the two
    services; the key is the only secret either one needs."""
    return {
        "serverchan": "https://sctapi.ftqq.com/{key}.send",
        "wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={key}",
    }


def url_for(cfg: Dict[str, Any]) -> str:
    return endpoints()[cfg["channel"]].format(key=urllib.parse.quote(str(cfg["key"])))


def account_like(text: str) -> bool:
    if ACCOUNT_LIKE.search(text or ""):
        return True
    low = (text or "").lower()
    return any(s in low for s in SECRETS)


def compose(policy: Dict[str, Any], job: str, state: str, line: str = "",
            now: Optional[dt.datetime] = None) -> Dict[str, str]:
    """The message, built from the journal. Facts come from code; `line` is the
    only text anybody typed, and it is optional."""
    now = now or dt.datetime.now(tz.SGT)
    title = ("%s: %s" % (job, state))[:TITLE_MAX]
    rows = ["**%s** — %s" % (job, state), "as of %s SGT" % now.strftime("%Y-%m-%d %H:%M")]

    hal = gate.halt_active(policy, now)
    rows.append("halt: %s" % (("HALT_ACK since %s, entries blocked"
                               % str(hal.get("since", ""))[:16]) if hal
                              else "none outstanding"))

    att = attendance.covers(policy, now=now)
    rows.append("attendance: %s (%s)" % ("covered" if att["covered"] else "NOT COVERED",
                                         att["why"]))

    plan = _read_json(ledger.plan_path("last_plan.json"))
    if plan:
        legs = plan.get("legs") or plan.get("approved") or []
        rows.append("plan %s: %d legs approved at seal" % (plan.get("plan_id", "?"),
                                                           len(legs)))
    since = now - dt.timedelta(hours=12)
    rej = [r for r in ledger._read(ledger.REJECTS_FILE)
           if str(r.get("ts_sgt", "")) >= since.isoformat()]
    if rej:
        rows.append("refusals in the last 12 h: %d — last: %s"
                    % (len(rej), str(rej[-1].get("reason", ""))[:120]))

    hb = _read_json(ledger.HEARTBEAT_FILE)
    if hb and hb.get("nav") is not None:
        rows.append("last NAV $%s (heartbeat %s)" % (hb["nav"], str(hb.get("ts_sgt", ""))[11:16]))

    if line:
        rows.append(line[:LINE_MAX])
    # The invariant is on the whole message, not only the typed line. A row from
    # our own journal is trusted to be clean today; a broker message copied into a
    # reject reason by a future pass is not, and 12 digits running together is the
    # shape of the thing that must never reach a third-party push service.
    rows = [r if not account_like(r) else "[row withheld: account-shaped]"
            for r in rows if r]
    return {"title": title, "body": "\n".join(rows)[:BODY_MAX]}


def _read_json(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def post(url: str, payload: Dict[str, Any], timeout: int = 15) -> Tuple[bool, str]:
    """Send it, and read the channel's own success field — HTTP 200 with an error
    code inside is a failure, and a push we believe happened but did not is the
    worst version of this feature."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return False, "HTTP %s: %s" % (exc.code, exc.reason)
    except (urllib.error.URLError, OSError) as exc:
        return False, "transport error: %s" % exc
    try:
        got = json.loads(raw)
    except ValueError:
        return False, "unreadable reply: %s" % raw[:120]
    for field in ("code", "errcode"):
        if field in got:
            return (int(got[field]) == 0,
                    str(got.get("message") or got.get("errmsg") or "ok"))
    return False, "no success field in reply: %s" % raw[:120]


def payload_for(cfg: Dict[str, Any], msg: Dict[str, str]) -> Dict[str, Any]:
    if cfg["channel"] == "wecom":
        return {"msgtype": "markdown",
                "markdown": {"content": "%s\n%s" % (msg["title"], msg["body"])}}
    return {"title": msg["title"], "desp": msg["body"]}


def send(policy: Dict[str, Any], job: str, state: str, line: str = "",
         dry: bool = False, path: Optional[str] = None,
         sender: Optional[Callable[[str, Dict[str, Any]], Tuple[bool, str]]] = None,
         now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Compose, then push — and return what happened, honestly.

    `dry` is the rehearsal the operator can run before trusting a night to this:
    it prints the exact text and the route, with the key masked, and touches no
    network. Nothing here raises for a reason a scheduler can act on; a push that
    failed comes back `sent: False` with the `why`, and `cli notify` turns that
    into a non-zero exit.
    """
    msg = compose(policy, job, state, line=line, now=now)
    tried = path or config_path()
    try:
        cfg = load_config(tried)
    except ValueError as exc:
        return dict(msg, sent=False, channel=None, why=str(exc))
    if not cfg:
        return dict(msg, sent=False, channel=None,
                    why="no notify config at %s ($%s names another place) — nothing "
                        "was pushed" % (tried or CONFIG_PATH, CONFIG_ENV))
    if dry:
        return dict(msg, sent=False, channel=cfg["channel"], key=mask(cfg),
                    url=url_for(cfg).replace(str(cfg["key"]), "***"), why="--check: not sent")
    ok, why = (sender or post)(url_for(cfg), payload_for(cfg, msg))
    return dict(msg, sent=ok, channel=cfg["channel"], key=mask(cfg), why=why)
