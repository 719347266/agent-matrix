"""你主要做什么: one line in the owner's own words ("做产品，负责会员和增长"). There are no fixed roles: 小波 and the
skill suggestions start from this line, what the owner has done, and the skills already installed.

    get(root)               {"text": "...", "by": "本人" | "AI"}; empty text when nobody has said yet
    set(root, text, by)     an AI's guess (by="AI") never replaces what the owner wrote
"""
import json
from pathlib import Path

MAX = 60


def _file(root):
    return Path(root) / "state" / "positioning.json"


def _old(root):
    """The role picked before roles were dropped (state/workflows.json): kept as the first line, in the same words."""
    try:
        data = json.loads((Path(root) / "state" / "workflows.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    role = data.get("role") if isinstance(data, dict) else None
    return {"text": str(role), "by": data.get("role_by") or "本人"} if isinstance(role, str) and role.strip() else None


def get(root):
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            return {"text": data["text"], "by": data.get("by") or "本人"}
    except (OSError, ValueError):
        pass
    return _old(root) or {"text": "", "by": ""}


def clean(text):
    return " ".join(str(text or "").split())[:MAX]


def set(root, text, by="本人"):
    text = clean(text)
    if by != "本人" and get(root).get("by") == "本人" and get(root).get("text"):
        return get(root)
    path = _file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"text": text, "by": by}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return get(root)
