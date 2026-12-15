#!/usr/bin/env python3
"""Ascolta command-line recorder."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ascolta.cli import main

if __name__ == "__main__":
    sys.exit(main())
