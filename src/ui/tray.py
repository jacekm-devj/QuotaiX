"""Ikony w trayu — jedna na włączony provider, z badge % okna 5h.

Ikona jest rysowana dynamicznie QPainterem: kształt identyfikuje providera
(Claude = zaokrąglony kwadrat, Codex = koło), kolor tła to kolor ostrzegawczy
zużycia okna 5h, tekst to procent (bez znaku %) albo "?" przy błędzie.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..providers import NoCredentialsError, ProviderError, UsageSnapshot
from . import theme

ICON_SIZE = 64


def _badge_text(percent: float | None) -> str:
    if percent is None:
        return "?"
    return str(min(99, max(0, round(percent))))


def render_badge_icon(percent: float | None, shape: str) -> QIcon:
    """Rysuje ikonę tray: kształt providera + badge z procentem okna 5h."""
    pixmap = QPixmap(ICON_SIZE, ICON_SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    rect = QRectF(2, 2, ICON_SIZE - 4, ICON_SIZE - 4)
    painter.setBrush(QColor(theme.status_color(percent)))
    painter.setPen(Qt.PenStyle.NoPen)
    if shape == "circle":
        painter.drawEllipse(rect)
    else:
        painter.drawRoundedRect(rect, 14, 14)

    text = _badge_text(percent)
    font = QFont()
    font.setBold(True)
    font.setPixelSize(34 if len(text) <= 2 else 28)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()

    return QIcon(pixmap)


def _tooltip_line(label: str, percent: float | None, countdown: str) -> str:
    if percent is None:
        return f"{label}: brak danych"
    suffix = f", reset za {countdown}" if countdown else ""
    return f"{label}: {percent:.0f}%{suffix}"


class ProviderTrayIcon(QSystemTrayIcon):
    """Ikona tray jednego providera."""

    #: kształt ikony per provider (identyfikacja wzrokowa)
    SHAPES = {"claude": "square", "codex": "circle"}

    def __init__(
        self,
        provider_name: str,
        display_name: str,
        menu: QMenu,
        on_toggle_widget: Callable[[], None],
    ) -> None:
        super().__init__()
        self._provider_name = provider_name
        self._display_name = display_name
        self._shape = self.SHAPES.get(provider_name, "square")
        self._on_toggle_widget = on_toggle_widget

        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)
        self.update_snapshot(None)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        # Lewy klik = pokaż/ukryj widget paska (SPEC pkt 4).
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._on_toggle_widget()

    def update_snapshot(self, snapshot: UsageSnapshot | None) -> None:
        if snapshot is None:
            self.setIcon(render_badge_icon(None, self._shape))
            self.setToolTip(f"{self._display_name}: ładowanie…")
            return
        session, weekly = snapshot.session, snapshot.weekly
        self.setIcon(render_badge_icon(session.percent, self._shape))
        self.setToolTip(
            f"{self._display_name}\n"
            + _tooltip_line("5h", session.percent, session.countdown_text())
            + "\n"
            + _tooltip_line("7d", weekly.percent, weekly.countdown_text())
        )

    def show_error(self, error: ProviderError) -> None:
        self.setIcon(render_badge_icon(None, self._shape))
        if isinstance(error, NoCredentialsError):
            self.setToolTip(
                f"{self._display_name}: zaloguj się w {self._provider_name} CLI"
            )
        else:
            self.setToolTip(f"{self._display_name}: błąd — {error}")
