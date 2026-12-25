@echo off
chcp 65001 >nul
if "%PYW%"=="" set "PYW=pythonw"
title 日语字幕工具 - 网页端（托盘版）
echo ============================================================
echo    日语字幕工具 - 局域网网页端（托盘版）
echo ============================================================
echo.

rem ---- 已经在跑就不再开第二个 ----
"%PYW%" "%~dp0subtitle_tray.py" --status 2>nul | findstr /C:"托盘实例: 运行中" >nul
if not errorlevel 1 (
    echo  [提示] 网页端已经在运行了。
    echo         请在任务栏右下角「显示隐藏的图标」（^ 箭头）里找到它，
    echo         双击图标即可打开信息窗口。
    echo.
    pause
    exit /b 0
)

rem ---- 本地 Qwen 翻译改为按需启动：翻译任务真正开始时由后端自动拉起，这里不再预启动 ----
echo.

echo  正在后台启动网页端（不占用这个窗口）...
start "" "%PYW%" "%~dp0subtitle_tray.py" --port 8000
echo.
echo  启动完成。之后：
echo    * 托盘图标：任务栏右下角「显示隐藏的图标」里找「日语字幕工具」
echo    * 双击图标  = 打开信息窗口（登录用户 / 运行时长 / 访问网址）
echo    * 右键图标  = 浏览器打开 / 复制网址 / 开机自启开关 / 退出
echo    * 网页地址  = 见信息窗口里的「局域网」那一行
echo.
pause
