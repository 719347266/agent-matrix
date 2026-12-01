"""The instructions each kind of AI job starts from (agent_matrix/prompts/*.md).

They travel inside the program, so every install has them: the Windows client, a pip install, a checkout.
A copy in the data folder's own `prompts/` wins, for whoever wants to reword one without touching the program.
In an installer build they are encrypted files (`.md.enc`, see promptcrypt / tools/protect.py), decrypted in memory.
"""
from pathlib import Path

BUILT_IN = Path(__file__).resolve().parent / "prompts"


def _raw(root, name):
    own = Path(root) / "prompts" / name
    if own.is_file():
        return own.read_text(encoding="utf-8")
    built = BUILT_IN / name
    if built.is_file():
        return built.read_text(encoding="utf-8")
    sealed = BUILT_IN / (name + ".enc")
    if sealed.is_file():
        from . import promptcrypt
        key = promptcrypt.key()
        if key is None:
            raise FileNotFoundError(name)
        return promptcrypt.decrypt(key, sealed.read_bytes()).decode("utf-8")
    raise FileNotFoundError(name)


def read(root, name):
    text = _raw(root, name)
    # Older per-user prompt overrides can still contain the original literal command.
    text = text.replace("~/.agent-matrix/bin/xinxiang ", "{xinxiang} ")
    if "{xinxiang}" in text and name != "worker.md":   # worker.md is a template, filled by itemwork.work_text
        from .instance_command import command
        text = text.replace("{xinxiang}", command(root))
    return text


def names():
    """Every built-in prompt file name (plain or sealed), relative to the prompts folder."""
    found = {p.relative_to(BUILT_IN).as_posix() for p in BUILT_IN.rglob("*.md")}
    found |= {p.relative_to(BUILT_IN).as_posix()[:-4] for p in BUILT_IN.rglob("*.md.enc")}
    return sorted(found)
