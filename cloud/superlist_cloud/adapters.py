"""供应商边界：邮箱验证码用部署方配置的 SMTP 发信（SmtpCodeSender）；推送适配器仍需部署方注入。"""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Protocol

log = logging.getLogger("superlist.delivery")


class CodeSender(Protocol):
    def send(self, destination: str, code: str) -> None: ...


class DevelopmentCodeSender:
    def send(self, destination, code):
        log.warning(
            "仅开发环境邮箱验证码 destination=%s code=%s",
            destination,
            code,
        )


class DisabledCodeSender:
    ready = False   # 邮箱登录开关开着但没配发信服务：接口如实说「暂未开通」，不会生成验证码

    def send(self, destination, code):
        raise NotImplementedError("正式环境验证码发送服务尚未配置，请联系管理员")


def mask(address):
    """me@example.com → m***@example.com: enough to tell mailboxes apart in a log, not enough to read it."""
    name, _, domain = str(address or "").partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


def smtp_ready(settings):
    return bool(settings.smtp_host and settings.smtp_user and settings.smtp_password and settings.smtp_from)


class SmtpCodeSender:
    """发验证码邮件：465 走 SSL，其它端口走 STARTTLS（京东云等出站封了 25，也不该明文发）。只发验证码，不带链接。"""

    ready = True

    def __init__(self, settings):
        self.settings = settings

    def message(self, destination, code):
        s = self.settings
        minutes = max(1, s.otp_seconds // 60)
        msg = EmailMessage()
        msg["Subject"] = f"超级清单登录验证码：{code}"
        msg["From"] = formataddr((s.smtp_from_name, s.smtp_from))
        msg["To"] = destination
        msg["Message-ID"] = make_msgid(domain=s.smtp_from.rpartition("@")[2] or None)
        line = f"你的超级清单登录验证码是 {code}，{minutes} 分钟内有效。不是你本人操作请忽略这封邮件。"
        msg.set_content(line)
        msg.add_alternative(
            "<!doctype html><html><body style=\"font-family:-apple-system,'PingFang SC',sans-serif;color:#222\">"
            f"<p>你的超级清单登录验证码是</p><p style=\"font-size:28px;font-weight:600;letter-spacing:4px\">{code}</p>"
            f"<p>{minutes} 分钟内有效。不是你本人操作请忽略这封邮件。</p></body></html>",
            subtype="html",
        )
        return msg

    def send(self, destination, code):
        s = self.settings
        context = ssl.create_default_context()
        if s.smtp_port == 465:
            server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout, context=context)
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout)
        try:
            if s.smtp_port != 465:
                server.starttls(context=context)
            server.login(s.smtp_user, s.smtp_password)
            server.send_message(self.message(destination, code))
        except Exception as exc:
            log.warning("验证码邮件发送失败 to=%s error=%s", mask(destination), type(exc).__name__)
            raise
        finally:
            try:
                server.quit()
            except Exception:
                pass


class PushSender(Protocol):
    def send(self, provider: str, token: str, event: str, data: dict) -> None: ...


class DevelopmentPushSender:
    def send(self, provider, token, event, data):
        # 不把推送令牌、清单内容写入日志。
        log.info("开发推送 provider=%s event=%s", provider, event)


class DisabledPushSender:
    def send(self, provider, token, event, data):
        raise NotImplementedError("正式推送服务尚未配置")
