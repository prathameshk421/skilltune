"""Module entry point for ``python3 -m skilltune``."""

from __future__ import annotations

import sys

from skilltune.cli import main

if __name__ == "__main__":
    sys.exit(main())
