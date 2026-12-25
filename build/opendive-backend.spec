# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec to bundle the OpenDive Python backend into opendive-backend.exe."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
BACKEND_DIR = ROOT / "backend"

datas = []
binaries = []
hiddenimports = [
    "config",
    "screen_stream",
    "audio_engine",
    "desktop_control",
    "safety",
    "tools",
    "gemini_live",
    "server",
    "wake_word",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "mss.windows",
    "pyperclip",
    "pyautogui",
    "dotenv",
]

for pkg in ("google.genai", "sounddevice", "_sounddevice_data", "websockets", "pydantic"):
    try:
        p_datas, p_bins, p_hidden = collect_all(pkg)
        datas += p_datas
        binaries += p_bins
        hiddenimports += p_hidden
    except Exception:
        pass

hiddenimports += collect_submodules("pynput")

a = Analysis(
    [str(BACKEND_DIR / "main.py")],
    pathex=[str(BACKEND_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="aboodi-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # Hide console window on Windows
    disable_windowed_traceback=False,
    icon=str(ROOT / "electron" / "build" / "icon.ico"),
)
