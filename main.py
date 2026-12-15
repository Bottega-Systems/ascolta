#!/usr/bin/env python3
"""Ascolta launcher.

Named `main.py` rather than `ascolta.py` so it cannot shadow the `ascolta`
package on a case-insensitive filesystem.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ascolta.app import main

if __name__ == "__main__":
    sys.exit(main())
