@echo off
setlocal
cd /d "%~dp0"
where py.exe >nul 2>&1
if errorlevel 1 (set "recorder_python=python") else (set "recorder_python=py -3")
%recorder_python% -X utf8 -B -c "import sys, struct, subprocess, tkinter; (sys.version_info >= (3, 10) and struct.calcsize('P') == 8) or sys.exit(1); subprocess.Popen([sys.executable, '-X', 'utf8', '-B', sys.argv[1]], creationflags=subprocess.CREATE_NO_WINDOW)" "%~dp0scripts\recorder_home.py"
if not errorlevel 1 exit /b 0
echo Desktop Select requires 64-bit Python 3.10 or later with Tkinter.
pause
exit /b 1
