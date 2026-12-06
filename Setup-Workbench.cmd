@echo off
setlocal
pushd "%~dp0" || exit /b 1
echo [1/2] Checking the local CAD environment...
call Check-CAD.cmd --no-pause
if errorlevel 1 goto :failed
echo [2/2] Installing the project-local assistant runtimes...
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules;%PSModulePath%"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-harness.ps1"
if errorlevel 1 goto :failed
echo Ready. Open FrameWorkbench.exe, then open Connection Settings to enter your own API key.
popd
if /i not "%~1"=="--no-pause" pause
exit /b 0
:failed
echo Setup did not finish. Resolve the issue reported above and run Setup-Workbench.cmd again.
popd
if /i not "%~1"=="--no-pause" pause
exit /b 1
