#!/bin/zsh
# Build the menu bar monitor, install it to ~/Applications and start it at login.
set -e
cd "$(dirname "$0")"
root="$(cd .. && pwd)"
app="$HOME/Applications/超级清单.app"
app_port="$("${SUPERLIST_PYTHON:-$root/.venv/bin/python}" -c 'import sys; from pathlib import Path; from agent_matrix.config import load; p=Path(sys.argv[1]); print(load(p).app_port if p.exists() else 47865)' "$root/config.yaml")"
build="$(mktemp -d)/超级清单.app"
# com.agent-matrix.monitor belongs to the owner's installed 超级清单 (and the release package): notifications, their
# permission, the icon macOS shows on them and the app's preferences all go by it. A build that is not installed here
# (checks, tests, temporary folders) is another app: com.agent-matrix.monitor.test, named 测试版, so it never takes them over.
bundle_id="com.agent-matrix.monitor"; display="超级清单"
if [[ -n "$SUPERLIST_BUILD_OUTPUT" ]]; then
  bundle_id="${SUPERLIST_BUNDLE_ID:-com.agent-matrix.monitor.test}"; display="超级清单 测试版"
  [[ "$bundle_id" == "com.agent-matrix.monitor" ]] && print -u2 "注意：这份用了正式版的 ID，会和装好的超级清单共用通知和图标；用完请 lsregister -u 注销"
fi
mkdir -p "$build/Contents/MacOS" "$build/Contents/Resources"
cp AppIcon.icns "$build/Contents/Resources/AppIcon.icns"  # redraw with: python make_icon.py
cp ../native/startup/startup.html "$build/Contents/Resources/startup.html"
cp ../src/agent_matrix/app/xiaobo/curious.png "$build/Contents/Resources/startup-face.png"
swiftc -O -parse-as-library -target arm64-apple-macos14 AgentMatrixMonitor.swift Permissions.swift ClientLinks.swift AppleLoginBridge.swift ../native/apple/AppleSignIn.swift -o "$build/Contents/MacOS/AgentMatrixMonitor"
# Why it reads protected folders, in the words macOS shows when it asks (both apps; tools/mac_bundle.py has the same).
usage="$("${SUPERLIST_PYTHON:-$root/.venv/bin/python}" "$root/tools/mac_usage.py" plist)"
cat > "$build/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$bundle_id</string>
  <key>CFBundleName</key><string>$display</string>
  <key>CFBundleDisplayName</key><string>$display</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>CFBundleExecutable</key><string>AgentMatrixMonitor</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
$usage
  <key>AgentMatrixRoot</key><string>$root</string>
  <key>AgentMatrixAppURL</key><string>http://127.0.0.1:$app_port/</string>
</dict></plist>
PLIST
# Ad-hoc builds never advertise native Apple sign-in. Production signing is explicit.
if [[ -n "$APPLE_SIGN_IDENTITY" ]]; then
  [[ -f "$APPLE_PROVISION_PROFILE" && -f "$APPLE_ENTITLEMENTS" ]] || { print -u2 "Apple 签名需要 provisioning profile 和 entitlements"; exit 1; }
  cp "$APPLE_PROVISION_PROFILE" "$build/Contents/embedded.provisionprofile"
  codesign --force --options runtime --entitlements "$APPLE_ENTITLEMENTS" --sign "$APPLE_SIGN_IDENTITY" "$build"
else
  codesign --force --sign - "$build" >/dev/null
fi
if [[ -n "$SUPERLIST_BUILD_OUTPUT" ]]; then
  [[ ! -e "$SUPERLIST_BUILD_OUTPUT" ]] || { print -u2 "输出已存在，不覆盖"; exit 1; }
  mv "$build" "$SUPERLIST_BUILD_OUTPUT"
  print "已构建（未安装/未启动）：$SUPERLIST_BUILD_OUTPUT"
  exit 0
fi
# stop only the installed copy (and the older names it replaces), never other builds that happen to run on this Mac
for old in "$app" "$HOME/Applications/事项中心监控.app" "$HOME/Applications/心响.app" "$HOME/Applications/小波.app"; do
  pkill -f "^$old/Contents/MacOS/AgentMatrixMonitor" 2>/dev/null || true
done
mkdir -p "$HOME/Applications"
rm -rf "$app" "$HOME/Applications/事项中心监控.app" "$HOME/Applications/心响.app" "$HOME/Applications/小波.app" && mv "$build" "$app"   # 心响.app, 小波.app: names before it became 超级清单
# 超级清单后台.app runs the background program and holds 「完全磁盘访问权限」 (to read WeChat). macOS ties that permission
# to this exact build, so it is rebuilt only when Launcher.swift changes: updates of 超级清单.app keep the permission.
helper="$HOME/Applications/超级清单后台.app"
stamp="$(shasum -a 256 Launcher.swift | cut -c1-16)"
if [[ "$(cat "$helper/Contents/Resources/source-stamp" 2>/dev/null)" != "$stamp" ]]; then
  hbuild="$(mktemp -d)/超级清单后台.app"
  mkdir -p "$hbuild/Contents/MacOS" "$hbuild/Contents/Resources"
  cp AppIcon.icns "$hbuild/Contents/Resources/AppIcon.icns"
  print -rn -- "$stamp" > "$hbuild/Contents/Resources/source-stamp"
  swiftc -O -target arm64-apple-macos14 Launcher.swift -o "$hbuild/Contents/MacOS/SuperListBackground"
  cat > "$hbuild/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.agent-matrix.background</string>
  <key>CFBundleName</key><string>超级清单后台</string>
  <key>CFBundleDisplayName</key><string>超级清单后台</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleExecutable</key><string>SuperListBackground</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSBackgroundOnly</key><true/>
$usage
</dict></plist>
PLIST
  codesign --force --sign - "$hbuild" >/dev/null
  rm -rf "$helper" && mv "$hbuild" "$helper"
  echo "installed $helper (new build: allow it once in 完全磁盘访问权限)"
fi
agent="$HOME/Library/LaunchAgents/com.agent-matrix.monitor.plist"
cat > "$agent" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.agent-matrix.monitor</string>
  <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-a</string><string>$app</string></array>
  <key>RunAtLoad</key><true/>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
</dict></plist>
PLIST
launchctl bootout "gui/$UID/com.agent-matrix.monitor" 2>/dev/null || true
launchctl bootstrap "gui/$UID" "$agent" 2>/dev/null || true
touch "$app"  # let Finder and the Dock pick up the icon
open -a "$app" || { sleep 2; open -a "$app"; }
echo "installed $app"
# the background program is started through 超级清单后台.app (macOS then asks about it for its permissions)
zsh "$root/launchd/install-listen.sh"
