"""页面模块之间按名字导入的，每一个都要真的导出。

前端测试的加载器会把每个顶层函数都导出（方便白盒检查），所以漏写 export 在测试里看不出来，浏览器里整页却加载不了。"""
from pathlib import Path
import re
import unittest

UI = Path(__file__).resolve().parents[1] / "src/agent_matrix/app/ui"


def exported(source):
    names = set()
    for block in re.finditer(r"^export\s*\{([^}]*)\}", source, re.M | re.S):
        names |= {n.strip().split(" as ")[-1].strip() for n in block.group(1).split(",") if n.strip()}
    names |= set(re.findall(r"^export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([\w$]+)", source, re.M))
    return names


class NamedImports(unittest.TestCase):
    def test_every_named_import_is_exported(self):
        files = {f.name: f.read_text(encoding="utf-8") for f in UI.glob("*.js")}
        exports = {name: exported(src) for name, src in files.items()}
        missing = []
        for name, src in files.items():
            for block in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*\"\./([\w.]+)\"", src, re.S):
                for item in block.group(1).split(","):
                    item = item.strip().split(" as ")[0].strip()
                    if item and item not in exports.get(block.group(2), set()):
                        missing.append(f"{name} imports {item} from {block.group(2)}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
