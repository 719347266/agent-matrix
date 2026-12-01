"""开发者账号的密码登录：只在开发版里有。

打包时 tools/protect.py 会删掉这个文件和 app/ui/devlogin.js，并检查安装包里不再有这段文字和接口调用；
从源码运行时也要再打开开关（环境变量 SUPERLIST_DEV_LOGIN=1，或在数据目录放一个空文件 dev-login），登录页才会出现这个入口。
"""
import os

from . import cloudaccount as ca

SWITCH_ENV, SWITCH_FILE = "SUPERLIST_DEV_LOGIN", "dev-login"
OPS = {"password_login"}


def enabled(root):
    """The switch: the environment variable, or the empty file in the data folder (also when another account's space runs)."""
    from .spaces import base_of
    return os.environ.get(SWITCH_ENV) == "1" or (base_of(root) / SWITCH_FILE).is_file()


def password_login(root, config, region, username, password, device_name=None):
    """Same way on from here as any other sign-in: this account's own space, its device and membership."""
    server = ca._email_server(config, region)
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise ca.CloudError(400, "PASSWORD_INVALID", "请输入专用账号密码")
    data = ca._http(server, "POST", "/v1/auth/password/login", {"username": username, "password": password})
    ca._drop(root, "pending.json")
    switched = ca._finish_login(root, {"server": server, "region": region, "provider": "password"}, data, device_name,
                                label=str(username or "").strip().lower())
    return {"state": "done", "switch": switched}


def login(root, config, body):
    """A developer sign-in from the login page (app.cloud_action finishes it like any other sign-in)."""
    region = str(body.get("region") or next(iter(ca.servers(config)), "global"))
    return password_login(root, config, region, body.get("username"), body.get("password"))
