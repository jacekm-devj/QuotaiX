"""Background thread refreshing the limits (QThread) with error backoff.

The schedule logic lives in ``core.schedule`` (pure Python, testable);
the QThread only drives it.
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
    """Periodically query the enabled providers and emit the results.

    The signals carry (provider_name, object): a UsageSnapshot on success,
    a ProviderError on failure. Errors never propagate to the UI as
    exceptions.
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

    # -- control from the UI thread -------------------------------------

    def set_interval(self, interval_s: int) -> None:
        with self._lock:
            self._interval_s = float(interval_s)
        self.request_refresh()

    def set_providers(self, providers: list[Provider]) -> None:
        """Swap the list of active providers (enable/disable from the menu)."""
        with self._lock:
            existing = {s.provider.name: s for s in self._schedules}
            self._schedules = [
                existing.get(p.name, ProviderSchedule(p)) for p in providers
            ]
            for schedule in self._schedules:
                schedule.next_poll_at = 0.0
        self.request_refresh()

    def request_refresh(self) -> None:
        """Refresh immediately (the "Refresh" menu item)."""
        with self._lock:
            for schedule in self._schedules:
                schedule.next_poll_at = 0.0
        self._wake.set()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        self.wait(5000)

    # -- thread loop -----------------------------------------------------

    def run(self) -> None:  # pragma: no cover - thread loop, logic in helpers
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
            log.warning("poll %s failed: %s", provider.name, error)
            self.poll_failed.emit(provider.name, error)
        except Exception:  # noqa: BLE001 - an error must not kill the thread
            schedule.record_failure(interval, time.monotonic())
            log.exception("unexpected error polling %s", provider.name)
            self.poll_failed.emit(
                provider.name, ProviderError("unexpected error — see the log for details")
            )
        else:
            schedule.record_success(interval, time.monotonic())
            self.snapshot_ready.emit(provider.name, snapshot)
