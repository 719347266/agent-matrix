"""独立内测账号（开发者账号）。只能从服务器命令行开通、轮换或撤销；没有真实邮箱，用专用地址加密码登录。"""
import argparse
import hashlib
import hmac
import secrets
import sys
from datetime import timedelta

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

LOGIN_NAME = "dev@hyperlist.top"   # 只走专用密码登录；这个地址不收信，也不能用邮箱验证码登录


class PasswordLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    username: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 << 20, dklen=32)


def change(db, action, password=None, years=None):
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
    if action != "provision":
        # 换密码或吊销：这个账号授权给外部 AI 的访问一并作废（吊销时同时关掉「允许 AI 访问」）。
        from .mcp_oauth import revoke_all
        from .models import McpAccess
        revoke_all(db, user.id)
        access = db.get(McpAccess, user.id)
        if access and action == "revoke":
            access.enabled, access.updated_at = False, now()
    if action != "revoke":
        credential.salt = secrets.token_bytes(16)
        credential.verifier = derive(password, credential.salt)
        if action == "provision":
            expiry = now() + timedelta(days=round(365.25 * years)) if years else None
            apply_grant(db, user, start=now(), expiry=expiry, interval="yearly", note="专用内测账号")
    return user.id


def provisioned(db):
    credential = db.get(DedicatedLogin, 1)
    return bool(credential and credential.verifier)


def verify(db, request, username, password):
    """核对专用账号的用户名和密码，返回账号。App 登录和远程 MCP 授权页共用同一份限频。"""
    if str(username or "").strip().lower() != LOGIN_NAME:
        fail(401, "BAD_CREDENTIALS", "账号或密码不正确")
    rate_limit(db, "dedicated-password", 20)
    db.commit()  # Failed checks also spend an attempt, across all workers.
    credential = db.get(DedicatedLogin, 1, with_for_update=True)
    if not credential or not credential.verifier or not hmac.compare_digest(
        derive(str(password or ""), credential.salt), credential.verifier
    ):
        fail(401, "BAD_CREDENTIALS", "账号或密码不正确")
    user = db.get(User, credential.user_id, with_for_update=True)
    if user.deletion_at and user.deletion_at <= now():
        fail(403, "ACCOUNT_CLOSED", "账号已注销")
    verified_account(db, request, user.id)
    return user


def login(body: PasswordLogin, request: Request, db=Depends(get_db)):
    user = verify(db, request, body.username, body.password.get_secret_value())
    return new_login(db, user, request.app.state.settings)


def main():
    from .config import Settings
    from .db import make_engine, session_factory
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("provision", "rotate", "revoke"))
    parser.add_argument("--years", type=float, default=None, help="开通时 Pro 的年限；不填为长期")
    args = parser.parse_args()
    if args.years is not None and (args.action != "provision" or not 0 < args.years <= 30):
        parser.error("--years 只用于 provision，取值 0–30")
    if args.action != "revoke" and sys.stdin.isatty():
        parser.error("请从受保护的文件通过标准输入提供密码")
    password = None if args.action == "revoke" else sys.stdin.readline(1025).rstrip("\r\n")
    engine = make_engine(Settings().database_url)
    try:
        with session_factory(engine).begin() as db:
            user_id = change(db, args.action, password, years=args.years)
    except ValueError as e:
        parser.exit(1, str(e) + "\n")
    finally:
        engine.dispose()
    print(args.action, user_id)


if __name__ == "__main__":
    main()
