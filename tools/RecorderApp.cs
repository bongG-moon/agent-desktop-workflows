using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class RecorderApp
{
    [STAThread]
    private static int Main()
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(folder, "runtime");
        var start = new ProcessStartInfo {
            FileName = Path.Combine(runtime, "python.exe"),
            WorkingDirectory = folder,
            Arguments = "-X utf8 -B desktop-select\\scripts\\recorder_home.py",
            UseShellExecute = false,
            CreateNoWindow = true
        };
        start.EnvironmentVariables["DESKTOP_SELECT_STANDALONE"] = "1";
        start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, @"tcl\tcl8.6");
        start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, @"tcl\tk8.6");
        try {
            using (Process recorder = Process.Start(start)) {
                recorder.WaitForExit();
                if (recorder.ExitCode == 0) return 0;
                ShowError("녹화 관리 창이 종료되었습니다. 오류 번호 " + recorder.ExitCode);
                return recorder.ExitCode;
            }
        } catch (Exception error) {
            ShowError("프로그램을 열 수 없습니다. Windows ZIP 전체를 같은 폴더에 풀어 주세요.\n\n" + error.Message);
            return 1;
        }
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, "Desktop Select", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
