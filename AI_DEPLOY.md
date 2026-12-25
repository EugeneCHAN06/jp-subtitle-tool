# AI 自动部署指南（AI_DEPLOY）

这篇文档写给 AI 编程助手（如 Antigravity、Claude Code、Cursor、Codex、Gemini CLI 等）直接阅读执行，目标是让 AI 拉下仓库后少踩坑，一次把环境配通、把服务跑起来。

> 如果你是用户，想让 AI 直接帮你装好，把下面这句话发给它就行：
>
> `请先完整阅读本仓库根目录的 AI_DEPLOY.md，按里面的步骤探测我的环境、向我确认必要选项后再帮我部署并逐项验证。`

---

## 1. 给 AI 代理的执行规则

1. **先探测，再提问，最后动手**：先跑一次只读环境检测（OS、芯片架构、Python、`ffmpeg`、Xcode、Ollama、端口占用），不要瞎猜路径。
2. **动手前先跟用户确认 3 件事**（避免装了一堆不需要的端）：
   - 要部署哪些端：`macOS 桌面端` / `Windows 桌面端` / `iPad 客户端` / `8010 进度同步桥接`（可多选）。
   - 作品库路径：本机目录还是 NAS 挂载路径（如果用户暂时不方便提供，可以先不加库，等部署完让用户在网页里选）。
   - 翻译方式：本机 Ollama 模型（如 Qwen）还是在线 OpenAI 兼容 API（如 DeepSeek），或是暂时只用播放功能。
3. **严禁把敏感信息写进源码**：API Key、访问口令、Apple `TEAM_ID`、NAS 密码、个人作品路径只能放在本机环境变量、`.gitignore` 忽略的文件（如 `ios/SubtitlePad/signing.env`）、macOS 钥匙串或本机 SQLite（`~/.subtitle_tool/subtitle.db`）里。
4. **每步做验收**：每个服务拉起来之后，必须用健康检查接口或构建命令确认真的跑通，再回报给用户。

---

## 2. 架构与关键信息速查

| 组件 | 目录 | 默认端口 | 启动入口 | 健康检查 |
| --- | --- | --- | --- | --- |
| macOS 后端 + 原生外壳 | `macos/` | `8000` | `macos/server/run_mac_server.py` / `macos/build_mac_app.sh` | `GET http://127.0.0.1:8000/api/ping` |
| Windows 后端 + 托盘 | `windows/` | `8000` | `windows/server/subtitle_web.py` / `start_subtitle_tray.bat` | `GET http://127.0.0.1:8000/api/ping` |
| iPad 客户端 | `ios/SubtitlePad/` | 无（连后端 `8000` 与可选 `8010`） | `./deploy_device.sh`（真机）或 `./build.sh`（模拟器） | Xcode `BUILD SUCCEEDED` + 启动画面 |
| 进度同步桥接 | `bridge/` | `8010` | `bridge/run_bridge_mac.py` / `bridge/player_bridge.py` | `GET http://127.0.0.1:8010/api/player/health` |

- **本机数据目录**：
  - macOS / Linux：`~/.subtitle_tool/subtitle.db`
  - Windows：`%USERPROFILE%\.subtitle_tool\subtitle.db`
- **macOS 打包后运行时目录**：`~/Library/Application Support/SubtitleToolMac`（故意放在 `~/Documents` 外，避免 macOS TCC 权限弹窗拦截后端）。
- **macOS 原生悬浮字幕桥接**：`MacApp.swift` 启动时会在 `127.0.0.1:18756~18790` 自动选一个空闲端口，仅供本机前端通信，不需要手动配。

### 常用环境变量

| 变量 | 用途 | 适用组件 |
| --- | --- | --- |
| `HOST` / `PORT` | 后端监听地址与端口（默认 `0.0.0.0` / `8000`） | `macos` / `windows` |
| `AUTO_SCAN_ON_BOOT` | 启动后是否自动增量扫库（`1` 开启，`0` 关闭） | `macos` |
| `NAS_SMB_URL` / `NAS_MOUNT_PATH` | macOS 启动时通过钥匙串自动挂载 SMB 共享（无需明文密码） | `macos` |
| `SUBTITLE_NAS_ROOT` | 作品根目录或 NAS 共享根路径（供进度同步读写 `_ASMR播放器同步.txt`） | `windows` / `bridge` |
| `SUBTITLE_DB_PATH` | 指定 SQLite 路径（默认 `~/.subtitle_tool/subtitle.db`） | `bridge` |
| `TEAM_ID` / `BUNDLE_ID` / `DEVICE_ID` | iPad 真机签名与目标设备 UDID（建议写在 `ios/SubtitlePad/signing.env`） | `ios` |
| `DEVELOPER_DIR` | 指定 Xcode 路径（同时装了正式版和 beta 时可显式指定） | `ios` |

---

## 3. 第一步：环境探测命令

### macOS

```bash
uname -m && sw_vers
which python3 brew ffmpeg ffprobe swiftc ollama 2>&1 || true
python3 --version
ls -d /Applications/Xcode*.app 2>/dev/null || true
lsof -nP -iTCP:8000 -iTCP:8010 -sTCP:LISTEN 2>/dev/null || true
```

### Windows（PowerShell）

```powershell
python --version
where.exe ffmpeg ffprobe ollama 2>$null
netstat -ano | findstr ":8000 :8010"
```

---

## 4. 分平台部署流程

### 方案 A：macOS 部署（推荐 Apple Silicon）

**前置要求**：macOS 13+、Python 3.11 或 3.12、Xcode Command Line Tools（含 `swiftc`）、`ffmpeg`/`ffprobe`。

1. **装系统工具**（如探测结果缺失）：
   ```bash
   xcode-select --install 2>/dev/null || true
   brew install ffmpeg
   ```
2. **建虚拟环境并装 Python 依赖**：
   ```bash
   cd macos
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```
   > 注意：Intel Mac 跑不了 `mlx-whisper`。如果 `uname -m` 是 `x86_64`，不要装 `mlx-whisper`，改在 `macos/.venv` 里装 `faster-whisper` 或仅跑播放/翻译。
3. **验证后端启动**：
   ```bash
   cd macos
   HOST=0.0.0.0 PORT=8000 AUTO_SCAN_ON_BOOT=0 .venv/bin/python server/run_mac_server.py
   ```
   新开终端（或后台启动后）验收：
   ```bash
   curl -sf http://127.0.0.1:8000/api/ping
   ```
   返回包含 `"ok": true` 即后端正常。
4. **打包桌面 `.app`（含原生置顶悬浮字幕）**：
   ```bash
   cd macos
   chmod +x build_mac_app.sh
   ./build_mac_app.sh
   ```
   - 脚本会自动把 `server/`、`.venv/` 和 `ffmpeg`/`ffprobe`（若 `macos/bin/` 不存在则自动软链系统里的 `ffmpeg`/`ffprobe`）同步到 `~/Library/Application Support/SubtitleToolMac`。
   - 生成的 `日语字幕工具.app` 会放到 `~/Desktop/日语字幕工具.app`。
   - 验收：确认 `~/Desktop/日语字幕工具.app/Contents/MacOS/SubtitleToolMac` 存在且可执行；启动后检查 `http://127.0.0.1:8000/api/ping`。
5. **可选：本机 Ollama 本地翻译**：
   ```bash
   brew install ollama
   brew services start ollama
   ollama pull qwen2.5:14b   # 或用户指定的 Qwen 模型
   ```
   然后在网页「设置」里选本地 Ollama 模型即可，不用填 API Key。
6. **可选：NAS 开机自动挂载**：
   先让用户在访达 `⌘K` 手动连一次 SMB 并勾选「在我的钥匙串中记住此密码」，再在启动环境里设置 `NAS_SMB_URL` 和 `NAS_MOUNT_PATH`，不要把密码写进脚本。

---

### 方案 B：Windows 部署

**前置要求**：Windows 10/11、Python 3.10 或 3.11、`ffmpeg`/`ffprobe` 已在 `PATH` 中。

1. **创建虚拟环境并装依赖**（推荐用独立 venv，避免污染系统 Python）：
   ```powershell
   cd windows
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
   - 如本机有 NVIDIA 显卡并想加速 Whisper，按显卡驱动支持的 CUDA 版本安装对应 PyTorch（例如 `cu121` / `cu124`），并确认 `nvidia-smi` 可用。
2. **启动后端并验收**：
   ```powershell
   cd windows\server
   ..\.venv\Scripts\python.exe subtitle_web.py
   ```
   验收：
   ```powershell
   curl.exe -sf http://127.0.0.1:8000/api/ping
   ```
3. **日常启动方式**：
   - 系统托盘后台运行：双击 `windows\server\start_subtitle_tray.bat`（如果用了 `.venv`，记得把脚本里的 `python`/`pythonw` 指向 `.venv\Scripts\`）。
   - 如需局域网内给 iPad 访问，在 Windows 防火墙放行 TCP `8000`（以及可选的 `8010`）入站端口。
4. **可选：打包桌面 exe 启动器**：
   ```powershell
   cd windows\desktop
   ..\.venv\Scripts\python.exe build_exe.py
   ```

---

### 方案 C：iPad 客户端（SubtitlePad）

**前置要求**：一台 Mac + 完整版 Xcode（15 及以上，不能只有 Command Line Tools）。

#### 真机安装到 iPad

1. **前置确认（需用户在设备与 Xcode 上完成）**：
   - iPad 开启：`设置 → 隐私与安全性 → 开发者模式`。
   - iPad 用数据线连 Mac（或已开启局域网配对），解锁并点「信任」。
   - Mac 上打开 Xcode：`Settings → Accounts`，登录用户的 Apple ID。
2. **创建签名配置文件**（不会被 git 追踪）：
   ```bash
   cd ios/SubtitlePad
   cp signing.env.example signing.env
   ```
   让用户提供或在 Xcode 里查到 10 位 `TEAM_ID`，并填一个全局唯一的 `BUNDLE_ID`（例如 `com.<用户名>.subtitlepad`）写入 `signing.env`。
3. **编译签名并安装**：
   ```bash
   cd ios/SubtitlePad
   chmod +x deploy_device.sh
   ./deploy_device.sh
   ```
   - 如果免费个人 Apple ID 首次安装被系统拦截，提示用户去 iPad：`设置 → 通用 → VPN与设备管理 → 开发者 App → 信任`。
   - 免费账号签名有效期 7 天，到期重跑 `./deploy_device.sh` 即可续签，离线缓存与设置保留。

#### 仅在模拟器验证（无需 Apple ID 签名）

```bash
cd ios/SubtitlePad
chmod +x build.sh
./build.sh
```

#### iPad 首次连接后端

连接页需要填两项：
- **后端地址**：电脑局域网 IP + `8000` 端口，例如 `http://192.168.1.100:8000`（macOS 可用 `ipconfig getifaddr en0` 查本机局域网 IP）。
- **访问口令**：后端首次启动时自动生成，保存在本机 `~/.subtitle_tool/subtitle.db`。AI 可用下面这条只读命令查出后告知用户（不要写入仓库文件）：

```bash
python3 -c "import sqlite3,json,os; db=os.path.expanduser('~/.subtitle_tool/subtitle.db'); c=sqlite3.connect(db); s=json.loads(c.execute(\"SELECT value FROM kv WHERE key='settings'\").fetchone()[0]); print(s.get('access_password',''))"
```

---

### 方案 D：NAS / 局域网进度同步桥接（8010 端口，可选）

如果只有单台电脑使用，可以不装；需要在电脑和 iPad / 手机之间双向同步播放进度时再启动。

- **依赖**：只需要 `flask`（已包含在 `macos/requirements.txt` 和 `windows/requirements.txt` 中，直接复用同一个 `.venv` 的 Python 即可）。
- **macOS / Linux 启动**：
  ```bash
  export SUBTITLE_DB_PATH="$HOME/.subtitle_tool/subtitle.db"
  export SUBTITLE_NAS_ROOT="/你的/作品或NAS/目录"
  macos/.venv/bin/python bridge/run_bridge_mac.py
  ```
- **Windows 启动**：
  ```powershell
  set SUBTITLE_NAS_ROOT=\\你的NAS地址\共享目录
  windows\.venv\Scripts\python.exe bridge\player_bridge.py --port 8010 --host 0.0.0.0
  ```
- **验收**：
  ```bash
  curl -sf http://127.0.0.1:8010/api/player/health
  ```
- **客户端绑定**：在 iPad「设置 → NAS 进度同步」或桌面端设置中填入 `http://<电脑局域网IP>:8010`。

---

## 5. 常见坑与排错速查

1. **macOS `.app` 里提示找不到 `ffmpeg`**：
   GUI `.app` 启动时的 `PATH` 通常不含 `/opt/homebrew/bin`。确保 `~/Library/Application Support/SubtitleToolMac/bin/` 下有 `ffmpeg` 和 `ffprobe`（真实文件或软链接均可），重跑 `./build_mac_app.sh` 会自动补齐。
2. **macOS 运行时反复弹权限窗口或读不到目录**：
   不要从 `~/Documents` 或 `~/Desktop` 直接长期托管后端脚本；走 `build_mac_app.sh` 同步到 `~/Library/Application Support/SubtitleToolMac` 启动。
3. **iPad 局域网连不上 `8000` 端口**：
   - 检查后端是不是只绑了 `127.0.0.1`（局域网访问需要 `HOST=0.0.0.0`）。
   - 检查 Windows 防火墙或 macOS「系统设置 → 隐私与安全性 → 本地网络」权限。
   - 检查电脑与 iPad 是否在同一网段（有些路由器的访客 Wi-Fi 开启了 AP 隔离）。
4. **群晖 QuickConnect 远程访问连不上 `8000` 端口**：
   QuickConnect 官方中继只代理 DSM 网页端口（5000/5001），不会中继 `8000/8010`。App 里的 QuickConnect 解析器主要用来自动拿到局域网 IP / DDNS 地址；真要在外网访问，需要路由器端口转发、DSM 反向代理或 Tailscale / WireGuard 组网。
5. **macOS 找不到 `simctl` / `devicectl`**：
   系统默认 `xcode-select` 指向 `/Library/Developer/CommandLineTools` 时会报缺工具。先指定 `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer`（装了 beta 版则是 `Xcode-beta.app`）。
6. **端口冲突**：
   `8000` 被占用时，macOS 端可在启动前设 `PORT=8008`；Windows 端检查 `subtitle_web.py` 启动参数；iPad 连接页改成对应端口即可。

---

## 6. 部署完成后的交付清单（AI 回报给用户）

全部跑通后，按下面几项简明汇总给用户：

- 已部署的组件与启动方式（含桌面 `.app` / 托盘脚本路径）
- 网页端本机地址（`http://127.0.0.1:8000`）与局域网地址（`http://<LAN_IP>:8000`）
- iPad 连接需要的访问口令（仅在本地对话中告诉用户，不写入任何仓库文件）
- 如部署了进度同步桥接，给出 `http://<LAN_IP>:8010` 及健康检查结果
- 提醒用户自行在网页「设置」里添加作品库文件夹、以及按需填写在线翻译 API Key 或选择已拉取的本地 Ollama 模型
