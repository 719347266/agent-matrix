"""Getting 小清 set up without the owner typing a single command.

The owner answers the few things only they know (in the page), then pastes one short message to the AI they
already use (Cindy, Claude Code, Codex, Cursor, Gemini …). That AI runs `xinxiang-setup doctor`, which says
what is still missing and exactly how to do each thing; it does them, asks the owner only for what a person
must do (sign in, approve in the browser), and runs doctor again until everything is ready.

    xinxiang-setup doctor                 what is ready, what is missing and how to do it
    xinxiang-setup set key=value ...      save a choice (the same checks as the settings page)
    xinxiang-setup test codex|claude|gemini   can this AI be reached right now
"""
import argparse
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

NAMES = {"cindy": "Cindy", "codex": "Codex", "claude": "Claude", "gemini": "Gemini"}
INSTALL = {"codex": ("@openai/codex", "codex login", "会打开浏览器，请本人登录 ChatGPT 账号"),
           "claude": ("@anthropic-ai/claude-code", "claude", "第一次运行会让本人登录 Claude 账号；登录完输入 /exit 退出"),
           "gemini": ("@google/gemini-cli", "gemini", "第一次运行会让本人登录 Google 账号；个人账号登录不了的话，请本人到 小清 → 设置 → 谁来做事 里填一个 Gemini API Key")}
SETTABLE = {"owner_name", "owner_aliases", "engine", "engine_sort", "intake_mode", "intake_tasks", "intake_chats", "intake_meetings", "brief_channel", "meeting_watch_enabled",
            "chat_watch_enabled", "feishu_tasks_enabled", "want_feishu", "want_slack", "want_wechat", "wechat_enabled",
            "wecom_enabled", "dingtalk_enabled", "mail_enabled", "want_wecom", "want_dingtalk", "want_mail", "cindy_project", "prework_enabled", "onboarded"}


from .setupshim import _cmd, install_shim, prompt, work_cmd  # noqa: F401


def _local(name, job, found, tests, here, cmd):
    """One local AI: is it installed, signed in and answering; if not, how to get there."""
    label, (package, login, login_note) = NAMES[name], INSTALL[name]
    test = tests.get(name) or {}
    if found.get(name) and test.get("ok"):
        return {"ok": True, "say": f"{label} 已连通。"}
    steps = []
    if not found.get(name):
        if not here.get("npm"):
            steps.append("先装 Node.js（LTS 版）：" + ("Windows 上运行 `winget install OpenJS.NodeJS.LTS`" if here.get("platform") == "windows"
                         else "macOS 上有 Homebrew 就运行 `brew install node`，没有就到 https://nodejs.org 下载安装包") + "。装完重新打开终端。")
        steps.append(f"安装命令行：`npm install -g {package}`")
    steps.append(f"登录：运行 `{login}`（{login_note}）。")
    steps.append(f"测试：运行 `{cmd} test {name}`，返回 ok 才算好；没好就看它给的原因再处理。")
    why = f"这台电脑上还没有 {label}" if not found.get(name) else f"{label} 还没试通" + (f"：{test.get('error')}" if test.get("error") else "")
    return {"ok": False, "say": f"{why}，{job}。", "steps": steps}


def report(root):
    """Everything 小清 needs, each with whether it is ready and, when not, how to make it so."""
    from . import thread
    from .app import system_info
    from .config import load
    root = Path(root).resolve()
    cmd = _cmd(root)
    s = system_info(root)
    here, record, found = s.get("here") or {}, s.get("record") or {}, s.get("engines") or {}
    try:
        config = load(root / "config.yaml")
    except Exception:
        config = None
    engine = thread.setting(root, "engine", "codex")
    sort = thread.setting(root, "engine_sort", engine if engine != "cindy" else "codex")
    tests = {k: thread.setting(root, f"engine_test:{k}", None) for k in INSTALL}
    manual = bool(config and config.intake_mode == "manual")
    feishu, want_feishu = bool(record.get("feishu_ready")), bool(thread.setting(root, "want_feishu", False))
    slack, want_slack = bool(s.get("slack")), bool(thread.setting(root, "want_slack", False))
    wx, want_wechat = s.get("wechat") or {}, bool(thread.setting(root, "want_wechat", False))
    wechat_on = bool(wx.get("enabled") and wx.get("installed"))
    reading = not manual and (feishu or slack or wechat_on)
    python = here.get("python") or sys.executable
    # what the AI installs itself before anything else needs it (the owner is only told what is happening)
    node_step = ("先装 Node.js（装飞书、微信命令行要用）：运行 `winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements`；"
                 "装完关掉终端重新打开再继续。没有 winget 的话，带本人从 https://nodejs.org 下载 LTS 安装包，一路点「下一步」。"
                 if here.get("platform") == "windows" else
                 "先装 Node.js（装飞书、微信命令行要用）：有 Homebrew 就运行 `brew install node`；没有就带本人从 https://nodejs.org 下载 LTS 安装包。装完重新打开终端。")
    npm_tip = "装命令行时如果提示没有权限：不要用 sudo，先运行 `npm config set prefix ~/.npm-global`，把 ~/.npm-global/bin 加进 PATH，再装一次。"
    out = []

    running = s.get("listener") == "运行中"
    out.append({"key": "listener", "title": "后台程序", "need": True, "ok": running,
                "say": "在运行。" if running else "没在运行，所以什么都不会自动发生。",
                "steps": [] if running else (["请本人从开始菜单（或桌面图标）重新打开「超级清单」，等一分钟。"] if here.get("client")
                          else [f"运行 `powershell -ExecutionPolicy Bypass -File \"{root}\\windows\\install.ps1\"`，等一分钟。"] if here.get("platform") == "windows"
                          else [f"运行 `\"{root}/launchd/install-listen.sh\"`（装好并开机自启），等一分钟。"])})

    problems = s.get("problems") or {}
    if problems.get("proxy"):
        proxy = problems["proxy"]
        out.append({"key": "proxy", "title": "网络代理", "need": True, "ok": False,
                    "say": f"这台电脑设了网络代理（{proxy}），但代理软件现在没开，所以飞书、安装命令都连不上外网。",
                    "steps": [f"先跟本人说清楚：这是他电脑自己的网络设置（{proxy} 一般是 Clash 这类代理软件），不是小清坏了。",
                              "请他二选一：打开平时用的代理软件；或者不用代理了，就在系统的网络设置里把代理关掉。不要替他改系统网络设置。",
                              "他弄好后，等一分钟再运行 doctor，这一项会自己变好。"]})

    def cindy(job):
        from .local_sessions import cindy_setup_text, cindy_status
        c = cindy_status(root)
        if c.get("ready") and c.get("same_project"):
            return {"ok": True, "say": "Cindy 每 5 分钟来领一次活。"}
        if not c.get("installed"):
            return {"ok": False, "say": f"这台电脑上没有装 Cindy，{job}。", "steps": [
                f"问本人：是装上 Cindy，还是换一个本机 AI 来做。换的话运行 `{cmd} set engine=codex`（或 claude、gemini），再运行一次 doctor。"]}
        return {"ok": False, "say": f"Cindy 的定时任务还没接好，{job}。", "steps": [
            "如果你就是 Cindy 里的 AI：直接照下面这段话做。否则请本人把这段话粘贴到 Cindy 里发送：\n" + cindy_setup_text(root)]}

    from . import aidrivers
    xin = work_cmd(root)
    takeover = (f"最省事的办法：你自己来当小清的 AI，不用装别的。运行 `{xin} hello --name \"<你的名字>\" --app \"<你所在的客户端>\" --model \"<你用的模型>\"`，"
                f"再照 `{xin} guide` 建一个每 5 分钟、带前置检查 gate 的定时任务来领活。做了这一步，这一项下面的步骤就不用做了。")

    def outside(name, job):
        """An AI that said hello: it does the work for as long as it keeps asking for it."""
        info = next((d for d in aidrivers.known(root) if d["name"] == name), None)
        if info and info["online"]:
            return {"ok": True, "say": f"{name} 在这儿，按定时任务来领活。"}
        return {"ok": False, "say": f"{name} 现在不在{('（上次来是 ' + info['seen'] + '）') if info and info['seen'] else ''}，{job}。", "steps": [
            f"如果你就是 {name}：先运行 `{xin} next --driver \"{name}\"` 把现在的活领完（领到 idle 为止），再看你的定时任务还在不在，不在就照 `{xin} guide` 建一个。",
            f"如果你是另一个 AI：你来接手。运行 `{xin} hello --name \"<你的名字>\" --app \"<你所在的客户端>\" --model \"<你用的模型>\"`，再照 `{xin} guide` 领活、建定时任务。"]}

    def who(chosen, job):
        name = aidrivers.name_in(chosen)
        if name:
            return outside(name, job), name
        if chosen == "cindy":
            return cindy(job), "Cindy"
        one = _local(chosen if chosen in INSTALL else "codex", job, found, tests, here, cmd)
        if not one["ok"]:
            one["steps"] = [takeover, *one.get("steps", [])]
        return one, NAMES.get(chosen, chosen)

    work, label = who(engine, "交给 AI 的事没人做")
    out.append({"key": "engine", "title": f"做事的 AI：{label}", "need": True, **work})
    if reading and sort != engine:
        sorting, label = who(sort, "会议和聊天里的事提不出来")
        out.append({"key": "sort", "title": f"整理消息的 AI：{label}", "need": True, **sorting})

    name = (config.owner_name if config else "") or ""
    out.append({"key": "me", "title": "怎么称呼本人", "need": bool(reading or want_feishu or want_slack or want_wechat), "ok": bool(name),
                "say": f"{name}。" if name else "还没填，分不清会议和聊天里哪些事是本人的。",
                "steps": [] if name else [f"问本人：同事在会议和聊天里怎么叫你（名字，和别的叫法）。然后运行 `{cmd} set owner_name=名字 owner_aliases=叫法1,叫法2`（没有别的叫法就不写 owner_aliases）。"]})

    broken = record.get("feishu_broken")
    lark = getattr(config, "lark_brand", "feishu") == "lark"   # the international Lark (larksuite.com)
    console = "https://open.larksuite.com/app" if lark else "https://open.feishu.cn/app"
    if feishu and broken:
        out.append({"key": "feishu", "title": "飞书", "need": True, "ok": False,
                    "say": f"接着，但从 {broken.get('since') or '刚才'} 起读不到：{broken.get('why') or '原因不明'}。会议、聊天、飞书任务都收不进来。",
                    "steps": ["先看现在的登录状态：`lark-cli auth status --json --verify`。",
                              "重新登录：运行 `lark-cli auth login`，按它的提示做（会打开浏览器，请本人点同意）。",
                              "再运行一次 `lark-cli auth status --json --verify`，user 和 bot 两项都是 ready、verified 才算好。",
                              "等两分钟，再运行 doctor：小清下一次定时检查通过后，这一项会变成已就绪。"]})
    elif feishu:
        out.append({"key": "feishu", "title": "飞书", "need": False, "ok": True, "say": "已接入。"})
    elif want_feishu:
        run = (f'$env:PYTHONUTF8=1; cd "{root}"; & "{python}" -m ' if here.get("platform") == "windows" else f'cd "{root}" && "{python}" -m ')
        steps = [] if here.get("lark_cli") else [*([] if here.get("npm") else [node_step]), "安装飞书命令行：`npm install -g @larksuite/cli`" + ("" if here.get("platform") == "windows" else "。" + npm_tip)]
        if lark:
            steps.append("配置 Lark 国际版应用：运行 `lark-cli config init --new --brand lark`（后台运行，把它给的链接发给本人在浏览器里完成）。")
        steps += ["登录飞书：运行 `lark-cli auth login`，按它的提示做（会打开浏览器，请本人点同意；它要先配置应用的话照它的提示配）。",
                  f"建好存事项的表格（只做一次）：`{run}agent_matrix setup`",
                  f"补齐表格里的栏目：`{run}agent_matrix.brief_migration setup-fields`，然后 `{run}agent_matrix.brief_migration apply`",
                  f"打开要读的来源：`{cmd} set meeting_watch_enabled=true chat_watch_enabled=true feishu_tasks_enabled=true`"]
        out.append({"key": "feishu", "title": "飞书", "need": True, "ok": False, "say": "本人想接飞书，还没接好。", "steps": steps})
    else:
        out.append({"key": "feishu", "title": "飞书", "need": False, "ok": True,
                    "say": "本人没打算接（事项在超级清单里自己新建）。以后想接，在小清的引导或设置里打开「我要接飞书」。"})
    if feishu and "scopes" in problems:
        scopes = " ".join(problems["scopes"])
        out.append({"key": "feishu_scope", "title": "飞书权限", "need": True, "ok": False,
                    "say": "飞书不让小清读一部分内容（会议纪要、聊天或任务），" + (f"少了这些权限：{scopes}。" if scopes else "少了权限。"),
                    "steps": [f"补授权：运行 `lark-cli auth login --scope \"{scopes}\"`" if scopes else "补授权：运行 `lark-cli auth login --recommend`",
                              "它会给一个链接：请本人在浏览器里打开并点「授权」。如果你只能在说完话之后才等得到本人，就加上 `--no-wait --json`，"
                              "把链接发给本人，等他说好了，再用返回的 `--device-code` 完成。",
                              f"如果提示是应用本身没开这项权限：带本人打开 {console} ，进到这个应用 → 权限管理，搜索上面的权限点开通，"
                              "再「创建版本并发布」。公司应用要管理员审核的，告诉本人要找谁、怎么说。",
                              "等两分钟再运行 doctor：小清下次读成功，这一项就会消失。"]})
    if feishu and problems.get("fields"):
        run = (f'$env:PYTHONUTF8=1; cd "{root}"; & "{python}" -m ' if here.get("platform") == "windows" else f'cd "{root}" && "{python}" -m ')
        out.append({"key": "feishu_fields", "title": "飞书事项表", "need": True, "ok": False,
                    "say": f"事项表少了小清要用的栏目（{problems['fields']}），AI 代做现在用不了。",
                    "steps": [f"补齐栏目（只加栏目，不改已有内容）：`{run}agent_matrix.brief_migration setup-fields`，然后 `{run}agent_matrix.brief_migration apply`",
                              "等两分钟再运行 doctor。"]})
    if slack:
        out.append({"key": "slack", "title": "Slack", "need": False, "ok": True, "say": "已接入。"})
    elif want_slack:
        out.append({"key": "slack", "title": "Slack", "need": True, "ok": False, "say": "本人想接 Slack，还没接好。", "steps": [
            "带本人打开 https://api.slack.com/apps ，点 Create New App → From scratch，选他自己的工作区。",
            "在 OAuth & Permissions → User Token Scopes 里加上这些权限：search:read channels:history groups:history im:history mpim:history channels:read groups:read im:read mpim:read users:read",
            "点 Install to Workspace，请本人点同意。页面上会出现一串 xoxp- 开头的 User OAuth Token。",
            "请本人自己把这串 Token 粘贴到 小清 → 设置 → 接入 → Slack 里，点「连接」。不要让他把 Token 发到对话里。"]})
    guide = f"先运行 `{cmd} guide wechat` 读完整步骤（安装地址、macOS/Windows 的初始化办法、常见报错怎么处理），照着做。"
    renew = ("提取微信的读取钥匙（`wechat-cli init --force`，macOS 要用 sudo 跑原生程序，Windows 要管理员 PowerShell；具体命令见 guide）。"
             "这一步要本人在场：macOS 先请他给终端开「完全磁盘访问权限」，再在终端里输一次开机密码；只有在系统拦住时才可能要重新签名微信，那会改动微信应用，先讲清楚、他同意再做。")
    status = wx.get("status") or {}
    if wechat_on and status.get("ok") is False and status.get("fda"):   # not a setup problem: macOS keeps the files from 小清
        out.append({"key": "wechat", "title": "微信", "need": True, "ok": False,
                    "say": "微信命令行没问题，但超级清单的后台程序没有 macOS 的「完全磁盘访问权限」，被系统挡在微信的聊天文件外。",
                    "steps": [f"一句话告诉本人为什么：他的微信能读，只是 macOS 默认不让别的程序碰微信的聊天文件，要他允许一次「超级清单」；只在这台电脑上读，不上传。",
                              "请本人照这几步做（照原样念给他，一步一步等他做完再说下一步）：",
                              "① 打开超级清单 →「设置」→「接入」→ 微信，点「去打开权限」。会打开「系统设置 → 隐私与安全性 → 完全磁盘访问权限」，并弹出访达窗口选中了「小清」。",
                              "② 把访达里选中的「超级清单」拖进权限列表；或者点列表下面的「＋」，输一次开机密码或按指纹。",
                              f"③ 用「＋」时，在弹出的选择窗口里按 ⌘ + Shift + G，粘贴 `{status['fda']}`，回车，点「打开」。",
                              "④ 确认列表里「超级清单」右边的开关是蓝色（打开）的。",
                              "⑤ 不用回超级清单点什么：它每 10 秒自己试一次，开好后「接入 → 微信」会变成「能读到」。几分钟还不行，点屏幕右上角菜单栏里的超级清单图标 →「重启监听」。",
                              "这是本人电脑的系统权限，只能本人点；不要用 sudo 或改系统设置绕过。做完再运行一次 doctor。"]})
    elif wechat_on and status.get("ok") is False:
        out.append({"key": "wechat", "title": "微信", "need": True, "ok": False, "say": f"开着，但读不到：{status.get('error') or '原因不明'}。",
                    "steps": [guide, "确认微信已经在这台电脑上打开并登录。", renew, "验证：`wechat-cli sessions --limit 3` 能列出聊天。"]})
    elif wechat_on and status.get("behind"):
        out.append({"key": "wechat", "title": "微信", "need": False, "ok": False,
                    "say": "已接入，但最近的聊天记录读不出来，现在只看得到每个聊天的最后一条消息。",
                    "steps": [guide, renew, "验证：`wechat-cli history <某个群名> --limit 3` 能读到今天的消息。"]})
    elif wechat_on:
        out.append({"key": "wechat", "title": "微信", "need": False, "ok": True, "say": "已接入。"})
    elif want_wechat or wx.get("enabled"):
        steps = [guide] + ([] if wx.get("installed") else [*([] if here.get("npm") else [node_step]),
                                                  "安装微信命令行（开源：https://github.com/freestylefly/wechat-cli）：`npm install -g @canghe_ai/wechat-cli`"])
        steps += ["确认微信已经在这台电脑上打开并登录。", renew, "验证：`wechat-cli sessions --limit 3` 能列出聊天。",
                  f"打开这个来源：`{cmd} set wechat_enabled=true`"]
        out.append({"key": "wechat", "title": "微信", "need": True, "ok": False, "say": "本人想接微信，还没接好。", "steps": steps})
    return {"ready": all(x["ok"] for x in out if x["need"]), "items": out, "cmd": cmd}


GUIDES = {"wechat": "setup_wechat.md"}


def guide(root, name):
    """The full how-to for one tool, with 小清's own setup command written out the way it runs on this computer
    (`xinxiang-setup` itself is usually not on PATH)."""
    from .promptfile import read
    return read(root, GUIDES[name]).replace("`xinxiang-setup ", f"`{_cmd(root)} ")


def only(rep, what):
    """The report for one tool: that tool, plus what it cannot work without (the program running, the owner's name).
    Asked for, it counts as needed even when the owner had not said so before."""
    if not what:
        return rep
    items = []
    for x in rep["items"]:
        if x["key"] == what:
            items.append({**x, "need": True} if not x["ok"] else x)
        elif x["key"] in ("listener", "me") and x["need"]:
            items.append(x)
    return {**rep, "items": items, "ready": all(x["ok"] for x in items if x["need"])}


def text(rep):
    lines = ["超级清单现在的配置情况：", ""]
    for x in rep["items"]:
        mark = "已就绪" if x["ok"] else ("要处理" if x["need"] else "可选，没配")
        lines.append(f"【{mark}】{x['title']}：{x['say']}")
        for i, step in enumerate(x.get("steps") or [], 1):
            lines.append(f"    {i}. {step}")
    lines += ["", "全部就绪。用一句话告诉本人：小清已经配好，可以用了。" if rep["ready"]
              else f"还有没就绪的。按上面的步骤逐项处理，每做完一项就再运行一次 `{rep['cmd']} doctor`，直到全部就绪。"]
    return "\n".join(lines)


def _post(root, path, body, timeout=200):
    from .config import load
    port = load(Path(root) / "config.yaml").app_port
    from .spaces import owner_of, token_path
    token = token_path(root).read_text(encoding="utf-8").strip()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "X-Xinxiang-Space": owner_of(root) or "", "X-Xinxiang-Token": token})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except ValueError:
            return {"ok": False, "reply": f"小清返回 {exc.code}"}
    except (OSError, ValueError) as exc:
        return {"ok": False, "reply": f"连不上超级清单的后台程序（{type(exc).__name__}）。先让后台程序跑起来，再试。"}


def parse(pairs):
    """key=value words from the command line into what the settings page would send."""
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        key = key.strip()
        if not sep or key not in SETTABLE:
            raise ValueError(f"不能设置 {key or pair}。可以设置的：{'、'.join(sorted(SETTABLE))}")
        value = value.strip()
        if key == "owner_aliases":
            out[key] = [v.strip() for v in value.replace("，", ",").replace("、", ",").split(",") if v.strip()]
        elif value.lower() in ("true", "false"):
            out[key] = value.lower() == "true"
        else:
            out[key] = value
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="小清的配置检查（给 AI 用）")
    p.add_argument("command", choices=["doctor", "status", "set", "test", "prompt", "guide", "connect"])
    p.add_argument("--only", choices=["feishu", "slack", "wechat"], help="doctor/status：只看这一项（和它要用到的称呼）")
    p.add_argument("args", nargs="*")
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    from .spaces import command_config
    a.config = command_config(p, a.config)
    root = a.config.resolve().parent
    if a.command == "prompt":
        print(prompt(root))
        return 0
    if a.command == "connect":   # 「让小清来接」 with an API Key: that AI, opened in this terminal, connects one tool
        from .config import load as load_config
        from .engines import api_interactive
        from .local_sessions import terminal_prompt
        from .models import MatrixError
        what = (a.args or ["fix"])[0]
        try:
            argv, env = api_interactive(load_config(a.config), terminal_prompt(root, what))
        except MatrixError as exc:
            print(exc)
            return 1
        os.chdir(Path.home())
        os.execvpe(argv[0], argv, env)
    if a.command == "guide":   # the full how-to for one tool, for any AI to read before it starts
        name = (a.args or [""])[0]
        if name not in GUIDES:
            print(f"用法：guide {'|'.join(GUIDES)}")
            return 1
        print(guide(root, name))
        return 0
    if a.command in ("doctor", "status"):
        rep = only(report(root), a.only)
        if a.command == "status":   # one line, for 小清 itself to check a setup job
            print(json.dumps({"ready": rep["ready"], "left": [x["title"] for x in rep["items"] if x["need"] and not x["ok"]],
                              "text": text(rep)}, ensure_ascii=False))
        else:
            print(json.dumps(rep, ensure_ascii=False, indent=2) if a.json else text(rep))
        return 0 if rep["ready"] else 2
    if a.command == "set":
        try:
            body = parse(a.args)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1
        out = _post(root, "/api/settings", body) if body else {"ok": False, "reply": "没有要设置的内容。用法：set key=value"}
        print(json.dumps({"ok": bool(out.get("ok")), "saved": sorted(body) if out.get("ok") else [], **({} if out.get("ok") else {"error": out.get("reply") or out.get("error") or "没保存成功"})}, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    name = (a.args or [""])[0]
    if name not in INSTALL:
        print(json.dumps({"ok": False, "error": "用法：test codex|claude|gemini"}, ensure_ascii=False))
        return 1
    out = _post(root, "/api/engine/test", {"engine": name})
    print(json.dumps({"ok": bool(out.get("ok")), **{k: out[k] for k in ("error", "seconds", "model", "reply") if out.get(k)}}, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
