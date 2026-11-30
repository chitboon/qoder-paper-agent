"""Pushing a night's outcome onto a phone without pushing the account with it.

Two ways this feature fails, and the tests split along them. A push that never went
out but was believed is an alarm that does not ring — so every path reports `sent`,
and HTTP 200 is not proof (both channels answer 200 with the failure inside the
body). And a push that says too much puts account-shaped data on a third-party
service, which is the payload this project already keeps out of `journal/`. So the
message is composed from the journal by code, and its one free-text slot is treated
as hostile input.
"""

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import attendance, cli, ledger, monitor, notify, tz   # noqa: E402
from agent import policy as policy_mod                          # noqa: E402

POL = None
SGT = tz.SGT
NOW = dt.datetime(2026, 11, 19, 21, 0, tzinfo=SGT)     # pre-open, a lease still possible
LIVE = dt.datetime(2026, 11, 19, 23, 30, tzinfo=SGT)   # session in progress
KEY = "SCT12345TABCDEF67890"
ACC = "999999999999999999"          # 12+ digits: the shape that may not leave
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "agent", "notify.py")


def setUpModule():
    global POL
    POL = policy_mod.load_policy()


class Isolated(unittest.TestCase):
    """Every artefact the message is built from, in a directory of its own.

    The environment is copied without `QODER_NOTIFY_CONFIG` rather than pointed
    elsewhere: a developer's real key must not be reachable from a test that
    believes it is checking the unconfigured path.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qoder-notify-")
        for name in ("ATTENDANCE_FILE", "ATTENDANCE_LOG", "HEARTBEAT_FILE",
                     "BREAKER_FILE", "ACKS_FILE", "REJECTS_FILE"):
            old = getattr(ledger, name)
            self.addCleanup(setattr, ledger, name, old)
            setattr(ledger, name, os.path.join(self.dir, name.lower()))
        old_plan_dir = ledger.PLAN_DIR
        self.addCleanup(setattr, ledger, "PLAN_DIR", old_plan_dir)
        ledger.PLAN_DIR = os.path.join(self.dir, "plan")
        env = {k: v for k, v in os.environ.items() if k != notify.CONFIG_ENV}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg = os.path.join(self.dir, "notify.json")

    def _config(self, channel="serverchan", key=KEY):
        with open(self.cfg, "w", encoding="utf-8") as fh:
            json.dump({"channel": channel, "key": key}, fh)
        return self.cfg

    def _json(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def _reject(self, ts, reason, symbol="US.IWM"):
        with open(ledger.REJECTS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts_sgt": ts.isoformat(), "symbol": symbol,
                                 "reason": reason}) + "\n")

    def _capture(self, ok=True, why="ok"):
        """Stand in for the network and remember what would have been sent."""
        sent = []

        def fake(url, payload):
            sent.append((url, payload))
            return ok, why
        return fake, sent


class Configured(Isolated):
    def test_nothing_configured_says_where_it_looked_and_sends_nothing(self):
        out = notify.send(POL, job="paper-report", state="OK", path=self.cfg, now=NOW)
        self.assertFalse(out["sent"])
        self.assertIsNone(out["channel"])
        self.assertIn(self.cfg, out["why"])
        self.assertIn("nothing was pushed", out["why"])

    def test_the_environment_variable_is_a_place_to_put_it(self):
        self._config()
        os.environ[notify.CONFIG_ENV] = self.cfg
        fake, sent = self._capture()
        out = notify.send(POL, job="paper-seal", state="OK", sender=fake, now=NOW)
        self.assertEqual(out["channel"], "serverchan")
        self.assertTrue(out["sent"])
        self.assertEqual(len(sent), 1)

    def test_a_typo_in_the_channel_is_an_error_not_an_absence(self):
        """Two different facts, and the fix a human makes is different for each."""
        out = notify.send(POL, job="paper-seal", state="OK",
                          path=self._config(channel="server-chen"), now=NOW)
        self.assertFalse(out["sent"])
        self.assertIn("needs", out["why"])
        self.assertIn(self.cfg, out["why"])

    def test_a_config_that_is_not_json_says_so(self):
        with open(self.cfg, "w", encoding="utf-8") as fh:
            fh.write("channel = serverchan\n")
        out = notify.send(POL, job="paper-seal", state="OK", path=self.cfg, now=NOW)
        self.assertIn("not readable JSON", out["why"])


class Composed(Isolated):
    """The message is a read of the journal, not a dictation by the pass sending it."""

    def test_the_facts_come_from_the_files(self):
        self._json(ledger.plan_path("last_plan.json"),
                   {"plan_id": "plan-20261119-2115",
                    "legs": [{"symbol": "US.IWM"}, {"symbol": "US.QQQ"}]})
        self._json(ledger.HEARTBEAT_FILE, {"ts_sgt": LIVE.isoformat(), "nav": 99412.5})
        self._reject(NOW - dt.timedelta(minutes=20), "no attendance lease")
        body = notify.compose(POL, "paper-execute", "BLOCKED", now=NOW)["body"]
        self.assertIn("paper-execute** — BLOCKED", body)
        self.assertIn("plan-20261119-2115: 2 legs", body)
        self.assertIn("NOT COVERED", body)
        self.assertIn("refusals in the last 12 h: 1", body)
        self.assertIn("99412.5", body)

    def test_a_refusal_two_days_old_is_not_reported_as_tonight_s(self):
        self._reject(NOW - dt.timedelta(days=2), "no attendance lease")
        self.assertNotIn("refusals", notify.compose(POL, "paper-report", "OK", now=NOW)["body"])

    def test_a_halt_the_watchdog_raised_is_named(self):
        """The line worth reading at 03:00: entries are stopped, and by what."""
        self._json(ledger.HEARTBEAT_FILE, {"ts_sgt": LIVE.isoformat()})
        monitor.watchdog_halt(POL, now=LIVE)
        body = notify.compose(POL, "paper-watchdog", "ESCALATE", now=LIVE)["body"]
        self.assertIn("HALT_ACK", body)
        self.assertIn("entries blocked", body)

    def test_a_granted_lease_reads_as_covered(self):
        attendance.grant(POL, spawn=False, now=NOW)
        self.assertIn("attendance: covered",
                      notify.compose(POL, "paper-execute", "OK", now=NOW)["body"])

    def test_a_first_night_with_nothing_on_disk_is_still_a_message(self):
        """No plan, no heartbeat, no refusals. The ping still goes out, because the
        whole point is that silence on the dashboard cannot be told apart from an
        agent that never ran."""
        msg = notify.compose(POL, "paper-report", "OK", now=NOW)
        self.assertEqual(msg["title"], "paper-report: OK")
        self.assertIn("halt: none outstanding", msg["body"])
        self.assertNotIn("legs", msg["body"])


class NothingAccountShaped(Isolated):
    def test_a_line_that_looks_account_shaped_is_withheld(self):
        body = notify.compose(POL, "paper-execute", "OK",
                              line="filled on account %s" % ACC, now=NOW)["body"]
        self.assertNotIn(ACC, body)
        self.assertIn("withheld", body)

    def test_a_field_name_leaks_as_surely_as_a_number(self):
        body = notify.compose(POL, "paper-execute", "OK",
                              line="see authorized_trd_accs in the reply", now=NOW)["body"]
        self.assertNotIn("authorized_trd_accs", body)
        self.assertIn("withheld", body)

    def test_a_journal_row_that_turned_out_account_shaped_is_withheld_too(self):
        """The typed line is not the only way in. A reject reason is a string, and a
        later revision may copy a broker reply into it, so the filter runs over the
        assembled message instead of trusting whoever wrote the row."""
        self._reject(NOW - dt.timedelta(minutes=5), "card_no 6229000012345678 declined")
        msg = notify.compose(POL, "paper-execute", "BLOCKED", now=NOW)
        self.assertNotIn("6229000012345678", msg["body"])
        self.assertIn("withheld", msg["body"])

    def test_a_real_quote_and_a_normal_line_stay_in(self):
        """The filter must not be so keen that it hides the facts it guards: an
        over-broad rule produces a status line that says nothing at 03:00."""
        msg = notify.compose(POL, "paper-execute", "OK",
                             line="3 legs filled, 1 stop raised to 24.15", now=NOW)
        self.assertIn("3 legs filled", msg["body"])

    def test_nothing_account_shaped_reaches_the_wire(self):
        self._config()
        fake, sent = self._capture()
        notify.send(POL, job="paper-execute", state="BLOCKED",
                    line="acc %s qty 5" % ACC, path=self.cfg, sender=fake, now=NOW)
        url, payload = sent[0]
        self.assertNotIn(ACC, url + json.dumps(payload))
        # The key rides in the URL by design (that is the channel's own protocol);
        # what must never appear is it inside the text stored on their servers.
        self.assertNotIn(KEY, json.dumps(payload))

    def test_the_blocklist_does_not_contain_the_thing_it_blocks(self):
        """A literal live account id in the file that sizes trades is a leak in the
        repo, so the rule has to be the shape rather than the number."""
        with open(SRC, encoding="utf-8") as fh:
            self.assertNotIn(ACC, fh.read())


class Sent(Isolated):
    class Resp:
        def __init__(self, raw):
            self.raw = raw

        def read(self):
            return self.raw

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _server(self, raw):
        """Replace the transport, and capture the request as it would leave."""
        box = []

        def fake(req, timeout=None):
            box.append(req)
            return self.Resp(raw)
        return mock.patch.object(notify.urllib.request, "urlopen", side_effect=fake), box

    def test_serverchan_takes_the_key_in_the_url_and_text_in_the_body(self):
        patcher, box = self._server(b'{"code":0,"message":"","data":{"pushid":"1"}}')
        with patcher:
            out = notify.send(POL, job="paper-report", state="OK",
                              path=self._config(), now=NOW)
        self.assertTrue(out["sent"], out["why"])
        req = box[0]
        self.assertEqual(req.full_url, "https://sctapi.ftqq.com/%s.send" % KEY)
        self.assertEqual(sorted(json.loads(req.data.decode())), ["desp", "title"])

    def test_wecom_takes_one_markdown_message(self):
        patcher, box = self._server(b'{"errcode":0,"errmsg":"ok"}')
        with patcher:
            out = notify.send(POL, job="paper-report", state="ESCALATE",
                              path=self._config(channel="wecom", key="abc1234567"), now=NOW)
        self.assertTrue(out["sent"], out["why"])
        payload = json.loads(box[0].data.decode())
        self.assertEqual(payload["msgtype"], "markdown")
        self.assertIn("paper-report", payload["markdown"]["content"])

    def test_an_http_200_carrying_an_error_code_is_not_a_send(self):
        """Both channels answer 200 with the failure in the body. Reading that as
        delivered leaves an operator who believes they were told."""
        patcher, _ = self._server(b'{"code":40001,"message":"invalid key"}')
        with patcher:
            out = notify.send(POL, job="paper-report", state="ESCALATE",
                              path=self._config(), now=NOW)
        self.assertFalse(out["sent"])
        self.assertEqual(out["why"], "invalid key")

    def test_a_reply_we_cannot_read_is_not_a_send(self):
        patcher, _ = self._server(b"<html>a proxy intercepted this</html>")
        with patcher:
            ok, why = notify.post("https://example.invalid", {"title": "t"})
        self.assertFalse(ok)
        self.assertIn("unreadable reply", why)

    def test_a_reply_with_no_success_field_is_not_a_send(self):
        patcher, _ = self._server(b'{"unexpected":true}')
        with patcher:
            ok, why = notify.post("https://example.invalid", {"title": "t"})
        self.assertFalse(ok)
        self.assertIn("no success field", why)

    def test_no_route_is_not_a_send(self):
        with mock.patch.object(notify.urllib.request, "urlopen",
                               side_effect=notify.urllib.error.URLError("no route to host")):
            ok, why = notify.post("https://example.invalid", {"title": "t"})
        self.assertFalse(ok)
        self.assertIn("no route to host", why)

    def test_check_prints_the_route_without_touching_the_network(self):
        boom = mock.Mock(side_effect=AssertionError("--check must not send"))
        with mock.patch.object(notify, "post", boom):
            out = notify.send(POL, job="paper-report", state="OK",
                              path=self._config(), dry=True, now=NOW)
        boom.assert_not_called()
        self.assertFalse(out["sent"])
        self.assertEqual(out["why"], "--check: not sent")
        self.assertIn("***", out["url"])
        self.assertNotIn(KEY, json.dumps(out))
        self.assertIn("NOT COVERED", out["body"])   # the rehearsal shows real text

    def test_the_key_is_identified_but_not_reproduced(self):
        self.assertEqual(notify.mask({"key": KEY}), "SCT1…90 (20 chars)")

    def test_a_short_key_is_masked_wholly(self):
        self.assertEqual(notify.mask({"key": "abc"}), "***")

    def test_a_long_free_text_is_cut_to_the_channel_limit(self):
        msg = notify.compose(POL, "paper-report", "OK", line="x" * 900, now=NOW)
        self.assertLessEqual(len(msg["body"].splitlines()[-1]), notify.LINE_MAX)
        self.assertLessEqual(len(msg["body"]), notify.BODY_MAX)


class Command(Isolated):
    def _args(self, **kw):
        ns = cli.argparse.Namespace(policy=policy_mod.POLICY_PATH, config=self.cfg,
                                    job="paper-report", state="OK", line="", check=False)
        for k, v in kw.items():
            setattr(ns, k, v)
        return ns

    def test_only_an_accepted_push_exits_zero(self):
        self._config()
        with mock.patch.object(notify, "post", lambda url, payload: (True, "ok")):
            self.assertEqual(cli.cmd_notify(self._args()), cli.OK)
        with mock.patch.object(notify, "post", lambda url, payload: (False, "invalid key")):
            self.assertEqual(cli.cmd_notify(self._args()), cli.ESCALATE)

    def test_an_unconfigured_operator_esculates_rather_than_passing_silently(self):
        """The scheduled passes will call this before a key exists. A 0 there reads
        as 'the incident was telephoned home' with no phone attached."""
        self.assertEqual(cli.cmd_notify(self._args()), cli.ESCALATE)

    def test_a_rehearsal_exits_zero_even_with_nothing_configured(self):
        """--check is the command that answers "is this wired up?", and it has to
        succeed at showing the message whether or not a key is installed."""
        self.assertEqual(cli.cmd_notify(self._args(check=True)), cli.OK)

    def test_the_states_a_pass_may_claim_are_a_closed_set(self):
        """Free text would let a pass invent a fourth outcome and have it read on a
        phone screen as one of the three the scheduler acts on."""
        with self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["notify", "--job", "paper-report",
                                           "--state", "PROBABLY_FINE"])


if __name__ == "__main__":
    unittest.main()
