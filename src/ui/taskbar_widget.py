"""Widget window above the taskbar: one row per provider + countdowns.

Primary approach: **overlay** — a frameless topmost window positioned over
the taskbar. Behind the ``attach_to_taskbar`` setting: embedding in
``Shell_TrayWnd`` via SetParent (Win10).

Layout
------
The taskbar is the hard constraint: on Win10 with small buttons it is only
30 px tall, while horizontally there is usually ~1000 px going spare. So the
widget lays both windows of a provider out in a SINGLE row and spends the
height it saves on a readable font::

    CC  5h ▓▓░ 40% 02:53  ·  7d ▓░░ 16% 29:13

Nothing here is a hard-coded pixel count tuned to one machine: the row height
comes from the measured taskbar (``_taskbar_height``), the font is derived
from that height, and every text column is measured with QFontMetrics. A
30 px bar, a 40 px bar and a Win11 48 px bar all fit without settings.

Left-clicking opens ``DetailPopup`` — the place for anything that does not fit
in one taskbar row.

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

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from ..core.settings import Settings
from ..providers import NoCredentialsError, ProviderError, UsageSnapshot, UsageWindow
from . import provider_icons, theme, win32_taskbar
from .detail_popup import DetailPopup

log = logging.getLogger(__name__)

PROVIDER_ORDER = ("claude", "codex")

#: Size of a provider's product mark, as a fraction of the widget height.
ICON_RATIO = 0.68

#: (label, UsageSnapshot attribute, widest value text this column ever shows)
#: drawn left-to-right within one provider. The template reserves width up
#: front so the widget does not resize — and jump along the taskbar — every
#: time a value gets one character wider. It is per column because the two
#: differ: a 5 h countdown never passes 05:00, while a weekly window spends
#: most of its life showing a weekday (see UsageWindow.reset_text) and only
#: its last day counting down.
WINDOW_COLUMNS = (
    ("5h", "session", "100% 05:00"),
    ("7d", "weekly", "100% Wed 00:00"),
)

#: Gap left above and below the widget inside the taskbar.
MARGIN_V = 3
#: Used when the taskbar cannot be measured (dev off Windows, vertical bar).
FALLBACK_TASKBAR_H = 40
MIN_WIDGET_HEIGHT = 18

PADDING_H = 7
GAP = 4
#: Between the 5h and 7d columns of the same provider. Deliberately much
#: tighter than BLOCK_SPACING: the two columns are one provider's story, so
#: they should read as a group rather than drift apart.
WINDOW_GAP = 6
#: Between providers.
BLOCK_SPACING = 18
#: Progress bar width. Deliberately short — the row is horizontal now, and
#: the bar is a glance-level cue; the number next to it carries the detail.
BAR_WIDTH = 36

#: Font size as a fraction of the widget height, then clamped. 30 px taskbar
#: -> 24 px widget -> 13 px font (the old stacked layout could only afford 10).
FONT_RATIO = 0.55
FONT_MIN = 10
FONT_MAX = 15

WATCHDOG_INTERVAL_MS = 5000


def _has_data(window: UsageWindow) -> bool:
    """Whether a provider actually reported this window at all."""
    return window.percent is not None or window.resets_at is not None


class TaskbarWidget(QWidget):
    """Compact limits bar, sized to whatever the taskbar actually is."""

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
        self._popup = DetailPopup()

        self._font_px = FONT_MIN
        self._apply_size()

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()

    # -- adaptive metrics --------------------------------------------------

    def _taskbar_height(self) -> int:
        """Measured height of the target taskbar, with a sane fallback."""
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        if taskbar is None or not taskbar.is_horizontal:
            return FALLBACK_TASKBAR_H
        return taskbar.rect.height

    def _row_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(self._font_px)
        return font

    def _enabled_providers(self) -> list[str]:
        enabled = []
        if self._settings.claude_enabled:
            enabled.append("claude")
        if self._settings.codex_enabled:
            enabled.append("codex")
        return enabled

    def _visible_columns(self, name: str) -> tuple[tuple[str, str, str], ...]:
        """Window columns worth drawing for a provider.

        A provider only exposes the windows its vendor actually reports: since
        July 2026 Codex has no 5 h window at all, so drawing "5h ?" next to it
        would be inventing a limit that does not exist. Before the first poll
        (no snapshot yet) every column is reserved, so the widget starts at a
        sensible width instead of growing under the cursor.
        """
        snapshot = self._snapshots.get(name)
        if snapshot is None:
            return WINDOW_COLUMNS
        visible = tuple(
            column
            for column in WINDOW_COLUMNS
            if _has_data(getattr(snapshot, column[1]))
        )
        # Everything empty means "no data yet", not "no such window".
        return visible or WINDOW_COLUMNS

    def _label_width(self, metrics: QFontMetrics) -> int:
        return max(metrics.horizontalAdvance(label) for label, _, _ in WINDOW_COLUMNS)

    def _column_width(self, metrics: QFontMetrics, template: str) -> int:
        """Width of one window column: label + bar + reserved value text."""
        return (
            self._label_width(metrics)
            + GAP
            + BAR_WIDTH
            + GAP
            + metrics.horizontalAdvance(template)
        )

    def _icon_size(self, height: int | None = None) -> int:
        """Side of the square a provider's product mark is drawn into.

        Takes the height explicitly because _apply_size needs the width while
        the new height is still only a local — self.height() is stale there.
        """
        if height is None:
            height = self.height()
        return max(8, round(height * ICON_RATIO))

    def _block_width(self, metrics: QFontMetrics, name: str, icon_size: int) -> int:
        """Width of one provider: its mark plus whichever windows it exposes."""
        columns = self._visible_columns(name)
        width = icon_size + GAP
        width += sum(self._column_width(metrics, template) for _, _, template in columns)
        width += (len(columns) - 1) * WINDOW_GAP
        return width

    def _apply_size(self) -> None:
        height = max(MIN_WIDGET_HEIGHT, self._taskbar_height() - 2 * MARGIN_V)
        self._font_px = max(FONT_MIN, min(FONT_MAX, round(height * FONT_RATIO)))
        metrics = QFontMetrics(self._row_font())
        icon = self._icon_size(height)

        providers = self._enabled_providers()
        width = PADDING_H * 2 + max(0, len(providers) - 1) * BLOCK_SPACING
        width += sum(self._block_width(metrics, name, icon) for name in providers)
        if self._sessions_count is not None and self._settings.show_sessions:
            width += metrics.horizontalAdvance(f"⚡{self._sessions_count}") + BLOCK_SPACING

        previous = self.size()
        self.setFixedSize(max(width, MIN_WIDGET_HEIGHT), height)
        # A provider dropping a window changes our width; keep the auto
        # position anchored to the taskbar instead of drifting from it.
        if (
            self.size() != previous
            and self.isVisible()
            and self._settings.widget_x is None
            and self._settings.widget_y is None
        ):
            self.reposition_to_default()

    # -- position ----------------------------------------------------------

    def apply_window_integration(self) -> None:
        """Win32 styles + positioning. Call after the first show()."""
        hwnd = int(self.winId())
        win32_taskbar.apply_tool_window_style(hwnd)
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        self._taskbar_hwnd = taskbar.hwnd if taskbar else 0
        self._apply_size()  # the taskbar may have changed height (DPI, Win11)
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

    # -- mouse: drag, and click to open the detail panel ----------------------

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
            else:
                self._toggle_popup()
            self._drag_offset = None
            self._dragged = False
            event.accept()

    def _toggle_popup(self) -> None:
        """Left click with no drag = show/hide the detail panel."""
        if self._popup.isVisible():
            self._popup.hide()
            return
        # A click outside a Qt popup both closes it and lands here; without
        # this guard the panel would immediately reopen.
        if self._popup.closed_just_now():
            return
        self._refresh_popup()
        geometry = self.frameGeometry()
        self._popup.show_above(geometry.left(), geometry.top(), geometry.width())

    def _refresh_popup(self) -> None:
        self._popup.update_data(
            self._snapshots,
            self._errors,
            self._enabled_providers(),
            self._sessions_count if self._settings.show_sessions else None,
        )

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
        if self._popup.isVisible():
            self._refresh_popup()

    def show_error(self, provider_name: str, error: ProviderError) -> None:
        self._errors[provider_name] = error
        self.update()
        if self._popup.isVisible():
            self._refresh_popup()

    def set_sessions_count(self, count: int | None) -> None:
        """Set the number of active Claude Code sessions (stage 6); None = hide."""
        if count != self._sessions_count:
            self._sessions_count = count
            self._apply_size()
            self.update()
            if self._popup.isVisible():
                self._refresh_popup()

    # -- painting -----------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.setBrush(QColor(theme.WIDGET_BG))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect(), 6, 6)

        painter.setFont(self._row_font())
        metrics = QFontMetrics(self._row_font())

        x = PADDING_H
        for name in self._enabled_providers():
            self._paint_provider_block(painter, metrics, x, name)
            x += self._block_width(metrics, name, self._icon_size()) + BLOCK_SPACING

        if self._sessions_count is not None and self._settings.show_sessions:
            text = f"⚡{self._sessions_count}"
            painter.setPen(QColor(theme.WIDGET_SUBTEXT))
            painter.drawText(
                x - BLOCK_SPACING + GAP,
                0,
                metrics.horizontalAdvance(text),
                self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
        painter.end()

    def _paint_provider_block(
        self, painter: QPainter, metrics: QFontMetrics, x: int, name: str
    ) -> None:
        snapshot = self._snapshots.get(name)
        error = self._errors.get(name)

        icon_size = self._icon_size()
        provider_icons.draw_provider_mark(
            painter,
            name,
            QRectF(x, (self.height() - icon_size) / 2, icon_size, icon_size),
            dimmed=snapshot is None and error is not None,
        )
        painter.setFont(self._row_font())

        content_x = x + icon_size + GAP
        if error is not None and snapshot is None:
            text = (
                "sign in via CLI"
                if isinstance(error, NoCredentialsError)
                else "error — retrying"
            )
            painter.setPen(QColor(theme.WIDGET_SUBTEXT))
            painter.drawText(
                content_x,
                0,
                self._block_width(metrics, name, icon_size) - icon_size - GAP,
                self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            return

        stale = error is not None  # we have old data, but the last poll failed
        x = content_x
        for label, attribute, template in self._visible_columns(name):
            window = getattr(snapshot, attribute) if snapshot else UsageWindow()
            self._paint_window_column(painter, metrics, x, label, window, template, stale)
            x += self._column_width(metrics, template) + WINDOW_GAP

    def _paint_window_column(
        self,
        painter: QPainter,
        metrics: QFontMetrics,
        x: int,
        label: str,
        window: UsageWindow,
        template: str,
        stale: bool,
    ) -> None:
        label_width = self._label_width(metrics)
        color = theme.WIDGET_SUBTEXT if stale else theme.WIDGET_TEXT

        painter.setPen(QColor(theme.WIDGET_SUBTEXT))
        painter.drawText(
            x,
            0,
            label_width,
            self.height(),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )

        bar_x = x + label_width + GAP
        bar_height = max(4, self.height() // 4)
        bar_y = (self.height() - bar_height) // 2
        radius = bar_height / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.BAR_TRACK))
        painter.drawRoundedRect(bar_x, bar_y, BAR_WIDTH, bar_height, radius, radius)

        if window.percent is not None:
            fill = max(0.0, min(100.0, window.percent)) / 100.0
            fill_width = int(BAR_WIDTH * fill)
            if fill_width > 0:
                painter.setBrush(QColor(theme.status_color(window.percent)))
                painter.drawRoundedRect(
                    bar_x, bar_y, fill_width, bar_height, radius, radius
                )

        if window.percent is None:
            text = "?"
        else:
            reset = window.reset_text()
            text = f"{window.percent:.0f}%"
            if reset:
                text += f" {reset}"
        painter.setPen(QColor(color))
        painter.drawText(
            bar_x + BAR_WIDTH + GAP,
            0,
            metrics.horizontalAdvance(template),
            self.height(),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
