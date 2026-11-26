"""Module entry point for ``python3 -m skillc``."""

from __future__ import annotations

import sys

from skillc.cli import main

if __name__ == "__main__":
    sys.exit(main())
