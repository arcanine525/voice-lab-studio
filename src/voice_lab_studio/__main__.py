"""Module entry point for ``python -m voice_lab_studio``."""

from __future__ import annotations

import sys

from voice_lab_studio.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
