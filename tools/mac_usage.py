"""Info.plist 用途说明：macOS 问「是否允许访问桌面 / 文稿 / …」时显示的那句话。

超级清单（窗口和菜单栏）和超级清单后台（跑后台程序）两个 App 都带：系统按实际读文件的那个 App 来问。
macapp/build.sh（开发版两个 App）和 tools/mac_bundle.py（打包版）都从这里取，说法只有一份。

    python tools/mac_usage.py plist   # 打印给 Info.plist 用的 <key>…</key><string>…</string>
"""
import sys
from xml.sax.saxutils import escape

USAGE = {
    "NSDesktopFolderUsageDescription": "超级清单的 AI 要在你放在「桌面」里的项目文件夹里干活，也可能从这里读你的数据。",
    "NSDocumentsFolderUsageDescription": "超级清单的 AI 要在你放在「文稿」里的项目文件夹里干活（默认是「文稿/超级清单」），也可能从这里读你的数据。",
    "NSDownloadsFolderUsageDescription": "超级清单要读你放在「下载」里、交给 AI 处理的文件。",
    "NSRemovableVolumesUsageDescription": "超级清单的项目文件夹放在外接磁盘上时，AI 要在那里干活。",
    "NSNetworkVolumesUsageDescription": "超级清单的项目文件夹放在网络磁盘上时，AI 要在那里干活。",
    "NSFileProviderDomainUsageDescription": "超级清单的项目文件夹放在 iCloud 云盘或其他网盘里时，AI 要在那里干活。",
}


def plist_lines(usage=USAGE):
    return "\n".join(f"  <key>{k}</key><string>{escape(v)}</string>" for k, v in usage.items())


if __name__ == "__main__":
    if sys.argv[1:] != ["plist"]:
        raise SystemExit(__doc__)
    print(plist_lines())
