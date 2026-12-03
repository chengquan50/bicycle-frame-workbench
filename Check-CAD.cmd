@echo off
setlocal
chcp 65001 >nul
set "frame_report=%TEMP%\FrameWorkbench-CAD-%RANDOM%-%RANDOM%.txt"
start "" /b /wait "%~dp0FrameWorkbench.exe" --diagnose "%frame_report%"
set "frame_check_status=%errorlevel%"
if exist "%frame_report%" type "%frame_report%"
if exist "%frame_report%" del /q "%frame_report%"
if "%frame_check_status%"=="2" echo FreeCAD Python could not be found. Install FreeCAD 1.1 x64, then start FrameWorkbench.exe to select pythonw.exe inside its bin folder.
if /i not "%~1"=="--no-pause" pause
exit /b %frame_check_status%
