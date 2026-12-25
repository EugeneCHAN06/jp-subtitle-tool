# 日语音声字幕工具（Windows / macOS / iPadOS）

自己平时用来整理、听和翻译日语音声/广播剧的一套本地工具，最早写在 Windows 上，后来顺手移植到了 macOS（Apple Silicon）和 iPad，加上一个放局域网/NAS 上的进度同步小服务。

所有东西都在自己机器或家里 NAS 上跑，不依赖第三方云端媒体库。

## 主要功能

- **语音识别与双语翻译**：接 Whisper（Windows 可用 faster-whisper / ReazonSpeech，macOS 可用 MLX-Whisper 跑 Metal GPU），翻译支持本地 Ollama（比如 Qwen）或者 DeepSeek 等兼容 OpenAI 接口的模型，可整篇批量翻译后自动生成 `.srt` 和带硬字幕的 `.mp4` / 双语 `.mp3`。
- **作品库与播放器**：按文件夹扫描作品、自动找封面和字幕、保留原版音轨序号顺序。播放进度条会在有字幕（人声）的位置标出橙色小竖线，方便直接跳到有人说话的地方。
- **桌面悬浮字幕**：Windows 和 macOS 都有置顶透明悬浮字幕窗，听音频或切到别的窗口干活时可以一直在屏幕底部看双语字幕。
- **iPad 客户端（SubtitlePad）**：连接局域网或远程 NAS（支持填群晖 QuickConnect ID 解析），支持只下载 MP4 和字幕到本地省空间、三击伪熄屏看字幕、锁屏媒体卡片显示当前台词。
- **跨设备进度同步**：各端读写同一份进度（`bridge/` 服务 + 作品目录内的 `_ASMR播放器同步.txt`）。iPad 离线播放时进度先存本机，连上 NAS 或点手动同步后自动回写。

## 界面预览

以下截图使用临时生成的示例数据录制，不含任何实际作品。

### 桌面端（macOS / Windows 共用 Web UI）

| 作品库 | 播放详情与人声进度标记 |
| :---: | :---: |
| ![桌面作品库](docs/screenshots/mac-library.png) | ![桌面播放器与橙色竖线](docs/screenshots/mac-player.png) |

| 悬浮双语台词（可拖动 / 桌面置顶） | 悬浮字幕外观设置（`Ctrl+Shift+C`） |
| :---: | :---: |
| ![桌面悬浮台词](docs/screenshots/mac-floating-subtitle.png) | ![悬浮字幕设置面板](docs/screenshots/mac-floating-panel.png) |

<details>
<summary>展开查看：识别与翻译工作台</summary>

![识别与翻译页面](docs/screenshots/mac-translate.png)

</details>

### iPad 端（SubtitlePad）

| 作品库 | 播放控制与人声橙色竖线 | 纯音频双语字幕播放 |
| :---: | :---: | :---: |
| ![iPad 作品库](docs/screenshots/ipad-library.png) | ![iPad 播放器](docs/screenshots/ipad-player.png) | ![iPad 音频双语字幕](docs/screenshots/ipad-audio-player.png) |

| 三击伪熄屏播放（黑屏看台词 + 定时） | 离线缓存与续播 / 待同步 | 设置与主题外观 |
| :---: | :---: | :---: |
| ![iPad 熄屏播放](docs/screenshots/ipad-sleep-playback.png) | ![iPad 离线缓存](docs/screenshots/ipad-offline-cache.png) | ![iPad 设置](docs/screenshots/ipad-settings.png) |

## 目录结构

```text
.
├── AI_DEPLOY.md  面向 AI 编程助手的快速部署手册（探测、安装、验收、排错）
├── windows/      Windows 桌面版（Web 后端 + 系统托盘 + 桌面窗口壳 / exe 打包脚本）
├── macos/        macOS 移植版（Swift AppKit 原生外壳 + 置顶悬浮字幕 + MLX-Whisper 后端）
├── ios/          iPadOS / Mac Catalyst 客户端（SwiftUI Xcode 工程 SubtitlePad）
├── bridge/       进度同步桥接服务（默认 8010 端口，同步各端播放进度）
└── docs/         数据库表结构、接口清单与演示截图
```

各平台的安装和运行方式见对应目录下的说明：

- [Windows 版说明](windows/README.md)
- [macOS 版说明](macos/README.md)
- [iPad / iOS 版说明](ios/README.md)
- [进度同步服务说明](bridge/README.md)

## 让 AI 帮你快速部署

仓库根目录附带了一份面向 AI 编程助手的部署手册：[AI_DEPLOY.md](AI_DEPLOY.md)，里面整理了环境探测命令、端口与环境变量表、各端打包步骤、验收方式以及常见坑。

如果你在用 Antigravity、Claude Code、Cursor、Codex 或 Gemini CLI 等工具，拉下仓库后直接发给它一句即可：

```text
请先完整阅读根目录的 AI_DEPLOY.md，探测我的环境并向我确认要装哪几个端，然后按文档帮我部署并逐项验证。
```

## 配置与隐私提醒

仓库里不包含任何 API Key、访问口令、Apple 开发者签名信息或本地数据库。第一次跑起来之后：

1. 网页端访问口令会在首次启动时自动生成，保存在本机 `~/.subtitle_tool/subtitle.db`。
2. 如需用在线模型翻译，在页面「设置」里填自己的 API Key（或配好本地 Ollama 后选本地模型即可，不用填 Key）。
3. 桌面端需要本机有 `ffmpeg` / `ffprobe`（PATH 里能找到，或放进对应平台的 `bin/` 目录）。

## 许可

[MIT](LICENSE)
