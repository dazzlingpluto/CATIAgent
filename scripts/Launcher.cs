// Windows GUI entry point. The desktop and MCP keep their normal Python stdio.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("CATIAgent")]
[assembly: AssemblyProduct("CATIAgent")]
[assembly: AssemblyDescription("CATIAgent")]

internal static class Launcher
{
    private static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    private static readonly string LogPath = Path.Combine(Root, "workspace", "logs", "desktop.log");
    private static readonly string Shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
    private static readonly object LogLock = new object();

    private static void Log(string line)
    {
        if (String.IsNullOrWhiteSpace(line)) return;
        try
        {
            lock (LogLock)
                File.AppendAllText(LogPath, DateTime.Now.ToString("s") + "  " + line + Environment.NewLine);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static int Run(string program, string arguments, Action<string> output)
    {
        var start = new ProcessStartInfo(program, arguments) {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        using (var process = new Process { StartInfo = start })
        {
            process.OutputDataReceived += (s, e) => { if (e.Data != null) output(e.Data); };
            process.ErrorDataReceived += (s, e) => Log(e.Data);
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    private static int Script(string script, string options, Action<string> output)
    {
        string path = Path.Combine(Root, "scripts", script);
        return Run(Shell, "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + path + "\" " + options, output);
    }

    private static bool Install()
    {
        if (MessageBox.Show("首次运行需要联网安装 Python 依赖到项目的 .venv。现在安装吗？",
            "CATIAgent", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return false;
        using (var form = new Form {
            Text = "CATIAgent", Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath),
            StartPosition = FormStartPosition.CenterScreen, FormBorderStyle = FormBorderStyle.FixedDialog,
            ClientSize = new Size(380, 84), ControlBox = false
        })
        {
            form.Controls.Add(new Label { Text = "正在安装依赖，完成后将自动打开 CATIAgent。", AutoSize = true, Left = 18, Top = 16 });
            form.Controls.Add(new ProgressBar { Style = ProgressBarStyle.Marquee, Left = 18, Top = 46, Width = 344 });
            Task<int> install = Task.Run(() => Script("setup_env.ps1", "", Log));
            form.Shown += async (s, e) => { await Task.WhenAny(install); form.Close(); };
            form.ShowDialog();
            if (install.GetAwaiter().GetResult() != 0) throw new InvalidOperationException("安装依赖失败。");
        }
        return true;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool check = args.Length == 1 && String.Equals(args[0], "-Check", StringComparison.OrdinalIgnoreCase);
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(LogPath));
            Application.EnableVisualStyles();
            string python = null;
            int status = Script("run.ps1", "-ResolvePython", line => python = line.Trim());
            if (status == 3 && !check)
            {
                if (!Install()) return 0;
                python = Path.Combine(Root, @".venv\Scripts\python.exe");
            }
            else if (status != 0) throw new InvalidOperationException("未找到可用的 Python 环境。");
            if (!File.Exists(python)) throw new FileNotFoundException("找不到 Python 解释器。");
            Log("[CATIAgent] Python: " + python);
            if (check) return 0;
            int exit = Run(python, "-m desktop.app", Log);
            if (exit != 0) throw new InvalidOperationException("应用异常退出，退出码 " + exit + "。");
            return 0;
        }
        catch (Exception error)
        {
            Log(error.ToString());
            if (!check) MessageBox.Show(error.Message + "\n\n请检查项目目录和运行日志\n" + LogPath,
                "CATIAgent", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
