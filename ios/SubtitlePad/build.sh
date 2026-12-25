#!/bin/bash
# 构建 SubtitlePad 到 iPad 模拟器。用法: ./build.sh [模拟器UDID]
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${DEVELOPER_DIR:-}" ]; then
  for cand in /Applications/Xcode.app/Contents/Developer /Applications/Xcode-beta.app/Contents/Developer; do
    if [ -x "$cand/usr/bin/simctl" ]; then
      export DEVELOPER_DIR="$cand"
      break
    fi
  done
fi
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"

UDID="${1:-$(xcrun simctl list devices available | grep -m1 'iPad' | sed -E 's/.*\(([0-9A-F-]{36})\).*/\1/')}"

if [ -z "$UDID" ]; then
  echo "找不到可用的 iPad 模拟器，请在 Xcode → Settings → Components 安装 iOS 模拟器运行时，或手动创建一个 iPad 设备。"
  exit 1
fi

if [ -f ../tools/gen_xcodeproj.py ]; then
  python3 ../tools/gen_xcodeproj.py
fi

xcodebuild -project SubtitlePad.xcodeproj -scheme SubtitlePad \
  -sdk iphonesimulator -destination "platform=iOS Simulator,id=$UDID" \
  -derivedDataPath build CODE_SIGNING_ALLOWED=NO build | tail -10

echo
echo "构建完成。安装并启动："
echo "  xcrun simctl boot $UDID 2>/dev/null || true"
echo "  xcrun simctl install $UDID build/Build/Products/Debug-iphonesimulator/SubtitlePad.app"
echo "  xcrun simctl launch $UDID com.example.subtitlepad"
