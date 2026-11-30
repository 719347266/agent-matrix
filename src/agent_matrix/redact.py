"""用户看得见的文字一律用产品说法：不出现命令行名、本机路径、提示词文件名、内部模块或函数名、堆栈。

    user_text(text)      一句话里的技术细节换成产品说法；整段是堆栈、命令行输出时，换成统一的一句话
    leaks(text)          这段文字里有没有不该给用户看的东西（测试和上线前自查用）
    debug(text, root)    详细技术信息只写本机调试日志 logs/debug.log，不进界面

界面能看到的所有出口（事项里的 AI 记录、运行提示、错误提示、小清回复里的系统消息、/api 返回的错误、运行日志）都经过这里。
"""
from datetime import datetime
from pathlib import Path
import re
import threading

GENERIC = "AI 服务这次没有成功，详细情况已记在本机调试日志里，稍后会自动再试"
RUNNING = "AI 正在执行"
BUSY = "AI 服务暂时连不上"

_PATH = re.compile(r"(?:[A-Za-z]:\\[^\s\"'，。）)]+|(?<![\w.])(?:~|/(?:Users|home|private|var|tmp|opt|usr|etc|Applications|Library|Volumes))/[^\s\"'，。）)]*)")
_PROMPT_FILE = re.compile(r"\b(?:_common|talk|worker|triage|plan_owner|plan|do|check|donecheck|learn|organize|people|catalog|tidy|"
                          r"profile_scan|profile_update|chat_extract|meeting_extract|setup_wechat|xiaobo_agents|AGENTS|CLAUDE)\.md\b")
_MODULE = re.compile(r"\b(?:agent_matrix|superlist_cloud)(?:\.\w+)*|\b(?:xiaobo_chat|itemwork|workenv|engines|chat_review|meeting_review|"
                     r"cloudaccount|account_gate|listen|prework|drive|worker|membership|assist)\.(?:py|\w+\(\))|\b\w+\.py\b(?::\d+)?")
_CLI = re.compile(r"(?:\b(?:claude|codex|gemini|lark-cli|wechat-cli|npx|node|python3?|uvicorn)\b(?:\s+(?:-{1,2}[\w-]+|exec|run|mcp|-p)\b)+)"
                  r"|(?:\b(?:claude|codex|gemini)\s*(?:命令行|命令|CLI|cli)\b)|命令行（\w+）|\b(?:lark-cli|wechat-cli)\b")
_TRACE = re.compile(r"Traceback \(most recent call last\)|^\s*File \".+\", line \d+|\b\w+(?:Error|Exception)\b(?::|\s*\()|"
                    r"\bat \w[\w.$]*\(.*:\d+\)|errno \d+|\bsubprocess\b|\bCalledProcessError\b", re.M)
_SECRET = re.compile(r"\b(?:sk|pk|xox[abp])-[\w-]{8,}|Bearer\s+[\w.-]{12,}")

PATTERNS = (_PATH, _PROMPT_FILE, _MODULE, _CLI, _TRACE, _SECRET)

_LOCK = threading.Lock()
_ROOT = None


def set_root(root):
    """Where the debug log goes (the data folder); set once when the background program or the page server starts."""
    global _ROOT
    _ROOT = Path(root) if root else None


def leaks(text):
    """The first thing in `text` a user should not see, or None."""
    text = str(text or "")
    for pat in PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def debug(text, root=None):
    """The full technical detail, for whoever debugs this computer: logs/debug.log, never the page."""
    root = Path(root) if root else _ROOT
    if not root:
        return
    try:
        path = root / "logs" / "debug.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            if path.exists() and path.stat().st_size > 2_000_000:
                path.replace(path.with_suffix(".log.1"))
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat(timespec='seconds')} {str(text)[:4000]}\n")
    except OSError:
        pass


def user_text(text, *, fallback=GENERIC, root=None):
    """`text` in product words. A message that is mostly technical (a stack, a command line's output) becomes `fallback`;
    otherwise the technical bits in it are replaced and the rest kept. The original goes to the debug log."""
    original = str(text or "")
    if not original.strip():
        return original
    if not leaks(original):
        return original
    debug(original, root)
    if _TRACE.search(original) or len(original) > 400 and leaks(original):
        return fallback
    out = _SECRET.sub("", original)
    out = _PATH.sub("本机文件", out)
    out = _PROMPT_FILE.sub("说明文件", out)
    out = _CLI.sub("AI 服务", out)
    out = _MODULE.sub("程序内部", out)
    out = re.sub(r"(?:本机文件\s*){2,}", "本机文件 ", out)
    return out.strip() or fallback


def clean_lines(lines):
    """Log lines for the page: the technical ones are dropped (they stay in the log file), the rest cleaned."""
    out = []
    for line in lines:
        if _TRACE.search(line) or re.match(r"^\s*(File \"|\^|\s{4,}\S)", line):
            continue
        out.append(user_text(line, fallback=""))
    return [x for x in out if x.strip()]
