"""Launcher QuotaiX — działa z dowolnego katalogu roboczego.

Używany przez wpis autostartu (rejestr Run) przy uruchamianiu ze źródeł
oraz jako entrypoint builda PyInstaller.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.main import main

if __name__ == "__main__":
    sys.exit(main())
