using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class FrameWorkbench
{
    private static bool IsFreeCadPython(string path)
    {
        if (!File.Exists(path)) return false;
        string name = Path.GetFileName(path);
        if (!name.Equals("pythonw.exe", StringComparison.OrdinalIgnoreCase) &&
            !name.Equals("python.exe", StringComparison.OrdinalIgnoreCase)) return false;
        string bin = Path.GetDirectoryName(path);
        return File.Exists(Path.Combine(bin, "FreeCAD.pyd")) ||
               File.Exists(Path.Combine(bin, "..", "lib", "FreeCAD.pyd"));
    }

    private static void AddFreeCad(List<string> paths, string folder)
    {
        if (String.IsNullOrWhiteSpace(folder) || !Directory.Exists(folder)) return;
        paths.Add(Path.Combine(folder, "bin", "pythonw.exe"));
        try
        {
            string[] dirs = Directory.GetDirectories(folder, "FreeCAD*");
            Array.Sort(dirs, StringComparer.OrdinalIgnoreCase);
            for (int i = dirs.Length - 1; i >= 0; i--)
                paths.Add(Path.Combine(dirs[i], "bin", "pythonw.exe"));
        }
        catch (UnauthorizedAccessException) { }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        string app = AppDomain.CurrentDomain.BaseDirectory;
        bool check = args.Length == 1 && args[0] == "--check-runtime";
        bool doctor = args.Length >= 1 && args.Length <= 2 && args[0] == "--diagnose";
        string setting = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                      "FrameWorkbench", "freecad-python.txt");
        var paths = new List<string>();
        string custom = Environment.GetEnvironmentVariable("FREECAD_PYTHON");
        if (!String.IsNullOrWhiteSpace(custom)) paths.Add(custom.Trim().Trim('"'));
        try
        {
            if (File.Exists(setting)) paths.Add(File.ReadAllText(setting).Trim());
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        AddFreeCad(paths, Path.Combine(app, "FreeCAD"));
        AddFreeCad(paths, Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs"));
        AddFreeCad(paths, Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles));
        foreach (var disk in DriveInfo.GetDrives())
        {
            if (disk.DriveType != DriveType.Fixed || !disk.IsReady) continue;
            string root = disk.RootDirectory.FullName;
            AddFreeCad(paths, Path.Combine(root, "Users", Environment.UserName, "AppData", "Local", "Programs"));
            AddFreeCad(paths, Path.Combine(root, "Program Files"));
        }
        string path = paths.Find(IsFreeCadPython);
        if (path == null && !check && !doctor)
        {
            using (var picker = new OpenFileDialog())
            {
                picker.Title = "选择 FreeCAD 安装目录 bin 中的 pythonw.exe（请先安装 Windows 64 位 FreeCAD 1.1）";
                picker.Filter = "FreeCAD Python|pythonw.exe;python.exe";
                if (picker.ShowDialog() == DialogResult.OK && IsFreeCadPython(picker.FileName))
                {
                    path = picker.FileName;
                    try
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(setting));
                        File.WriteAllText(setting, path);
                    }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }
        if (path != null)
        {
            try
            {
                if (check) return;
                string script = Path.Combine(app, doctor ? "frame_cad_doctor.py" : "frame_app.py");
                if (!File.Exists(script)) throw new FileNotFoundException("请先解压整个工作台压缩包。", script);
                string exe = doctor ? Path.Combine(Path.GetDirectoryName(path), "python.exe") : path;
                string parameters = "-X utf8 \"" + script + "\"";
                if (doctor && args.Length == 2) parameters += " \"" + Path.GetFullPath(args[1]) + "\"";
                var info = new ProcessStartInfo(exe, parameters);
                info.WorkingDirectory = app;
                info.UseShellExecute = false;
                info.CreateNoWindow = !doctor || args.Length == 2;
                using (Process process = Process.Start(info))
                {
                    if (doctor)
                    {
                        process.WaitForExit();
                        Environment.ExitCode = process.ExitCode;
                    }
                }
                return;
            }
            catch (Exception ex)
            {
                if (doctor) Console.Error.WriteLine(ex.Message);
                else MessageBox.Show(ex.Message, "车架建模工作台", MessageBoxButtons.OK, MessageBoxIcon.Error);
                Environment.ExitCode=1;
                return;
            }
        }
        Environment.ExitCode=2;
        if (check || doctor) return;
        MessageBox.Show("未找到 FreeCAD 自带的 Python。请安装 Windows 版 FreeCAD 1.1，或将 FREECAD_PYTHON 环境变量设置为其 bin 文件夹内 pythonw.exe 的完整路径。","车架建模工作台",MessageBoxButtons.OK,MessageBoxIcon.Information);
    }
}
