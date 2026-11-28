from typing import Literal, Annotated
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    EmailStr,
    TypeAdapter,
    model_validator,
)

Key = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")]
Fingerprint = Annotated[
    str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CodeRequest(Strict):
    channel: Literal["email"] = "email"
    destination: str = Field(min_length=3, max_length=254)

    @model_validator(mode="after")
    def normalize(self):
        self.destination = str(
            TypeAdapter(EmailStr).validate_python(self.destination)
        ).lower()
        return self


class Login(CodeRequest):
    code: str = Field(pattern=r"^\d{6}$")


class Refresh(Strict):
    refresh_token: str = Field(min_length=20, max_length=256)


class DeviceCreate(Strict):
    kind: Literal["desktop", "mobile"]
    name: str = Field(min_length=1, max_length=80)


class DeviceRename(Strict):
    name: str = Field(min_length=1, max_length=80)


class DeviceBind(Strict):
    device_token: str = Field(min_length=20, max_length=256)


class PushRegistration(Strict):
    provider: Literal["apns", "fcm", "huawei", "xiaomi", "oppo", "vivo", "honor"]
    token: str = Field(min_length=8, max_length=512)


class Cancellation(Strict):
    confirmation: Literal["确认注销超级清单账号"]
