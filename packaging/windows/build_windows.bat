@echo off
setlocal
set "WIN_DIR=%~dp0"
for %%I in ("%WIN_DIR%..\..") do set "ROOT_DIR=%%~fI"
set "VENV_DIR=%ROOT_DIR%\.build_venv"
set "PYTHON_EXE="

REM Find Python 3 executable (skipping WindowsApps stub)
for /f "delims=" %%D in ('dir /b /ad /o-n "%LOCALAPPDATA%\Programs\Python\Python3*" 2^>nul') do (
    if not defined PYTHON_EXE if exist "%LOCALAPPDATA%\Programs\Python\%%D\python.exe" (
        set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\%%D\python.exe"
    )
)
if not defined PYTHON_EXE (
    for /f "delims=" %%P in ('where python.exe 2^>nul') do (
        if not defined PYTHON_EXE (
            echo %%P | findstr /i "WindowsApps" >nul
            if errorlevel 1 set "PYTHON_EXE=%%P"
        )
    )
)
if not defined PYTHON_EXE (
    echo ERROR: Could not find Python 3.10+.
    exit /b 1
)

echo [1/4] Preparing build virtual environment...
if not exist "%VENV_DIR%\Scripts\python.exe" (
    "%PYTHON_EXE%" -m venv "%VENV_DIR%"
    if errorlevel 1 exit /b 1
)
"%VENV_DIR%\Scripts\python.exe" -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    "%VENV_DIR%\Scripts\python.exe" -m pip install --upgrade pip pyinstaller
    if errorlevel 1 exit /b 1
)

echo [2/4] Generating application icons...
"%VENV_DIR%\Scripts\python.exe" "%ROOT_DIR%\packaging\generate_assets.py"
if errorlevel 1 exit /b 1

echo [3/4] Building BetterClip.exe with PyInstaller...
pushd "%ROOT_DIR%"
"%VENV_DIR%\Scripts\pyinstaller.exe" --noconfirm --clean "%ROOT_DIR%\packaging\windows\betterclip.spec"
set "PYI_RC=%errorlevel%"
popd
if not "%PYI_RC%"=="0" exit /b %PYI_RC%

echo [4/4] Compiling Windows installer with Inno Setup...
set "ISCC_EXE="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC_EXE if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC_EXE if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC_EXE (
    for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do (
        if not defined ISCC_EXE set "ISCC_EXE=%%I"
    )
)

if not defined ISCC_EXE (
    echo WARNING: Inno Setup 6 ^(ISCC.exe^) not found.
    echo Install it with: winget install JRSoftware.InnoSetup
    echo Portable app bundle is ready at: %ROOT_DIR%\dist\BetterClip\BetterClip.exe
    exit /b 0
)

"%ISCC_EXE%" "%ROOT_DIR%\packaging\windows\BetterClip.iss"
if errorlevel 1 exit /b 1

echo.
echo SUCCESS! Windows installer built at:
echo   %ROOT_DIR%\dist\BetterClip-1.0.0-Windows-Setup.exe
exit /b 0
