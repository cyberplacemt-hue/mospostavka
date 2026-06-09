@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

:: ============================================================
:: Build script for МосПоставка помогатор (Windows)
:: ============================================================
:: Usage:   build.bat
:: Requires: .venv with pyinstaller and all dependencies installed
:: Output:   dist\MosPostavka.exe
:: Copy:     для зауска программы\MosPostavka.exe
:: ============================================================

set "PROJECT_DIR=%~dp0"
cd /d "%PROJECT_DIR%"

set "VENV_PY=%PROJECT_DIR%.venv\Scripts\python.exe"
set "VENV_PI=%PROJECT_DIR%.venv\Scripts\pyinstaller.exe"
set "DIST_DIR=%PROJECT_DIR%dist"
set "BUILD_DIR=%PROJECT_DIR%build"
set "RELEASE_DIR=%PROJECT_DIR%для зауска программы"

:: --- Check virtual environment --------------------------------
if not exist "%VENV_PY%" (
    echo [ERROR] Python not found in .venv\Scripts\python.exe
    echo Please create venv and install requirements:
    echo   python -m venv .venv
    echo   .venv\Scripts\pip install -r requirements.txt pyinstaller
    pause
    exit /b 1
)

if not exist "%VENV_PI%" (
    echo [ERROR] pyinstaller not found. Installing...
    "%VENV_PY%" -m pip install pyinstaller
    if errorlevel 1 (
        echo [ERROR] Failed to install pyinstaller
        pause
        exit /b 1
    )
)

:: --- Clean previous builds ------------------------------------
echo [INFO] Cleaning previous builds...
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
if exist "%DIST_DIR%" rmdir /s /q "%DIST_DIR%"

:: --- Build ----------------------------------------------------
echo [INFO] Building MosPostavka.exe (onefile)...
"%VENV_PI%" --clean --noconfirm "%PROJECT_DIR%MosPostavka.spec"
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed
    pause
    exit /b 1
)

:: --- Verify output --------------------------------------------
set "EXE_PATH=%DIST_DIR%\MosPostavka.exe"
if not exist "%EXE_PATH%" (
    echo [ERROR] Output not found: %EXE_PATH%
    pause
    exit /b 1
)

for %%I in ("%EXE_PATH%") do set "SIZE=%%~zI"
echo [INFO] Build success: MosPostavka.exe (%SIZE% bytes)

:: --- Copy to release folder -----------------------------------
if not exist "%RELEASE_DIR%" mkdir "%RELEASE_DIR%"
copy /y "%EXE_PATH%" "%RELEASE_DIR%\MosPostavka.exe" >nul
echo [INFO] Copied to: %RELEASE_DIR%\MosPostavka.exe

:: --- Optional: build noconsole variant ------------------------
:: Uncomment next 3 lines to also build windowed (no CMD) version
:: echo [INFO] Building windowed variant (noconsole)...
:: "%VENV_PI%" --clean --noconfirm --noconsole --name MosPostavka_noconsole run_app.py
:: echo [INFO] Windowed build complete.

:: --- Build installer (if Inno Setup available) ----------------
set "ISCC="
for %%p in (
    "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
    "%ProgramFiles%\Inno Setup 6\ISCC.exe"
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
) do (
    if exist "%%~p" set "ISCC=%%~p"
)
:: Also check PATH
if "%ISCC%"=="" (
    for %%X in (iscc.exe) do (
        if not "%%~$PATH:X"=="" set "ISCC=%%~$PATH:X"
    )
)

if exist "%ISCC%" (
    echo [INFO] Building installer with Inno Setup...
    "%ISCC%" "%PROJECT_DIR%installer.iss"
    if errorlevel 1 (
        echo [WARN] Inno Setup compilation failed (non-critical)
    ) else (
        :: Copy the most recently built installer (filename follows version macro in .iss)
        for /f "delims=" %%f in ('dir /b /o-d "%DIST_DIR%\Setup_MosPostavka_*.exe" 2^>nul') do (
            copy /y "%DIST_DIR%\%%f" "%RELEASE_DIR%\%%f" >nul
            echo [INFO] Installer: %RELEASE_DIR%\%%f
            goto :installer_done
        )
        :installer_done
    )
) else (
    echo [WARN] Inno Setup not found. Skipping installer build.
    echo   Install Inno Setup 6+ to build Setup_MosPostavka_130.exe
)

:: --- Done -----------------------------------------------------
echo.
echo ==========================================
echo Build complete!
echo   Executable: %EXE_PATH%
echo   Release:    %RELEASE_DIR%\MosPostavka.exe
echo ==========================================
pause
