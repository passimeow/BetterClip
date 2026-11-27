@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "PYTHONW="

REM 1. Prefer pythonw installed under LocalAppData\Programs\Python (avoids Microsoft Store stub)
for /f "delims=" %%D in ('dir /b /ad /o-n "%LOCALAPPDATA%\Programs\Python\Python3*" 2^>nul') do (
    if not defined PYTHONW if exist "%LOCALAPPDATA%\Programs\Python\%%D\pythonw.exe" (
        set "PYTHONW=%LOCALAPPDATA%\Programs\Python\%%D\pythonw.exe"
    )
)

REM 2. Check pythonw on PATH (skipping WindowsApps stub)
if not defined PYTHONW (
    for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do (
        if not defined PYTHONW (
            echo %%P | findstr /i "WindowsApps" >nul
            if errorlevel 1 set "PYTHONW=%%P"
        )
    )
)

REM 3. Fallback to Python Launcher (pyw)
if not defined PYTHONW (
    for /f "delims=" %%P in ('where pyw.exe 2^>nul') do (
        if not defined PYTHONW set "PYTHONW=%%P"
    )
)

if not defined PYTHONW (
    echo Could not find Python 3 ^(pythonw.exe^). Please install Python 3.10+ from python.org.
    pause
    exit /b 1
)

if "%~1"=="" (
    start "" /D "%SCRIPT_DIR%" "%PYTHONW%" "%SCRIPT_DIR%run_betterclip.pyw" --show
) else (
    start "" /D "%SCRIPT_DIR%" "%PYTHONW%" "%SCRIPT_DIR%run_betterclip.pyw" %*
)
exit /b 0
