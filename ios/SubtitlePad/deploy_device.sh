#!/bin/bash
# 把 SubtitlePad 重新签名并装到已连接的 iPad 上。
#
# 前置条件：
#   1. iPad 打开「开发者模式」：设置 → 隐私与安全性 → 开发者模式 → 打开
#   2. iPad 用 USB 连 Mac（或同局域网已配对），并在 iPad 上解锁、点「信任」
#   3. Xcode 已登录 Apple ID：Xcode → Settings → Accounts → + → 登录
#
# 用法：
#   ./deploy_device.sh                 # 自动识别当前已连接的实体 iPad 并重签安装
#   FORCE_RESIGN=1 ./deploy_device.sh  # 强制删除旧 .app 产物后重签（确保续签 7 天描述文件）
#   DEVICE_ID=xxx ./deploy_device.sh   # 指定单个设备 UDID
set -uo pipefail
cd "$(dirname "$0")"

# 自动选择包含 devicectl 的 Xcode
if [ -z "${DEVELOPER_DIR:-}" ]; then
  for cand in /Applications/Xcode-beta.app/Contents/Developer /Applications/Xcode.app/Contents/Developer; do
    if [ -x "$cand/usr/bin/devicectl" ]; then
      export DEVELOPER_DIR="$cand"
      break
    fi
  done
fi
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode-beta.app/Contents/Developer}"

# 若存在 signing.env 则读取 TEAM_ID/BUNDLE_ID
if [ -f signing.env ]; then
  # shellcheck disable=SC1091
  . ./signing.env
fi
TEAM_ID="${TEAM_ID:-}"
BUNDLE_ID="${BUNDLE_ID:-com.example.subtitlepad}"
CONFIG="${CONFIG:-Debug}"
FORCE_RESIGN="${FORCE_RESIGN:-1}"
APP="build-dev/Build/Products/${CONFIG}-iphoneos/SubtitlePad.app"

fail() { printf "\n\033[31m✗ %s\033[0m\n" "$*"; exit 1; }
step() { printf "\n\033[1;36m==> %s\033[0m\n" "$*"; }

# ---------- 1. 识别已连接的实体 iPad（支持有线 + 无线局域网自动唤醒） ----------
step "检查已连接的 iPad"
TARGET_IDS=()
if [ -n "${DEVICE_ID:-}" ]; then
  TARGET_IDS+=("$DEVICE_ID")
else
  # 先找已处于 connected 的实体 iPad
  while IFS=$'\t' read -r udid name model transport; do
    [ -n "$udid" ] || continue
    echo "  • $name ($model) [$transport] -> $udid"
    TARGET_IDS+=("$udid")
  done < <(
    xcrun devicectl list devices --json-output - --omit-deprecated-fields-in-json --quiet 2>/dev/null | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for d in data.get("result", {}).get("devices", []):
    props = d.get("properties", {})
    hw = props.get("hardware", {})
    conn = props.get("connection", {})
    st = props.get("state", {})
    if hw.get("fidelity") == "physical" and hw.get("productFamily") == "iPad" and conn.get("state") == "connected":
        udid = hw.get("udid") or d.get("identifier") or ""
        name = st.get("name") or "iPad"
        model = hw.get("marketingName") or hw.get("productType") or ""
        transport = conn.get("transportType") or ""
        if udid:
            print(f"{udid}\t{name}\t{model}\t{transport}")
'
  )

  # 若没有直接 connected 的，主动探测所有已配对实体 iPad（支持 Wi-Fi 自动唤醒）
  if [ "${#TARGET_IDS[@]}" -eq 0 ]; then
    echo "  正在通过局域网探测已配对的 iPad…"
    while IFS=$'\t' read -r udid name model; do
      [ -n "$udid" ] || continue
      INFO="$(xcrun devicectl device info details --device "$udid" --timeout 6 2>&1)"
      if echo "$INFO" | grep -q "Device State: connected"; then
        TRANS="$(echo "$INFO" | grep -m1 "Transport Type:" | sed 's/.*Transport Type:[[:space:]]*//')"
        echo "  • $name ($model) [${TRANS:-localNetwork}] -> $udid"
        TARGET_IDS+=("$udid")
      fi
    done < <(
      xcrun devicectl list devices --json-output - --omit-deprecated-fields-in-json --quiet 2>/dev/null | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for d in data.get("result", {}).get("devices", []):
    props = d.get("properties", {})
    hw = props.get("hardware", {})
    conn = props.get("connection", {})
    st = props.get("state", {})
    if hw.get("fidelity") == "physical" and hw.get("productFamily") == "iPad" and conn.get("pairingState") == "paired":
        udid = hw.get("udid") or d.get("identifier") or ""
        name = st.get("name") or "iPad"
        model = hw.get("marketingName") or hw.get("productType") or ""
        if udid:
            print(f"{udid}\t{name}\t{model}")
'
    )
  fi
fi

if [ "${#TARGET_IDS[@]}" -eq 0 ]; then
  fail "没有检测到可达的实体 iPad。
请确认 iPad 与 Mac 在同一 Wi-Fi（或用数据线连接），解锁 iPad 并点「信任」，然后重试。"
fi

# 检查开发者模式
for dev in "${TARGET_IDS[@]}"; do
  INFO="$(xcrun devicectl device info details --device "$dev" 2>&1)"
  if echo "$INFO" | grep -q "Developer Mode is turned off"; then
    fail "iPad ($dev) 的开发者模式未开启。
请在 iPad 上：设置 → 隐私与安全性 → 开发者模式 → 打开 → 重启 → 重启后点「打开」。"
  fi
done

# ---------- 2. 签名条件 ----------
step "检查签名身份"
CERT_COUNT="$(security find-identity -v -p codesigning 2>/dev/null | grep -c "Apple Development" || true)"
if [ "${CERT_COUNT:-0}" -eq 0 ]; then
  echo "  ⚠ 暂无开发证书：xcodebuild 会在这次构建里自动申请（需要 Team 已登录且联网）"
else
  echo "  找到 $CERT_COUNT 个开发证书"
fi

# ---------- 3. 构建并强制重签 ----------
if [ "$FORCE_RESIGN" = "1" ] && [ -d "$APP" ]; then
  rm -rf "$APP"
fi

PRIMARY_DEVICE="${TARGET_IDS[0]}"
step "构建并重签 ${CONFIG} 到真机 (${PRIMARY_DEVICE})"
ARGS=(-project SubtitlePad.xcodeproj -scheme SubtitlePad -configuration "$CONFIG"
      -sdk iphoneos -destination "id=$PRIMARY_DEVICE"
      -derivedDataPath build-dev -allowProvisioningUpdates -allowProvisioningDeviceRegistration
      PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID")
[ -n "$TEAM_ID" ] && ARGS+=("DEVELOPMENT_TEAM=$TEAM_ID")
if ! xcodebuild "${ARGS[@]}" build 2>&1 | tail -25; then
  fail "构建或签名失败。常见原因：未联网 / Apple ID 登录过期（请打开 Xcode → Settings → Accounts 重新登录）/ 设备未注册到该 Team。"
fi
[ -d "$APP" ] || fail "没找到产物：$APP"

# ---------- 4. 安装 + 启动（支持多台已连接 iPad） ----------
for dev in "${TARGET_IDS[@]}"; do
  step "安装到 iPad ($dev)"
  xcrun devicectl device install app --device "$dev" "$APP" || fail "安装到 $dev 失败（多为签名/描述文件问题）"

  step "启动 ($dev)"
  xcrun devicectl device process launch --device "$dev" "$BUNDLE_ID" || true
done

printf "\n\033[32m完成！已重新签名并安装到 %d 台 iPad。\033[0m\n" "${#TARGET_IDS[@]}"
printf "若首次安装或更换证书后被拦截，请在 iPad 上信任开发者：\n"
printf "  设置 → 通用 → VPN与设备管理 → 开发者 App → 信任\n"
printf "免费账号签名有效期 7 天，到期后双击桌面脚本即可自动续签。\n"
