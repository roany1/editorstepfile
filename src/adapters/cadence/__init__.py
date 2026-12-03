"""Cadence Celsius EC Solver adapter.

* :mod:`tcad.adapters.cadence.equipment` — read ``.equipment`` models and
  write them back (template based, experimental). The format was derived from a
  user-supplied Celsius EC 2024.36 sample; see that module for what is verified.
* Neutral interoperability package (STEP + tables) through
  :func:`tcad.adapters.interop.export_package` with ``target="cadence_ec"``.
"""

from tcad.adapters.interop import NATIVE_STATUS, export_package

TARGET = "cadence_ec"
STATUS = NATIVE_STATUS[TARGET]


def export(doc, folder, materials_db=None):
    return export_package(doc, folder, TARGET, materials_db)
