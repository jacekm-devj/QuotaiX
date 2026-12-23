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
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ..core import accounts
from ..core.accounts import Account
from ..core.settings import Settings
from ..core.status import SessionStatus
from ..providers import NoCredentialsError, ProviderError, UsageSnapshot, UsageWindow
from . import provider_icons, theme, win32_taskbar
from .detail_popup import DetailPopup

log = logging.getLogger(__name__)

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
#: Reserved value text of a window that has no reset time — one not started
#: yet (a 5 h window opens with the first message), so there is nothing to
#: count down and the time half of the template would be a blank gap.
PERCENT_ONLY_TEMPLATE = "100%"

#: Vertical rule between providers: height as a fraction of the widget, and
#: its colour as a blend from the background towards the text colour.
SEPARATOR_HEIGHT_RATIO = 0.6
SEPARATOR_MIX = 0.3

#: Gap left above and below the widget inside the taskbar.
MARGIN_V = 3
#: Gap left between the widget and the notification area beside it.
DEFAULT_MARGIN_H = 8
#: Used when the taskbar cannot be measured (dev off Windows, vertical bar).
FALLBACK_TASKBAR_H = 40
MIN_WIDGET_HEIGHT = 18

PADDING_H = 7
GAP = 4

#: Font size as a fraction of the widget height, then clamped. 30 px taskbar
#: -> 24 px widget -> 13 px font (the old stacked layout could only afford 10).
FONT_RATIO = 0.55
FONT_MIN = 10
FONT_MAX = 15

#: Dot diameter as a fraction of widget height, for the mark in modes that
#: draw a dot instead of a bar. ~9 px at a 24 px widget — big enough to read
#: the colour, small enough to stay a dot.
DOT_RATIO = 0.38
DOT_MIN = 6


@dataclass(frozen=True)
class _Layout:
    """The handful of numbers a presentation mode changes.

    Everything else — widget height, font size, every text width — stays
    measured and mode-independent. A mode only decides how tight the spacing
    is, whether a window's usage is a progress bar or a single colour dot, and
    which parts of a window column are drawn at all.
    """

    #: Between the 5h and 7d columns of one provider. Kept tighter than
    #: block_spacing so the two windows read as that provider's own pair.
    window_gap: int
    #: Between providers (and before the session counter).
    block_spacing: int
    #: Progress-bar length. 0 means draw a colour dot instead — narrower, and
    #: the number beside it still carries the detail.
    bar_width: int
    #: Draw the "5h"/"7d" labels. Without them the order says which is which
    #: (session first), and the detail popup spells it out.
    labels: bool = True
    #: Draw the bar/dot. Without it the percentage itself takes the status
    #: colour, so the warning still shows.
    usage_mark: bool = True
    #: Draw the reset countdown/date next to the percentage.
    resets: bool = True


#: Presentation modes, in the order the context menu offers them. "default" is
#: the full look; "slim" collapses each bar to a dot and pulls everything in;
#: "ultra" keeps only the mark and the coloured percentages — reset times are
#: one click away in the detail popup.
LAYOUTS: dict[str, _Layout] = {
    "default": _Layout(window_gap=6, block_spacing=18, bar_width=36),
    "slim": _Layout(window_gap=3, block_spacing=9, bar_width=0),
    "ultra": _Layout(
        window_gap=6,
        block_spacing=14,
        bar_width=0,
        labels=False,
        usage_mark=False,
        resets=False,
    ),
}
DEFAULT_MODE = "default"
#: Menu labels for the modes. Keys must stay in sync with LAYOUTS.
DISPLAY_MODE_LABELS = {"default": "Default", "slim": "Slim", "ultra": "Ultra slim"}


#: Session counters from status_file: (SessionStatus attribute, mark, badge
#: colour while non-zero). Each is a filled badge with the mark and the number
#: in white, so the two cannot run together and the group reads apart from the
#: limits. A zero counter stays as a faint badge, so the others do not shift.
STATUS_COUNTERS = (
    ("waiting", "!", theme.RED),
    ("working", "▶", theme.GREEN),
    ("done", "✓", theme.BLUE),
)
#: Between two badges; inside a badge, left/right of its text.
STATUS_GAP = 5
BADGE_PAD_H = 6
#: Badge height as a fraction of the widget height.
BADGE_RATIO = 0.74
#: Between a badge's mark and its number (a narrow no-break space).
BADGE_SPACE = "\u202f"
#: The waiting badge blinks this many half-periods when sessions start to wait.
FLASH_TICKS = 16
FLASH_INTERVAL_MS = 450


def _layout_for(mode: str) -> _Layout:
    """Return a mode's layout, falling back to default for unknown names."""
    return LAYOUTS.get(mode, LAYOUTS[DEFAULT_MODE])

WATCHDOG_INTERVAL_MS = 5000


@dataclass(frozen=True)
class _Scale:
    """Converts the taskbar's device pixels into the ones Qt lays out in.

    win32 reports device pixels; Qt positions windows in device-independent
    ones. At 100% scaling the two are the same number, which is why the
    taskbar's own rectangle could be handed straight to ``move()``. On a
    monitor at 150% it is not: the widget would be placed a full half-screen
    past where it belongs — off a 4K desktop entirely.

    ``factor`` is measured from the two rectangles rather than taken from
    ``devicePixelRatio``, so it stays right whatever rounding policy Qt is
    using. The origins are kept separately because Qt does not guarantee that
    a screen starts at the same coordinate in both systems.
    """

    factor: float = 1.0
    device_origin: tuple[int, int] = (0, 0)
    logical_origin: tuple[int, int] = (0, 0)

    def length(self, value: int) -> int:
        """Convert a width/height/gap to logical pixels."""
        return round(value / self.factor)

    def device_length(self, value: int) -> int:
        """Convert a width/height/gap back to device pixels."""
        return round(value * self.factor)

    def point(self, x: int, y: int) -> tuple[int, int]:
        """Convert a screen position to logical coordinates."""
        return (
            self.logical_origin[0] + round((x - self.device_origin[0]) / self.factor),
            self.logical_origin[1] + round((y - self.device_origin[1]) / self.factor),
        )

    def device_point(self, x: int, y: int) -> tuple[int, int]:
        """Convert a screen position back to device coordinates."""
        return (
            self.device_origin[0] + round((x - self.logical_origin[0]) * self.factor),
            self.device_origin[1] + round((y - self.logical_origin[1]) * self.factor),
        )

    def rect(self, rect: win32_taskbar.Rect) -> QRect:
        """Convert a win32 rectangle to a logical one."""
        left, top = self.point(rect.left, rect.top)
        return QRect(left, top, self.length(rect.width), self.length(rect.height))


def _scale_for(taskbar: win32_taskbar.TaskbarInfo | None) -> _Scale:
    """Work out the device-to-logical scale of the monitor a taskbar is on.

    Falls back to 1:1 whenever the monitor cannot be paired with a QScreen —
    which is also the correct answer everywhere off Windows.
    """
    if taskbar is None:
        return _Scale()
    monitor = win32_taskbar.monitor_for_window(taskbar.hwnd)
    if monitor is None or monitor.rect.width <= 0:
        return _Scale()
    screen = next(
        (s for s in QGuiApplication.screens() if s.name() == monitor.device), None
    )
    if screen is None or screen.geometry().width() <= 0:
        return _Scale()
    geometry = screen.geometry()
    return _Scale(
        factor=monitor.rect.width / geometry.width(),
        device_origin=(monitor.rect.left, monitor.rect.top),
        logical_origin=(geometry.left(), geometry.top()),
    )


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
        self._status: SessionStatus | None = None
        #: (x from, x to, group) of each session badge as last painted — a
        #: click runs status_command with {group} filled in; the separator and
        #: the gaps belong to the badge beside them, group "" left of the first.
        self._status_spans: list[tuple[int, int, str]] = []
        #: Half-blinks left of the waiting badge after more sessions started to
        #: wait (odd = inverted), so a new one catches the eye.
        self._flash_ticks = 0
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(FLASH_INTERVAL_MS)
        self._flash_timer.timeout.connect(self._flash_tick)
        self._drag_offset: QPoint | None = None
        self._press_pos: QPoint | None = None
        self._dragged = False
        self._taskbar_hwnd = 0
        self._attached = False
        self._popup = DetailPopup()
        #: Colours resolved against the widget's background; refreshed to match
        #: the taskbar in apply_window_integration.
        self._palette = theme.DEFAULT_PALETTE

        self._font_px = FONT_MIN
        self._apply_size()

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()

    # -- adaptive metrics --------------------------------------------------

    def _target_taskbar(self) -> win32_taskbar.TaskbarInfo | None:
        return win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)

    def _taskbar_height(self) -> int:
        """Measured height of the target taskbar, with a sane fallback."""
        taskbar = self._target_taskbar()
        if taskbar is None or not taskbar.is_horizontal:
            return FALLBACK_TASKBAR_H
        return _scale_for(taskbar).length(taskbar.rect.height)

    def _row_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(self._font_px)
        return font

    def _enabled_providers(self) -> list[Account]:
        return accounts.enabled_accounts(self._settings)

    def _visible_columns(self, name: str) -> tuple[tuple[str, str, str], ...]:
        """Window columns worth drawing for a provider.

        A provider only exposes the windows its vendor actually reports: since
        July 2026 Codex has no 5 h window at all, so drawing "5h ?" next to it
        would be inventing a limit that does not exist. Before the first poll
        (no snapshot yet) every column is reserved, so the widget starts at a
        sensible width instead of growing under the cursor.

        A window without a reset time (not started yet) reserves room for its
        percentage only — the widget then grows once, when the window opens.
        """
        show_resets = self._layout().resets
        snapshot = self._snapshots.get(name)
        visible = []
        for label, attribute, template in WINDOW_COLUMNS:
            window = getattr(snapshot, attribute) if snapshot else None
            if window is not None and not _has_data(window):
                continue
            if not show_resets or (window is not None and window.resets_at is None):
                template = PERCENT_ONLY_TEMPLATE
            visible.append((label, attribute, template))
        if visible:
            return tuple(visible)
        # Everything empty means "no data yet", not "no such window".
        return tuple(
            (label, attribute, template if show_resets else PERCENT_ONLY_TEMPLATE)
            for label, attribute, template in WINDOW_COLUMNS
        )

    def _layout(self) -> _Layout:
        return _layout_for(self._settings.display_mode)

    def _dot_size(self, height: int | None = None) -> int:
        if height is None:
            height = self.height()
        return max(DOT_MIN, round(height * DOT_RATIO))

    def _mark_width(self, layout: _Layout, height: int | None = None) -> int:
        """Width of the usage mark — the bar's length, the dot's diameter, or
        0 when the mode draws none."""
        if not layout.usage_mark:
            return 0
        return layout.bar_width or self._dot_size(height)

    def _label_width(self, metrics: QFontMetrics) -> int:
        """Width of the "5h"/"7d" label, or 0 when the mode hides it."""
        if not self._layout().labels:
            return 0
        return max(metrics.horizontalAdvance(label) for label, _, _ in WINDOW_COLUMNS)

    def _column_width(self, metrics: QFontMetrics, template: str, mark_width: int) -> int:
        """Width of one window column: label + mark + reserved value text."""
        width = metrics.horizontalAdvance(template)
        label_width = self._label_width(metrics)
        if label_width:
            width += label_width + GAP
        if mark_width:
            width += mark_width + GAP
        return width

    def _icon_size(self, height: int | None = None) -> int:
        """Side of the square a provider's product mark is drawn into.

        Takes the height explicitly because _apply_size needs the width while
        the new height is still only a local — self.height() is stale there.
        """
        if height is None:
            height = self.height()
        return max(8, round(height * ICON_RATIO))

    def _block_width(
        self,
        metrics: QFontMetrics,
        name: str,
        icon_size: int,
        mark_width: int,
        window_gap: int,
    ) -> int:
        """Width of one provider: its mark plus whichever windows it exposes."""
        columns = self._visible_columns(name)
        width = icon_size + GAP
        width += sum(
            self._column_width(metrics, template, mark_width) for _, _, template in columns
        )
        width += (len(columns) - 1) * window_gap
        return width

    def _tail_parts(self) -> list[tuple[str, str, str | None]]:
        """(text, text colour, badge fill or None) drawn after the providers:
        the session counters from status_file while it is fresh, else ⚡n as
        plain text, else nothing."""
        if self._status is not None:
            faint = self._palette.track
            if not self._status.available:
                return [
                    (f"{mark}{BADGE_SPACE}–", self._palette.subtext, faint)
                    for _, mark, _ in STATUS_COUNTERS
                ]
            parts = []
            for attribute, mark, color in STATUS_COUNTERS:
                items = getattr(self._status, attribute)
                text = f"{mark}{BADGE_SPACE}{len(items)}"
                if not items:
                    parts.append((text, self._palette.subtext, faint))
                elif attribute == "waiting" and self._flash_ticks % 2:
                    # the blink: the same badge inverted, white with red text
                    parts.append((text, color, "#ffffff"))
                else:
                    parts.append((text, "#ffffff", color))
            return parts
        if self._sessions_count is not None and self._settings.show_sessions:
            return [(f"⚡{self._sessions_count}", self._palette.subtext, None)]
        return []

    def _badge_font(self) -> QFont:
        font = self._row_font()
        font.setBold(True)
        return font

    def _tail_width(self, parts: list[tuple[str, str, str | None]]) -> int:
        plain = QFontMetrics(self._row_font())
        badge = QFontMetrics(self._badge_font())
        widths = [
            badge.horizontalAdvance(text) + 2 * BADGE_PAD_H
            if fill
            else plain.horizontalAdvance(text)
            for text, _, fill in parts
        ]
        return sum(widths) + STATUS_GAP * (len(parts) - 1)

    def _apply_size(self) -> None:
        height = max(MIN_WIDGET_HEIGHT, self._taskbar_height() - 2 * MARGIN_V)
        self._font_px = max(FONT_MIN, min(FONT_MAX, round(height * FONT_RATIO)))
        metrics = QFontMetrics(self._row_font())
        icon = self._icon_size(height)
        layout = self._layout()
        mark = self._mark_width(layout, height)

        providers = self._enabled_providers()
        width = PADDING_H * 2 + max(0, len(providers) - 1) * layout.block_spacing
        width += sum(
            self._block_width(metrics, account.name, icon, mark, layout.window_gap)
            for account in providers
        )
        parts = self._tail_parts()
        if parts:
            width += self._tail_width(parts) + layout.block_spacing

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
        taskbar = self._target_taskbar()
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
        self._resolve_palette(taskbar)

    def _resolve_palette(self, taskbar) -> None:
        """Pick the widget background: an explicit setting, else the sampled
        taskbar colour, else the built-in dark. Positioning must have happened
        first so the sample can exclude our own rectangle."""
        bg = self._settings.widget_bg or self._sampled_taskbar_bg(taskbar) or theme.WIDGET_BG
        self._palette = theme.palette_for(bg)
        self.update()

    def _sampled_taskbar_bg(self, taskbar) -> str | None:
        """Average the taskbar's on-screen colour so the widget can match it.

        Captured with QScreen.grabWindow rather than win32 GetPixel: the bar is
        translucent (acrylic), so the colour the user sees only exists on the
        composited desktop — the bar's own surface is near-black. GetPixel on
        the live screen is also unreliable under a running compositor, whereas
        a Qt grab is not. Bright pixels (icons, text, the clock) and the
        widget's own rectangle are skipped; the rest is averaged, because the
        bar carries a faint gradient with no single representative pixel.
        """
        if taskbar is None:
            return None
        screen = self.screen()
        # grabWindow takes the logical coordinates Qt lays out in, not the
        # device pixels the taskbar reports.
        rect = _scale_for(taskbar).rect(taskbar.rect)
        if screen is None or rect.width() <= 0 or rect.height() <= 0:
            return None
        shot = screen.grabWindow(
            0, rect.left(), rect.top(), rect.width(), rect.height()
        ).toImage()
        if shot.isNull() or shot.width() == 0:
            return None

        # Our own rectangle, as a fraction of the bar width, so we skip it
        # regardless of the capture's device-pixel scaling.
        geo = self.frameGeometry()
        self_x0 = (geo.left() - rect.left()) / rect.width()
        self_x1 = (geo.right() - rect.left()) / rect.width()

        width, height = shot.width(), shot.height()
        rows = (height // 4, height // 2, 3 * height // 4)
        r_sum = g_sum = b_sum = count = 0
        for ix in range(0, width, max(1, width // 240)):
            if self_x0 <= ix / width <= self_x1:
                continue
            for iy in rows:
                colour = shot.pixelColor(ix, iy)
                luminance = 0.299 * colour.red() + 0.587 * colour.green() + 0.114 * colour.blue()
                if luminance > 100 or colour.alpha() == 0:
                    continue  # icon, text, clock — not the plain background
                r_sum += colour.red()
                g_sum += colour.green()
                b_sum += colour.blue()
                count += 1
        if count < 20:  # too little background captured to trust
            return None
        return "#{:02x}{:02x}{:02x}".format(
            round(r_sum / count), round(g_sum / count), round(b_sum / count)
        )

    def _restore_or_default_position(self) -> None:
        x, y = self._settings.widget_x, self._settings.widget_y
        if x is not None and y is not None:
            if self._on_a_screen(QRect(x, y, self.width(), self.height())):
                self._move_widget(x, y)
                return
            # The monitor it was dragged onto is gone, or shrank. A pinned
            # position nobody can see is worse than the default one.
            log.info("saved widget position is off-screen — using the default")
        self.reposition_to_default()

    @staticmethod
    def _on_a_screen(rect: QRect) -> bool:
        return any(
            screen.geometry().intersects(rect) for screen in QGuiApplication.screens()
        )

    def reposition_to_default(self) -> None:
        taskbar = self._target_taskbar()
        if taskbar is None:
            # Dev on non-Windows: bottom-right corner of the work area.
            screen = self.screen()
            if screen is not None:
                area = screen.availableGeometry()
                self._move_widget(
                    area.right() - self.width() - 8, area.bottom() - self.height() - 8
                )
            return
        # The anchoring happens in the taskbar's own device pixels — our size
        # goes in converted, and the position comes back out converted.
        scale = _scale_for(taskbar)
        x, y = win32_taskbar.default_widget_position(
            taskbar,
            scale.device_length(self.width()),
            scale.device_length(self.height()),
            margin=scale.device_length(DEFAULT_MARGIN_H),
        )
        x, y = scale.point(x, y)
        # Apply the manual nudge here — on the auto position, so it re-applies
        # on every resolution/size change rather than pinning an absolute spot.
        self._move_widget(
            x + self._settings.widget_offset_x, y + self._settings.widget_offset_y
        )

    def _move_widget(self, x: int, y: int) -> None:
        if self._attached and self._taskbar_hwnd:
            scale = _scale_for(self._target_taskbar())
            cx, cy = win32_taskbar.screen_to_taskbar_client(
                self._taskbar_hwnd, *scale.device_point(x, y)
            )
            # Client coordinates are relative to the taskbar, so only the
            # lengths need converting back — no origin involved.
            self.move(scale.length(cx), scale.length(cy))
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
        taskbar = self._target_taskbar()
        if taskbar is None:
            return  # explorer is still coming up; we will retry in 5 s
        self.apply_window_integration()

    def _refit_to_taskbar(self) -> None:
        """Re-measure and re-place after the display layout changed.

        Repositioning alone is not enough: a different monitor means a
        different bar height and a different scaling factor, so the widget has
        to be resized before it can be anchored.
        """
        self._apply_size()
        self._restore_or_default_position()

    def nativeEvent(self, event_type, message):  # noqa: N802 - Qt API
        if win32_taskbar.IS_WINDOWS and event_type == b"windows_generic_MSG":
            import ctypes.wintypes

            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message in (
                win32_taskbar.WM_DISPLAYCHANGE,
                win32_taskbar.WM_DPICHANGED,
            ):
                log.info("display change (0x%04X) — refitting the widget", msg.message)
                QTimer.singleShot(500, self._refit_to_taskbar)
        return super().nativeEvent(event_type, message)

    # -- mouse: drag, and click to open the detail panel ----------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_pos - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            position = event.globalPosition().toPoint()
            # Windows sends a move between press and release even when the
            # cursor did not budge; only a real move past the system's drag
            # threshold is a drag, anything less is still a click.
            if not self._dragged and self._press_pos is not None:
                moved = (position - self._press_pos).manhattanLength()
                if moved < QApplication.startDragDistance():
                    return
            target = position - self._drag_offset
            self.move(target)
            self._dragged = True
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            if self._dragged:
                position = self.frameGeometry().topLeft()
                self._on_position_changed(position.x(), position.y())
            else:
                group = self._status_group_at(event.position().toPoint().x())
                if group is None or not self._run_status_command(group):
                    self._toggle_popup()
            self._drag_offset = None
            self._dragged = False
            event.accept()

    def _status_group_at(self, x: int) -> str | None:
        """The session group ("waiting", "working", "done") of the badge under
        x, or None when x is not on the badges."""
        for start, end, group in self._status_spans:
            if start <= x <= end:
                return group
        return None

    def _run_status_command(self, group: str) -> bool:
        """Start status_command with {group} filled in, detached; False when
        unset or it failed (the click then opens the popup as usual)."""
        command = self._settings.status_command
        if not command:
            return False
        command = command.replace("{group}", group)
        try:
            if sys.platform == "win32":
                subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                subprocess.Popen(shlex.split(command), start_new_session=True)
        except (OSError, ValueError) as exc:
            log.warning("status_command failed: %s", exc)
            return False
        self._popup.hide()
        return True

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
            self._status,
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

    def set_session_status(self, status: SessionStatus | None) -> None:
        """Set the session summary from status_file; None = show ⚡n instead."""
        if status != self._status:
            before = len(self._status.waiting) if self._status else 0
            if status is not None and len(status.waiting) > before:
                self._flash_ticks = FLASH_TICKS
                self._flash_timer.start()
            self._status = status
            self._apply_size()
            self.update()
            if self._popup.isVisible():
                self._refresh_popup()

    def _flash_tick(self) -> None:
        self._flash_ticks = max(0, self._flash_ticks - 1)
        if not self._flash_ticks:
            self._flash_timer.stop()
        self.update()

    def apply_display_mode(self) -> None:
        """Re-lay-out after the presentation mode changed (reads settings)."""
        self._apply_size()  # a mode changes the width; reposition rides along
        self.update()

    # -- painting -----------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.setBrush(QColor(self._palette.bg))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect(), 6, 6)

        painter.setFont(self._row_font())
        metrics = QFontMetrics(self._row_font())
        layout = self._layout()
        mark = self._mark_width(layout)
        icon_size = self._icon_size()

        x = PADDING_H
        content_end: int | None = None
        for account in self._enabled_providers():
            if content_end is not None:
                # Midway between what the previous block actually drew and
                # this block's mark — its reserved width ends further right
                # than its text, so the gap's own centre looks off.
                self._paint_separator(painter, (content_end + x) / 2)
            content_end = self._paint_provider_block(
                painter, metrics, x, account, layout, mark
            )
            x += (
                self._block_width(metrics, account.name, icon_size, mark, layout.window_gap)
                + layout.block_spacing
            )

        parts = self._tail_parts()
        self._status_spans = []
        if parts:
            # The counters are not a subscription, but set off the same way —
            # otherwise they read as one more number of the last provider.
            if content_end is not None:
                self._paint_separator(painter, (content_end + x) / 2)
            edge = x - layout.block_spacing // 2
            badge_h = round(self.height() * BADGE_RATIO)
            top = (self.height() - badge_h) / 2
            for text, color, fill in parts:
                font = self._badge_font() if fill else self._row_font()
                width = QFontMetrics(font).horizontalAdvance(text)
                if fill:
                    width += 2 * BADGE_PAD_H
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(fill))
                    radius = badge_h / 2
                    painter.drawRoundedRect(QRectF(x, top, width, badge_h), radius, radius)
                painter.setFont(font)
                painter.setPen(QColor(color))
                painter.drawText(
                    x,
                    0,
                    width,
                    self.height(),
                    Qt.AlignmentFlag.AlignVCenter
                    | (Qt.AlignmentFlag.AlignHCenter if fill else Qt.AlignmentFlag.AlignLeft),
                    text,
                )
                if self._status is not None:
                    # each badge with half the gap on both sides; the first
                    # from the separator, the last to the right edge
                    group = STATUS_COUNTERS[len(self._status_spans)][0]
                    self._status_spans.append((edge, x + width + STATUS_GAP // 2, group))
                    edge = x + width + STATUS_GAP // 2 + 1
                x += width + STATUS_GAP
            if self._status_spans:
                start, _, group = self._status_spans[-1]
                self._status_spans[-1] = (start, self.width(), group)
            painter.setFont(self._row_font())
        painter.end()

    def _paint_separator(self, painter: QPainter, x: float) -> None:
        """A thin vertical rule centred in the gap between two providers."""
        height = self.height() * SEPARATOR_HEIGHT_RATIO
        top = (self.height() - height) / 2
        color = theme.mix(self._palette.bg, self._palette.text, SEPARATOR_MIX)
        painter.setPen(QColor(color))
        painter.drawLine(QPointF(x, top), QPointF(x, top + height))

    def _paint_provider_block(
        self,
        painter: QPainter,
        metrics: QFontMetrics,
        x: int,
        account: Account,
        layout: _Layout,
        mark_width: int,
    ) -> int:
        """Paint one provider; return the right edge of what was drawn."""
        name = account.name
        snapshot = self._snapshots.get(name)
        error = self._errors.get(name)

        icon_size = self._icon_size()
        provider_icons.draw_provider_mark(
            painter,
            account.kind,
            QRectF(x, (self.height() - icon_size) / 2, icon_size, icon_size),
            dimmed=snapshot is None and error is not None,
            badge=account.badge,
        )
        painter.setFont(self._row_font())

        content_x = x + icon_size + GAP
        if error is not None and snapshot is None:
            text = (
                "sign in via CLI"
                if isinstance(error, NoCredentialsError)
                else "error — retrying"
            )
            painter.setPen(QColor(self._palette.subtext))
            block = self._block_width(metrics, name, icon_size, mark_width, layout.window_gap)
            painter.drawText(
                content_x,
                0,
                block - icon_size - GAP,
                self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            return content_x + min(metrics.horizontalAdvance(text), block - icon_size - GAP)

        stale = error is not None  # we have old data, but the last poll failed
        x = content_x
        content_end = content_x
        for label, attribute, template in self._visible_columns(name):
            window = getattr(snapshot, attribute) if snapshot else UsageWindow()
            content_end = self._paint_window_column(
                painter, metrics, x, label, window, template, stale, layout, mark_width
            )
            x += self._column_width(metrics, template, mark_width) + layout.window_gap
        return content_end

    def _paint_window_column(
        self,
        painter: QPainter,
        metrics: QFontMetrics,
        x: int,
        label: str,
        window: UsageWindow,
        template: str,
        stale: bool,
        layout: _Layout,
        mark_width: int,
    ) -> int:
        """Paint one window column; return the right edge of its value text."""
        if stale:
            color = self._palette.subtext
        elif layout.usage_mark:
            color = self._palette.text
        else:
            # No bar or dot to carry the warning colour — the number does.
            color = theme.status_color(window.percent)

        text_x = x
        label_width = self._label_width(metrics)
        if label_width:
            painter.setPen(QColor(self._palette.subtext))
            painter.drawText(
                x,
                0,
                label_width,
                self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )
            text_x += label_width + GAP

        if mark_width:
            if layout.bar_width:
                self._paint_bar(painter, text_x, mark_width, window)
            else:
                self._paint_dot(painter, text_x, mark_width, window)
            text_x += mark_width + GAP

        if window.percent is None:
            text = "?"
        else:
            reset = window.reset_text() if layout.resets else ""
            text = f"{window.percent:.0f}%"
            if reset:
                text += f" {reset}"
        painter.setPen(QColor(color))
        text_width = metrics.horizontalAdvance(template)
        # Without labels only the spacing ties a pair of numbers together, so
        # align them right: "0%" then sits as close to "7%" as "40%" to "75%".
        align = Qt.AlignmentFlag.AlignLeft if label_width else Qt.AlignmentFlag.AlignRight
        painter.drawText(
            text_x,
            0,
            text_width,
            self.height(),
            Qt.AlignmentFlag.AlignVCenter | align,
            text,
        )
        if not label_width:
            return text_x + text_width
        return text_x + min(metrics.horizontalAdvance(text), text_width)

    def _paint_bar(self, painter: QPainter, x: int, width: int, window: UsageWindow) -> None:
        bar_height = max(4, self.height() // 4)
        bar_y = (self.height() - bar_height) // 2
        radius = bar_height / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._palette.track))
        painter.drawRoundedRect(x, bar_y, width, bar_height, radius, radius)

        if window.percent is not None:
            fill = max(0.0, min(100.0, window.percent)) / 100.0
            fill_width = int(width * fill)
            if fill_width > 0:
                painter.setBrush(QColor(theme.status_color(window.percent)))
                painter.drawRoundedRect(x, bar_y, fill_width, bar_height, radius, radius)

    def _paint_dot(self, painter: QPainter, x: int, width: int, window: UsageWindow) -> None:
        """A single dot coloured by usage — status_color(None) is the grey
        "no data" swatch, so an empty window still reads as a dot."""
        diameter = width
        y = (self.height() - diameter) / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.status_color(window.percent)))
        painter.drawEllipse(QRectF(x, y, diameter, diameter))
