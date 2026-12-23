"""Taskbar widget: width per presentation mode, click versus drag."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

# taskbar_widget needs Qt at import time; CI runs the pure-logic tests
# without PySide6, so skip there (the release workflow still runs these).
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu

from src.core.settings import Settings
from src.providers import UsageSnapshot, UsageWindow
from src.ui.taskbar_widget import LAYOUTS, TaskbarWidget

RESET = datetime.now(timezone.utc) + timedelta(hours=3)


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def widget_width(mode: str, snapshot: UsageSnapshot) -> int:
    settings = Settings(display_mode=mode, show_sessions=False, codex_enabled=False)
    widget = TaskbarWidget(QMenu(), settings, lambda x, y: None)
    widget.update_snapshots({"claude": snapshot}, settings)
    return widget.width()


def started() -> UsageSnapshot:
    window = UsageWindow(percent=40.0, resets_at=RESET)
    return UsageSnapshot("claude", session=window, weekly=window)


def test_each_mode_is_narrower_than_the_one_before(app) -> None:
    widths = [widget_width(mode, started()) for mode in ("default", "slim", "ultra")]
    assert widths == sorted(widths, reverse=True) and len(set(widths)) == 3


def test_ultra_does_not_resize_when_a_window_starts(app) -> None:
    not_started = UsageSnapshot(
        "claude",
        session=UsageWindow(percent=0.0),
        weekly=UsageWindow(percent=40.0, resets_at=RESET),
    )
    assert widget_width("ultra", not_started) == widget_width("ultra", started())


def test_window_without_reset_reserves_no_countdown_space(app) -> None:
    not_started = UsageSnapshot(
        "claude",
        session=UsageWindow(percent=0.0),
        weekly=UsageWindow(percent=40.0, resets_at=RESET),
    )
    assert widget_width("default", not_started) < widget_width("default", started())


def test_ultra_is_offered_in_the_menu() -> None:
    assert "ultra" in LAYOUTS


def mouse(kind: QEvent.Type, widget: TaskbarWidget, dx: int = 0) -> QMouseEvent:
    local = QPointF(10 + dx, 10)
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    return QMouseEvent(
        kind,
        local,
        widget.mapToGlobal(local),
        button,
        Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def click_with_move(dx: int) -> tuple[TaskbarWidget, list]:
    moves: list = []
    widget = TaskbarWidget(QMenu(), Settings(), lambda x, y: moves.append((x, y)))
    widget.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, widget))
    widget.mouseMoveEvent(mouse(QEvent.Type.MouseMove, widget, dx))
    widget.mouseReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, widget, dx))
    return widget, moves


def test_click_with_a_stray_move_event_opens_the_popup(app) -> None:
    widget, moves = click_with_move(0)
    assert widget._popup.isVisible() and moves == []
    widget._popup.hide()


def test_moving_past_the_drag_threshold_drags(app) -> None:
    widget, moves = click_with_move(QApplication.startDragDistance() + 5)
    assert not widget._popup.isVisible() and len(moves) == 1


@pytest.mark.parametrize("index", [0, 1], ids=["primary", "secondary"])
def test_popup_opens_on_the_screen_of_its_anchor(app, index: int) -> None:
    from src.ui.detail_popup import DetailPopup

    screens = QApplication.screens()
    if index >= len(screens):
        pytest.skip("needs a second monitor")
    area = screens[index].availableGeometry()
    popup = DetailPopup()
    popup.show_above(area.center().x() - 50, area.bottom() - 30, 100)
    try:
        assert area.contains(popup.geometry())
    finally:
        popup.hide()


def status_widget(command: str | None) -> TaskbarWidget:
    from src.core.status import SessionStatus, StatusItem

    settings = Settings(codex_enabled=False, status_command=command)
    widget = TaskbarWidget(QMenu(), settings, lambda x, y: None)
    widget.update_snapshots({"claude": started()}, settings)
    widget.set_session_status(
        SessionStatus(
            waiting=(StatusItem("Fix login", "app", "Which variant?"),),
            working=(StatusItem("Refactor", "api", ""), StatusItem("Docs", "web", "")),
            done=(),
        )
    )
    widget.grab()  # paints, which records where the counters are
    return widget


def release_at(widget: TaskbarWidget, x: int) -> None:
    local = QPointF(x, 10)
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        event = QMouseEvent(
            kind,
            local,
            widget.mapToGlobal(local),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        if kind == QEvent.Type.MouseButtonPress:
            widget.mousePressEvent(event)
        else:
            widget.mouseReleaseEvent(event)


def test_session_counters_replace_the_session_count(app) -> None:
    widget = status_widget(None)
    assert [text for text, _, _ in widget._tail_parts()] == ["!\u202f1", "▶\u202f2", "✓\u202f0"]
    widget.set_session_status(None)
    widget.set_sessions_count(4)
    assert [text for text, _, _ in widget._tail_parts()] == ["⚡4"]


def test_click_on_the_counters_runs_the_status_command(app, monkeypatch) -> None:
    import src.ui.taskbar_widget as module

    started_commands: list = []
    monkeypatch.setattr(module.subprocess, "Popen", lambda cmd, **kw: started_commands.append(cmd))
    widget = status_widget("wt.exe -w _quake focus-tab -t 0")
    release_at(widget, widget.width() - 5)
    assert started_commands == ["wt.exe -w _quake focus-tab -t 0" if module.sys.platform == "win32" else ["wt.exe", "-w", "_quake", "focus-tab", "-t", "0"]]
    assert not widget._popup.isVisible()
    release_at(widget, 10)
    assert len(started_commands) == 1 and widget._popup.isVisible()
    widget._popup.hide()


def test_click_on_the_counters_without_a_command_opens_the_popup(app) -> None:
    from PySide6.QtWidgets import QLabel

    widget = status_widget(None)
    release_at(widget, widget.width() - 5)
    assert widget._popup.isVisible()
    texts = [label.text() for label in widget._popup.findChildren(QLabel)]
    assert "Sessions" in texts and "Fix login" in texts and "app · Which variant?" in texts
    assert "waiting" in texts and "working" in texts and "done" not in texts
    widget._popup.hide()


def test_popup_shows_session_names_as_plain_text(app) -> None:
    from PySide6.QtWidgets import QLabel

    from src.core.status import SessionStatus, StatusItem
    from src.ui.detail_popup import DetailPopup

    popup = DetailPopup()
    markup = '<img src="//host/share/x.png">'
    popup.update_data({}, {}, [], None, SessionStatus((StatusItem(markup, "app", "<b>q</b>"),), (), ()))
    labels = popup.findChildren(QLabel)
    assert labels and all(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
    assert markup in [label.text() for label in labels]
