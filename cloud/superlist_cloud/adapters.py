"""供应商边界：正式发码/推送适配器需部署方注入，不在本期连接外部账号。"""

import logging
from typing import Protocol

log = logging.getLogger("superlist.delivery")


class CodeSender(Protocol):
    def send(self, channel: str, destination: str, code: str) -> None: ...


class DevelopmentCodeSender:
    def send(self, channel, destination, code):
        log.warning(
            "仅开发环境验证码 channel=%s destination=%s code=%s",
            channel,
            destination,
            code,
        )


class DisabledCodeSender:
    def send(self, channel, destination, code):
        raise NotImplementedError("正式环境验证码发送服务尚未配置，请联系管理员")


class PushSender(Protocol):
    def send(self, provider: str, token: str, event: str, data: dict) -> None: ...


class DevelopmentPushSender:
    def send(self, provider, token, event, data):
        # 不把推送令牌、清单内容写入日志。
        log.info("开发推送 provider=%s event=%s", provider, event)


class DisabledPushSender:
    def send(self, provider, token, event, data):
        raise NotImplementedError("正式推送服务尚未配置")
