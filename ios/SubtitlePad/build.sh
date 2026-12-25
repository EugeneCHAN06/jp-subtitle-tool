#!/bin/bash
# 重新生成 Xcode 工程并构建到模拟器。用法: ./build.sh [模拟器UDID]
set -euo pipefail
cd "$(dirname "$0")"

export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode-beta.app/Contents/Developer}"
UDID="${1:-$(xcrun simctl list devices available | grep -m1 'iPad' | sed -E 's/.*\(([0-9A-F-]{36})\).*/\1/')}"

if [ -z "$UDID" ]; then
  echo "找不到 iPad 模拟器，先运行: xcrun simctl create 'iPad Pro 13 M5' com.apple.CoreSimulator.SimDeviceType.iPad-Pro-13-inch-M5-16GB com.apple.CoreSimulator.SimRuntime.iOS-27-3"
  exit 1
fi

python3 ../tools/gen_xcodeproj.py
xcodebuild -project SubtitlePad.xcodeproj -scheme SubtitlePad \
  -sdk iphonesimulator -destination "platform=iOS Simulator,id=$UDID" \
  -derivedDataPath build build | tail -5

echo
echo "构建完成。安装并启动："
echo "  xcrun simctl install $UDID build/Build/Products/Debug-iphonesimulator/SubtitlePad.app"
echo "  xcrun simctl launch $UDID com.example.subtitlepad"
