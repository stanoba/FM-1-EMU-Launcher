#!/usr/bin/env python3
"""FM-1 EMU Launcher. Double-click it (Windows), or run: python3 launcher.pyw [--help]"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fm1launcher.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
