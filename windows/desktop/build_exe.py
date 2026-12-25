# -*- coding: utf-8 -*-
"""日语字幕工具 · 桌面版 EXE 构建脚本（纯 Python，不依赖 .ps1 执行策略）

做三件事：
  1) 用 Pillow 画 app.ico（紫色圆角方块 + 两条字幕条，与托盘图标同款）；
  2) 用 .NET Framework 的 csc.exe 把 launcher\\launcher.cs 编译成
     dist\\日语字幕工具.exe（/target:winexe：GUI 子系统，双击不弹控制台）；
  3) 打印产物路径 / 大小 / 编译耗时。

用法（项目根目录）：
    python build_exe.py

为什么用 Python 而不是 .ps1：本机 PowerShell 执行策略禁止直接运行 .ps1 脚本。
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")
LAUNCHER_SRC = os.path.join(ROOT, "launcher", "launcher.cs")
ICO_PATH = os.path.join(ROOT, "app.ico")
EXE_NAME = "日语字幕工具.exe"
EXE_PATH = os.path.join(DIST, EXE_NAME)

CSC_CANDIDATES = [
    r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
]

ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def log(msg):
    print(msg, flush=True)


def _tray_image(size=256):
    """与 subtitle_tray.py 的 tray_image 完全一致的图标（紫色圆角块 + 两条白条）。"""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 1, size - 2, size - 2], radius=int(size * 0.24),
                        fill=(103, 80, 164, 255))
    d.rounded_rectangle(
        [int(size * .18), int(size * .32), int(size * .82), int(size * .45)],
        radius=int(size * .06), fill=(255, 255, 255, 255))
    d.rounded_rectangle(
        [int(size * .18), int(size * .55), int(size * .64), int(size * .68)],
        radius=int(size * .06), fill=(255, 255, 255, 215))
    return img


def build_icon():
    log("[1/3] 生成图标 app.ico …")
    img = _tray_image(256)
    img.save(ICO_PATH, format="ICO", sizes=ICO_SIZES)
    log("      -> %s（%d 字节，含 %d 个尺寸）"
        % (ICO_PATH, os.path.getsize(ICO_PATH), len(ICO_SIZES)))


def find_csc():
    for p in CSC_CANDIDATES:
        if os.path.isfile(p):
            return p
    raise SystemExit("[错误] 找不到 csc.exe（已找过：%s）" % ", ".join(CSC_CANDIDATES))


def ensure_utf8_bom(path):
    """给 C# 源码补 UTF-8 BOM：csc 对无 BOM 文件按系统代码页解码，中文常量会乱码。"""
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(b"\xef\xbb\xbf"):
        with open(path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + data)
        log("      -> 已为 launcher.cs 补 UTF-8 BOM")


def _q(s):
    return '"%s"' % s if (" " in s or "\t" in s) else s


def compile_exe(csc):
    log("[2/3] 编译 launcher.cs -> %s" % EXE_NAME)
    if not os.path.isfile(LAUNCHER_SRC):
        raise SystemExit("[错误] 找不到启动器源码：%s" % LAUNCHER_SRC)
    if not os.path.isfile(ICO_PATH):
        raise SystemExit("[错误] 找不到图标：%s" % ICO_PATH)
    ensure_utf8_bom(LAUNCHER_SRC)

    os.makedirs(DIST, exist_ok=True)
    # 旧 exe 可能正在运行（文件被占用）：改名留档，不要因为删除失败就中断构建
    if os.path.exists(EXE_PATH):
        try:
            os.remove(EXE_PATH)
        except OSError:
            bak = EXE_PATH + ".old-%d" % int(time.time())
            try:
                os.replace(EXE_PATH, bak)
                log("      -> 旧 exe 被占用，已改名为 %s" % os.path.basename(bak))
            except OSError as e:
                raise SystemExit("[错误] 旧 exe 无法替换（正在运行？）：%s" % e)

    fw_dir = os.path.dirname(csc)
    args = [
        csc,
        "/nologo",
        "/target:winexe",       # GUI 子系统：双击不弹控制台
        "/platform:anycpu",
        "/optimize+",
        "/utf8output",          # 编译输出用 UTF-8，便于 Python 捕获
        "/codepage:65001",      # 源码按 UTF-8 读
        "/win32icon:" + ICO_PATH,
        "/out:" + EXE_PATH,
        "/r:" + os.path.join(fw_dir, "System.Windows.Forms.dll"),
        "/r:" + os.path.join(fw_dir, "System.Drawing.dll"),
        LAUNCHER_SRC,
    ]
    t0 = time.time()
    proc = subprocess.run(args, cwd=ROOT, capture_output=True)
    elapsed = time.time() - t0
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    if out.strip():
        log(out.rstrip())
    if err.strip():
        log(err.rstrip())
    if proc.returncode != 0:
        raise SystemExit("[错误] csc 编译失败（exit=%d）" % proc.returncode)
    log("      编译完成，耗时 %.2fs" % elapsed)


def report():
    log("[3/3] 产物：")
    if not os.path.isfile(EXE_PATH):
        raise SystemExit("[错误] 编译成功但找不到产物：%s" % EXE_PATH)
    size = os.path.getsize(EXE_PATH)
    log("      %s" % EXE_PATH)
    log("      大小 %.1f KB（%d 字节）" % (size / 1024.0, size))
    log("      修改时间 %s" % time.strftime("%Y-%m-%d %H:%M:%S",
                                          time.localtime(os.path.getmtime(EXE_PATH))))
    log("")
    log("提示：exe 只是窗口客户端，依赖：")
    log("  - 项目目录 %s（desktop_app.py 等）" % ROOT)
    log("  - pythonw.exe：pythonw.exe")
    log("  - 后台服务由托盘版 subtitle_tray.py 在 127.0.0.1:8000 提供常驻")


def main():
    t0 = time.time()
    log("=" * 66)
    log("日语字幕工具 · 桌面版 EXE 构建")
    log("项目目录：%s" % ROOT)
    log("=" * 66)
    build_icon()
    csc = find_csc()
    log("[2/3] 使用编译器：%s" % csc)
    compile_exe(csc)
    report()
    log("全部完成，总耗时 %.2fs" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
