"""Detail panel shown after left-clicking the taskbar widget.

The widget itself is bounded by the taskbar height (often only 30 px), so it
can show the essentials and nothing more. This panel is where the full
picture goes — and where it grows: add rows in ``_add_provider_rows``
and they appear here without touching the widget's tight layout.
"""

from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout, QWidget

from ..core.accounts import Account
from ..core.status import SessionStatus
from ..providers import NoCredentialsError, ProviderError, UsageSnapshot, UsageWindow
from ..providers.base import DATE_THRESHOLD_S
from . import theme

#: (row label, UsageSnapshot attribute) — extend here to show more windows.
WINDOW_ROWS = (("5h", "session"), ("7d", "weekly"))

FONT_PX = 14
TITLE_FONT_PX = 16
#: Grid spacing: between columns, between rows, and the extra space above a
#: provider's title so each account reads as its own group.
COLUMN_SPACING = 18
ROW_SPACING = 6
SECTION_SPACING = 10
#: How long after closing to ignore a re-open click (the click that dismisses
#: a Qt popup also lands on the widget underneath).
REOPEN_GUARD_S = 0.25


#: Session groups of status_file: (SessionStatus attribute, label, colour).
STATUS_GROUPS = (
    ("waiting", "waiting", theme.RED),
    ("working", "working", theme.GREEN),
    ("done", "done", theme.BLUE),
)
#: Rows per group, and how much of a name / detail fits before "…".
STATUS_MAX_ROWS = 6
STATUS_NAME_CHARS = 40
STATUS_DETAIL_CHARS = 60


def _elide(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _plain(text: str) -> QLabel:
    """A label that never renders its text as rich text: names, details and
    error messages come from files and APIs, and QLabel would otherwise take
    HTML in them as markup (an <img> pointing at a share, for one)."""
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    return label


def _clear_layout(layout) -> None:
    """Remove and delete every item of a layout, recursively."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
            continue
        child = item.layout()
        if child is not None:
            _clear_layout(child)
            child.deleteLater()


def _has_data(window: UsageWindow) -> bool:
    """Whether a provider actually reported this window at all."""
    return window.percent is not None or window.resets_at is not None


def _credits_text(count: int) -> str:
    """Explain what the banked-reset number is, without overstating it."""
    if count == 0:
        return "none banked"
    return "banked, redeemable when limited"


def _reset_text(window: UsageWindow) -> str:
    """Describe when a window resets.

    Follows the same threshold as the widget (``UsageWindow.reset_text``): far
    out, only the weekday and time — pairing a date with "in 167:22" would
    just restate it in a unit nobody reads. Close in, the countdown leads and
    the wall-clock time backs it up, because that is the pair you plan with.
    """
    if window.resets_at is None:
        return "—"
    local = window.resets_at.astimezone()
    remaining = window.remaining()
    if remaining is not None and remaining > DATE_THRESHOLD_S:
        return local.strftime("%a %H:%M")
    countdown = window.countdown_text()
    return f"in {countdown}  ({local:%H:%M})" if countdown else local.strftime("%H:%M")


class DetailPopup(QWidget):
    """Frameless panel with the full per-provider breakdown."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setObjectName("detailPopup")
        self.setStyleSheet(
            f"""
            QWidget#detailPopup {{
                background: {theme.WIDGET_BG};
                border: 1px solid {theme.BAR_TRACK};
                border-radius: 8px;
            }}
            QLabel {{ color: {theme.WIDGET_TEXT}; }}
            """
        )
        self._closed_at = 0.0
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(18, 16, 18, 16)
        self._root.setSpacing(14)

    # -- open/close -------------------------------------------------------

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._closed_at = time.monotonic()
        super().hideEvent(event)

    def closed_just_now(self) -> bool:
        """Whether the panel closed so recently that a click should be ignored."""
        return (time.monotonic() - self._closed_at) < REOPEN_GUARD_S

    def show_above(self, anchor_left: int, anchor_top: int, anchor_width: int) -> None:
        """Place the panel directly above the widget, right edges aligned.

        The screen is the one under the widget, not ``self.screen()`` — that
        is wherever the panel was last shown (the primary screen at first),
        and clamping to it would drag the panel off a widget on another
        monitor. It is set before sizing so a monitor with another DPI scale
        lays the panel out at its own scale.
        """
        screen = QGuiApplication.screenAt(QPoint(anchor_left + anchor_width // 2, anchor_top))
        if screen is not None:
            self.setScreen(screen)
        else:
            screen = self.screen()
        self.adjustSize()
        x = anchor_left + anchor_width - self.width()
        y = anchor_top - self.height() - 6
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left() + 4, min(x, area.right() - self.width() - 4))
            if y < area.top():
                y = anchor_top + 6
        self.move(x, y)
        self.show()

    # -- content ----------------------------------------------------------

    def update_data(
        self,
        snapshots: dict[str, UsageSnapshot],
        errors: dict[str, ProviderError],
        enabled: list[Account],
        sessions_count: int | None,
        status: SessionStatus | None = None,
    ) -> None:
        """Rebuild the panel contents from the current state."""
        _clear_layout(self._root)
        # One grid for every provider, so the percentages and reset times of
        # all accounts line up in the same columns.
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(COLUMN_SPACING)
        grid.setVerticalSpacing(ROW_SPACING)
        grid.setColumnStretch(2, 1)
        row = 0
        for index, account in enumerate(enabled):
            if index:
                grid.setRowMinimumHeight(row, SECTION_SPACING)
                grid.addWidget(self._divider(), row, 0, 1, 3)
                row += 1
            row = self._add_provider_rows(
                grid,
                row,
                account.display_name,
                snapshots.get(account.name),
                errors.get(account.name),
            )
        if status is not None:
            grid.setRowMinimumHeight(row, SECTION_SPACING)
            grid.addWidget(self._divider(), row, 0, 1, 3)
            row = self._add_status_rows(grid, row + 1, status)
            # the counters say it all; ⚡n would count the same sessions again
            sessions_count = None
        self._root.addLayout(grid)
        footer = self._build_footer(snapshots, sessions_count)
        if footer is not None:
            self._root.addWidget(footer)
        self.adjustSize()

    def _add_provider_rows(
        self,
        grid: QGridLayout,
        row: int,
        title_text: str,
        snapshot: UsageSnapshot | None,
        error: ProviderError | None,
    ) -> int:
        """Add one provider's rows to ``grid`` from ``row``; return the next free row."""
        title = _plain(title_text)
        title_font = QFont()
        title_font.setPixelSize(TITLE_FONT_PX)
        title_font.setBold(True)
        title.setFont(title_font)
        grid.addWidget(title, row, 0, 1, 3)

        if snapshot is None:
            grid.addWidget(self._muted(self._error_text(error)), row + 1, 0, 1, 3)
            return row + 2

        # Only windows the vendor actually reports — Codex has had no 5 h
        # window since July 2026, and an empty "5h —" row would imply one.
        rows = [
            (label, getattr(snapshot, attribute))
            for label, attribute in WINDOW_ROWS
            if _has_data(getattr(snapshot, attribute))
        ]
        if not rows and not snapshot.scoped:
            grid.addWidget(self._muted("no data"), row + 1, 0, 1, 3)
            return row + 2

        for label, window in rows:
            row += 1
            grid.addWidget(self._muted(label), row, 0)
            grid.addWidget(self._percent(window), row, 1)
            grid.addWidget(self._muted(_reset_text(window)), row, 2)

        # Per-model caps (e.g. Claude's separate Fable weekly limit), labelled
        # by the model. They sit below the account-wide windows because that
        # is what they qualify.
        for scoped in snapshot.scoped:
            row += 1
            grid.addWidget(self._muted(scoped.label), row, 0)
            grid.addWidget(self._percent(scoped.window), row, 1)
            grid.addWidget(self._muted(_reset_text(scoped.window)), row, 2)

        # Only when the provider reports the concept at all: None = it does
        # not (Claude), 0 = it does and you are out.
        if snapshot.reset_credits is not None:
            row += 1
            grid.addWidget(self._muted("resets"), row, 0)
            grid.addWidget(self._count(snapshot.reset_credits), row, 1)
            grid.addWidget(self._muted(_credits_text(snapshot.reset_credits)), row, 2)

        if error is not None:
            row += 1
            grid.addWidget(
                self._muted(f"stale — {self._error_text(error)}"), row, 0, 1, 3
            )
        return row + 1

    def _add_status_rows(self, grid: QGridLayout, row: int, status: SessionStatus) -> int:
        """Sessions from status_file: a heading per non-empty group, then one
        row per session (name, project and what it waits for)."""
        title = _plain("Sessions")
        title_font = QFont()
        title_font.setPixelSize(TITLE_FONT_PX)
        title_font.setBold(True)
        title.setFont(title_font)
        grid.addWidget(title, row, 0, 1, 3)
        row += 1
        if not status.available:
            grid.addWidget(
                self._muted("no fresh summary for over a minute — is the tool that writes it running?"),
                row,
                0,
                1,
                3,
            )
            return row + 1
        groups = [(label, color, getattr(status, attr)) for attr, label, color in STATUS_GROUPS]
        if not any(items for _, _, items in groups):
            grid.addWidget(self._muted("none running"), row, 0, 1, 3)
            return row + 1
        for label, color, items in groups:
            for index, item in enumerate(items[:STATUS_MAX_ROWS]):
                if index == 0:
                    head = _plain(label)
                    head.setFont(self._base_font())
                    head.setStyleSheet(f"color: {color};")
                    grid.addWidget(head, row, 0)
                name = _plain(_elide(item.name, STATUS_NAME_CHARS))
                name.setFont(self._base_font())
                name.setStyleSheet(f"color: {theme.WIDGET_TEXT};")
                grid.addWidget(name, row, 1)
                where = " · ".join(part for part in (item.project, item.detail) if part)
                grid.addWidget(self._muted(_elide(where, STATUS_DETAIL_CHARS)), row, 2)
                row += 1
            if len(items) > STATUS_MAX_ROWS:
                grid.addWidget(self._muted(f"+{len(items) - STATUS_MAX_ROWS} more"), row, 1, 1, 2)
                row += 1
        return row

    def _build_footer(
        self, snapshots: dict[str, UsageSnapshot], sessions_count: int | None
    ) -> QLabel | None:
        parts: list[str] = []
        if sessions_count is not None:
            suffix = "" if sessions_count == 1 else "s"
            parts.append(f"⚡ {sessions_count} active session{suffix}")
        fetched = [s.fetched_at for s in snapshots.values()]
        if fetched:
            newest = max(fetched).astimezone()
            parts.append(f"updated {newest:%H:%M:%S}")
        if not parts:
            return None
        return self._muted("  ·  ".join(parts))

    # -- small label helpers ------------------------------------------------

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BAR_TRACK}; border: none;")
        return line

    def _base_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(FONT_PX)
        return font

    def _muted(self, text: str) -> QLabel:
        label = _plain(text)
        label.setFont(self._base_font())
        label.setStyleSheet(f"color: {theme.WIDGET_SUBTEXT};")
        return label

    def _count(self, value: int) -> QLabel:
        """A plain bold number, aligned with the percentages above it."""
        label = _plain(str(value))
        font = self._base_font()
        font.setBold(True)
        label.setFont(font)
        label.setStyleSheet(
            f"color: {theme.WIDGET_TEXT if value else theme.WIDGET_SUBTEXT};"
        )
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return label

    def _percent(self, window: UsageWindow) -> QLabel:
        text = "?" if window.percent is None else f"{window.percent:.0f}%"
        label = _plain(text)
        font = self._base_font()
        font.setBold(True)
        label.setFont(font)
        label.setStyleSheet(f"color: {theme.status_color(window.percent)};")
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return label

    @staticmethod
    def _error_text(error: ProviderError | None) -> str:
        if error is None:
            return "loading…"
        if isinstance(error, NoCredentialsError):
            return "not signed in — run the CLI once"
        return str(error)
