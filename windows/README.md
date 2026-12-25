# Windows 版

最早开发的主版本，包含局域网 Web 后端、系统托盘控制、Windows 悬浮字幕和简单的桌面窗口启动器。

## 目录内容

- `server/`：Flask/Waitress 后端与前端页面
  - `subtitle_web.py`：主服务，负责作品库扫描、音视频流式播放、识别、翻译和嵌字
  - `subtitle_tray.py`：系统托盘入口（查看局域网地址、设置开机自启）
  - `subtitle_overlay.py` / `overlay_host.py`：桌面置顶透明悬浮字幕
  - `local_llm.py`：本地模型调用封装
  - `reazon_bridge.py`：ReazonSpeech 桥接
  - `player_sync_hook.py`：读写作品目录下的进度同步文件
  - `ios_extra_routes.py`：给 iPad 端用的轻量列表与历史接口
  - `start_subtitle_web.bat` / `start_subtitle_tray.bat`：双击启动脚本
- `desktop/`：可选桌面窗口壳与 C# 启动器（`desktop_app.py`、`launcher/launcher.cs`、`build_exe.py`）

## 环境准备

- Windows 10 / 11，Python 3.10 或 3.11
- 安装 `ffmpeg` 和 `ffprobe`，并加到系统 `PATH`
- （可选）如果跑本地翻译，安装 Ollama 并拉好模型；如果需要 NVIDIA GPU 加速 Whisper，按自己显卡的 CUDA 版本装 PyTorch

```bat
cd windows
pip install -r requirements.txt
```

## 运行方式

直接命令行启动（看日志方便）：

```bat
cd windows\server
python subtitle_web.py
```

或者双击 `windows\server\start_subtitle_tray.bat` 走系统托盘后台运行。默认监听 `8000` 端口，本机打开 `http://127.0.0.1:8000`。

如果需要连 NAS 同步进度，可以在启动前设置环境变量：

```bat
set SUBTITLE_NAS_ROOT=\\192.168.1.100\Media\Audio
```

## 打包桌面启动器（可选）

`desktop/` 里带了一个很薄的 C# 启动器，方便在桌面双击直接打开窗口、不弹黑框：

```bat
cd windows\desktop
python build_exe.py
```

打包前请确认 `pythonw.exe` 在 `PATH` 中，或按自己电脑路径调整 `desktop_app.py` 和 `launcher\launcher.cs` 里的路径。
