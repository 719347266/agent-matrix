from pathlib import Path
from functools import lru_cache
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLOUD_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    environment: str = "development"
    region: str = "local"
    database_url: str = "sqlite:///./data/cloud.db"
    public_url: str = "http://localhost:8000"
    jwt_secret: str = "development-only-change-this-secret-before-deployment"
    entitlement_private_key: str = ""
    access_minutes: int = Field(default=60, ge=1)
    refresh_days: int = Field(default=90, ge=1)
    session_max_days: int = Field(default=0, ge=0)  # 0 表示无绝对上限
    device_proof_days: int = Field(default=30, ge=1)
    login_profile: str = "cn"
    enabled_login_methods: list[str] | None = None
    email_login_enabled: bool = False
    # 邮箱验证码的发信服务（例如阿里云邮件推送 smtpdm.aliyun.com:465）；465 用 SSL，其它端口用 STARTTLS，不支持明文 25
    smtp_host: str = ""
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "超级清单"
    smtp_contact: str = "ppt1748@gmail.com"  # 邮件页脚与 Reply-To 的联系邮箱
    smtp_timeout: int = Field(default=15, ge=3, le=60)
    # 只在本机测试环境：邮箱登录额外认一个管理员测试账号（test_login.py）。正式环境打开会拒绝启动
    dev_test_login: bool = False
    trusted_proxies: list[str] = []
    failure_limit: int = Field(default=30, ge=1)
    ban_minutes: int = Field(default=5, ge=1)
    auth_flow_seconds: int = Field(default=300, ge=60, le=600)
    qr_seconds: int = Field(default=180, ge=30, le=300)
    auth_ip_minute_limit: int = Field(default=60, ge=1)
    auth_account_hour_limit: int = Field(default=300, ge=1)
    pair_device_minute_limit: int = Field(default=30, ge=1)
    dingtalk_client_id: str = ""
    dingtalk_client_secret: str = ""
    dingtalk_corp_id: str = ""
    feishu_client_id: str = ""
    feishu_client_secret: str = ""
    feishu_tenant_key: str = ""
    feishu_any_tenant: bool = False   # 飞书商店应用：任何企业的飞书账号都能登录（企业自建应用只认 feishu_tenant_key 那一家）
    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_secret: str = ""
    google_client_ids: list[str] = []
    apple_client_ids: list[str] = []  # Native Bundle IDs only; each flow pins exactly one.
    apple_service_id: str = ""
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key_path: str = Field(default="", repr=False)
    apple_token_encryption_key: str = Field(default="", repr=False)  # Fernet key, separate from JWT signing.

    carrier_provider: str = "aliyun"
    aliyun_access_key_id: str = ""
    aliyun_access_key_secret: str = ""
    jverification_app_key: str = ""
    jverification_master_secret: str = ""
    jverification_private_key: str = ""
    otp_seconds: int = Field(default=300, ge=60)
    otp_interval: int = Field(default=60, ge=0)
    otp_hour_limit: int | None = Field(default=5, ge=1)
    otp_attempts: int = Field(default=5, ge=1, le=10)
    cancellation_days: int = Field(default=7, ge=1, le=30)
    trial_days: int = Field(default=3, ge=0)
    internal_api_key: str = ""
    billing_timezone: str = "UTC"
    plans_file: Path = Path(__file__).with_name("plans.json")
    # 远程 MCP（外部 AI 只读查本人的超级清单）。地址留空即不开放
    mcp_public_url: str = ""
    mcp_access_minutes: int = Field(default=60, ge=5, le=1440)
    mcp_refresh_days: int = Field(default=30, ge=1, le=365)
    mcp_pat_days: int = Field(default=365, ge=1, le=730)
    mcp_call_seconds: float = Field(default=25, gt=0, le=60)
    mcp_result_bytes: int = Field(default=80000, ge=4096, le=85000)   # 须小于服务端 WebSocket 单帧上限 90000
    mcp_calls_per_minute: int = Field(default=60, ge=1)
    mcp_inflight: int = Field(default=4, ge=1, le=16)
    mcp_register_hour_limit: int = Field(default=30, ge=1)

    @model_validator(mode="after")
    def production_guard(self):
        from zoneinfo import ZoneInfo

        from ipaddress import ip_address

        for address in self.trusted_proxies:
            ip_address(address)
        ZoneInfo(self.billing_timezone)
        allowed = {"dingtalk", "feishu", "wecom", "carrier", "google", "apple", "qr"}
        if self.login_profile not in {"cn", "global"}:
            raise ValueError("登录部署配置须为 cn 或 global")
        if (
            self.enabled_login_methods is not None
            and not set(self.enabled_login_methods) <= allowed
        ):
            raise ValueError("登录方式配置包含不支持的类型；邮箱请使用独立开关")
        if self.carrier_provider not in {"aliyun", "jverification"}:
            raise ValueError("号码认证服务商须为 aliyun 或 jverification")
        if len(self.jwt_secret) < 32:
            raise ValueError("请设置至少 32 字符的 CLOUD_JWT_SECRET")
        if self.internal_api_key and len(self.internal_api_key) < 32:
            raise ValueError("内部接口密钥至少需要 32 字符")
        if self.environment not in {"development", "test", "production"}:
            raise ValueError("运行环境须为 development、test 或 production")
        if self.apple_service_id and self.apple_service_id in self.apple_client_ids:
            raise ValueError("Apple Services ID 与原生 Bundle ID 必须分开配置")
        if self.apple_token_encryption_key:
            from cryptography.fernet import Fernet
            try:
                Fernet(self.apple_token_encryption_key.encode())
            except Exception:
                raise ValueError("Apple 凭据加密密钥格式无效") from None
        if self.environment == "production":
            if self.otp_interval < 60 or not self.otp_hour_limit or self.otp_hour_limit > 10:
                raise ValueError("正式环境邮箱验证码间隔至少 60 秒，每邮箱每小时最多 10 次")
            if self.dev_test_login:
                raise ValueError("正式环境不允许打开测试账号登录（CLOUD_DEV_TEST_LOGIN），请删掉这个配置")
            if len(self.jwt_secret) < 32 or self.jwt_secret.startswith("development-"):
                raise ValueError("正式环境必须设置至少 32 字符的随机 CLOUD_JWT_SECRET")
            if not self.entitlement_private_key or not self.public_url.startswith(
                "https://"
            ):
                raise ValueError("正式环境须设置权益签名私钥和 HTTPS 公网地址")
            if self.mcp_public_url and not self.mcp_public_url.startswith("https://"):
                raise ValueError("正式环境的远程 MCP 地址须为 HTTPS")
            if not self.database_url.startswith("postgresql"):
                raise ValueError("正式环境请使用 PostgreSQL")
        return self


@lru_cache
def get_settings():
    return Settings()
