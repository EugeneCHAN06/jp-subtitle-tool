# -*- coding: utf-8 -*-
"""日语字幕工具 · 桌面版卸载脚本（Python 版，与 install_desktop.py 反向）

做的事：
  1. 移除桌面上的「日语字幕工具.exe」——默认不真删，移到
     ROOT\\_archive_20261130\\uninstalled_desktop_exe\\（可用 --delete 彻底删除）；
  2. 恢复被 install_desktop.py 归档的旧桌面快捷方式（如果归档里有、
     且桌面上现在没有）——这样卸载后还能用回旧的启动方式；
  3. 打印托盘开机自启状态（**不改**：托盘后台服务是独立功能，
     如要停用请在托盘菜单里关「开机自启」或运行 subtitle_tray.py --uninstall）。

为什么用 Python 而不是 .ps1：本机 PowerShell 执行策略禁止运行脚本。

用法（在项目目录下）：
    python uninstall_desktop.py                 卸载（归档 exe、恢复旧快捷方式）
    python uninstall_desktop.py --dry-run       只打印计划
    python uninstall_desktop.py --delete        彻底删除桌面 exe（不归档）
    python uninstall_desktop.py --keep-legacy-archived   不恢复旧快捷方式
    python uninstall_desktop.py --desktop-dir DIR        指定桌面目录

退出码：0 成功；2 桌面目录不存在；3 移动/删除失败。
"""
import argparse
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE_NAME = "日语字幕工具.exe"
ARCHIVE_ROOT = ROOT / "_archive_20261130"
ARCHIVE_SHORTCUT_DIR = ARCHIVE_ROOT / "old_desktop_shortcut"
ARCHIVE_EXE_DIR = ARCHIVE_ROOT / "uninstalled_desktop_exe"

LEGACY_LNK_NAMES = [
    "start_subtitle_desktop.bat - 快捷方式.lnk",
    "start_subtitle_desktop.bat.lnk",
    "start_subtitle_desktop - 快捷方式.lnk",
]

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


def get_desktop_dir():
    """当前用户的桌面目录（兼容 OneDrive 重定向 / 中文「桌面」目录）。"""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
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


def check_tray_autostart():
    reg_cmd = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            try:
                val, _ = winreg.QueryValueEx(k, RUN_VALUE)
                reg_cmd = str(val or "")
            except FileNotFoundError:
                reg_cmd = ""
    except Exception:
        pass
    startup_ok = False
    startup_dir = Path(os.environ.get("APPDATA", "")) / (
        r"Microsoft\Windows\Start Menu\Programs\Startup")
    try:
        if startup_dir.is_dir():
            for p in startup_dir.iterdir():
                name = p.name.lower()
                if "japanesesubtitlewebtray" in name:
                    startup_ok = True
                    break
    except Exception:
        pass
    return reg_cmd, startup_ok


def unique_target(target_dir, name):
    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / name
    if dst.exists():
        p = Path(name)
        dst = target_dir / ("%s.%s.%s" % (p.stem, stamp(), p.suffix.lstrip(".") or "bak"))
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="日语字幕工具 · 桌面版卸载（移除桌面 exe + 恢复旧快捷方式）")
    ap.add_argument("--desktop-dir", default="",
                    help="桌面目录（默认自动探测当前用户桌面）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不做改动")
    ap.add_argument("--delete", action="store_true",
                    help="彻底删除桌面 exe（默认是移到归档目录）")
    ap.add_argument("--keep-legacy-archived", action="store_true",
                    help="不恢复被归档的旧桌面快捷方式")
    args = ap.parse_args(argv)

    desktop = (Path(args.desktop_dir).resolve() if args.desktop_dir
               else get_desktop_dir())
    dst = desktop / EXE_NAME
    dry = args.dry_run
    prefix = "[dry-run] " if dry else ""

    log("=" * 66)
    log("  日语字幕工具 · 桌面版卸载%s" % ("（演练，不改动任何文件）" if dry else ""))
    log("=" * 66)
    log("  项目目录：%s" % ROOT)
    log("  桌面目录：%s" % desktop)
    log("")

    if not desktop.is_dir():
        log("  [错误] 桌面目录不存在：%s" % desktop)
        return 2

    # ---- 1. 移除桌面 exe ----
    log("  [1/3] 移除桌面 exe")
    if dst.is_file():
        log("    %s删除：%s" % (prefix, dst))
        if not dry:
            try:
                if args.delete:
                    if dst.is_dir():
                        shutil.rmtree(str(dst))
                    else:
                        dst.unlink()
                    log("    已彻底删除")
                else:
                    ARCHIVE_EXE_DIR.mkdir(parents=True, exist_ok=True)
                    target = unique_target(ARCHIVE_EXE_DIR, dst.name)
                    shutil.move(str(dst), str(target))
                    log("    已移到归档：%s" % target)
                    log("    （想彻底删除可加 --delete，或手动清 _archive_20261130）")
            except Exception as e:
                log("  [错误] 删除/移动桌面 exe 失败：%s" % e)
                log("         若提示「另一个程序正在使用此文件」，请先关掉桌面窗口再试。")
                return 3
    else:
        log("    桌面上没有 %s，跳过" % EXE_NAME)
    log("")

    # ---- 2. 恢复旧快捷方式 ----
    log("  [2/3] 恢复旧桌面快捷方式（install 时归档的）")
    if args.keep_legacy_archived:
        log("    --keep-legacy-archived：跳过")
    else:
        restored = 0
        for name in LEGACY_LNK_NAMES:
            src = ARCHIVE_SHORTCUT_DIR / name
            if not src.is_file():
                continue
            d = desktop / name
            if d.exists():
                log("    桌面上已存在 %s，跳过恢复" % name)
                continue
            log("    %s恢复：%s -> %s" % (prefix, src, d))
            if not dry:
                try:
                    shutil.move(str(src), str(d))
                    restored += 1
                except Exception as e:
                    log("  [警告] 恢复旧快捷方式失败（忽略）：%s" % e)
        if not restored and not dry:
            log("    没有可恢复的旧快捷方式（归档目录为空或桌面已有同名文件）")
    log("")

    # ---- 3. 托盘自启状态（只读） ----
    log("  [3/3] 托盘开机自启状态（未修改）")
    reg_cmd, startup_ok = check_tray_autostart()
    if reg_cmd:
        log("    注册表 Run\\%s：仍开启（后台服务继续随登录启动）" % RUN_VALUE)
        log("      命令：%s" % reg_cmd)
    else:
        log("    注册表 Run\\%s：未设置" % RUN_VALUE)
    log("    启动文件夹快捷方式：%s" % ("存在" if startup_ok else "不存在"))
    log("    说明：卸载桌面 exe 不影响托盘后台服务；如不再需要开机自启，")
    log("          可在托盘菜单里关「开机自启」或运行 python subtitle_tray.py --uninstall")
    log("")

    log("=" * 66)
    if dry:
        log("  演练结束：以上计划未执行。")
    else:
        log("  卸载完成（耗时 %.1f 秒）" % (time.time() - _T0))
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
