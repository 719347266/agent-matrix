"""Windows 系统通知（toast）：超级清单在 Windows 上只用系统的通知，不自己画。

安装包给开始菜单里的「超级清单」快捷方式登记了 APP_ID（AppUserModelID）：系统按它显示名字和图标，放进通知中心，
也按它在「设置 → 系统 → 通知」里列出超级清单的开关。点通知走 hyperlist://open/<去哪>（安装包登记了这个协议，
交给 winclient --open 打开那件事）。

    show(title, body, target)   发一条；从源码跑（没有安装）时退回托盘气泡，它也是系统的通知
"""
import base64
import subprocess
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

APP_ID = "Xinxiang.HyperList"
SCHEME = "hyperlist"
NO_WINDOW = 0x08000000

SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
    "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]|Out-Null;"
    "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
    "$x.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml}')));"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show([Windows.UI.Notifications.ToastNotification]::new($x))"
)


def launch_uri(target):
    return f"{SCHEME}://open/{quote(str(target or 'list'), safe='-')}"


def target_of(uri):
    """hyperlist://open/item-12 → item-12 (list / inbox / item-N only; anything else opens the list)."""
    parts = urlsplit(str(uri or ""))
    target = unquote(parts.path.strip("/")) if parts.scheme == SCHEME and parts.netloc == "open" else ""
    import re
    return target if re.fullmatch(r"item-\d+|inbox|list", target) else "list"


def toast_xml(title, body, target):
    attr = {'"': "&quot;"}
    return (f'<toast activationType="protocol" launch="{escape(launch_uri(target), attr)}"><visual><binding template="ToastGeneric">'
            f"<text>{escape(str(title))}</text><text>{escape(str(body))}</text></binding></visual></toast>")


def show(title, body, target="list", *, installed=True, run=subprocess.run, fallback=None):
    """Send one system notification. Returns "toast", "balloon" (the tray's) or "" when neither worked."""
    if installed:
        xml = base64.b64encode(toast_xml(title, body, target).encode("utf-8")).decode("ascii")
        try:
            done = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                        SCRIPT.replace("{xml}", xml).replace("{app}", APP_ID)],
                       capture_output=True, timeout=20, creationflags=NO_WINDOW)
            if done.returncode == 0:
                return "toast"
        except (OSError, subprocess.SubprocessError):
            pass
    if fallback:
        try:
            fallback(str(title), str(body))
            return "balloon"
        except Exception:
            pass
    return ""
