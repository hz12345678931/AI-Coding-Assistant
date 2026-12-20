using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        string bundle = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(bundle, "runtime", "python.exe");
        string script = Path.Combine(bundle, "app", "desktop.py");
        string example = Path.Combine(bundle, "example");

        if (!File.Exists(python) || !File.Exists(script) || !Directory.Exists(example))
        {
            ShowError("请先完整解压压缩包，再双击启动程序。");
            return 1;
        }

        try
        {
            var start = new ProcessStartInfo
            {
                FileName = python,
                Arguments = "-E -s -X utf8 \"" + script + "\"",
                WorkingDirectory = example,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true,
                StandardErrorEncoding = Encoding.UTF8
            };
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            start.EnvironmentVariables.Remove("TCL_LIBRARY");
            start.EnvironmentVariables.Remove("TK_LIBRARY");

            using (Process process = Process.Start(start))
            {
                string error = process.StandardError.ReadToEnd().Trim();
                process.WaitForExit();
                if (process.ExitCode != 0)
                {
                    ShowError("程序异常退出，退出码为 " + process.ExitCode + "。\n\n" + error);
                }
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            ShowError("无法启动桌面窗口。\n\n" + error.Message);
            return 1;
        }
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, "我的 AI 编程助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
