"""Cadence Celsius EC Solver adapter.

Status (v0.1.0): native file formats and API automation are NOT implemented,
because no official specification, SDK, licence or authorised sample files
were available to develop and verify them. See
tcad.adapters.interop.NATIVE_STATUS and FORMAT_COMPATIBILITY.md.

What is available: the neutral interoperability package
(:func:`tcad.adapters.interop.export_package` with target="cadence") and the
"cadence_ec" Smart Thermal Simplification profile. A native implementation must be
added here only against the vendor's official, documented interfaces.
"""

from tcad.adapters.interop import NATIVE_STATUS, export_package

TARGET = "cadence_ec"
STATUS = NATIVE_STATUS[TARGET]


def export(doc, folder, materials_db=None):
    return export_package(doc, folder, TARGET, materials_db)
