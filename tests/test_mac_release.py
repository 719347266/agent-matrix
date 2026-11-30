"""tools/mac_release.py: which files get signed, in which order, and which certificate is picked (no real signing)."""
import importlib.util
import plistlib
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mac_release", ROOT / "tools" / "mac_release.py")
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)

MACHO = b"\xcf\xfa\xed\xfe" + b"\0" * 28


class SignOrder(unittest.TestCase):
    def test_inside_out_and_main_executable_last(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "超级清单.app"
            (app / "Contents/MacOS").mkdir(parents=True)
            (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Main"}))
            (app / "Contents/MacOS/Main").write_bytes(MACHO)
            (app / "Contents/MacOS/helper").write_bytes(MACHO)
            lib = app / "Contents/Resources/python/lib/python3.12/lib-dynload"
            lib.mkdir(parents=True)
            (lib / "_ssl.so").write_bytes(MACHO)
            (lib / "readme.txt").write_text("not a binary")
            fw = app / "Contents/Frameworks/Python.framework"
            (fw / "Versions/3.12").mkdir(parents=True)
            (fw / "Versions/3.12/Python").write_bytes(MACHO)
            order = [p.relative_to(app).as_posix() for p in mr.sign_order(app)]
        self.assertNotIn("Contents/MacOS/Main", order)          # the app's own executable is signed with the app
        self.assertIn("Contents/MacOS/helper", order)
        self.assertNotIn("Contents/Resources/python/lib/python3.12/lib-dynload/readme.txt", order)
        self.assertLess(order.index("Contents/Resources/python/lib/python3.12/lib-dynload/_ssl.so"),
                        order.index("Contents/MacOS/helper"))   # deeper first
        self.assertEqual(order[-1], "Contents/Frameworks/Python.framework")   # bundles after every loose binary

    def test_only_developer_id_application_identities(self):
        text = ('  1) AAAA "Apple Development: YUHAO LIN (JXZA485959)"\n'
                '  2) BBBB "Developer ID Application: YUHAO LIN (ZMN7Q8RTTG)"\n'
                '  3) CCCC "Developer ID Installer: YUHAO LIN (ZMN7Q8RTTG)"\n')
        self.assertEqual(mr.identities(text), ["Developer ID Application: YUHAO LIN (ZMN7Q8RTTG)"])

    def test_app_entitlements_keep_only_what_the_app_uses(self):
        prof = {"entitlements": {"com.apple.application-identifier": "T.com.x", "com.apple.developer.team-identifier": "T",
                                 "com.apple.developer.applesignin": ["Default"], "keychain-access-groups": ["T.*"],
                                 "com.apple.developer.associated-domains": "*"}}
        got = plistlib.loads(mr.app_entitlements(prof).read_bytes())
        self.assertIn("com.apple.developer.applesignin", got)
        self.assertNotIn("com.apple.developer.associated-domains", got)

    def test_no_secret_in_the_script(self):
        text = (ROOT / "tools" / "mac_release.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"-----BEGIN|AuthKey_[A-Z0-9]{10}\.p8|--password")


if __name__ == "__main__":
    unittest.main()
