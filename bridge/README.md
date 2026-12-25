# 进度同步桥接服务（bridge）

一个跑在 8010 端口上的轻量 HTTP 服务，用来在 Windows / macOS / iPad / 手机浏览器之间同步各部作品的播放进度。

工作方式比较简单：它会读取并写回每部作品目录下的 `_ASMR播放器同步.txt`（同时兼容 SQLite 记录），各端在启动或点击「手动同步」时拉取和回写一次，不在播放过程中频繁刷盘。

## 文件说明

- `player_bridge.py`：主服务（含进度读写 API 和简易移动端播放页接口）
- `mobile_player.html`：手机浏览器直接打开就能用的轻量播放页面
- `start_player_bridge.bat` / `stop_player_bridge.bat` / `install_autostart.bat`：Windows 启动与开机自启脚本
- `run_bridge_mac.py`：macOS 下的启动包装脚本

## 启动方法

### macOS / Linux

```bash
export SUBTITLE_DB_PATH="$HOME/.subtitle_tool/subtitle.db"
export SUBTITLE_NAS_ROOT="/Volumes/NAS/Media"
python3 bridge/run_bridge_mac.py
```

### Windows

先设置 `SUBTITLE_NAS_ROOT`（指向放作品的根目录或共享路径），然后运行：

```bat
cd bridge
set SUBTITLE_NAS_ROOT=\\192.168.1.100\Media\Audio
python player_bridge.py --port 8010 --host 0.0.0.0
```

启动后，在 iPad 客户端的「设置 → NAS 进度同步」或桌面端设置里填入 `http://你的IP:8010` 即可。
