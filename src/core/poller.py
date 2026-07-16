"""Wątek odświeżający limity w tle (QThread) z backoffem przy błędach.

Logika harmonogramu żyje w ``core.schedule`` (czysty Python, testowalny);
QThread tylko ją napędza.
"""

from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from ..providers import Provider, ProviderError, UsageSnapshot
from .schedule import ProviderSchedule

log = logging.getLogger(__name__)


class Poller(QThread):
    """Cyklicznie odpytuje włączone providery i emituje wyniki.

    Sygnały niosą (nazwa_providera, obiekt): UsageSnapshot przy sukcesie,
    ProviderError przy porażce. Błędy nigdy nie propagują wyjątkiem do UI.
    """

    snapshot_ready = Signal(str, object)  # (provider.name, UsageSnapshot)
    poll_failed = Signal(str, object)  # (provider.name, ProviderError)

    def __init__(self, providers: list[Provider], interval_s: int = 60) -> None:
        super().__init__()
        self._schedules = [ProviderSchedule(p) for p in providers]
        self._interval_s = float(interval_s)
        self._wake = threading.Event()
        self._stopping = False
        self._lock = threading.Lock()

    # -- sterowanie z wątku UI ------------------------------------------

    def set_interval(self, interval_s: int) -> None:
        with self._lock:
            self._interval_s = float(interval_s)
        self.request_refresh()

    def set_providers(self, providers: list[Provider]) -> None:
        """Podmienia listę aktywnych providerów (włącz/wyłącz z menu)."""
        with self._lock:
            existing = {s.provider.name: s for s in self._schedules}
            self._schedules = [
                existing.get(p.name, ProviderSchedule(p)) for p in providers
            ]
            for schedule in self._schedules:
                schedule.next_poll_at = 0.0
        self.request_refresh()

    def request_refresh(self) -> None:
        """Natychmiastowe odświeżenie (menu "Odśwież")."""
        with self._lock:
            for schedule in self._schedules:
                schedule.next_poll_at = 0.0
        self._wake.set()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        self.wait(5000)

    # -- pętla wątku -----------------------------------------------------

    def run(self) -> None:  # pragma: no cover - pętla wątku, logika w helperach
        while not self._stopping:
            now = time.monotonic()
            with self._lock:
                due = [s for s in self._schedules if s.next_poll_at <= now]
                interval = self._interval_s

            for schedule in due:
                if self._stopping:
                    return
                self._poll_one(schedule, interval)

            with self._lock:
                if self._schedules:
                    next_at = min(s.next_poll_at for s in self._schedules)
                    timeout = max(0.5, next_at - time.monotonic())
                else:
                    timeout = interval
            self._wake.wait(timeout=timeout)
            self._wake.clear()

    def _poll_one(self, schedule: ProviderSchedule, interval: float) -> None:
        provider = schedule.provider
        try:
            snapshot: UsageSnapshot = provider.fetch()
        except ProviderError as error:
            schedule.record_failure(interval, time.monotonic())
            log.warning("poll %s nieudany: %s", provider.name, error)
            self.poll_failed.emit(provider.name, error)
        except Exception:  # noqa: BLE001 - błąd nie może ubić wątku
            schedule.record_failure(interval, time.monotonic())
            log.exception("nieoczekiwany błąd poll %s", provider.name)
            self.poll_failed.emit(
                provider.name, ProviderError("nieoczekiwany błąd — szczegóły w logu")
            )
        else:
            schedule.record_success(interval, time.monotonic())
            self.snapshot_ready.emit(provider.name, snapshot)
