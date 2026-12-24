@echo off
chcp 65001 >nul
echo ============================================
echo   OpenDive Windows Setup (Gemini Live API)
echo ============================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.11+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

where node >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Node.js is not installed or not in PATH.
    echo Please install Node.js 20+ from https://nodejs.org/
    pause
    exit /b 1
)

echo [1/4] Creating Python virtual environment...
if not exist "backend\.venv" (
    python -m venv backend\.venv
)

echo [2/4] Installing Python dependencies...
call backend\.venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
)

echo [3/4] Installing Electron dependencies...
pushd electron
call npm install
if %errorlevel% neq 0 (
    popd
    echo [ERROR] Failed to install Electron dependencies.
    pause
    exit /b 1
)
popd

echo [4/4] Checking .env file...
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Created .env from .env.example (you can also enter your key in Settings).
)

echo.
echo [DONE] OpenDive is ready! Run run.bat to start.
pause
