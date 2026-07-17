"""Start with Windows — an entry under the HKCU\\...\\Run registry key.

Best-effort: failures are logged and returned as False, never crashing the
UI. On systems other than Windows the functions are no-ops.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "QuotaiX"


def _launch_command() -> str:
    """Return the launch command: the PyInstaller exe, or pythonw -m src.main."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    # Running from source: pythonw (no console window) plus the launcher,
    # which sets up sys.path itself — works from any working directory.
    interpreter = Path(sys.executable)
    pythonw = interpreter.with_name("pythonw.exe")
    if pythonw.exists():
        interpreter = pythonw
    launcher = Path(__file__).resolve().parents[2] / "run_quotaix.py"
    return f'"{interpreter}" "{launcher}"'


def set_autostart(enabled: bool) -> bool:
    """Enable/disable autostart. Return True when the operation succeeded."""
    if sys.platform != "win32":
        log.info("autostart skipped — not Windows")
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _launch_command())
            else:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError as error:
        log.warning("changing autostart failed: %s", error)
        return False


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
        return True
    except OSError:
        return False
