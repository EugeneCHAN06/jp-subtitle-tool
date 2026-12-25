@echo off
chcp 65001 >nul
title 日语字幕工具 - 网页版 (局域网)
echo ============================================================
echo    日语字幕工具 - 网页版（局域网）
echo ============================================================
echo.
echo  本机访问 / Local :  http://127.0.0.1:8000
echo  局域网 / LAN     :  http://本机IP:8000
echo.
echo  关闭此窗口即停止服务。
echo.

rem ---- 本地 Qwen 翻译改为按需启动：翻译任务真正开始时由后端自动拉起，这里不再预启动 ----
echo.

"python" "%~dp0subtitle_web.py"

echo.
echo 服务已停止。
pause
