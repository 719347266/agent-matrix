from datetime import datetime, UTC
from uuid import uuid4
from sqlalchemy import (
    Text,
    String,
    LargeBinary,
    Integer,
    BigInteger,
    Boolean,
    DateTime,
    JSON,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def uid():
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    identity: Mapped[str] = mapped_column(String(254), unique=True)
    channel: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    deletion_at: Mapped[datetime | None] = mapped_column(DateTime)


class OTP(Base):
    __tablename__ = "otps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    identity: Mapped[str] = mapped_column(String(254), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)


class RateBucket(Base):
    __tablename__ = "rate_buckets"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    count: Mapped[int] = mapped_column(Integer, default=0)


class Subscription(Base):
    __tablename__ = "subscriptions"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    plan: Mapped[str] = mapped_column(String(16), default="pro")
    channel: Mapped[str] = mapped_column(String(64), default="trial")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    trial: Mapped[bool] = mapped_column(Boolean, default=True)
    billing_interval: Mapped[str] = mapped_column(String(16), default="monthly")
    period_started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    period_ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    scheduled_plan: Mapped[str | None] = mapped_column(String(16))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    pending_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    pending_interval: Mapped[str | None] = mapped_column(String(16))
    pending_channel: Mapped[str | None] = mapped_column(String(64))


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(80))
    binding_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    binding_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    device_id: Mapped[str | None] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    absolute_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True)
    previous_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class PushToken(Base):
    __tablename__ = "push_tokens"
    device_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(24))
    token: Mapped[str] = mapped_column(String(512))


class CreditLedger(Base):
    __tablename__ = "credit_ledger"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(80))
    month: Mapped[str] = mapped_column(String(7), index=True)
    operation: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[int] = mapped_column(Integer)
    credits: Mapped[int] = mapped_column(BigInteger)
    monthly_credits: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (UniqueConstraint("user_id", "request_id"),)


class CreditGrant(Base):
    __tablename__ = "credit_grants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(80))
    credits: Mapped[int] = mapped_column(BigInteger)
    remaining: Mapped[int] = mapped_column(BigInteger)
    channel: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (UniqueConstraint("user_id", "request_id"),)


class CreditAllocation(Base):
    __tablename__ = "credit_allocations"
    ledger_id: Mapped[str] = mapped_column(
        ForeignKey("credit_ledger.id", ondelete="CASCADE"), primary_key=True
    )
    grant_id: Mapped[str] = mapped_column(
        ForeignKey("credit_grants.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    credits: Mapped[int] = mapped_column(BigInteger)


class WechatAllowance(Base):
    __tablename__ = "wechat_allowances"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    conversation_hmac: Mapped[str] = mapped_column(String(64), primary_key=True)
    __table_args__ = (CheckConstraint("length(conversation_hmac) = 64"),)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class LegacyMeetingCount(Base):
    """迁移前已用场次；不保留旧会议标识。"""

    __tablename__ = "legacy_meeting_counts"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    used: Mapped[int] = mapped_column(BigInteger)


class MeetingClaim(Base):
    __tablename__ = "meeting_claims"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    meeting_hmac: Mapped[str] = mapped_column(String(64))
    month: Mapped[str] = mapped_column(String(7))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (
        UniqueConstraint("user_id", "meeting_hmac"),
        CheckConstraint("length(meeting_hmac) = 64"),
    )


class LoginIdentity(Base):
    __tablename__ = "login_identities"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(24))
    tenant: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(254))
    email: Mapped[str | None] = mapped_column(String(254))
    email_private: Mapped[bool] = mapped_column(Boolean, default=False)
    email_forwarding: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (UniqueConstraint("provider", "tenant", "subject"),)


class AuthFlow(Base):
    __tablename__ = "auth_flows"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(24))
    proof_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str | None] = mapped_column(String(254))
    mode: Mapped[str | None] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(String(40))
    apple_grant: Mapped[str | None] = mapped_column(Text)

    binding_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    binding_session_id: Mapped[str | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE")
    )
    identity: Mapped[dict | None] = mapped_column(JSON)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class TokenReplay(Base):
    __tablename__ = "auth_token_replays"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class QRLogin(Base):
    __tablename__ = "qr_logins"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    desktop_session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE")
    )
    qr_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scan_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    confirmation_code: Mapped[str | None] = mapped_column(String(8))
    device_name: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class RelayPair(Base):
    __tablename__ = "relay_pairs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    desktop_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    mobile_id: Mapped[str | None] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    desktop_fp: Mapped[str] = mapped_column(String(64))
    mobile_fp: Mapped[str | None] = mapped_column(String(64))
    offer_hash: Mapped[str | None] = mapped_column(String(64))
    # 待确认的配对有期限，双向扫码确认后清空。
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)


class RelayEnvelope(Base):
    __tablename__ = "relay_envelopes"
    pair_id: Mapped[str] = mapped_column(
        ForeignKey("relay_pairs.id", ondelete="CASCADE"), primary_key=True
    )
    sender_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    recipient_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    sent_at: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)


class RelayReceipt(Base):
    __tablename__ = "relay_receipts"
    pair_id: Mapped[str] = mapped_column(
        ForeignKey("relay_pairs.id", ondelete="CASCADE"), primary_key=True
    )
    sender_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    message_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class AppleGrant(Base):
    __tablename__ = "apple_grants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(254))
    token: Mapped[str] = mapped_column(Text)  # Encrypted refresh token, never a plaintext secret.


class MembershipLedger(Base):
    """人工开通 / 撤销 / 档位迁移记录：只追加，不可改、不可删（ORM 事件与数据库触发器双重拦截）。"""

    __tablename__ = "membership_ledger"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(16))
    plan: Mapped[str] = mapped_column(String(16))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(64), default="")


class UsageReport(Base):
    """桌面端联网补报的本月计数（只有数字，没有任何内容）；auto_items 只增不减。"""

    __tablename__ = "usage_reports"
    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    sources: Mapped[int] = mapped_column(Integer, default=0)
    auto_items: Mapped[int] = mapped_column(Integer, default=0)
    reported_at: Mapped[datetime] = mapped_column(DateTime, default=now)


from sqlalchemy import event as _event


@_event.listens_for(MembershipLedger, "before_update")
@_event.listens_for(MembershipLedger, "before_delete")
def _ledger_is_append_only(*_):
    raise ValueError("开通记录只追加，不能修改或删除")


class DedicatedLogin(Base):
    __tablename__ = "dedicated_login"
    __table_args__ = (CheckConstraint("slot = 1"),)
    slot: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    salt: Mapped[bytes] = mapped_column(LargeBinary)
    verifier: Mapped[bytes | None] = mapped_column(LargeBinary)


# ---- 远程 MCP：只读授权给外部 AI。只存授权和令牌摘要，不存任何事项内容 ----------------------------------

class McpAccess(Base):
    """本人在电脑端打开「允许 AI 访问」才为真；关闭时所有授权一并撤销。"""
    __tablename__ = "mcp_access"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class McpClient(Base):
    """动态注册的 AI 客户端（RFC 7591）。客户端密钥只存摘要。"""
    __tablename__ = "mcp_clients"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    secret_hash: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    redirect_uris: Mapped[list] = mapped_column(JSON)
    auth_method: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)


class McpRequest(Base):
    """一次网页授权：从打开授权页到本人允许或拒绝，最多 10 分钟。"""
    __tablename__ = "mcp_requests"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("mcp_clients.id", ondelete="CASCADE"))
    params: Mapped[dict] = mapped_column(JSON)
    csrf: Mapped[str] = mapped_column(String(64))
    destination: Mapped[str | None] = mapped_column(String(254))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    flow_state: Mapped[str | None] = mapped_column(String(64), index=True)
    flow_proof: Mapped[str | None] = mapped_column(String(128))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class McpGrant(Base):
    """每个 AI 客户端（或每个个人访问令牌）一份授权，可单独撤销。"""
    __tablename__ = "mcp_grants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("mcp_clients.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(8))
    label: Mapped[str] = mapped_column(String(120))
    scope: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class McpCode(Base):
    __tablename__ = "mcp_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    grant_id: Mapped[str] = mapped_column(ForeignKey("mcp_grants.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(128))
    resource: Mapped[str | None] = mapped_column(Text)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class McpToken(Base):
    """访问令牌、刷新令牌和个人访问令牌，只存摘要。刷新令牌轮换后保留一段时间用来识别重放。"""
    __tablename__ = "mcp_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    grant_id: Mapped[str] = mapped_column(ForeignKey("mcp_grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    rotated: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
