# iPad / iOS 客户端（SubtitlePad）

原生 SwiftUI 写的 iPad 客户端（同时也支持 Mac Catalyst 编译），用来连接 Windows 或 macOS 后端看库、听音频、播视频和离线缓存。

## 主要特性

- **局域网 + 远程连接**：支持填局域网地址、公网/反代地址，也支持填群晖 QuickConnect ID 自动解析可用线路。
- **离线缓存**：支持单部或多选下载，只下 MP4 和字幕文件以节省平板空间；文件存在 App 的 `Documents` 下，可在系统「文件」App 里看到。
- **离线/在线进度双向同步**：离线缓存卡片的「播放」旁边带「继续播放」按钮。断网播放时进度先落本地并标出「待同步」，连回 NAS 或点击「手动同步进度」时自动把离线记录全部回写。
- **播放器细节**：
  - 进度条上用橙色小竖线标出所有台词出现的时间点，方便拖动跳过纯环境音。
  - 播放界面三击进入伪熄屏模式，黑底显示双语字幕（字号、位置、样式可调）。
  - 支持后台播放与锁屏媒体卡片显示当前台词。
  - 全局单播放引擎互斥，防止自动连播时后台串音。
- **外观**：跟随系统浅色 / 深色模式，内置 7 套低饱和主题色。

## 编译与安装到真机

需要一台 Mac 和 Xcode（15 及以上）。

### 1. 配置签名

复制一份签名模板：

```bash
cd ios/SubtitlePad
cp signing.env.example signing.env
```

打开 `signing.env`，填入你自己的 `TEAM_ID` 和全局唯一的 `BUNDLE_ID`（`signing.env` 已经在 `.gitignore` 里，不会被提交）。

或者直接在 Xcode 打开 `ios/SubtitlePad/SubtitlePad.xcodeproj`，在 `Signing & Capabilities` 里选自己的 Apple ID 账号和 Team。

### 2. 部署到 iPad

iPad 上先开启「设置 → 隐私与安全性 → 开发者模式」，插上数据线（或同 Wi-Fi 配对过）后运行：

```bash
cd ios/SubtitlePad
./deploy_device.sh
```

免费 Apple ID 个人签名的有效期是 7 天，到期后重新跑一次 `./deploy_device.sh` 即可续签，本地缓存和设置不会丢。

### 3. 在模拟器中运行

```bash
cd ios/SubtitlePad
./build.sh
```

首次启动 App 后，在连接页填入你后端的地址（例如 `http://192.168.1.100:8000`）和服务端生成的访问口令即可。
