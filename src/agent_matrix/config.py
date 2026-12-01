import os
from pathlib import Path
import tempfile
import yaml
from pydantic import ValidationError
from .models import Config, MatrixError


def load(path: Path) -> Config:
    """Read the config. A key this version does not know, or a value that no longer fits, is dropped (and noted
    in config-ignored.txt next to the file) instead of stopping the whole program from starting."""
    data = {}
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:   # written by an older build in the system code page
            text = path.read_text()
        data = yaml.safe_load(text)
    if not isinstance(data, dict):
        data = {}
    dropped = []
    for _ in range(20):
        try:
            config = Config.model_validate(data)
            break
        except ValidationError as exc:
            bad = {e["loc"][0] for e in exc.errors() if e.get("loc") and e["loc"][0] in data}
            if not bad:
                raise
            for key in bad:
                value = data.pop(key)
                dropped.append(f"{key}: 配置格式错误" if key == "context_oauth_apps" else f"{key}: {value!r}")
    else:
        raise MatrixError("配置文件无法读取")
    if dropped:
        try:
            (path.parent / "config-ignored.txt").write_text(
                "这些配置项当前版本不认识或值不合法，已忽略（config.yaml 未改动）：\n" + "\n".join(dropped) + "\n", encoding="utf-8")
        except OSError:
            pass
    config._instance_root = path.resolve().parent
    return config


def save(path: Path, config: Config) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as stream:
            yaml.safe_dump(config.model_dump(), stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def external_drivers_enabled():
    """「AI 提示词驱动」（把提示词交给别的 AI 工具去执行）已停用，不对外：只有开发调试时设 XINXIANG_ALLOW_EXTERNAL=1 才开。"""
    return os.environ.get("XINXIANG_ALLOW_EXTERNAL") == "1"
