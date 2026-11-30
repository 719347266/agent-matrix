"""独立内测账号。只能从服务器命令行开通、轮换或撤销。"""
import argparse
import hashlib
import hmac
import secrets
import sys

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, update

from .common import fail
from .db import get_db
from .login_service import new_login
from .membership_admin import apply_grant, apply_revoke
from .models import DedicatedLogin, Session, User, now, uid
from .request_guard import verified_account
from .security import lock_bucket, rate_limit

LOGIN_NAME = "dev@hyperlist.invalid"


class PasswordLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    username: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 << 20, dklen=32)


def change(db, action, password=None):
    if action not in {"provision", "rotate", "revoke"}:
        raise ValueError("未知操作")
    lock_bucket(db, "dedicated-admin")
    credential = db.get(DedicatedLogin, 1, with_for_update=True)
    if action == "provision" and credential and credential.verifier:
        raise ValueError("账号已开通，变更密码请使用 rotate")
    if action != "provision" and (not credential or not credential.verifier):
        raise ValueError("账号尚未开通")
    if action != "revoke" and (not password or not 24 <= len(password) <= 256):
        raise ValueError("请使用至少 24 位随机密码")
    if not credential:
        user = User(identity="account:" + uid(), channel="password")
        db.add(user)
        db.flush()
        credential = DedicatedLogin(slot=1, user_id=user.id)
        db.add(credential)
    else:
        user = db.get(User, credential.user_id, with_for_update=True)
        db.execute(update(Session).where(Session.user_id == user.id, Session.revoked_at.is_(None)).values(revoked_at=now()))
    if action == "revoke":
        credential.verifier = None
        apply_revoke(db, user, note="撤销专用内测账号")
    else:
        credential.salt = secrets.token_bytes(16)
        credential.verifier = derive(password, credential.salt)
        if action == "provision":
            apply_grant(db, user, start=now(), expiry=None, interval="yearly", note="专用内测账号")
    return user.id


def login(body: PasswordLogin, request: Request, db=Depends(get_db)):
    if body.username.strip().lower() != LOGIN_NAME:
        fail(401, "BAD_CREDENTIALS", "账号或密码不正确")
    rate_limit(db, "dedicated-password", 20)
    db.commit()  # Failed checks also spend an attempt, across all workers.
    credential = db.get(DedicatedLogin, 1, with_for_update=True)
    if not credential or not credential.verifier or not hmac.compare_digest(
        derive(body.password.get_secret_value(), credential.salt), credential.verifier
    ):
        fail(401, "BAD_CREDENTIALS", "账号或密码不正确")
    user = db.get(User, credential.user_id, with_for_update=True)
    if user.deletion_at and user.deletion_at <= now():
        fail(403, "ACCOUNT_CLOSED", "账号已注销")
    verified_account(db, request, user.id)
    return new_login(db, user, request.app.state.settings)


def main():
    from .config import Settings
    from .db import make_engine, session_factory
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("provision", "rotate", "revoke"))
    args = parser.parse_args()
    if args.action != "revoke" and sys.stdin.isatty():
        parser.error("请从受保护的文件通过标准输入提供密码")
    password = None if args.action == "revoke" else sys.stdin.readline(1025).rstrip("\r\n")
    engine = make_engine(Settings().database_url)
    try:
        with session_factory(engine).begin() as db:
            user_id = change(db, args.action, password)
    except ValueError as e:
        parser.exit(1, str(e) + "\n")
    finally:
        engine.dispose()
    print(args.action, user_id)


if __name__ == "__main__":
    main()
