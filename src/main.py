"""QuotaiX entrypoint.

Usage:
    python -m src.main            # full widget (stages 2-3)
    python -m src.main --cli      # one-shot print of the limits in the console
    python -m src.main --diagnose # additionally, a detailed diagnostic log
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from .core import accounts
from .core import settings as settings_mod
from .providers import (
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
            lines.append(f"  {label}: no data")
            continue
        countdown = window.countdown_text()
        reset_info = f"  (resets in {countdown})" if countdown else ""
        lines.append(f"  {label}: {window.percent:5.1f}%{reset_info}")
    return "\n".join(lines)


def run_cli() -> int:
    """Print every configured account's limits once (stage 1)."""
    providers: list[Provider] = [
        accounts.make_provider(account)
        for account in accounts.all_accounts(settings_mod.load())
    ]
    exit_code = 0
    for provider in providers:
        try:
            snapshot = provider.fetch()
        except NoCredentialsError as error:
            print(f"{provider.display_name}: not signed in ({error})")
        except ProviderError as error:
            print(f"{provider.display_name}: error — {error}")
            exit_code = 1
        else:
            print(format_snapshot(snapshot, provider.display_name))
    return exit_code


def run_gui() -> int:
    """Full application: tray icons + taskbar widget."""
    try:
        from .app import run  # local import — PySide6 only in GUI mode
    except ModuleNotFoundError as error:
        print(f"GUI mode unavailable ({error}); use --cli or install the dependencies.")
        return 2
    return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quotaix", description="QuotaiX — Claude/Codex limits")
    parser.add_argument("--cli", action="store_true", help="print the limits in the console once")
    parser.add_argument("--diagnose", action="store_true", help="detailed diagnostic log")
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
