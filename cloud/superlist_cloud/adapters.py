"""供应商边界：邮箱验证码用部署方配置的 SMTP 发信（SmtpCodeSender）；推送适配器仍需部署方注入。"""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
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
        contact = s.smtp_contact
        domain = s.smtp_from.rpartition("@")[2] or None
        msg = EmailMessage()
        msg["Subject"] = f"{code} 是你的超级清单登录验证码"
        msg["From"] = formataddr((s.smtp_from_name, s.smtp_from))
        msg["To"] = destination
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain=domain)
        msg["Auto-Submitted"] = "auto-generated"
        if contact:
            msg["Reply-To"] = contact
        footer = f"这封邮件由超级清单自动发送，仅用于登录验证。如有疑问请联系 {contact}。" if contact else "这封邮件由超级清单自动发送，仅用于登录验证。"
        msg.set_content(
            f"超级清单 Hyper List\n\n你的登录验证码：{code}\n\n验证码 {minutes} 分钟内有效，请勿告诉他人。\n"
            f"不是你本人操作请忽略这封邮件，不会有任何影响。\n\n{footer}\n"
        )
        msg.add_alternative(
            "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<meta name=\"color-scheme\" content=\"light\"></head>"
            "<body style=\"margin:0;padding:0;background:#f4f5f7\">"
            "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"background:#f4f5f7;padding:28px 12px\"><tr><td align=\"center\">"
            "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"max-width:460px;background:#ffffff;border-radius:14px;"
            "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Helvetica Neue',Arial,sans-serif;color:#1d1d1f\">"
            "<tr><td style=\"padding:28px 32px 4px\"><span style=\"font-size:18px;font-weight:700;letter-spacing:.5px\">超级清单</span>"
            "<span style=\"font-size:12px;color:#8a8f98;margin-left:8px\">Hyper List</span></td></tr>"
            "<tr><td style=\"padding:16px 32px 0;font-size:15px;line-height:1.6\">你正在登录超级清单，验证码如下：</td></tr>"
            "<tr><td align=\"center\" style=\"padding:18px 32px\">"
            f"<div style=\"font-family:'SF Mono',Menlo,Consolas,monospace;font-size:34px;font-weight:700;letter-spacing:8px;padding:16px 0;background:#f4f5f7;border-radius:10px\">{code}</div></td></tr>"
            f"<tr><td style=\"padding:0 32px;font-size:14px;line-height:1.7;color:#4a4f57\">验证码 {minutes} 分钟内有效，请勿告诉他人。<br>"
            "不是你本人操作请忽略这封邮件，不会有任何影响。</td></tr>"
            f"<tr><td style=\"padding:22px 32px 28px;font-size:12px;line-height:1.6;color:#8a8f98;border-top:0\">{footer}</td></tr>"
            "</table></td></tr></table></body></html>",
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
