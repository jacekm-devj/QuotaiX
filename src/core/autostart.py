"""Autostart z Windows — wpis w kluczu rejestru HKCU\\...\\Run.

Best-effort: porażka jest logowana i zwracana jako False, nigdy nie
crashuje UI. Na systemach innych niż Windows funkcje są no-op.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "QuotaiX"


def _launch_command() -> str:
    """Polecenie startowe: exe z PyInstallera albo pythonw -m src.main."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    # Uruchomienie ze źródeł: pythonw (bez okna konsoli) + launcher, który
    # sam ustawia sys.path — działa z dowolnego katalogu roboczego.
    interpreter = Path(sys.executable)
    pythonw = interpreter.with_name("pythonw.exe")
    if pythonw.exists():
        interpreter = pythonw
    launcher = Path(__file__).resolve().parents[2] / "run_quotaix.py"
    return f'"{interpreter}" "{launcher}"'


def set_autostart(enabled: bool) -> bool:
    """Włącza/wyłącza autostart. Zwraca True gdy operacja się powiodła."""
    if sys.platform != "win32":
        log.info("autostart pomijany — to nie Windows")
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
        log.warning("zmiana autostartu nieudana: %s", error)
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
