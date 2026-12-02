"""Make the ``src/`` directory importable as the ``tcad`` package.

When the project is installed (``pip install .``) setuptools maps ``src`` to
``tcad`` (see ``pyproject.toml``). When running from a source checkout, call
:func:`ensure_tcad` before importing anything from ``tcad``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def ensure_tcad() -> None:
    """Register ``tcad``. In a source checkout the ``src/`` tree always wins
    over an installed copy (so tests never run stale installed code); in an
    installed or frozen application the installed package is used."""
    if "tcad" in sys.modules:
        return
    src = ROOT / "src"
    if not (src / "__init__.py").is_file():
        return  # installed / frozen: regular import machinery
    spec = importlib.util.spec_from_file_location(
        "tcad", src / "__init__.py", submodule_search_locations=[str(src)]
    )
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"Cannot load tcad package from {src}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["tcad"] = module
    spec.loader.exec_module(module)


def worker_init() -> None:
    """Initializer for spawned worker processes (see tcad.core.jobs)."""
    ensure_tcad()
    from tcad.utils.occ import silence_occt_messages

    silence_occt_messages()
