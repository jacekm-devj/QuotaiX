"""Application controller: wires settings + poller + tray (+ widget since stage 3)."""

from __future__ import annotations

import logging
from functools import partial

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .core import autostart as autostart_mod
from .core import export as export_mod
from .core import sessions as sessions_mod
from .core import settings as settings_mod
from .core.poller import Poller
from .core.settings import Settings
from .providers import (
    ClaudeProvider,
    CodexProvider,
    Provider,
    ProviderError,
    UsageSnapshot,
)
from .ui import taskbar_widget, win32_taskbar
from .ui.taskbar_widget import TaskbarWidget
from .ui.tray import ProviderTrayIcon

log = logging.getLogger(__name__)

INTERVAL_CHOICES_S = (30, 60, 120, 300, 600)


class QuotaixApp:
    """Holds all application state and reacts to poller and menu signals."""

    def __init__(self, app: QApplication) -> None:
        self._app = app
        self._settings: Settings = settings_mod.load()
        self._snapshots: dict[str, UsageSnapshot] = {}
        self._errors: dict[str, ProviderError] = {}

        self._menu = self._build_menu()
        self._trays: dict[str, ProviderTrayIcon] = {}
        self._rebuild_trays()

        self._widget = TaskbarWidget(
            self._menu, self._settings, self._on_widget_position_changed
        )
        if self._settings.widget_visible:
            self._widget.show()
        self._widget.apply_window_integration()

        self._poller = Poller(
            self._enabled_providers(), self._settings.clamped_interval()
        )
        self._poller.snapshot_ready.connect(self._on_snapshot)
        self._poller.poll_failed.connect(self._on_poll_failed)
        self._poller.start()

        # Active Claude Code session counter (stage 6) — a cheap local file
        # read, so it can run more often than the network poll.
        self._sessions_timer = QTimer()
        self._sessions_timer.setInterval(10_000)
        self._sessions_timer.timeout.connect(self._update_sessions_count)
        self._sessions_timer.start()
        self._update_sessions_count()

    # -- providers -------------------------------------------------------

    def _enabled_providers(self) -> list[Provider]:
        providers: list[Provider] = []
        if self._settings.claude_enabled:
            providers.append(ClaudeProvider())
        if self._settings.codex_enabled:
            providers.append(CodexProvider())
        return providers

    # -- context menu (SPEC item 5) ---------------------------------------

    def _build_menu(self) -> QMenu:
        menu = QMenu()

        refresh = QAction("Refresh", menu)
        refresh.triggered.connect(lambda: self._poller.request_refresh())
        menu.addAction(refresh)

        models = menu.addMenu("Models")
        self._claude_action = QAction("Claude Code", models, checkable=True)
        self._claude_action.setChecked(self._settings.claude_enabled)
        self._claude_action.toggled.connect(partial(self._set_provider_enabled, "claude"))
        models.addAction(self._claude_action)
        self._codex_action = QAction("Codex", models, checkable=True)
        self._codex_action.setChecked(self._settings.codex_enabled)
        self._codex_action.toggled.connect(partial(self._set_provider_enabled, "codex"))
        models.addAction(self._codex_action)

        intervals = menu.addMenu("Refresh interval")
        group = QActionGroup(intervals)
        group.setExclusive(True)
        for seconds in INTERVAL_CHOICES_S:
            label = f"{seconds} s" if seconds < 120 else f"{seconds // 60} min"
            action = QAction(label, intervals, checkable=True)
            action.setChecked(seconds == self._settings.clamped_interval())
            action.triggered.connect(partial(self._set_interval, seconds))
            group.addAction(action)
            intervals.addAction(action)

        view = menu.addMenu("Display")
        view_group = QActionGroup(view)
        view_group.setExclusive(True)
        for mode in taskbar_widget.LAYOUTS:
            action = QAction(
                taskbar_widget.DISPLAY_MODE_LABELS.get(mode, mode.title()),
                view,
                checkable=True,
            )
            action.setChecked(mode == self._settings.display_mode)
            action.triggered.connect(partial(self._set_display_mode, mode))
            view_group.addAction(action)
            view.addAction(action)

        self._monitor_menu = menu.addMenu("Monitor")
        self._monitor_menu.aboutToShow.connect(self._rebuild_monitor_menu)
        self._rebuild_monitor_menu()

        self._autostart_action = QAction("Start with Windows", menu, checkable=True)
        self._autostart_action.setChecked(self._settings.autostart)
        self._autostart_action.toggled.connect(self._set_autostart)
        menu.addAction(self._autostart_action)

        reset_position = QAction("Reset position", menu)
        reset_position.triggered.connect(self._reset_widget_position)
        menu.addAction(reset_position)

        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)

        return menu

    def _rebuild_trays(self) -> None:
        wanted = {
            "claude": ("Claude Code", self._settings.claude_enabled),
            "codex": ("Codex", self._settings.codex_enabled),
        }
        for name, (display, enabled) in wanted.items():
            tray = self._trays.get(name)
            if enabled and tray is None:
                tray = ProviderTrayIcon(name, display, self._menu, self.toggle_widget)
                snapshot = self._snapshots.get(name)
                if snapshot is not None:
                    tray.update_snapshot(snapshot)
                tray.show()
                self._trays[name] = tray
            elif not enabled and tray is not None:
                tray.hide()
                del self._trays[name]

    # -- menu actions ------------------------------------------------------

    def _set_provider_enabled(self, name: str, enabled: bool) -> None:
        if name == "claude":
            self._settings.claude_enabled = enabled
        else:
            self._settings.codex_enabled = enabled
        # Do not let both be turned off — the app would have nothing to show.
        if not self._settings.claude_enabled and not self._settings.codex_enabled:
            if name == "claude":
                self._settings.codex_enabled = True
                self._codex_action.setChecked(True)
            else:
                self._settings.claude_enabled = True
                self._claude_action.setChecked(True)
        settings_mod.save(self._settings)
        self._rebuild_trays()
        self._poller.set_providers(self._enabled_providers())
        self._refresh_widget()

    def _set_interval(self, seconds: int) -> None:
        self._settings.refresh_interval_s = seconds
        settings_mod.save(self._settings)
        self._poller.set_interval(seconds)

    def _set_display_mode(self, mode: str) -> None:
        self._settings.display_mode = mode
        settings_mod.save(self._settings)
        if self._widget is not None:
            self._widget.apply_display_mode()

    def _rebuild_monitor_menu(self) -> None:
        """Rebuild the monitor list every time the menu opens (hot-plug)."""
        self._monitor_menu.clear()
        group = QActionGroup(self._monitor_menu)
        group.setExclusive(True)
        taskbars = win32_taskbar.find_taskbars()
        count = max(1, len(taskbars))
        for index in range(count):
            label = "Primary" if index == 0 else f"Monitor {index + 1}"
            action = QAction(label, self._monitor_menu, checkable=True)
            action.setChecked(index == self._settings.monitor_index)
            action.triggered.connect(partial(self._set_monitor, index))
            group.addAction(action)
            self._monitor_menu.addAction(action)

    def _set_monitor(self, index: int) -> None:
        self._settings.monitor_index = index
        # Changing the monitor invalidates the manually saved position.
        self._settings.widget_x = None
        self._settings.widget_y = None
        settings_mod.save(self._settings)
        if self._widget is not None:
            self._widget.apply_window_integration()

    def _set_autostart(self, enabled: bool) -> None:
        if autostart_mod.set_autostart(enabled) or not enabled:
            self._settings.autostart = enabled
        else:
            # Writing the registry entry failed — revert the toggle.
            self._settings.autostart = False
            self._autostart_action.setChecked(False)
        settings_mod.save(self._settings)

    def _reset_widget_position(self) -> None:
        self._settings.widget_x = None
        self._settings.widget_y = None
        settings_mod.save(self._settings)
        if self._widget is not None:
            self._widget.reposition_to_default()

    # -- widget (stage 3) --------------------------------------------------

    def _on_widget_position_changed(self, x: int, y: int) -> None:
        self._settings.widget_x = x
        self._settings.widget_y = y
        settings_mod.save(self._settings)

    def toggle_widget(self) -> None:
        if self._widget is None:
            return
        visible = not self._widget.isVisible()
        self._widget.setVisible(visible)
        self._settings.widget_visible = visible
        settings_mod.save(self._settings)

    def _refresh_widget(self) -> None:
        if self._widget is not None:
            self._widget.update_snapshots(self._snapshots, self._settings)

    def _update_sessions_count(self) -> None:
        if self._widget is None:
            return
        if not self._settings.show_sessions:
            self._widget.set_sessions_count(None)
            return
        sessions = sessions_mod.read_active_sessions()
        self._widget.set_sessions_count(
            len(sessions) if sessions is not None else None
        )

    # -- poller signals ------------------------------------------------------

    def _on_snapshot(self, provider_name: str, snapshot: UsageSnapshot) -> None:
        self._snapshots[provider_name] = snapshot
        self._errors.pop(provider_name, None)
        tray = self._trays.get(provider_name)
        if tray is not None:
            tray.update_snapshot(snapshot)
        self._refresh_widget()
        self._export_usage()

    def _on_poll_failed(self, provider_name: str, error: ProviderError) -> None:
        self._errors[provider_name] = error
        tray = self._trays.get(provider_name)
        if tray is not None:
            tray.show_error(error)
        if self._widget is not None:
            self._widget.show_error(provider_name, error)
        self._export_usage()

    # -- export for other tools -------------------------------------------

    def _export_usage(self) -> None:
        """Write usage.json for other tools; never let it break the app.

        The export is a convenience — a full disk or a locked file must not
        take down polling, so every failure ends in the log and nowhere else.
        """
        try:
            export_mod.write_payload(
                export_mod.build_payload(
                    self._snapshots, self._errors, self._settings
                )
            )
        except Exception as exc:  # noqa: BLE001 - non-essential side channel
            log.warning("could not write usage.json: %s", exc)

    # -- lifecycle -----------------------------------------------------------

    def quit(self) -> None:
        self._poller.stop()
        self._app.quit()


def run() -> int:
    import sys

    # Per-monitor DPI awareness MUST be set before Qt starts.
    win32_taskbar.ensure_dpi_awareness()

    app = QApplication(sys.argv)
    app.setApplicationName("QuotaiX")
    app.setQuitOnLastWindowClosed(False)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("No notification area (tray) available — cannot start.")
        return 1

    controller = QuotaixApp(app)
    exit_code = app.exec()
    controller._poller.stop()
    return exit_code
