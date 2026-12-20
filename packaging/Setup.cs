using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("我的 AI 编程助手安装程序")]
[assembly: AssemblyProduct("我的 AI 编程助手")]
[assembly: AssemblyCompany("Vibe Coding Project")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

internal static class Setup
{
    private const string Title = "我的 AI 编程助手 v1.0.0";

    [STAThread]
    private static int Main()
    {
        if (MessageBox.Show(
                "将为当前 Windows 用户安装 AI 编程助手，并创建桌面和开始菜单快捷方式。",
                Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Information) != DialogResult.OK)
        {
            return 0;
        }

        string temporary = Path.Combine(Path.GetTempPath(), "AI-Coding-Assistant-" + Guid.NewGuid().ToString("N"));
        string package = Path.Combine(temporary, "AI-Coding-Assistant.msi");
        try
        {
            Directory.CreateDirectory(temporary);
            ExtractPackage(package);
            int result = InstallPackage(package);
            switch (result)
            {
                case 0:
                    Notify("安装完成。请双击桌面上的「我的 AI 编程助手」。", MessageBoxIcon.Information);
                    break;
                case 1641:
                case 3010:
                    Notify("安装完成。Windows 重新启动后，可用桌面快捷方式打开软件。", MessageBoxIcon.Information);
                    break;
                case 1602:
                    Notify("安装已取消。", MessageBoxIcon.Information);
                    break;
                default:
                    Notify("安装未完成。Windows 安装程序返回错误代码 " + result + "。", MessageBoxIcon.Error);
                    break;
            }
            return result;
        }
        catch (Exception error)
        {
            Notify("无法完成安装。" + Environment.NewLine + error.Message, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            DeleteTemporaryPackage(package, temporary);
        }
    }

    private static void ExtractPackage(string path)
    {
        using (Stream package = Assembly.GetExecutingAssembly().GetManifestResourceStream("ProductPackage"))
        {
            if (package == null)
                throw new InvalidOperationException("安装程序中缺少软件包。");
            using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                package.CopyTo(output);
        }
    }

    private static int InstallPackage(string package)
    {
        var start = new ProcessStartInfo
        {
            FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "msiexec.exe"),
            Arguments = "/i \"" + package + "\" /passive /norestart",
            WorkingDirectory = Path.GetDirectoryName(package),
            UseShellExecute = false,
            CreateNoWindow = true
        };

        using (Process installer = Process.Start(start))
        {
            if (installer == null)
                throw new InvalidOperationException("Windows 安装程序未启动。");
            installer.WaitForExit();
            return installer.ExitCode;
        }
    }

    private static void DeleteTemporaryPackage(string package, string temporary)
    {
        try
        {
            if (File.Exists(package))
                File.Delete(package);
            if (Directory.Exists(temporary))
                Directory.Delete(temporary);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static void Notify(string message, MessageBoxIcon icon)
    {
        MessageBox.Show(message, Title, MessageBoxButtons.OK, icon);
    }
}
