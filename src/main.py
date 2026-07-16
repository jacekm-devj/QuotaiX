"""Entrypoint QuotaiX.

Uruchamianie:
    python -m src.main            # pełny widget (etapy 2-3)
    python -m src.main --cli      # jednorazowy wydruk limitów w konsoli
    python -m src.main --diagnose # dodatkowo szczegółowy log diagnostyczny
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from .providers import (
    ClaudeProvider,
    CodexProvider,
    NoCredentialsError,
    Provider,
    ProviderError,
    UsageSnapshot,
)
from .version import __version__

LOG_PATH = Path(tempfile.gettempdir()) / "quotaix.log"


def setup_logging(diagnose: bool) -> None:
    level = logging.DEBUG if diagnose else logging.INFO
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if diagnose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def format_snapshot(snapshot: UsageSnapshot, display_name: str) -> str:
    lines = [f"{display_name}:"]
    for label, window in (("5h ", snapshot.session), ("7d ", snapshot.weekly)):
        if window.percent is None:
            lines.append(f"  {label}: brak danych")
            continue
        countdown = window.countdown_text()
        reset_info = f"  (reset za {countdown})" if countdown else ""
        lines.append(f"  {label}: {window.percent:5.1f}%{reset_info}")
    return "\n".join(lines)


def run_cli() -> int:
    """Jednorazowy wydruk limitów obu providerów (etap 1)."""
    providers: list[Provider] = [ClaudeProvider(), CodexProvider()]
    exit_code = 0
    for provider in providers:
        try:
            snapshot = provider.fetch()
        except NoCredentialsError as error:
            print(f"{provider.display_name}: niezalogowany ({error})")
        except ProviderError as error:
            print(f"{provider.display_name}: błąd — {error}")
            exit_code = 1
        else:
            print(format_snapshot(snapshot, provider.display_name))
    return exit_code


def run_gui() -> int:
    """Pełna aplikacja: tray + widget paska zadań."""
    try:
        from .app import run  # import lokalny — PySide6 tylko w trybie GUI
    except ModuleNotFoundError as error:
        print(f"Tryb GUI niedostępny ({error}); użyj --cli albo doinstaluj zależności.")
        return 2
    return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quotaix", description="QuotaiX — limity Claude/Codex")
    parser.add_argument("--cli", action="store_true", help="jednorazowy wydruk limitów w konsoli")
    parser.add_argument("--diagnose", action="store_true", help="szczegółowy log diagnostyczny")
    parser.add_argument(
        "--version", action="version", version=f"QuotaiX {__version__}"
    )
    args = parser.parse_args(argv)

    setup_logging(args.diagnose)
    logging.info("QuotaiX %s start", __version__)

    if args.cli:
        return run_cli()
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
