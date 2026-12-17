#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="AGY Switch.app"
APP_VERSION="9.1.0"
APP_BUNDLE="$ROOT_DIR/$APP_NAME"
ICONSET="/tmp/AGYSwitch.iconset"
ICON_PNG="$ROOT_DIR/macos/icon_1024.png"
CHECK_ONLY=0

if [ "${1:-}" = "--check-only" ]; then
  CHECK_ONLY=1
fi

echo "0/5 工程质量门禁（版本一致性 + Python 语法 + 单元测试）..."
/usr/bin/python3 "$ROOT_DIR/scripts/check_version_consistency.py"
/usr/bin/python3 -m py_compile "$ROOT_DIR/server.py" "$ROOT_DIR/browser_guard.py" "$ROOT_DIR/fleet_telemetry.py" "$ROOT_DIR/clash_ledger.py" "$ROOT_DIR/relay_strategy.py" "$ROOT_DIR/powertools_bridge.py" "$ROOT_DIR/audit_engine.py" "$ROOT_DIR/phase2_planner.py" "$ROOT_DIR/mcp_profiles.py" "$ROOT_DIR/burn_microscope.py" "$ROOT_DIR/handoff_generator.py" "$ROOT_DIR/savings_ledger.py" "$ROOT_DIR/scripts/agy_gemini_bridge.py" "$ROOT_DIR/scripts/sync_cli_hackintosh.py"
/usr/bin/python3 -m unittest discover -s "$ROOT_DIR/tests" -v >/dev/null

if [ "$CHECK_ONLY" -eq 1 ]; then
  echo "1/1 Swift 零警告类型检查 (--check-only)..."
  swiftc -warnings-as-errors -typecheck "$ROOT_DIR"/macos/Sources/*.swift
  echo "✅ AGY Switch 质量门禁检查全部通过（--check-only，未重新打包安装）！"
  exit 0
fi

echo "1/5 生成 1024px 视网膜图标..."
swift "$ROOT_DIR/macos/make_icon.swift" "$ICON_PNG" >/dev/null
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for sz in 16 32 128 256 512; do
  sips -z $sz $sz "$ICON_PNG" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  sips -z $sz2 $sz2 "$ICON_PNG" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
done

echo "2/5 组装应用包并编译模块化 SwiftUI 原生二进制 (v${APP_VERSION})..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
iconutil -c icns "$ICONSET" -o "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
for pyf in "$ROOT_DIR"/*.py; do
  [ -f "$pyf" ] && cp "$pyf" "$APP_BUNDLE/Contents/Resources/"
done
mkdir -p "$APP_BUNDLE/Contents/Resources/scripts"
cp "$ROOT_DIR/scripts/egress_guard.py" "$APP_BUNDLE/Contents/Resources/scripts/egress_guard.py"
[ -f "$ROOT_DIR/CHANGELOG.md" ] && cp "$ROOT_DIR/CHANGELOG.md" "$APP_BUNDLE/Contents/Resources/CHANGELOG.md"

# 打包产物脱离源码目录独立冒烟检查（防漏打依赖模块）
(cd /tmp && /usr/bin/python3 -c "
import sys, pathlib
res = pathlib.Path(r'$APP_BUNDLE/Contents/Resources')
sys.path.insert(0, str(res))
for mod in ('server', 'relay_strategy', 'browser_guard', 'clash_ledger', 'fleet_telemetry', 'powertools_bridge', 'audit_engine', 'phase2_planner', 'mcp_profiles', 'third_party_cli_guard', 'burn_microscope', 'handoff_generator', 'savings_ledger'):
    __import__(mod)
assert (res / 'scripts' / 'egress_guard.py').is_file(), 'missing scripts/egress_guard.py'
assert (res / 'CHANGELOG.md').is_file(), 'missing CHANGELOG.md'
print('✅ 打包产物脱离源码目录冒烟检查通过')
")

SERVER_SHA256=$(shasum -a 256 "$APP_BUNDLE/Contents/Resources/server.py" | awk '{print $1}')

cat > "$APP_BUNDLE/Contents/Info.plist" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>AgySwitch</string>
  <key>CFBundleIdentifier</key>
  <string>io.agyswitch.app</string>
  <key>CFBundleName</key>
  <string>AGY Switch</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>AgyApprovedServerSHA256</key>
  <string>${SERVER_SHA256}</string>
</dict>
</plist>
EOF

swiftc -O -warnings-as-errors "$ROOT_DIR"/macos/Sources/*.swift -o "$APP_BUNDLE/Contents/MacOS/AgySwitch"

echo "3/5 执行 Ad-hoc 签名稳定 macOS AppleEvents 权限..."
codesign --force --deep --sign - "$APP_BUNDLE"

echo "4/5 安装到 /Applications/$APP_NAME..."
pkill -f "AGY Switch.app/Contents/MacOS/AgySwitch" 2>/dev/null || true
rm -rf "/Applications/$APP_NAME"
cp -R "$APP_BUNDLE" "/Applications/$APP_NAME"
touch "/Applications/$APP_NAME"

echo "5/5 启动 AGY Switch v${APP_VERSION}..."
sleep 1
open "/Applications/$APP_NAME"
echo "✅ AGY Switch v${APP_VERSION} 构建与安装完成！"
