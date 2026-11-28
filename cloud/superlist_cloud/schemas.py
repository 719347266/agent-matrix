"""只允许清单业务字段，来源配置与登录凭据没有上传入口。"""

import json
import re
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
Text = Annotated[str, Field(max_length=32000)]
Kind = Literal["item", "message", "project", "person", "deliverable"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CodeRequest(Strict):
    channel: Literal["email", "phone"]
    destination: str = Field(min_length=3, max_length=254)

    @model_validator(mode="after")
    def normalize(self):
        if self.channel == "email":
            self.destination = str(
                TypeAdapter(EmailStr).validate_python(self.destination)
            ).lower()
        elif not re.fullmatch(r"\+[1-9][0-9]{7,14}", self.destination):
            raise ValueError("手机号请使用带国家区号的格式，如 +8613800000000")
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


class ItemContent(Strict):
    title: str = Field(min_length=1, max_length=500)
    description: Text = ""
    status: Literal["todo", "in_progress", "done", "cancelled", "awaiting_review"] = (
        "todo"
    )
    due_at: str | None = Field(default=None, max_length=64)
    project_id: Key | None = None
    person_ids: list[Key] = Field(default_factory=list, max_length=100)
    source: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9_-]+$")
    source_reference: str | None = Field(default=None, max_length=500)
    original_text: Text = ""
    attachment_ids: list[Key] = Field(default_factory=list, max_length=100)


class MessageContent(Strict):
    conversation_id: Key
    role: Literal["user", "assistant", "system"]
    text: Text
    item_id: Key | None = None
    attachment_ids: list[Key] = Field(default_factory=list, max_length=100)


class ProjectContent(Strict):
    name: str = Field(min_length=1, max_length=500)
    description: Text = ""
    status: Literal["active", "archived"] = "active"


class PersonContent(Strict):
    name: str = Field(min_length=1, max_length=200)
    notes: Text = ""
    organization: str = Field(default="", max_length=500)


class DeliverableContent(Strict):
    title: str = Field(min_length=1, max_length=500)
    item_id: Key | None = None
    text: Text = ""
    attachment_ids: list[Key] = Field(default_factory=list, max_length=100)
    status: Literal["draft", "awaiting_review", "accepted", "rejected"] = "draft"


CONTENT_SCHEMAS = {
    "item": ItemContent,
    "message": MessageContent,
    "project": ProjectContent,
    "person": PersonContent,
    "deliverable": DeliverableContent,
}
# 避免误把来源配置文件或明显凭据粘进业务文本；不声称能识别任意自然语言秘密。
SECRET_PATTERN = re.compile(
    r"(?i)(?:wechat[_ -]?(?:key|secret)|(?:access|refresh|api)[_ -]?token|"
    r"api[_ -]?key|client[_ -]?secret|authorization|password|邮箱授权码|微信钥匙|"
    r"飞书登录凭证|电报\s*token)\s*[=:：]\s*\S+|"
    r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)


def check_business_text(value):
    if SECRET_PATTERN.search(json.dumps(value, ensure_ascii=False)):
        raise ValueError(
            "内容疑似包含来源登录凭据，请移除凭据后重试；凭据只能保存在电脑上"
        )
    return value


class MutationIn(Strict):
    mutation_id: Key
    id: Key
    kind: Kind
    base_version: int = Field(ge=0)
    operation: Literal["upsert", "delete", "restore"] = "upsert"
    content: dict | None = None

    @model_validator(mode="after")
    def business_content(self):
        if self.operation == "upsert":
            self.content = (
                CONTENT_SCHEMAS[self.kind]
                .model_validate(self.content)
                .model_dump(mode="json")
            )
            check_business_text(self.content)
        elif self.content is not None:
            raise ValueError("删除和恢复操作无需提交内容")
        return self


class PushChanges(Strict):
    changes: list[MutationIn] = Field(min_length=1, max_length=100)


class CommandPayload(Strict):
    text: Text
    item_id: Key | None = None
    conversation_id: Key | None = None

    @model_validator(mode="after")
    def no_credentials(self):
        check_business_text(self.model_dump())
        return self


class CommandCreate(Strict):
    request_id: Key
    target_device_id: str = Field(max_length=36)
    action: Literal["send_to_ai", "chat"]
    payload: CommandPayload
    expires_in_seconds: int = Field(default=86400, ge=60, le=604800)


class CommandReport(Strict):
    lease_token: str = Field(min_length=20, max_length=256)
    status: Literal["running", "succeeded", "failed"]
    progress: int = Field(default=0, ge=0, le=100)
    result: Text | None = None

    @model_validator(mode="after")
    def no_credentials(self):
        check_business_text(self.result)
        return self


class AttachmentCreate(Strict):
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    content_type: str = Field(
        default="application/octet-stream",
        max_length=100,
        pattern=r"^[\w.+-]+/[\w.+-]+$",
    )
    size_bytes: int = Field(ge=1)


class PushRegistration(Strict):
    provider: Literal["apns", "fcm", "huawei", "xiaomi", "oppo", "vivo", "honor"]
    token: str = Field(min_length=8, max_length=512)


class Cancellation(Strict):
    confirmation: Literal["确认注销超级清单账号"]
