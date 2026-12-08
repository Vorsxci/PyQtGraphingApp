@echo off
rem Builds dist\PubliGraphSuite\PubliGraphSuite.exe. Double-click this file, or run
rem "build_exe.bat onefile" for a single self-contained dist\PubliGraphSuite.exe.
setlocal
cd /d "%~dp0"

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv ...
    %PY% -m venv .venv || goto :fail
)

echo Installing dependencies and PyInstaller ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller || goto :fail

if /i "%~1"=="onefile" (set "GRAPHSUITE_ONEFILE=1") else (set "GRAPHSUITE_ONEFILE=")

echo Building ...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean packaging\graphsuite.spec || goto :fail

echo.
if defined GRAPHSUITE_ONEFILE (
    echo Done: %CD%\dist\PubliGraphSuite.exe
) else (
    echo Done: %CD%\dist\PubliGraphSuite\PubliGraphSuite.exe
)
echo Right-click the exe to pin it to the taskbar or create a shortcut.
if "%~1"=="" pause
exit /b 0

:fail
echo.
echo Build failed. See the messages above.
if "%~1"=="" pause
exit /b 1
