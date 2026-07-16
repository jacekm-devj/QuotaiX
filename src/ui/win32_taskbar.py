"""Integracja win32 z paskiem zadań Windows.

Odpowiada za:
* DPI-awareness procesu (per-monitor) — wołane PRZED startem Qt,
* znalezienie paska zadań (``Shell_TrayWnd`` na monitorze głównym,
  ``Shell_SecondaryTrayWnd`` na pozostałych) i jego prostokąta,
* znalezienie wolnego miejsca na pasku (między listą okien a zegarem),
* style okna widgetu: ``WS_EX_TOOLWINDOW`` (poza Alt+Tab) i
  ``WS_EX_NOACTIVATE`` (nie kradnie fokusu),
* opcjonalne osadzenie widgetu w pasku przez ``SetParent`` (flaga
  ``attach_to_taskbar`` w settings; zalecane tylko na Win10),
* wykrycie restartu ``explorer.exe`` (uchwyt paska przestaje istnieć).

Moduł importuje się bezpiecznie na innych systemach (funkcje zwracają
None/noop) — dzięki temu logika i testy działają na macOS/Linux w dev.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes

    import win32con
    import win32gui
else:  # pragma: no cover - gałąź dev na nie-Windows
    ctypes = None  # type: ignore[assignment]
    win32con = None  # type: ignore[assignment]
    win32gui = None  # type: ignore[assignment]

#: komunikat Windows o zmianie rozdzielczości / układu monitorów
WM_DISPLAYCHANGE = 0x007E


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


@dataclass(frozen=True)
class TaskbarInfo:
    """Jeden pasek zadań (główny albo na dodatkowym monitorze)."""

    hwnd: int
    rect: Rect
    is_primary: bool

    @property
    def is_horizontal(self) -> bool:
        return self.rect.width >= self.rect.height


def ensure_dpi_awareness() -> None:
    """Ustawia per-monitor DPI awareness. Wołać PRZED utworzeniem QApplication.

    Qt 6 sam ustawia Per-Monitor V2, ale jawne wywołanie gwarantuje poprawne
    prostokąty z win32 API także gdyby Qt zmienił domyślne zachowanie.
    Gdy proces ma już ustawioną świadomość DPI, wywołanie jest ignorowane
    (E_ACCESSDENIED) — to oczekiwane.
    """
    if not IS_WINDOWS:
        return
    try:
        PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
    except OSError:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            log.warning("nie udało się ustawić DPI awareness")


def _window_rect(hwnd: int) -> Rect | None:
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    except win32gui.error:
        return None
    return Rect(left, top, right, bottom)


def find_taskbars() -> list[TaskbarInfo]:
    """Wszystkie paski zadań: główny + paski dodatkowych monitorów."""
    if not IS_WINDOWS:
        return []
    taskbars: list[TaskbarInfo] = []

    primary = win32gui.FindWindow("Shell_TrayWnd", None)
    if primary:
        rect = _window_rect(primary)
        if rect is not None:
            taskbars.append(TaskbarInfo(hwnd=primary, rect=rect, is_primary=True))

    secondary = 0
    while True:
        secondary = win32gui.FindWindowEx(0, secondary, "Shell_SecondaryTrayWnd", None)
        if not secondary:
            break
        rect = _window_rect(secondary)
        if rect is not None:
            taskbars.append(TaskbarInfo(hwnd=secondary, rect=rect, is_primary=False))

    return taskbars


def primary_taskbar() -> TaskbarInfo | None:
    for taskbar in find_taskbars():
        if taskbar.is_primary:
            return taskbar
    return None


def taskbar_for_monitor(monitor_index: int) -> TaskbarInfo | None:
    """Pasek zadań monitora o podanym indeksie (0 = główny)."""
    taskbars = find_taskbars()
    if not taskbars:
        return None
    if monitor_index <= 0:
        return next((t for t in taskbars if t.is_primary), taskbars[0])
    secondaries = [t for t in taskbars if not t.is_primary]
    if 0 < monitor_index <= len(secondaries):
        return secondaries[monitor_index - 1]
    return next((t for t in taskbars if t.is_primary), taskbars[0])


def tray_notify_rect(taskbar_hwnd: int) -> Rect | None:
    """Prostokąt obszaru powiadomień (zegar + ikony) danego paska."""
    if not IS_WINDOWS:
        return None
    child = win32gui.FindWindowEx(taskbar_hwnd, 0, "TrayNotifyWnd", None)
    if not child:
        return None
    return _window_rect(child)


def default_widget_position(
    taskbar: TaskbarInfo, widget_width: int, widget_height: int, margin: int = 8
) -> tuple[int, int]:
    """Domyślna pozycja widgetu: na pasku, tuż na lewo od obszaru powiadomień
    (tam zwykle jest wolne miejsce), wycentrowany w pionie.

    Dla paska pionowego — nad dolną krawędzią paska.
    """
    rect = taskbar.rect
    if taskbar.is_horizontal:
        notify = tray_notify_rect(taskbar.hwnd)
        right_edge = notify.left if notify is not None else rect.right - 200
        x = right_edge - margin - widget_width
        y = rect.top + max(0, (rect.height - widget_height) // 2)
    else:
        x = rect.left + max(0, (rect.width - widget_width) // 2)
        y = rect.bottom - margin - widget_height - 200
    return x, y


def is_window_alive(hwnd: int) -> bool:
    """Czy uchwyt okna wciąż istnieje (False po restarcie explorer.exe)."""
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(win32gui.IsWindow(hwnd))


def apply_tool_window_style(hwnd: int) -> None:
    """WS_EX_TOOLWINDOW (poza Alt+Tab) + WS_EX_NOACTIVATE (nie kradnie fokusu)."""
    if not IS_WINDOWS or not hwnd:
        return
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    style |= win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE
    style &= ~win32con.WS_EX_APPWINDOW
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)


def make_topmost(hwnd: int) -> None:
    """Wymusza pozycję nad paskiem zadań (tryb overlay)."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOPMOST,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
    except win32gui.error:
        log.debug("SetWindowPos TOPMOST nieudane", exc_info=True)


def attach_to_taskbar(widget_hwnd: int, taskbar_hwnd: int) -> bool:
    """Osadza widget w Shell_TrayWnd przez SetParent (tryb eksperymentalny,
    flaga ``attach_to_taskbar``; działa dobrze na Win10, na Win11 zostaw
    overlay). Zwraca True przy sukcesie."""
    if not IS_WINDOWS or not widget_hwnd or not taskbar_hwnd:
        return False
    try:
        win32gui.SetParent(widget_hwnd, taskbar_hwnd)
        return True
    except win32gui.error:
        log.warning("SetParent do paska zadań nieudany — zostaję przy overlay")
        return False


def detach_from_taskbar(widget_hwnd: int) -> None:
    if not IS_WINDOWS or not widget_hwnd:
        return
    try:
        win32gui.SetParent(widget_hwnd, 0)
    except win32gui.error:
        log.debug("SetParent(NULL) nieudane", exc_info=True)


def screen_to_taskbar_client(taskbar_hwnd: int, x: int, y: int) -> tuple[int, int]:
    """Przelicza współrzędne ekranowe na klienckie paska (dla trybu SetParent)."""
    if not IS_WINDOWS:
        return x, y
    try:
        return win32gui.ScreenToClient(taskbar_hwnd, (x, y))
    except win32gui.error:
        return x, y
