# -*- coding: utf-8 -*-
"""日语字幕工具 · 桌面版安装脚本（Python 版）

为什么用 Python 而不是 .ps1：本机 PowerShell 执行策略禁止运行脚本
（Restricted），.ps1 交付物一运行就报「禁止运行脚本」；.py 用系统已装的
Python 直接跑，不受执行策略影响。

它做四件事：
  1. 把构建产物 ROOT\\dist\\日语字幕工具.exe 复制到桌面，文件名「日语字幕工具.exe」
     （桌面上已有旧 exe 时先备份到 ROOT\\_archive_20261130\\old_desktop_exe\\）；
  2. 把桌面上旧快捷方式 `start_subtitle_desktop.bat - 快捷方式.lnk` 归档到
     ROOT\\_archive_20261130\\old_desktop_shortcut\\（旧的 15 秒二启链路不再使用）；
  3. 核对托盘版开机自启是否仍在（注册表 HKCU\\...\\Run\\JapaneseSubtitleWebTray
     或启动文件夹），只报告不修改；
  4. （可选）归档项目根目录的旧启动脚本 start_subtitle_desktop.bat。

用法（在项目目录下）：
    python install_desktop.py                 安装
    python install_desktop.py --dry-run       只打印将要做的事，不做改动
    python install_desktop.py --dist D:\\x\\日语字幕工具.exe   指定窗口 exe
    python install_desktop.py --desktop-dir D:\\SomeDesktop    指定桌面目录
    python install_desktop.py --no-legacy-cleanup              不动旧快捷方式
    python install_desktop.py --archive-legacy-bat             顺手归档旧 bat

退出码：0 成功；2 前提不满足（缺 exe / 桌面目录不存在）；3 复制或移动失败。
"""
import argparse
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE_NAME = "日语字幕工具.exe"
DEFAULT_DIST = ROOT / "dist" / EXE_NAME
ARCHIVE_ROOT = ROOT / "_archive_20261130"
ARCHIVE_SHORTCUT_DIR = ARCHIVE_ROOT / "old_desktop_shortcut"
ARCHIVE_EXE_DIR = ARCHIVE_ROOT / "old_desktop_exe"
ARCHIVE_LAUNCHER_DIR = ARCHIVE_ROOT / "old_launcher"

# 旧桌面快捷方式可能叫这几种名字（都指向 start_subtitle_desktop.bat）
LEGACY_LNK_NAMES = [
    "start_subtitle_desktop.bat - 快捷方式.lnk",
    "start_subtitle_desktop.bat.lnk",
    "start_subtitle_desktop - 快捷方式.lnk",
]
LEGACY_BAT_NAME = "start_subtitle_desktop.bat"

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "JapaneseSubtitleWebTray"

_T0 = time.time()


def _setup_stdout():
    """输出被管道/重定向捕获时改用 UTF-8，避免中文在日志/终端里变乱码。"""
    try:
        if sys.stdout is not None and not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr is not None and not sys.stderr.isatty():
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


_setup_stdout()


def log(msg=""):
    print(msg, flush=True)


def stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def human_size(n):
    try:
        n = int(n)
    except Exception:
        return "?"
    if n >= 1024 * 1024:
        return "%.2f MB" % (n / 1024.0 / 1024.0)
    if n >= 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % n


# ---------------------------------------------------------------- 桌面目录
def get_desktop_dir():
    """当前用户的桌面目录（兼容 OneDrive 重定向 / 中文「桌面」目录）。"""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        # CSIDL_DESKTOPDIRECTORY = 0x0010（「桌面」已知文件夹，随重定向变化）
        rc = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
        if rc == 0 and buf.value and os.path.isdir(buf.value):
            return Path(buf.value)
    except Exception:
        pass
    home = Path(os.path.expanduser("~"))
    for name in ("Desktop", "桌面"):
        p = home / name
        if p.is_dir():
            return p
    return home / "Desktop"


# ---------------------------------------------------------------- 托盘自启核对
def check_tray_autostart():
    """返回 (注册表命令或空串, 启动文件夹里是否有对应 lnk)。只读，不修改。"""
    reg_cmd = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            try:
                val, _ = winreg.QueryValueEx(k, RUN_VALUE)
                reg_cmd = str(val or "")
            except FileNotFoundError:
                reg_cmd = ""
    except Exception as e:
        reg_cmd = ""
        log("  [警告] 读取注册表自启项失败：%s" % e)

    startup_ok = False
    startup_dir = Path(os.environ.get("APPDATA", "")) / (
        r"Microsoft\Windows\Start Menu\Programs\Startup")
    try:
        if startup_dir.is_dir():
            for p in startup_dir.iterdir():
                name = p.name.lower()
                if "japanesesubtitlewebtray" in name or (
                        p.suffix.lower() == ".lnk" and "subtitle" in name and "tray" in name):
                    startup_ok = True
                    break
    except Exception:
        pass
    return reg_cmd, startup_ok


def print_tray_autostart(reg_cmd, startup_ok):
    log("  [托盘自启核对]")
    if reg_cmd:
        log("    注册表 Run\\%s：已开启" % RUN_VALUE)
        log("      命令：%s" % reg_cmd)
    else:
        log("    注册表 Run\\%s：未设置" % RUN_VALUE)
    log("    启动文件夹快捷方式：%s" % ("存在" if startup_ok else "不存在"))
    if not (reg_cmd or startup_ok):
        log("    [警告] 托盘开机自启没找到！桌面窗口会依赖 8000 后台服务：")
        log("           修复：在项目目录运行  python subtitle_tray.py --install")
        return False
    log("    结论：开机自启仍在（桌面窗口复用 8000 后台服务）")
    return True


# ---------------------------------------------------------------- 小工具
def backup_to(path, target_dir, tag):
    """把已存在的文件移到归档目录（重名时加时间戳），返回归档后的路径。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / path.name
    if dst.exists():
        dst = target_dir / ("%s.%s.%s" % (path.stem, stamp(), path.suffix.lstrip(".") or "bak"))
    shutil.move(str(path), str(dst))
    return dst


# ---------------------------------------------------------------- 主流程
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="日语字幕工具 · 桌面版安装（复制窗口 exe 到桌面 + 归档旧快捷方式）")
    ap.add_argument("--dist", default=str(DEFAULT_DIST),
                    help="窗口 exe 路径（默认 ROOT\\dist\\日语字幕工具.exe）")
    ap.add_argument("--desktop-dir", default="",
                    help="桌面目录（默认自动探测当前用户桌面）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不做改动")
    ap.add_argument("--no-legacy-cleanup", action="store_true",
                    help="不移动旧桌面快捷方式")
    ap.add_argument("--archive-legacy-bat", action="store_true",
                    help="同时归档项目根目录的旧启动脚本 start_subtitle_desktop.bat")
    args = ap.parse_args(argv)

    src = Path(args.dist).resolve()
    desktop = (Path(args.desktop_dir).resolve() if args.desktop_dir
               else get_desktop_dir())
    dst = desktop / EXE_NAME
    dry = args.dry_run
    prefix = "[dry-run] " if dry else ""

    log("=" * 66)
    log("  日语字幕工具 · 桌面版安装%s" % ("（演练，不改动任何文件）" if dry else ""))
    log("=" * 66)
    log("  项目目录：%s" % ROOT)
    log("  窗口 exe：%s" % src)
    log("  桌面目录：%s" % desktop)
    log("")

    # ---- 0. 前提检查 ----
    failed = False
    if not src.is_file():
        log("  [错误] 找不到窗口 exe：%s" % src)
        log("         请先构建出 ROOT\\dist\\日语字幕工具.exe（或确认 dist 目录里有它）")
        failed = True
    if not desktop.is_dir():
        log("  [错误] 桌面目录不存在：%s" % desktop)
        failed = True
    if failed:
        log("")
        log("  安装中止（什么也没改）。")
        return 2

    # ---- 1. 复制 exe 到桌面 ----
    log("  [1/3] 安装桌面 exe")
    if dst.exists():
        log("    %s已存在，先备份到 %s" % (prefix, ARCHIVE_EXE_DIR))
        if not dry:
            try:
                bak = backup_to(dst, ARCHIVE_EXE_DIR, "old-exe")
                log("    已备份：%s" % bak)
            except Exception as e:
                log("  [错误] 备份旧桌面 exe 失败：%s" % e)
                return 3
    else:
        log("    %s桌面上没有旧 exe，直接写入" % prefix)
    log("    复制：%s  ->  %s" % (src, dst))
    if not dry:
        try:
            shutil.copy2(str(src), str(dst))
        except Exception as e:
            log("  [错误] 复制 exe 失败：%s" % e)
            log("         若提示「另一个程序正在使用此文件」，请先关掉正在运行的桌面窗口再试。")
            return 3
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            log("  [错误] 复制后校验失败：大小不一致")
            return 3
        log("    完成：%s（%s）" % (dst, human_size(dst.stat().st_size)))
    log("")

    # ---- 2. 归档旧桌面快捷方式 ----
    log("  [2/3] 归档旧桌面快捷方式（旧的 start_subtitle_desktop.bat 链路已废弃）")
    if args.no_legacy_cleanup:
        log("    --no-legacy-cleanup：跳过，保持原样")
    else:
        found = False
        for name in LEGACY_LNK_NAMES:
            p = desktop / name
            if not p.is_file():
                continue
            found = True
            log("    %s移动：%s" % (prefix, p))
            log("          ->  %s" % ARCHIVE_SHORTCUT_DIR)
            if not dry:
                try:
                    bak = backup_to(p, ARCHIVE_SHORTCUT_DIR, "old-shortcut")
                    log("    已归档：%s" % bak)
                except Exception as e:
                    log("  [错误] 移动旧快捷方式失败：%s" % e)
                    return 3
        if not found:
            log("    桌面上没有旧快捷方式（可能已清理过），跳过")

        if args.archive_legacy_bat:
            bat = ROOT / LEGACY_BAT_NAME
            if bat.is_file():
                log("    %s归档旧启动脚本：%s -> %s" % (prefix, bat, ARCHIVE_LAUNCHER_DIR))
                if not dry:
                    try:
                        bak = backup_to(bat, ARCHIVE_LAUNCHER_DIR, "old-launcher")
                        log("    已归档：%s" % bak)
                    except Exception as e:
                        log("  [警告] 归档旧启动脚本失败（忽略）：%s" % e)
            else:
                log("    项目根目录没有 %s，跳过" % LEGACY_BAT_NAME)
    log("")

    # ---- 3. 核对托盘自启（只读） ----
    log("  [3/3] 核对托盘开机自启（本次不修改）")
    reg_cmd, startup_ok = check_tray_autostart()
    ok = print_tray_autostart(reg_cmd, startup_ok)
    log("")

    log("=" * 66)
    if dry:
        log("  演练结束：以上计划未执行。去掉 --dry-run 即真正安装。")
    else:
        log("  安装完成（耗时 %.1f 秒）" % (time.time() - _T0))
        log("  桌面双击「%s」即可打开窗口（复用 8000 后台服务，无控制台）。" % EXE_NAME)
        log("  卸载：python uninstall_desktop.py")
    if not ok:
        log("  注意：托盘开机自启缺失，见上方警告。")
    log("=" * 66)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已取消。")
        sys.exit(130)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
