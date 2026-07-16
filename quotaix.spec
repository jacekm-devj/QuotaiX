# -*- mode: python ; coding: utf-8 -*-
# Build: pyinstaller quotaix.spec
# Wynik: dist/QuotaiX.exe (onefile, bez konsoli)

a = Analysis(
    ["run_quotaix.py"],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=["win32gui", "win32con", "win32api"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Nieużywane, ciężkie moduły Qt — mniejszy plik wynikowy.
        "PySide6.QtNetwork",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtPdf",
        "tkinter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="QuotaiX",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX zwiększa liczbę false-positive antywirusów
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
