@echo off
chcp 65001 >nul
if not exist "backend\.venv" (
    echo First-time setup required. Running setup.bat...
    call setup.bat
)
if not exist "electron\node_modules" (
    echo Installing Electron dependencies...
    pushd electron
    call npm install
    popd
)

echo Starting OpenDive (Press Ctrl+Space to show/hide)...
pushd electron
call npm start
popd
