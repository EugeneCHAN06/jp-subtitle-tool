// 日语字幕工具 · 桌面启动器（C# WinExe，无控制台窗口）
//
// 职责（非常薄，真正的窗口逻辑都在 desktop_app.py 里）：
//   1) 已有窗口壳（控制端口 8765 有响应）→ POST /show 唤回窗口后立即退出；
//   2) 没有 → 用 pythonw.exe 隐藏启动 desktop_app.py（工作目录=项目目录）；
//   3) 单实例：命名 Mutex 防「连点两下」拉起两个窗口壳；
//   4) 失败（找不到项目目录 / pythonw.exe / 窗口壳起不来）→ MessageBox 报错。
//
// 编译：python build_exe.py
//   csc.exe /target:winexe /win32icon:app.ico /out:dist\日语字幕工具.exe launcher\launcher.cs
//
// 注意：项目目录与解释器路径按本机环境固定；换机器/换安装位置时改这里的常量
// （desktop_app.py 内部也有同样的约定，见它的 PYTHONW 常量）。
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace JapaneseSubtitleToolLauncher
{
    internal static class Program
    {
        private const string AppTitle = "日语字幕工具";
        private static readonly string ProjectDir = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        private const string DefaultPythonw =
            @"pythonw.exe";
        private const string ShellScriptName = "desktop_app.py";
        private const int ControlPort = 8765;
        private const string MutexName = @"Local\JapaneseSubtitleTool.DesktopLauncher";
        private const int WaitControlMs = 15000;   // 等 pythonw 把控制端口拉起来
        private static readonly object LogLock = new object();

        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                Log("launcher 启动 args=[" + string.Join(" ", args) + "]");

                if (!Directory.Exists(ProjectDir))
                {
                    Fail("找不到程序目录：\n" + ProjectDir +
                         "\n\n请确认「日语字幕工具」项目文件夹没有被移动或改名。");
                    return 2;
                }

                string script = Path.Combine(ProjectDir, ShellScriptName);
                if (!File.Exists(script))
                {
                    Fail("找不到窗口壳脚本：\n" + script +
                         "\n\n项目文件可能被移动或删除。");
                    return 4;
                }

                // ① 已有窗口壳（最常见路径：隐藏后再次双击）→ /show 立即唤回
                // ⚠ 先用 TCP 探测端口：本机对「未监听的端口」发 HTTP 请求不会
                // 立刻 RST，而是静默等到 timeout（实测 1.5s）；第一次双击时
                // 白等 1.5s 会直接拖慢「双击 → 窗口可见」的耗时。
                if (PortOpen(200) && PostRequest("show", 1500))
                {
                    Log("已有窗口壳在运行，已发送 /show");
                    return 0;
                }

                // ② 单实例：连点两下时，第二个启动器等第一个拉起后 /show 退出
                using (Mutex mutex = new Mutex(false, MutexName))
                {
                    bool ownsMutex = WaitMutex(mutex);
                    if (!ownsMutex)
                    {
                        Log("另一个启动器正在拉起窗口，等待控制端口…");
                        bool ok = WaitControlAndShow(80);
                        Log("等待结果=" + ok);
                        return ok ? 0 : 6;
                    }
                    try
                    {
                        if (PortOpen(200) && PostRequest("show", 300))
                        {
                            Log("已有窗口壳在运行，已发送 /show");
                            return 0;
                        }

                        string pythonw = ResolvePythonw();
                        if (pythonw == null)
                        {
                            Fail("找不到 pythonw.exe。\n请确认 Python 3.11 已安装：\n" +
                                 DefaultPythonw);
                            return 3;
                        }

                        ProcessStartInfo psi = new ProcessStartInfo();
                        psi.FileName = pythonw;
                        psi.Arguments = "\"" + script + "\"";
                        psi.WorkingDirectory = ProjectDir;
                        psi.UseShellExecute = false;   // 关键：不弹控制台
                        psi.CreateNoWindow = true;
                        psi.WindowStyle = ProcessWindowStyle.Hidden;

                        Process proc = Process.Start(psi);
                        if (proc == null)
                        {
                            Fail("无法启动窗口壳进程。");
                            return 5;
                        }
                        Log("已隐藏启动窗口壳 pythonw pid=" + proc.Id);

                        // 等控制端口就绪再退出（更快、也更可靠）：这既保证
                        // 「连点两下」的第二次能 /show，也能尽早发现启动失败。
                        bool ready = false;
                        int loops = Math.Max(1, WaitControlMs / 200);
                        for (int i = 0; i < loops; i++)
                        {
                            if (proc.HasExited) break;
                            // 先快速探端口，监听了再发 HTTP（避免每次白等 300ms）
                            if (PortOpen(150) && PostRequest("show", 1500))
                            {
                                ready = true;
                                break;
                            }
                            Thread.Sleep(200);
                        }
                        Log("窗口壳控制端口就绪=" + ready + "，启动器退出");
                        if (!ready && proc.HasExited)
                        {
                            Fail("窗口壳启动失败（进程已退出）。\n\n排错日志：\n" +
                                 Path.Combine(Environment.GetFolderPath(
                                     Environment.SpecialFolder.UserProfile),
                                     ".subtitle_tool", "desktop_app.log"));
                            return 5;
                        }
                        return 0;
                    }
                    finally
                    {
                        try { mutex.ReleaseMutex(); } catch { }
                    }
                }
            }
            catch (Exception ex)
            {
                Log("异常: " + ex);
                Fail("启动失败：\n" + ex.Message);
                return 1;
            }
        }

        private static bool WaitMutex(Mutex mutex)
        {
            try
            {
                return mutex.WaitOne(0, false);
            }
            catch (AbandonedMutexException)
            {
                return true;   // 上一个启动器异常退出，锁留下了，视为拿到
            }
        }

        private static bool WaitControlAndShow(int loops)
        {
            for (int i = 0; i < loops; i++)
            {
                if (PortOpen(150) && PostRequest("show", 1500)) return true;
                Thread.Sleep(200);
            }
            return false;
        }

        /// <summary>
        /// 127.0.0.1 上控制端口是否有监听（快速 TCP 探测）。
        /// 必须自己限时：本机对未监听端口 connect 不返回 RST，会静默挂到超时。
        /// </summary>
        private static bool PortOpen(int timeoutMs)
        {
            try
            {
                using (TcpClient client = new TcpClient())
                {
                    IAsyncResult ar = client.BeginConnect(
                        "127.0.0.1", ControlPort, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(timeoutMs)) return false;
                    client.EndConnect(ar);
                    return client.Connected;
                }
            }
            catch
            {
                return false;
            }
        }

        /// <summary>给窗口壳控制端口发 POST；返回是否 200。绝不抛异常。</summary>
        private static bool PostRequest(string action, int timeoutMs)
        {
            try
            {
                string url = "http://127.0.0.1:" + ControlPort + "/" + action;
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "POST";
                req.ContentLength = 0;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.KeepAlive = false;
                req.Proxy = null;   // 127.0.0.1 必须直连，不能走系统代理
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    return (int)resp.StatusCode == 200;
                }
            }
            catch
            {
                return false;
            }
        }

        private static string ResolvePythonw()
        {
            if (File.Exists(DefaultPythonw)) return DefaultPythonw;
            string local = Environment.GetFolderPath(
                Environment.SpecialFolder.LocalApplicationData);
            string[] guesses = new string[]
            {
                Path.Combine(local, @"Programs\Python\Python313\pythonw.exe"),
                Path.Combine(local, @"Programs\Python\Python312\pythonw.exe"),
                Path.Combine(local, @"Programs\Python\Python311\pythonw.exe"),
                Path.Combine(local, @"Programs\Python\Python310\pythonw.exe"),
            };
            for (int i = 0; i < guesses.Length; i++)
            {
                if (File.Exists(guesses[i])) return guesses[i];
            }
            return null;
        }

        private static void Log(string msg)
        {
            try
            {
                string dir = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                    ".subtitle_tool");
                Directory.CreateDirectory(dir);
                string file = Path.Combine(dir, "launcher.log");
                string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                              "  " + msg + Environment.NewLine;
                lock (LogLock)
                {
                    File.AppendAllText(file, line, new UTF8Encoding(false));
                }
            }
            catch { }
        }

        private static void Fail(string message)
        {
            Log("错误: " + message);
            try
            {
                MessageBox.Show(message, AppTitle,
                                MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            catch { }
        }
    }
}
