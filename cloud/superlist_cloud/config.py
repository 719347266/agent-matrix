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
    access_minutes: int = Field(default=15, ge=1, le=60)
    refresh_days: int = Field(default=30, ge=1, le=90)
    otp_seconds: int = Field(default=300, ge=60)
    otp_interval: int = Field(default=60, ge=1)
    otp_hour_limit: int = Field(default=5, ge=1)
    otp_ip_hour_limit: int = Field(default=30, ge=1)
    otp_attempts: int = Field(default=5, ge=1, le=10)
    cancellation_days: int = Field(default=7, ge=1, le=30)
    trial_days: int = Field(default=14, ge=0)
    internal_api_key: str = ""
    billing_timezone: str = "UTC"
    plans_file: Path = Path(__file__).with_name("plans.json")
    storage_backend: str = "local"
    storage_path: Path = Path("data/attachments")
    max_upload_bytes: int = Field(default=50_000_000, ge=1)
    upload_minutes: int = Field(default=30, ge=1, le=120)
    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_region: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""

    @model_validator(mode="after")
    def production_guard(self):
        from zoneinfo import ZoneInfo

        ZoneInfo(self.billing_timezone)
        if len(self.jwt_secret) < 32:
            raise ValueError("请设置至少 32 字符的 CLOUD_JWT_SECRET")
        if self.internal_api_key and len(self.internal_api_key) < 32:
            raise ValueError("内部接口密钥至少需要 32 字符")
        if self.environment not in {"development", "test", "production"}:
            raise ValueError("运行环境须为 development、test 或 production")
        if self.storage_backend not in {"local", "s3"}:
            raise ValueError("存储类型须为 local 或 s3")
        if self.environment == "production":
            if len(self.jwt_secret) < 32 or self.jwt_secret.startswith("development-"):
                raise ValueError("正式环境必须设置至少 32 字符的随机 CLOUD_JWT_SECRET")
            if not self.entitlement_private_key or not self.public_url.startswith(
                "https://"
            ):
                raise ValueError("正式环境须设置权益签名私钥和 HTTPS 公网地址")
            if not self.database_url.startswith("postgresql"):
                raise ValueError("正式环境请使用 PostgreSQL")
        return self


@lru_cache
def get_settings():
    return Settings()
