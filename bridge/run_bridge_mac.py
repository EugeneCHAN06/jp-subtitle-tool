#!/usr/bin/env python3
"""macOS 端启动进度同步桥接服务（默认监听 8010 端口）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import player_bridge as pb

pb.DB_PATH = os.environ.get("SUBTITLE_DB_PATH", os.path.expanduser("~/.subtitle_tool/subtitle.db"))
pb.NAS_ROOT = os.environ.get("SUBTITLE_NAS_ROOT", "")
port = os.environ.get("BRIDGE_PORT", "8010")
host = os.environ.get("BRIDGE_HOST", "0.0.0.0")
sys.argv = ["player_bridge.py", "--port", port, "--host", host, "--no-prewarm"]
raise SystemExit(pb.main())
