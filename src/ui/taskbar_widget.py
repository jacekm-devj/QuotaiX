"""Widget window above the taskbar: 5h/7d bars per provider + countdowns.

Primary approach: **overlay** — a frameless topmost window positioned over
the taskbar. Behind the ``attach_to_taskbar`` setting: embedding in
``Shell_TrayWnd`` via SetParent (Win10).

Resilience (SPEC stage 3):
* ``WM_DISPLAYCHANGE`` (nativeEvent) — a resolution/monitor change
  repositions the widget,
* a QTimer watchdog detects an ``explorer.exe`` restart (the taskbar handle
  disappears) and re-attaches the widget,
* mouse dragging, saving the position to settings.
"""

from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QMenu, QWidget

from ..core.settings import Settings
from ..providers import NoCredentialsError, ProviderError, UsageSnapshot, UsageWindow
from . import theme, win32_taskbar

log = logging.getLogger(__name__)

PROVIDER_ORDER = ("claude", "codex")
PROVIDER_LABELS = {"claude": "CC", "codex": "CX"}

# Logical dimensions (Qt scales them by the monitor's DPI).
ROW_HEIGHT = 15
PADDING = 5
LABEL_WIDTH = 22
BAR_WIDTH = 64
BAR_HEIGHT = 7
TEXT_WIDTH = 86
BLOCK_SPACING = 14
WATCHDOG_INTERVAL_MS = 5000


class TaskbarWidget(QWidget):
    """Compact limits bar, designed to fit the taskbar's height."""

    def __init__(
        self,
        menu: QMenu,
        settings: Settings,
        on_position_changed: Callable[[int, int], None],
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._menu = menu
        self._settings = settings
        self._on_position_changed = on_position_changed
        self._snapshots: dict[str, UsageSnapshot] = {}
        self._errors: dict[str, ProviderError] = {}
        self._sessions_count: int | None = None  # stage 6
        self._drag_offset: QPoint | None = None
        self._dragged = False
        self._taskbar_hwnd = 0
        self._attached = False

        self._apply_size()

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()

    # -- size / position ---------------------------------------------------

    def _enabled_providers(self) -> list[str]:
        enabled = []
        if self._settings.claude_enabled:
            enabled.append("claude")
        if self._settings.codex_enabled:
            enabled.append("codex")
        return enabled

    def _block_width(self) -> int:
        return LABEL_WIDTH + 4 + BAR_WIDTH + 4 + TEXT_WIDTH

    def _apply_size(self) -> None:
        blocks = max(1, len(self._enabled_providers()))
        width = PADDING * 2 + blocks * self._block_width() + (blocks - 1) * BLOCK_SPACING
        if self._sessions_count is not None and self._settings.show_sessions:
            width += 30
        height = PADDING * 2 + 2 * ROW_HEIGHT
        self.setFixedSize(width, height)

    def apply_window_integration(self) -> None:
        """Win32 styles + positioning. Call after the first show()."""
        hwnd = int(self.winId())
        win32_taskbar.apply_tool_window_style(hwnd)
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        self._taskbar_hwnd = taskbar.hwnd if taskbar else 0
        if (
            self._settings.attach_to_taskbar
            and taskbar is not None
            and win32_taskbar.attach_to_taskbar(hwnd, taskbar.hwnd)
        ):
            self._attached = True
        else:
            self._attached = False
            win32_taskbar.make_topmost(hwnd)
        self._restore_or_default_position()

    def _restore_or_default_position(self) -> None:
        if self._settings.widget_x is not None and self._settings.widget_y is not None:
            self._move_widget(self._settings.widget_x, self._settings.widget_y)
            return
        self.reposition_to_default()

    def reposition_to_default(self) -> None:
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        if taskbar is None:
            # Dev on non-Windows: bottom-right corner of the work area.
            screen = self.screen()
            if screen is not None:
                area = screen.availableGeometry()
                self.move(
                    area.right() - self.width() - 8, area.bottom() - self.height() - 8
                )
            return
        x, y = win32_taskbar.default_widget_position(taskbar, self.width(), self.height())
        self._move_widget(x, y)

    def _move_widget(self, x: int, y: int) -> None:
        if self._attached and self._taskbar_hwnd:
            cx, cy = win32_taskbar.screen_to_taskbar_client(self._taskbar_hwnd, x, y)
            self.move(cx, cy)
        else:
            self.move(x, y)

    # -- watchdog / system events -------------------------------------------

    def _watchdog_tick(self) -> None:
        if not win32_taskbar.IS_WINDOWS:
            return
        if self._taskbar_hwnd and win32_taskbar.is_window_alive(self._taskbar_hwnd):
            if not self._attached:
                # The taskbar can jump above the overlay — re-assert topmost.
                win32_taskbar.make_topmost(int(self.winId()))
            return
        # explorer.exe restarted — the taskbar has a new handle.
        log.info("taskbar disappeared (explorer restart?) — re-attaching")
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        if taskbar is None:
            return  # explorer is still coming up; we will retry in 5 s
        self.apply_window_integration()

    def nativeEvent(self, event_type, message):  # noqa: N802 - Qt API
        if win32_taskbar.IS_WINDOWS and event_type == b"windows_generic_MSG":
            import ctypes.wintypes

            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == win32_taskbar.WM_DISPLAYCHANGE:
                log.info("WM_DISPLAYCHANGE — repositioning the widget")
                QTimer.singleShot(500, self._restore_or_default_position)
        return super().nativeEvent(event_type, message)

    # -- dragging -------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(target)
            self._dragged = True
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            if self._dragged:
                position = self.frameGeometry().topLeft()
                self._on_position_changed(position.x(), position.y())
            self._drag_offset = None
            self._dragged = False
            event.accept()

    def contextMenuEvent(self, event) -> None:
        self._menu.exec(event.globalPos())

    # -- data -------------------------------------------------------------------

    def update_snapshots(
        self, snapshots: dict[str, UsageSnapshot], settings: Settings
    ) -> None:
        self._snapshots = dict(snapshots)
        for name in snapshots:
            self._errors.pop(name, None)
        self._settings = settings
        self._apply_size()
        self.update()

    def show_error(self, provider_name: str, error: ProviderError) -> None:
        self._errors[provider_name] = error
        self.update()

    def set_sessions_count(self, count: int | None) -> None:
        """Set the number of active Claude Code sessions (stage 6); None = hide."""
        if count != self._sessions_count:
            self._sessions_count = count
            self._apply_size()
            self.update()

    # -- painting -----------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.setBrush(QColor(theme.WIDGET_BG))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect(), 6, 6)

        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)

        x = PADDING
        for name in self._enabled_providers():
            self._paint_provider_block(painter, x, name)
            x += self._block_width() + BLOCK_SPACING

        if self._sessions_count is not None and self._settings.show_sessions:
            painter.setPen(QColor(theme.WIDGET_SUBTEXT))
            painter.drawText(
                x - BLOCK_SPACING + 4,
                PADDING,
                26,
                2 * ROW_HEIGHT,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"⚡{self._sessions_count}",
            )
        painter.end()

    def _paint_provider_block(self, painter: QPainter, x: int, name: str) -> None:
        snapshot = self._snapshots.get(name)
        error = self._errors.get(name)

        painter.setPen(QColor(theme.WIDGET_TEXT))
        bold = QFont(painter.font())
        bold.setBold(True)
        painter.setFont(bold)
        painter.drawText(
            x,
            PADDING,
            LABEL_WIDTH,
            2 * ROW_HEIGHT,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            PROVIDER_LABELS.get(name, name[:2].upper()),
        )
        normal = QFont(painter.font())
        normal.setBold(False)
        painter.setFont(normal)

        if error is not None and snapshot is None:
            text = (
                "sign in via CLI"
                if isinstance(error, NoCredentialsError)
                else "error — retrying"
            )
            painter.setPen(QColor(theme.WIDGET_SUBTEXT))
            painter.drawText(
                x + LABEL_WIDTH + 4,
                PADDING,
                BAR_WIDTH + TEXT_WIDTH,
                2 * ROW_HEIGHT,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            return

        session = snapshot.session if snapshot else UsageWindow()
        weekly = snapshot.weekly if snapshot else UsageWindow()
        stale = error is not None  # we have old data, but the last poll failed
        self._paint_usage_row(painter, x, PADDING, "5h", session, stale)
        self._paint_usage_row(painter, x, PADDING + ROW_HEIGHT, "7d", weekly, stale)

    def _paint_usage_row(
        self,
        painter: QPainter,
        x: int,
        y: int,
        label: str,
        window: UsageWindow,
        stale: bool,
    ) -> None:
        bar_x = x + LABEL_WIDTH + 4
        bar_y = y + (ROW_HEIGHT - BAR_HEIGHT) // 2

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.BAR_TRACK))
        painter.drawRoundedRect(bar_x, bar_y, BAR_WIDTH, BAR_HEIGHT, 3, 3)

        if window.percent is not None:
            fill = max(0.0, min(100.0, window.percent)) / 100.0
            fill_width = int(BAR_WIDTH * fill)
            if fill_width > 0:
                painter.setBrush(QColor(theme.status_color(window.percent)))
                painter.drawRoundedRect(bar_x, bar_y, fill_width, BAR_HEIGHT, 3, 3)

        if window.percent is None:
            text = f"{label} ?"
        else:
            countdown = window.countdown_text()
            text = f"{label} {window.percent:.0f}%"
            if countdown:
                text += f" {countdown}"
        color = theme.WIDGET_SUBTEXT if stale else theme.WIDGET_TEXT
        painter.setPen(QColor(color))
        painter.drawText(
            bar_x + BAR_WIDTH + 4,
            y,
            TEXT_WIDTH,
            ROW_HEIGHT,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
