# macOS 版

基于 Windows 后端移植过来的 macOS 版本，针对 Apple Silicon（M 系列芯片）改了识别、编码和原生窗口壳。

## 和 Windows 版的主要区别

- **原生 Swift 外壳（`MacShell/MacApp.swift`）**：用 AppKit + WKWebView 套壳，悬浮字幕用系统原生置顶透明 `NSPanel` 实现，切到全屏或别的桌面空间也能常驻。
- **Apple Silicon 硬件加速**：识别优先用 `mlx-whisper` 走 Metal GPU；视频烧录硬字幕优先走 `h264_videotoolbox`。
- **macOS 文件名乱码修复（`server/text_fix.py`）**：处理了 macOS 上常见的日文 NFD 浊音分解、Shift-JIS 解压乱码，以及翻译产物丢失原始序号时的排序错乱问题。
- **进度条人声标记**：播放器底栏进度条上会对有台词的时间点画橙色竖线（关掉悬浮字幕时也会照常显示）。

## 环境准备

- macOS 13+（推荐 Apple Silicon）
- Xcode Command Line Tools（需要 `swiftc`）
- Python 3.11 / 3.12
- `ffmpeg` / `ffprobe`：用 Homebrew 安装（`brew install ffmpeg`），或放进 `macos/bin/`
- （可选）本地翻译使用 Ollama：`brew install ollama` 后拉取需要的模型

```bash
cd macos
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 运行与打包

### 直接跑后端（浏览器访问）

```bash
cd macos
.venv/bin/python server/run_mac_server.py
```

默认监听 `http://127.0.0.1:8000`。

### 打包成桌面 `.app`

```bash
cd macos
chmod +x build_mac_app.sh
./build_mac_app.sh
```

脚本会把服务端运行文件同步到 `~/Library/Application Support/SubtitleToolMac`（避开 `~/Documents` 的权限弹窗），编译 `MacShell/MacApp.swift` 生成 `日语字幕工具.app` 并放到桌面。

### 可选：启动时自动挂载 NAS

如果作品放在群晖等 SMB 共享里，可以先在访达里连一次并把密码勾进「钥匙串」，然后在启动环境变量里传入下面两个参数，源码里不用写任何密码：

```bash
export NAS_SMB_URL="smb://你的用户名@192.168.1.100/共享名"
export NAS_MOUNT_PATH="/Volumes/共享名/你的目录"
```
