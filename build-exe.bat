@echo off
chcp 65001 >nul
echo ========================================================
echo   OpenDive Standalone Windows .exe Builder
echo   Outputs: dist\OpenDive.exe (Portable)
echo            dist\OpenDive-1.0.0-Setup.exe (Installer)
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.11+ is required to build the .exe.
    echo Download: https://www.python.org/downloads/
    pause
    exit /b 1
)

where node >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Node.js 20+ is required to build the .exe.
    echo Download: https://nodejs.org/
    pause
    exit /b 1
)

echo [1/4] Preparing Python build environment...
if not exist "backend\.venv" (
    python -m venv backend\.venv
)
call backend\.venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r backend\requirements.txt pyinstaller
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install Python dependencies / PyInstaller.
    pause
    exit /b 1
)

echo [2/4] Bundling Python backend into opendive-backend.exe...
if exist "electron\resources\backend" rmdir /s /q "electron\resources\backend"
mkdir "electron\resources\backend"
pyinstaller --clean --noconfirm --distpath "electron\resources\backend" --workpath "build\pyi_work" build\opendive-backend.spec
if %errorlevel% neq 0 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo [3/4] Installing Electron & electron-builder dependencies...
pushd electron
call npm install
if %errorlevel% neq 0 (
    popd
    echo [ERROR] npm install failed.
    pause
    exit /b 1
)

echo [4/4] Building OpenDive.exe (Installer + Portable)...
call npm run dist:win
if %errorlevel% neq 0 (
    popd
    echo [ERROR] electron-builder failed.
    pause
    exit /b 1
)
popd

echo.
echo ========================================================
echo   [DONE] Build complete! Check the "dist" folder:
echo     - dist\OpenDive.exe              (Single Portable EXE)
echo     - dist\OpenDive-1.0.0-Setup.exe  (Windows Installer)
echo ========================================================
explorer dist
pause
