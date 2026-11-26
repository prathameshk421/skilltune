#!/usr/bin/env python3
"""Simple fixture checker script."""

import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    p = Path(sys.argv[1])
    return 0 if p.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
