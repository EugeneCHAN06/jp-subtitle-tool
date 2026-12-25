#!/bin/zsh
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
RUNTIME_ROOT="$HOME/Library/Application Support/SubtitleToolMac"
APP_NAME="日语字幕工具.app"
DIST_DIR="$PROJECT_ROOT/dist"
APP_DIR="$DIST_DIR/$APP_NAME"
ICON_SRC="$PROJECT_ROOT/../ios/SubtitlePad/SubtitlePad/Assets.xcassets/AppIcon.appiconset/AppIcon.png"
DESKTOP_APP="$HOME/Desktop/$APP_NAME"

echo "==> Syncing runtime (server, bin, .venv) to $RUNTIME_ROOT (outside ~/Documents to avoid macOS TCC block)"
mkdir -p "$RUNTIME_ROOT"
rm -rf "$RUNTIME_ROOT/server" "$RUNTIME_ROOT/bin"
cp -cR "$PROJECT_ROOT/server" "$RUNTIME_ROOT/server"
if [[ -d "$PROJECT_ROOT/bin" ]]; then
  cp -cR "$PROJECT_ROOT/bin" "$RUNTIME_ROOT/bin"
else
  mkdir -p "$RUNTIME_ROOT/bin"
  for tool in ffmpeg ffprobe; do
    tool_path="$(command -v "$tool" 2>/dev/null || true)"
    if [[ -z "$tool_path" ]]; then
      for cand in "/opt/homebrew/bin/$tool" "/usr/local/bin/$tool"; do
        [[ -x "$cand" ]] && { tool_path="$cand"; break; }
      done
    fi
    if [[ -n "$tool_path" ]]; then
      ln -sf "$tool_path" "$RUNTIME_ROOT/bin/$tool"
    else
      echo "WARN: $tool not found in macos/bin or PATH (install via: brew install ffmpeg)"
    fi
  done
fi
if [[ ! -x "$RUNTIME_ROOT/.venv/bin/python" ]]; then
  if [[ ! -x "$PROJECT_ROOT/.venv/bin/python" ]]; then
    echo "ERROR: $PROJECT_ROOT/.venv not found. Run: cd macos && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
    exit 1
  fi
  rm -rf "$RUNTIME_ROOT/.venv"
  cp -cR "$PROJECT_ROOT/.venv" "$RUNTIME_ROOT/.venv"
fi
xattr -cr "$RUNTIME_ROOT/bin" 2>/dev/null || true

echo "==> Preparing app bundle at $APP_DIR"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"

# 1. Build AppIcon.icns
if [[ -f "$ICON_SRC" ]]; then
  echo "==> Generating AppIcon.icns from $ICON_SRC"
  ICONSET="$DIST_DIR/AppIcon.iconset"
  rm -rf "$ICONSET"
  mkdir -p "$ICONSET"
  for sz in 16 32 128 256 512; do
    sips -z $sz $sz "$ICON_SRC" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z $sz2 $sz2 "$ICON_SRC" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$APP_DIR/Contents/Resources/AppIcon.icns"
  rm -rf "$ICONSET"
else
  echo "WARN: Icon source not found at $ICON_SRC"
fi

# 2. Write Info.plist
cat > "$APP_DIR/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>日语字幕工具</string>
  <key>CFBundleExecutable</key>
  <string>SubtitleToolMac</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.example.subtitletool.mac</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>日语字幕工具</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key>
    <true/>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
  <key>NSLocalNetworkUsageDescription</key>
  <string>日语字幕工具需要访问本地与局域网服务以提供播放、识别、翻译与悬浮字幕同步。</string>
  <key>NSDesktopFolderUsageDescription</key>
  <string>日语字幕工具需要读取您在桌面选择的音频、视频与字幕作品文件夹。</string>
  <key>NSDownloadsFolderUsageDescription</key>
  <string>日语字幕工具需要读取您在“下载”目录中的音频、视频与字幕作品文件夹。</string>
  <key>NSDocumentsFolderUsageDescription</key>
  <string>日语字幕工具需要读取您在“文稿”目录中的音频、视频与字幕作品文件夹。</string>
  <key>NSRemovableVolumesUsageDescription</key>
  <string>日语字幕工具需要读取外置硬盘或移动存储中的作品文件夹。</string>
  <key>NSNetworkVolumesUsageDescription</key>
  <string>日语字幕工具需要访问已挂载的 NAS 共享目录以扫描、播放作品并同步播放进度。</string>
  <key>SubtitleProjectRoot</key>
  <string>${RUNTIME_ROOT}</string>
</dict>
</plist>
PLIST

# 3. Compile Swift native macOS shell
echo "==> Compiling MacShell/MacApp.swift"
SWIFTC_CMD=(swiftc)
SDK_FLAGS=()
if [[ -d "/Applications/Xcode-beta.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk" ]]; then
  SDK_FLAGS=(-sdk "/Applications/Xcode-beta.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk")
fi

"${SWIFTC_CMD[@]}" -O "${SDK_FLAGS[@]}" \
  -framework Cocoa -framework WebKit \
  "$PROJECT_ROOT/MacShell/MacApp.swift" \
  -o "$APP_DIR/Contents/MacOS/SubtitleToolMac"

chmod +x "$APP_DIR/Contents/MacOS/SubtitleToolMac"

# 4. Ad-hoc codesign & clear quarantine
echo "==> Codesigning $APP_DIR"
xattr -cr "$APP_DIR" 2>/dev/null || true
codesign --force --deep --sign - "$APP_DIR"

# 5. Install to Desktop
echo "==> Installing launcher to $DESKTOP_APP"
rm -rf "$DESKTOP_APP"
cp -R "$APP_DIR" "$DESKTOP_APP"
xattr -cr "$DESKTOP_APP" 2>/dev/null || true
touch "$DESKTOP_APP"

echo "==> DONE: $DESKTOP_APP"
ls -la "$DESKTOP_APP/Contents/MacOS" "$DESKTOP_APP/Contents/Resources"
