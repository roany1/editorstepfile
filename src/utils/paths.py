"""Per-platform locations for user data, autosave and logs (offline only)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from tcad import APP_SHORT_NAME


def user_data_dir() -> Path:
    override = os.environ.get("TCAD_DATA_DIR")
    if override:
        p = Path(override)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_SHORT_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_SHORT_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_SHORT_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def autosave_dir() -> Path:
    p = user_data_dir() / "autosave"
    p.mkdir(exist_ok=True)
    return p


def log_dir() -> Path:
    p = user_data_dir() / "logs"
    p.mkdir(exist_ok=True)
    return p
