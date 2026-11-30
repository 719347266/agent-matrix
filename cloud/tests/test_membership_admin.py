"""两档会员的人工开通：grant / revoke / show / list、顺延、歧义拒绝、演练与 --yes、只追加记录、旧档位迁移、计数补报。"""
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text

from superlist_cloud.cli import main
from superlist_cloud.models import LoginIdentity, MembershipLedger, Subscription, UsageReport, User, now

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cli(app, monkeypatch, capsys):
    monkeypatch.setenv("CLOUD_DATABASE_URL", app.state.settings.database_url)
    monkeypatch.setenv("CLOUD_ENVIRONMENT", "test")

    def run(*argv, ok=True):
        capsys.readouterr()
        try:
            main(list(argv))
            code = 0
        except SystemExit as exit_:
            code = exit_.code
        out = capsys.readouterr()
        assert (code == 0) is ok, (code, out.out, out.err)
        return out.out + out.err

    return run


def sub_of(app, user_id):
    with app.state.sessions.begin() as db:
        s = db.get(Subscription, user_id)
        return s.plan, s.expires_at


def ledger(app):
    with app.state.sessions.begin() as db:
        return [(r.action, r.plan, r.note) for r in db.scalars(select(MembershipLedger).order_by(MembershipLedger.id))]


def test_dry_run_changes_nothing_and_yes_grants_and_appends(app, account, cli):
    user = account(plan="free")
    out = cli("grant", user.user_id, "--months", "1", "--note", "收款 ¥29")
    assert "演练" in out and "将变为：Pro" in out
    assert sub_of(app, user.user_id)[0] == "free" and ledger(app) == []
    out = cli("grant", user.user_id, "--months", "1", "--note", "收款 ¥29", "--yes")
    assert "已执行" in out
    plan, expires = sub_of(app, user.user_id)
    assert plan == "pro" and expires and timedelta(days=27) < expires - now() < timedelta(days=32)
    assert ledger(app) == [("grant", "pro", "收款 ¥29")]
    assert user.get("/v1/membership").json()["plan"] == "pro", "client sees it on the next sync"


def test_extends_from_the_current_expiry_not_from_today(app, account, cli):
    user = account(plan="free")
    cli("grant", user.user_id, "--days", "10", "--yes")
    first = sub_of(app, user.user_id)[1]
    cli("grant", user.user_id, "--months", "12", "--note", "年付 ¥199", "--yes")
    second = sub_of(app, user.user_id)[1]
    assert second.year in (first.year + 1, first.year) and second - first > timedelta(days=360)
    assert [r[0] for r in ledger(app)] == ["grant", "grant"]
    # an expired one counts from now
    with app.state.sessions.begin() as db:
        db.get(Subscription, user.user_id).expires_at = now() - timedelta(days=3)
    cli("grant", user.user_id, "--days", "30", "--yes")
    assert timedelta(days=29) < sub_of(app, user.user_id)[1] - now() < timedelta(days=31)


def test_until_sets_an_exact_day_and_never_shortens(app, account, cli):
    user = account(plan="free")
    target = (now() + timedelta(days=100)).date().isoformat()
    cli("grant", user.user_id, "--until", target, "--yes")
    assert sub_of(app, user.user_id)[1].date().isoformat() == target
    out = cli("grant", user.user_id, "--until", (now() + timedelta(days=5)).date().isoformat(), "--yes", ok=False)
    assert "不会缩短" in out
    assert "晚于现在" in cli("grant", user.user_id, "--until", "2001-01-01", ok=False)


def test_lookup_by_id_login_email_and_apple_hidden_email_and_ambiguity_is_refused(app, account, cli):
    a, b = account(plan="free"), account(plan="free")
    with app.state.sessions.begin() as db:
        db.add(LoginIdentity(user_id=a.user_id, provider="apple", tenant="t", subject="s1", email="hide-1@privaterelay.appleid.com", email_private=True))
        db.add(LoginIdentity(user_id=a.user_id, provider="google", tenant="t", subject="s2", email="shared@example.com"))
        db.add(LoginIdentity(user_id=b.user_id, provider="google", tenant="t", subject="s3", email="shared@example.com"))
    assert a.user_id in cli("show", "HIDE-1@privaterelay.appleid.com")
    assert a.user_id in cli("show", a.destination)
    out = cli("grant", "shared@example.com", "--months", "1", "--yes", ok=False)
    assert "匹配到多个账号" in out and a.user_id in out and b.user_id in out
    assert sub_of(app, a.user_id)[0] == "free" and sub_of(app, b.user_id)[0] == "free" and ledger(app) == []
    assert "没有找到" in cli("show", "nobody@example.com", ok=False)


def test_revoke_is_immediate_logged_and_dry_run_first(app, account, cli):
    user = account(plan="free")
    cli("grant", user.user_id, "--months", "12", "--yes")
    assert "演练" in cli("revoke", user.user_id)
    assert sub_of(app, user.user_id)[0] == "pro"
    cli("revoke", user.user_id, "--note", "退款", "--yes")
    assert sub_of(app, user.user_id) == ("free", None)
    assert user.get("/v1/membership").json()["plan"] == "free"
    assert [r[0] for r in ledger(app)] == ["grant", "revoke"]


def test_show_and_list_read_usage_and_the_last_ten_records(app, account, cli):
    user = account(plan="free")
    for n in range(12):
        cli("grant", user.user_id, "--days", "1", "--note", f"第{n}次", "--yes")
    assert user.post("/v1/membership/usage", json={"month": datetime.now().strftime("%Y-%m"), "sources": 2, "auto_items": 17}).status_code == 200
    shown = cli("show", user.user_id)
    assert "当前档位：Pro" in shown and "2 种" in shown and "17 件" in shown
    assert shown.count("grant pro") == 10 and "第11次" in shown and "第0次" not in shown
    assert cli("list", "--limit", "3").count("grant") == 3


def test_the_ledger_is_append_only(app, account, cli):
    user = account(plan="free")
    cli("grant", user.user_id, "--months", "1", "--yes")
    with pytest.raises(ValueError):
        with app.state.sessions.begin() as db:
            db.scalars(select(MembershipLedger)).first().note = "改写"
    with pytest.raises(ValueError):
        with app.state.sessions.begin() as db:
            db.delete(db.scalars(select(MembershipLedger)).first())
    assert len(ledger(app)) == 1


def test_usage_report_only_counts_up_and_carries_no_content(app, account):
    user = account(plan="free")
    month = datetime.now().strftime("%Y-%m")
    assert user.post("/v1/membership/usage", json={"month": month, "sources": 1, "auto_items": 20}).status_code == 200
    assert user.post("/v1/membership/usage", json={"month": month, "sources": 2, "auto_items": 5}).json()["auto_items"] == 20
    assert user.post("/v1/membership/usage", json={"month": month, "sources": 2, "auto_items": 5, "title": "不该收内容"}).status_code == 422
    with app.state.sessions.begin() as db:
        assert db.get(UsageReport, (user.user_id, month)).auto_items == 20


def test_the_migration_folds_legacy_plans_into_pro_and_is_idempotent(database_url):
    from superlist_cloud.db import make_engine
    env = {**os.environ, "CLOUD_DATABASE_URL": database_url, "CLOUD_ENVIRONMENT": "test"}

    def migrate(rev):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", rev], cwd=ROOT, env=env, check=True)

    migrate("0005")
    engine = make_engine(database_url)
    with engine.begin() as db:
        for uid, plan in (("u1", "basic"), ("u2", "premium"), ("u3", "free")):
            db.execute(text("INSERT INTO users (id, identity, channel, created_at) VALUES (:i,:n,'email',CURRENT_TIMESTAMP)"), {"i": uid, "n": uid + "@example.com"})
            db.execute(text("INSERT INTO subscriptions (user_id, plan, channel, trial, billing_interval, period_started_at, cancel_at_period_end) VALUES (:i,:p,'admin',0,'monthly',CURRENT_TIMESTAMP,0)"), {"i": uid, "p": plan})
    migrate("head")
    migrate("head")   # again: nothing changes
    with engine.connect() as db:
        assert dict(db.execute(text("SELECT user_id, plan FROM subscriptions ORDER BY user_id")).all()) == {"u1": "pro", "u2": "pro", "u3": "free"}
        rows = db.execute(text("SELECT user_id, action, note FROM membership_ledger ORDER BY user_id")).all()
        assert [r[0] for r in rows] == ["u1", "u2"] and all(r[1] == "migrate" for r in rows) and "basic" in rows[0][2] and "premium" in rows[1][2]
        with pytest.raises(Exception):
            db.execute(text("UPDATE membership_ledger SET note='x'"))
    engine.dispose()


def test_a_not_yet_migrated_legacy_row_still_reads_as_pro(account):
    assert account(plan="premium").get("/v1/membership").json()["plan"] == "pro"
    assert account(plan="basic").get("/v1/membership").json()["plan"] == "pro"


def test_usage_report_is_rechecked_against_the_server_plan(app, account):
    month = datetime.now().strftime("%Y-%m")
    free = account(plan="free")
    got = free.post("/v1/membership/usage", json={"month": month, "sources": 5, "auto_items": 30}).json()
    assert got["over"] == {"sources": True, "auto_items": True}
    ok = free.post("/v1/membership/usage", json={"month": month, "sources": 2, "auto_items": 3}).json()
    assert ok["over"]["sources"] is False and ok["auto_items"] == 30   # the server's count only goes up


def test_membership_serves_the_configured_prices(app, account):
    prices = account(plan="free").get("/v1/membership").json()["prices"]
    assert prices == {"monthly_cny": 29, "yearly_cny": 199}
    app.state.plans["pro"]["price_cny_yearly"] = 188
    assert account(plan="free").get("/v1/membership").json()["prices"]["yearly_cny"] == 188
