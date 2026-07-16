"""Widget-okno nad paskiem zadań: paski 5h/7d per provider + odliczanie.

Podejście podstawowe: **overlay** — frameless okno topmost pozycjonowane na
pasku zadań. Za flagą ``attach_to_taskbar`` w settings: osadzenie w
``Shell_TrayWnd`` przez SetParent (Win10).

Odporność (SPEC etap 3):
* ``WM_DISPLAYCHANGE`` (nativeEvent) — zmiana rozdzielczości/monitorów
  repozycjonuje widget,
* watchdog QTimer wykrywa restart ``explorer.exe`` (uchwyt paska znika)
  i osadza widget ponownie,
* przeciąganie myszą z zapisem pozycji w settings.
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

# Wymiary logiczne (Qt skaluje wg DPI monitora).
ROW_HEIGHT = 15
PADDING = 5
LABEL_WIDTH = 22
BAR_WIDTH = 64
BAR_HEIGHT = 7
TEXT_WIDTH = 86
BLOCK_SPACING = 14
WATCHDOG_INTERVAL_MS = 5000


class TaskbarWidget(QWidget):
    """Kompaktowy pasek z limitami, projektowany pod wysokość paska zadań."""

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
        self._sessions_count: int | None = None  # etap 6
        self._drag_offset: QPoint | None = None
        self._dragged = False
        self._taskbar_hwnd = 0
        self._attached = False

        self._apply_size()

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()

    # -- rozmiar / pozycja -------------------------------------------------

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
        """Style win32 + pozycjonowanie. Wołać po pierwszym show()."""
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
            # Dev na nie-Windows: prawy dolny róg obszaru roboczego.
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

    # -- watchdog / zdarzenia systemowe -------------------------------------

    def _watchdog_tick(self) -> None:
        if not win32_taskbar.IS_WINDOWS:
            return
        if self._taskbar_hwnd and win32_taskbar.is_window_alive(self._taskbar_hwnd):
            if not self._attached:
                # Pasek potrafi wskoczyć nad overlay — dociskamy topmost.
                win32_taskbar.make_topmost(int(self.winId()))
            return
        # explorer.exe zrestartował się — pasek ma nowy uchwyt.
        log.info("pasek zadań zniknął (restart explorera?) — ponowne osadzanie")
        taskbar = win32_taskbar.taskbar_for_monitor(self._settings.monitor_index)
        if taskbar is None:
            return  # explorer jeszcze wstaje; spróbujemy za 5 s
        self.apply_window_integration()

    def nativeEvent(self, event_type, message):  # noqa: N802 - API Qt
        if win32_taskbar.IS_WINDOWS and event_type == b"windows_generic_MSG":
            import ctypes.wintypes

            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == win32_taskbar.WM_DISPLAYCHANGE:
                log.info("WM_DISPLAYCHANGE — repozycjonuję widget")
                QTimer.singleShot(500, self._restore_or_default_position)
        return super().nativeEvent(event_type, message)

    # -- przeciąganie ---------------------------------------------------------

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

    # -- dane -------------------------------------------------------------------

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
        """Liczba aktywnych sesji Claude Code (etap 6); None = ukryj."""
        if count != self._sessions_count:
            self._sessions_count = count
            self._apply_size()
            self.update()

    # -- rysowanie ----------------------------------------------------------------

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
                "zaloguj się w CLI"
                if isinstance(error, NoCredentialsError)
                else "błąd — ponawiam"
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
        stale = error is not None  # mamy stare dane, ale ostatni poll zawiódł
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
