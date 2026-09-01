"""Win32 integration with the Windows taskbar.

Responsible for:
* per-monitor DPI awareness of the process — called BEFORE Qt starts,
* locating the taskbar (``Shell_TrayWnd`` on the primary monitor,
  ``Shell_SecondaryTrayWnd`` on the others) and its rectangle,
* identifying the monitor a taskbar sits on, so the caller can pair it with
  the matching ``QScreen`` and convert coordinates,
* finding free space on the taskbar (between the window list and the clock),
* widget window styles: ``WS_EX_TOOLWINDOW`` (out of Alt+Tab) and
  ``WS_EX_NOACTIVATE`` (does not steal focus),
* optionally embedding the widget in the taskbar via ``SetParent`` (the
  ``attach_to_taskbar`` setting; recommended on Win10 only),
* detecting an ``explorer.exe`` restart (the taskbar handle stops existing).

The module imports safely on other systems (functions return None/no-op) —
which keeps the logic and the tests runnable on macOS/Linux during dev.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    import ctypes.wintypes

    import win32con
    import win32gui

    class _MonitorInfoEx(ctypes.Structure):
        """MONITORINFOEXW — adds ``szDevice`` to MONITORINFO.

        ``szDevice`` is the ``\\\\.\\DISPLAY<n>`` name that ``QScreen.name()``
        also reports, which is what lets a taskbar be matched to its QScreen.
        """

        _fields_ = [
            ("cbSize", ctypes.wintypes.DWORD),
            ("rcMonitor", ctypes.wintypes.RECT),
            ("rcWork", ctypes.wintypes.RECT),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szDevice", ctypes.c_wchar * 32),
        ]

else:  # pragma: no cover - dev branch on non-Windows
    ctypes = None  # type: ignore[assignment]
    win32con = None  # type: ignore[assignment]
    win32gui = None  # type: ignore[assignment]

#: Windows message about a resolution / monitor layout change
WM_DISPLAYCHANGE = 0x007E
#: Sent when the window moves to a monitor with a different scaling factor.
WM_DPICHANGED = 0x02E0

_MONITOR_DEFAULTTONEAREST = 2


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
    """A single taskbar (primary, or one on a secondary monitor)."""

    hwnd: int
    rect: Rect
    is_primary: bool

    @property
    def is_horizontal(self) -> bool:
        return self.rect.width >= self.rect.height


@dataclass(frozen=True)
class MonitorInfo:
    """A physical monitor, named the way Qt names it."""

    #: ``\\.\DISPLAY<n>`` — matches ``QScreen.name()`` on Windows.
    device: str
    #: The monitor's rectangle in device pixels.
    rect: Rect


def ensure_dpi_awareness() -> None:
    """Set per-monitor DPI awareness. Call BEFORE creating the QApplication.

    Qt 6 sets Per-Monitor V2 itself, but calling this explicitly guarantees
    correct rectangles from the win32 API even if Qt were to change its
    default behaviour. When the process already has DPI awareness set, the
    call is ignored (E_ACCESSDENIED) — that is expected.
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
            log.warning("could not set DPI awareness")


def _window_rect(hwnd: int) -> Rect | None:
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    except win32gui.error:
        return None
    return Rect(left, top, right, bottom)


def find_taskbars() -> list[TaskbarInfo]:
    """Return all taskbars: the primary one plus secondary monitors' bars."""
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
    """Return the taskbar of the monitor at the given index (0 = primary)."""
    taskbars = find_taskbars()
    if not taskbars:
        return None
    if monitor_index <= 0:
        return next((t for t in taskbars if t.is_primary), taskbars[0])
    secondaries = [t for t in taskbars if not t.is_primary]
    if 0 < monitor_index <= len(secondaries):
        return secondaries[monitor_index - 1]
    return next((t for t in taskbars if t.is_primary), taskbars[0])


def monitor_for_window(hwnd: int) -> MonitorInfo | None:
    """Return the monitor a window sits on: its device name and device-pixel rect.

    Everything win32 reports here is in device pixels. Qt positions windows in
    device-independent ones, so a caller that wants to place a Qt window over a
    win32 rectangle needs both this rectangle and the QScreen of the same name
    to work out the scale between the two.
    """
    if not IS_WINDOWS or not hwnd:
        return None
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = ctypes.c_void_p
    user32.MonitorFromWindow.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.DWORD]
    monitor = user32.MonitorFromWindow(
        ctypes.wintypes.HWND(hwnd), _MONITOR_DEFAULTTONEAREST
    )
    if not monitor:
        return None
    info = _MonitorInfoEx()
    info.cbSize = ctypes.sizeof(_MonitorInfoEx)
    user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    area = info.rcMonitor
    return MonitorInfo(
        device=info.szDevice,
        rect=Rect(area.left, area.top, area.right, area.bottom),
    )


def tray_notify_rect(taskbar_hwnd: int) -> Rect | None:
    """Return the notification area rectangle (clock + icons) of a taskbar."""
    if not IS_WINDOWS:
        return None
    child = win32gui.FindWindowEx(taskbar_hwnd, 0, "TrayNotifyWnd", None)
    if not child:
        return None
    return _window_rect(child)


def default_widget_position(
    taskbar: TaskbarInfo, widget_width: int, widget_height: int, margin: int = 8
) -> tuple[int, int]:
    """Return the widget's default position: on the taskbar, just left of the
    notification area (usually free space), vertically centred.

    For a vertical taskbar — above the bar's bottom edge.

    Every number here is a device pixel, on both sides: it is the taskbar's own
    coordinate system. Callers placing a Qt window convert the result.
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
    """Return whether the window handle still exists (False after an explorer.exe restart)."""
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(win32gui.IsWindow(hwnd))


def apply_tool_window_style(hwnd: int) -> None:
    """WS_EX_TOOLWINDOW (out of Alt+Tab) + WS_EX_NOACTIVATE (does not steal focus)."""
    if not IS_WINDOWS or not hwnd:
        return
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    style |= win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE
    style &= ~win32con.WS_EX_APPWINDOW
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)


def make_topmost(hwnd: int) -> None:
    """Force the window above the taskbar (overlay mode)."""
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
        log.debug("SetWindowPos TOPMOST failed", exc_info=True)


def attach_to_taskbar(widget_hwnd: int, taskbar_hwnd: int) -> bool:
    """Embed the widget in Shell_TrayWnd via SetParent (experimental mode, the
    ``attach_to_taskbar`` setting; works well on Win10, on Win11 stay with the
    overlay). Return True on success."""
    if not IS_WINDOWS or not widget_hwnd or not taskbar_hwnd:
        return False
    try:
        win32gui.SetParent(widget_hwnd, taskbar_hwnd)
        return True
    except win32gui.error:
        log.warning("SetParent to the taskbar failed — staying with the overlay")
        return False


def detach_from_taskbar(widget_hwnd: int) -> None:
    if not IS_WINDOWS or not widget_hwnd:
        return
    try:
        win32gui.SetParent(widget_hwnd, 0)
    except win32gui.error:
        log.debug("SetParent(NULL) failed", exc_info=True)


def screen_to_taskbar_client(taskbar_hwnd: int, x: int, y: int) -> tuple[int, int]:
    """Convert screen coordinates to the taskbar's client ones (for SetParent mode)."""
    if not IS_WINDOWS:
        return x, y
    try:
        return win32gui.ScreenToClient(taskbar_hwnd, (x, y))
    except win32gui.error:
        return x, y
