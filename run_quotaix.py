"""QuotaiX launcher — works from any working directory.

Used by the autostart entry (Run registry key) when running from source, and
as the entrypoint of the PyInstaller build.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.main import main

if __name__ == "__main__":
    sys.exit(main())
