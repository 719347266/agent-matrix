"""邮箱一键授权：Gmail / Outlook sign in through the provider's own consent page; tokens stay on this computer."""
import base64
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from agent_matrix.config import load, save
from agent_matrix.models import Config, MatrixError
from agent_matrix.sources import mail, mailoauth


def id_token(email):
    body = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).rstrip(b"=").decode()
    return f"x.{body}.y"


class MailOAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "state").mkdir()
        self.config = Config(mail_google_client_id="gid.apps.example", mail_google_client_secret="gsecret",
                             mail_microsoft_client_id="mid-0000")
        save(self.root / "config.yaml", self.config)
        mailoauth._PENDING.clear()
        mailoauth._ACCESS.clear()

    def test_nothing_registered_means_no_button(self):
        self.assertEqual(mailoauth.available(Config()), {"google": False, "microsoft": False})
        with self.assertRaises(MatrixError):
            mailoauth.start(self.root, Config(), "google")

    def test_the_consent_page_asks_for_mail_with_pkce(self):
        got = mailoauth.start(self.root, self.config, "google")
        q = {k: v[0] for k, v in parse_qs(urlparse(got["url"]).query).items()}
        self.assertTrue(got["url"].startswith("https://accounts.google.com/"))
        self.assertEqual((q["client_id"], q["redirect_uri"], q["state"], q["code_challenge_method"], q["access_type"]),
                         ("gid.apps.example", mailoauth.REDIRECT, got["state"], "S256", "offline"))
        self.assertIn("https://mail.google.com/", q["scope"])
        ms = {k: v[0] for k, v in parse_qs(urlparse(mailoauth.start(self.root, self.config, "microsoft")["url"]).query).items()}
        self.assertIn("IMAP.AccessAsUser.All", ms["scope"]); self.assertIn("offline_access", ms["scope"])

    def test_back_from_the_browser_the_tokens_stay_here_and_refresh(self):
        got = mailoauth.start(self.root, self.config, "microsoft")
        sent = []

        def post(url, form):
            sent.append((url, dict(form)))
            if form["grant_type"] == "authorization_code":
                return {"access_token": "a1", "expires_in": 3600, "refresh_token": "r1", "id_token": id_token("Ann@Outlook.com")}
            return {"access_token": "a2", "expires_in": 3600, "refresh_token": "r2"}   # Microsoft hands out a new refresh token
        with patch.object(mailoauth, "_post", side_effect=post):
            out = mailoauth.finish(self.root, self.config, got["state"], "code-1")
            self.assertEqual(out, {"address": "ann@outlook.com", "provider": "microsoft"})
            self.assertEqual(sent[0][1]["code_verifier"] and sent[0][1]["redirect_uri"], mailoauth.REDIRECT)
            self.assertNotIn("client_secret", sent[0][1])                     # no secret for Microsoft desktop apps
            path = mailoauth._tokens_path(self.root)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(mailoauth.access_token(self.root, self.config, "ann@outlook.com"), "a1")   # still fresh
            mailoauth._ACCESS["ann@outlook.com"] = ("a1", 0)                                            # ran out
            self.assertEqual(mailoauth.access_token(self.root, self.config, "ann@outlook.com"), "a2")
        self.assertEqual(json.loads(path.read_text())["ann@outlook.com"]["refresh"], "r2")
        self.assertNotIn("r2", (self.root / "config.yaml").read_text(), "tokens never go into config.yaml")
        self.assertEqual(mailoauth.status(got["state"]), {"state": "waiting"})   # done only once the mailbox is kept
        mailoauth.complete(got["state"], "ann@outlook.com")
        self.assertEqual(mailoauth.status(got["state"]), {"state": "ok", "address": "ann@outlook.com"})
        mailoauth.forget(self.root, "ann@outlook.com")
        self.assertFalse(mailoauth.has_tokens(self.root, "ann@outlook.com"))

    def test_a_stale_or_unknown_state_is_refused(self):
        with self.assertRaises(MatrixError):
            mailoauth.finish(self.root, self.config, "made-up", "code")

    def test_imap_signs_in_with_xoauth2(self):
        self.assertEqual(mailoauth.xoauth2("a@gmail.com", "tok"), b"user=a@gmail.com\x01auth=Bearer tok\x01\x01")
        account = {"address": "a@gmail.com", "provider": "gmail", "auth": "oauth"}
        self.assertEqual(mail.accounts(Config(mail_accounts=[account])), [account])
        self.assertEqual(mail.public(account)["auth"], "oauth")

        class FakeIMAP:
            capabilities = ()
            def __init__(self, *a, **k): self.how = None
            def authenticate(self, mech, cb): self.how = (mech, cb(b""))
            def login(self, *a): raise AssertionError("no password for an authorized mailbox")
            def logout(self): pass
        with patch.object(mail.imaplib, "IMAP4_SSL", FakeIMAP):
            imap = mail.connect({**account, "_token": "tok"})
        self.assertEqual(imap.how, ("XOAUTH2", b"user=a@gmail.com\x01auth=Bearer tok\x01\x01"))
        with patch.object(mail.imaplib, "IMAP4_SSL", FakeIMAP), self.assertRaises(MatrixError):
            mail.connect(account)                                               # no token: asks to authorize, no guess

    def test_probe_offers_one_click_only_when_it_is_open(self):
        with patch.object(mail, "reachable", return_value=True):
            self.assertEqual(mail.probe("a@gmail.com", oauth={"google": True})["oauth"], "google")
            self.assertNotIn("oauth", mail.probe("a@gmail.com", oauth={"google": False}))
            self.assertEqual(mail.probe("a@hotmail.com", oauth={"microsoft": True})["provider"], "outlook")
            self.assertFalse(mail.probe("a@hotmail.com", oauth={})["ok"])

    def test_the_callback_adds_the_mailbox_after_reading_it(self):
        from agent_matrix import app
        got = mailoauth.start(self.root, self.config, "google")
        tokens = {"access_token": "a1", "expires_in": 3600, "refresh_token": "r1", "id_token": id_token("bob@gmail.com")}
        with patch.object(mailoauth, "_post", return_value=tokens), patch.object(mail, "check", return_value={"ok": True}) as tried:
            page = app._mail_oauth_back(self.root, f"/oauth/mail?state={got['state']}&code=c")   # as the browser sends it
        self.assertIn("邮箱已接入", page)
        self.assertEqual(tried.call_args[0][0]["_token"], "a1")
        boxes = load(self.root / "config.yaml").mail_accounts
        self.assertEqual([(b["address"], b["provider"], b["auth"]) for b in boxes], [("bob@gmail.com", "gmail", "oauth")])
        self.assertNotIn("r1", json.dumps(boxes))
        self.assertEqual(mailoauth.status(got["state"])["state"], "ok")
        # cancelled in the browser: said so, nothing added
        again = mailoauth.start(self.root, self.config, "google")
        self.assertIn("没有授权", app._mail_oauth_back(self.root, {"state": [again["state"]], "error": ["access_denied"]}))
        self.assertEqual(mailoauth.status(again["state"])["state"], "error")
        # a mailbox that cannot be read is not kept, and its tokens go
        third = mailoauth.start(self.root, self.config, "google")
        tokens["id_token"] = id_token("cat@gmail.com")
        with patch.object(mailoauth, "_post", return_value=tokens), patch.object(mail, "check", return_value={"ok": False, "error": "IMAP 没开"}):
            self.assertIn("IMAP 没开", app._mail_oauth_back(self.root, {"state": [third["state"]], "code": ["c"]}))
        self.assertFalse(mailoauth.has_tokens(self.root, "cat@gmail.com"))


if __name__ == "__main__":
    unittest.main()
