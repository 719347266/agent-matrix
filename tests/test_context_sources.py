from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from agent_matrix import account_gate, cloudaccount as ca, context_sources as service, inbox, membership, memories
from agent_matrix.config import load
from agent_matrix.models import MatrixError
from agent_matrix.sources import context_auth as auth, context_readers as readers


class SourceLifecycle(unittest.TestCase):
    def test_zoho_dc_specific_client_and_token_endpoint(self):
        self.cfg.context_oauth_apps = {"zoho.cn": {"client_id": "cn-app", "client_secret": "local-secret"}}
        view = service.view(self.root, self.cfg, self.owner)["zoho"]
        self.assertEqual(view["regions"], ["cn"])
        self.assertTrue(view["oauth"])
        url = urlsplit(auth.start(self.root, self.owner, self.cfg, "zoho", "cn", 49009))
        params = parse_qs(url.query)
        self.assertEqual((url.hostname, params["client_id"][0]), ("accounts.zoho.com.cn", "cn-app"))
        with patch.object(auth, "exchange", return_value={"access_token": "a", "refresh_token": "b"}) as post:
            auth.finish(self.root, self.owner, self.cfg, params["state"][0], "code")
            self.assertEqual(post.call_args.args[0], "https://accounts.zoho.com.cn/oauth/v2/token")
            self.assertEqual(post.call_args.kwargs["form"]["client_secret"], "local-secret")
        with self.assertRaises(MatrixError):
            auth.start(self.root, self.owner, self.cfg, "zoho", "eu", 49009)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        account = {"server": "https://account.example", "user_id": "test-id"}
        self.owner = account_gate.owner_key(account)
        self.cfg = load(self.root / "config.yaml")
        for mock in (
            patch.object(ca, "account", return_value=account),
            patch.object(account_gate, "status", return_value={"allowed": True, "user": self.owner}),
            patch.object(
                membership, "limits", return_value={"plan": "pro", "max_sources": None, "wechat_allowed": True}
            ),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def act(self, kind, op, **fields):
        return service.action(self.root, {"kind": kind, "op": op, **fields}, 49009)

    def test_grant_verified_locally_snapshot_resume_and_forget(self):
        vault = self.root / "vault"
        vault.mkdir()
        (vault / "Alex.md").write_text("---\ntype: contact\n---\nDesign")
        self.assertEqual(self.act("obsidian", "connect", folder=str(vault))["count"], 1)
        self.assertEqual(memories.source_page(self.root, self.owner, "people")["rows"][0]["name"], "Alex")
        self.assertEqual(memories.source_page(self.root, "other", "people")["rows"], [])
        self.assertTrue(memories.source_lines(self.root, "Alex 来访"))
        self.assertIn("obsidian", membership.connected(self.cfg))
        with self.assertRaises(MatrixError):
            self.act("obsidian", "connect", folder="invalid")
        self.assertEqual(service.view(self.root, self.cfg, self.owner)["obsidian"]["count"], 1)
        self.act("obsidian", "pause")
        (vault / "Alex.md").unlink()
        self.assertNotIn("obsidian", membership.connected(self.cfg))
        with self.assertRaises(MatrixError):
            self.act("obsidian", "sync")
        self.act("obsidian", "resume")
        self.assertEqual(self.act("obsidian", "sync")["count"], 0)
        self.act("obsidian", "forget")
        self.assertFalse(service.view(self.root, self.cfg, self.owner)["obsidian"]["connected"])

    def test_stale_read_cannot_restore_revoked_grant(self):
        with patch.object(readers, "read", return_value=[]):
            self.act("hubspot", "connect", token="contract-secret")
        self.assertNotIn("contract-secret", json.dumps(service.view(self.root, self.cfg, self.owner)))

        def overlap(*args):
            self.act("hubspot", "forget")
            return [readers.row("person", "A", "Alex")]

        with patch.object(readers, "read", side_effect=overlap), self.assertRaises(MatrixError):
            self.act("hubspot", "sync")
        self.assertEqual(memories.source_page(self.root, self.owner, "people")["rows"], [])

    def test_quota_blocks_connection_before_network_and_pause_on_downgrade(self):
        with (
            patch.object(membership, "limits", return_value={"max_sources": 0, "wechat_allowed": False}),
            patch.object(readers, "read") as get,
        ):
            out = self.act("hubspot", "connect", token="test")
            self.assertEqual(out["code"], "SOURCE_LIMIT")
            get.assert_not_called()
        with patch.object(readers, "read", return_value=[]) as get:
            self.act("hubspot", "connect", token="test")
            with (
                patch.object(membership, "selection", return_value={"allowed": []}),
                self.assertRaises(MatrixError),
            ):
                self.act("hubspot", "sync")
            self.assertEqual(get.call_count, 1)

    def test_oauth_state_pkce_cancel_replay_and_owner(self):
        self.cfg.context_oauth_apps = {"google_workspace": {"client_id": "test-app"}}

        def state():
            url = auth.start(self.root, self.owner, self.cfg, "google_workspace", "us", 49009)
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params["code_challenge_method"], ["S256"])
            return params["state"][0]

        with self.assertRaises(MatrixError):
            auth.finish(self.root, "other", self.cfg, state(), "code")
        with self.assertRaises(MatrixError):
            auth.finish(self.root, self.owner, self.cfg, state(), "")
        key = state()
        with patch.object(auth, "exchange", return_value={"access_token": "a", "refresh_token": "r"}) as exchange:
            _, creds, _ = auth.finish(self.root, self.owner, self.cfg, key, "code")
            self.assertEqual(creds["refresh_token"], "r")
            self.assertIn("code_verifier", exchange.call_args.kwargs["form"])
            with self.assertRaises(MatrixError):
                auth.finish(self.root, self.owner, self.cfg, key, "code")
            self.assertEqual(exchange.call_count, 1)

    def test_crm_relations_are_provider_scoped_and_local_read_failure_preserves_snapshot(self):
        records = [
            readers.row("person", "1", "Alex", "sales", refs=["company:2"]),
            readers.row("company", "2", "North"),
            readers.row("deal", "3", "Renewal", refs=["company:2"]),
            readers.row("activity", "4", "Call", refs=["person:1"]),
        ]
        with patch.object(readers, "read", return_value=records):
            self.act("hubspot", "connect", token="fake")
        with (
            patch.object(readers, "read", side_effect=OSError("private text")),
            self.assertRaisesRegex(MatrixError, "读取失败"),
        ):
            self.act("hubspot", "sync")
        self.assertNotIn("private text", json.dumps(service.view(self.root, self.cfg, self.owner)))
        own = memories.source_page(self.root, self.owner, "people")["rows"][0]
        self.assertEqual(set(own["related"]), {"Call", "North", "Renewal"})
        memories.replace_source(self.root, self.owner, "salesforce", [readers.row("person", "1", "Alex")])
        self.assertFalse(memories.source_lines(self.root, "Alex"))
        self.assertEqual(len(memories.source_page(self.root, self.owner, "people")["rows"]), 2)

    def test_calendar_briefs_dedupe_preparation_and_followup(self):
        start = datetime(2026, 12, 1, 5, tzinfo=timezone.utc)
        event = readers.row(
            "event",
            "meeting",
            "Roadmap",
            start=start.isoformat(),
            end=(start + timedelta(hours=1)).isoformat(),
            attendees=["Alex"],
        )
        records = [event, readers.row("person", "2", "Alex", "设计主管")]
        with patch.object(readers, "read", return_value=records):
            service._connect(self.root, self.owner, self.cfg, "google_workspace", {"access_token": "fake"}, "")
        for delta in (-20, -19, 65, 70):
            service.calendar_briefs(self.root, ["google_workspace"], start + timedelta(minutes=delta))
        messages = inbox.messages(self.root)
        self.assertEqual(len(messages), 2)
        summary = str(messages)
        for label in ("会前准备", "会后跟进", "设计主管"):
            self.assertIn(label, summary)
