#!/usr/bin/env python3
"""Wasmer WASIX entrypoint for foresightlabs/nodecode."""

import sys
from pathlib import Path

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from nodecode_wasm.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
