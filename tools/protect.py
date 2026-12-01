"""正式安装包的保护：只带编译后的字节码，提示词加密。可重复运行，不含任何密钥（每次构建随机生成）。

    python tools/protect.py build  <已装好的 agent_matrix 目录>   # 源码 .py → 优化字节码 .pyc（去掉文档字符串和断言，不带源码路径），
                                                                  # prompts/**/*.md → .md.enc，写入随机密钥模块 _pk；然后删掉 .py 和 .md
    python tools/protect.py check  <目录或 .app / 安装目录>          # 里面还有 .py 或明文提示词就失败（发版前自查，mac_release doctor 也用）

必须用「和安装包里同一个小版本的 Python」运行 build（字节码跟 Python 小版本绑定）：
Mac 用包里自带的 python，Windows 用 dist\Xinxiang\python\python.exe（windows/build.ps1 已经这样调用）。

为什么选字节码而不是 Nuitka / Cython：
  · 稳：包里已经有一套 Python 运行环境，字节码和它完全兼容；动态导入、pydantic、线程等零风险；Nuitka/Cython 要为 Mac(arm64) 和 Windows
    各编一套、各自的编译器和 SDK，出问题时很难定位。
  · 小、快：包体不变（字节码比源码还小），启动更快（不用再编译）。
  · 代价：字节码可以被反编译（工具现成，变量名、结构保留）。要再提高一档，只把最关键的几个模块（membership、cloudaccount、trust）
    用 Nuitka 编成原生扩展，其余照旧——放第二期，等第一期包稳定后再做。
"""
import argparse
import os
import re
import py_compile
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from agent_matrix import promptcrypt   # noqa: E402

PK_TEMPLATE = '''import hashlib
_A = {a!r}
_B = {b!r}
_C = {c!r}
def key():
    return hashlib.sha256(bytes(x ^ y ^ z for x, y, z in zip(_A, _B, _C))).digest()
'''


def build(package):
    package = Path(package).resolve()
    if not (package / "__init__.py").is_file():
        raise SystemExit(f"{package} 里没有 __init__.py，不是 agent_matrix 目录")
    secret = secrets.token_bytes(32)
    a, b = secrets.token_bytes(32), secrets.token_bytes(32)
    c = bytes(s ^ x ^ y for s, x, y in zip(secret, a, b))
    (package / "_pk.py").write_text(PK_TEMPLATE.format(a=a, b=b, c=c), encoding="utf-8")
    key = __import__("hashlib").sha256(secret).digest()
    sealed = 0
    for md in sorted((package / "prompts").rglob("*.md")):
        md.with_name(md.name + ".enc").write_bytes(promptcrypt.encrypt(key, md.read_text(encoding="utf-8").encode("utf-8")))
        md.unlink()
        sealed += 1
    compiled = 0
    for src in sorted(package.rglob("*.py")):
        dest = src.with_suffix(".pyc")   # the old-style place: next to where the source was, imported without it
        rel = src.relative_to(package.parent).as_posix()
        py_compile.compile(str(src), cfile=str(dest), dfile=rel, optimize=2, doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        src.unlink()
        compiled += 1
    for cache in package.rglob("__pycache__"):
        for f in cache.iterdir():
            f.unlink()
        cache.rmdir()
    print(f"已保护：{compiled} 个模块转为字节码，{sealed} 份提示词已加密（Python {sys.version.split()[0]}）")


def ui_problems(package):
    """Check every stylesheet and relative module import reachable from the installed shell."""
    app = Path(package) / "app"
    shell = app / "xinxiang.html"
    if not shell.is_file():
        return ["缺少页面外壳：" + str(shell)]
    pending = re.findall(r'(?:src|href)="/ui/__VERSION__/([\w.-]+)"', shell.read_text(encoding="utf-8"))
    if not {"main.js", "app.css"}.issubset(pending):
        return ["页面缺少脚本或样式入口"]
    seen, missing = set(), []
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        asset = app / "ui" / name
        if not asset.is_file():
            missing.append("缺少页面资源：" + name)
        elif asset.suffix == ".js":
            pending.extend(re.findall(r"""(?:from|import)\s+["']\./([\w.-]+)["']""", asset.read_text(encoding="utf-8")))
    return missing


def problems(root):
    """What still shows source or plain prompts under `root` (a package folder, an install folder or a .app)."""
    root = Path(root)
    bad = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if p.name == "__init__.pyc" and p.parent.name == "agent_matrix":
            bad.extend(ui_problems(p.parent))
        if "agent_matrix" in rel and p.suffix == ".py":
            bad.append("源码：" + rel)
        elif "agent_matrix/prompts/" in rel and p.suffix in (".md", ".json"):
            bad.append("明文提示词：" + rel)
    return bad


def check(root):
    root = Path(root)
    if not root.exists():
        raise SystemExit(f"{root} 不存在")
    bad = problems(root)
    if not any("agent_matrix" in p.as_posix() for p in root.rglob("*.pyc")) and not bad:
        bad.append("没找到 agent_matrix 的字节码：路径不对，或还没跑 build")
    for line in bad[:20]:
        print(line, file=sys.stderr)
    if len(bad) > 20:
        print(f"…还有 {len(bad) - 20} 条", file=sys.stderr)
    print("保护检查通过：没有源码和明文提示词" if not bad else f"保护检查未通过（{len(bad)} 项）")
    return 0 if not bad else 1


def main(argv=None):
    p = argparse.ArgumentParser(description="安装包保护：字节码 + 提示词加密")
    p.add_argument("cmd", choices=["build", "check"])
    p.add_argument("path")
    a = p.parse_args(argv)
    if a.cmd == "build":
        build(a.path)
        return 0
    return check(a.path)


if __name__ == "__main__":
    sys.exit(main())
