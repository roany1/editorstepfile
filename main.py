"""Thermal CAD Studio Professional — launcher.

    python main.py [file.step|file.tcad] [--demo] [--lang it|en] [--self-test] [--version]

Developed by Roany Romano.
"""

import multiprocessing
import sys
from pathlib import Path

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tcad_bootstrap

    tcad_bootstrap.ensure_tcad()
    from tcad.app import main

    sys.exit(main())
