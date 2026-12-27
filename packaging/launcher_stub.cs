using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("\u82f1\u8bed\u7814\u4e60\u5ba4")]
[assembly: AssemblyProduct("\u82f1\u8bed\u7814\u4e60\u5ba4")]
[assembly: AssemblyDescription("\u82f1\u8bed\u7814\u4e60\u5ba4\u684c\u9762\u7aef\u542f\u52a8\u5668")]

internal static class LauncherStub
{
    private const string AppTitle = "\u82f1\u8bed\u7814\u4e60\u5ba4";

    [STAThread]
    private static int Main(string[] args)
    {
        string rawBaseDir = AppDomain.CurrentDomain.BaseDirectory;
        string baseDir = rawBaseDir.Length > 3
            ? rawBaseDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
            : rawBaseDir;

        string packagedApp = Path.Combine(baseDir, "desktop", "CET-Practice-App.exe");
        string devElectron = Path.Combine(baseDir, "desktop", "node_modules", "electron", "dist", "electron.exe");
        string devMainJs = Path.Combine(baseDir, "desktop", "main.js");
        string desktopDir = Path.Combine(baseDir, "desktop");
        string webExe = Path.Combine(baseDir, "CET-Practice.exe");
        string startBat = Path.Combine(baseDir, "Start.bat");

        bool waitForExit = HasFlag(args, "--smoke-test");

        try
        {
            if (File.Exists(packagedApp))
            {
                return Launch(packagedApp, BuildArguments(null, args), baseDir, false, waitForExit);
            }

            if (File.Exists(Path.Combine(baseDir, "desktop-rust", "Cargo.toml")))
            {
                return Launch(Path.Combine(baseDir, "Start-App.bat"), BuildArguments(null, args), baseDir, true, waitForExit);
            }

            if (File.Exists(devElectron) && File.Exists(devMainJs))
            {
                return Launch(devElectron, BuildArguments(desktopDir, args), baseDir, false, waitForExit);
            }

            if (File.Exists(webExe))
            {
                return Launch(webExe, BuildArguments(null, args), baseDir, true, waitForExit);
            }

            if (File.Exists(startBat))
            {
                return Launch(startBat, BuildArguments(null, args), baseDir, true, waitForExit);
            }

            string missingMessage =
                "\u672a\u627e\u5230\u82f1\u8bed\u7814\u4e60\u5ba4\u8fd0\u884c\u73af\u5883\u3002\n\n" +
                "\u8bf7\u786e\u8ba4\u5df2\u5b8c\u6574\u89e3\u538b\u538b\u7f29\u5305\uff0c\u4e14\u4ee5\u4e0b\u6587\u4ef6\u4e4b\u4e00\u4e0e\u672c\u7a0b\u5e8f\u4f4d\u4e8e\u540c\u4e00\u76ee\u5f55\uff1a\n" +
                "\u2022 desktop\\CET-Practice-App.exe\uff08\u684c\u9762\u5ba2\u6237\u7aef\uff09\n" +
                "\u2022 desktop\\node_modules\\electron\\dist\\electron.exe\uff08\u6e90\u7801\u5f00\u53d1\u7248\uff09\n" +
                "\u2022 CET-Practice.exe \u6216 Start.bat\uff08\u7f51\u9875\u6a21\u5f0f\uff09";
            MessageBox.Show(missingMessage, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "\u542f\u52a8\u82f1\u8bed\u7814\u4e60\u5ba4\u5931\u8d25\uff1a\n\n" + ex.Message,
                AppTitle,
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    private static int Launch(string fileName, string arguments, string workingDir, bool useShellExecute, bool waitForExit)
    {
        ProcessStartInfo psi = new ProcessStartInfo
        {
            FileName = fileName,
            Arguments = arguments,
            WorkingDirectory = workingDir,
            UseShellExecute = useShellExecute,
        };

        using (Process proc = Process.Start(psi))
        {
            if (proc != null && waitForExit)
            {
                proc.WaitForExit();
                return proc.ExitCode;
            }
        }
        return 0;
    }

    private static bool HasFlag(string[] args, string flag)
    {
        if (args == null) return false;
        for (int i = 0; i < args.Length; i++)
        {
            if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return false;
    }

    private static string BuildArguments(string firstArg, string[] extraArgs)
    {
        List<string> parts = new List<string>();
        if (!string.IsNullOrEmpty(firstArg))
        {
            parts.Add(QuoteArg(firstArg));
        }
        if (extraArgs != null)
        {
            for (int i = 0; i < extraArgs.Length; i++)
            {
                parts.Add(QuoteArg(extraArgs[i]));
            }
        }
        return string.Join(" ", parts.ToArray());
    }

    private static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg))
        {
            return "\"\"";
        }

        bool needsQuotes = false;
        for (int i = 0; i < arg.Length; i++)
        {
            char c = arg[i];
            if (char.IsWhiteSpace(c) || c == '"')
            {
                needsQuotes = true;
                break;
            }
        }
        if (!needsQuotes)
        {
            return arg;
        }

        StringBuilder sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        for (int i = 0; i < arg.Length; i++)
        {
            char c = arg[i];
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0)
                {
                    sb.Append('\\', backslashes);
                    backslashes = 0;
                }
                sb.Append(c);
            }
        }
        if (backslashes > 0)
        {
            sb.Append('\\', backslashes * 2);
        }
        sb.Append('"');
        return sb.ToString();
    }
}
