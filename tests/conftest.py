"""Safe test environment: importing the server must never reach a live account."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "xtquant_250516"))
os.environ.setdefault("ACCOUNT_ID", "test-account")
os.environ.setdefault("XTQUANT_PATH", str(ROOT / "xtquant_250516"))
os.environ.setdefault("LOG_TO_FILE", "False")
