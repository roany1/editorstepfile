# Format and simulator compatibility matrix

Status of v0.1.0. "Tested" means covered by the automated suite on the
development platform (Linux x86-64, OCCT via cadquery-ocp 8.0.1.1); see
`docs/VALIDATION_REPORT.md` for the run actually performed.

## CAD formats

| Format | Import | Export | Assemblies / names / colours / placements | Tested | Notes |
|--------|:------:|:------:|:-----------------------------------------:|:------:|-------|
| STEP AP203 | ✅ | ✅ | ✅ | import of exported AP214/242 | `schema="AP203"` export available |
| STEP AP214 | ✅ | ✅ (default in UI: AP242/AP214) | ✅ | ✅ | instancing preserved |
| STEP AP242 | ✅ | ✅ | ✅ | ✅ | PMI/metadata not transferred |
| IGES | ✅ | ✅ | names/colours when present; assemblies flattened by IGES | ✅ | |
| BREP (OCCT) | ✅ | ✅ | single shape, bodies split on import | ✅ | |
| STL | ✅ (faceted, flagged) | ✅ | — | ✅ | not suitable for exact edits |
| glTF / GLB | — | ✅ | ✅ (visual) | ✅ GLB | visualisation only |
| OBJ, PLY | ⛔ | ⛔ | | | readers/writers absent from the bundled OCP build |
| Parasolid XT/XB | ⛔ | ⛔ | | | requires a licensed Parasolid SDK |
| Native CAD (Creo, SolidWorks, CATIA, NX...) | ⛔ | ⛔ | | | geometry needs licensed kernels (SolidWorks stores Parasolid inside); use STEP AP242 / Parasolid export from the CAD |
| Cadence Celsius EC `.equipment` | ✅ | 🟡 experimental | chassis/PCB/components as boxes | ✅ synthetic + real sample | format derived from a user sample, no vendor spec |
| ECAD IDF / ODB++ / IPC-2581 / IDX | ⛔ | ⛔ | | | planned; only legally usable specifications will be implemented |

## Tables

| Format | Use | Tested |
|--------|-----|:------:|
| CSV (`,` `;` tab, units in header or values) | power import, material library, reports | ✅ |
| XLSX | power import, reports | ✅ |
| JSON / XML (documented) | material library | ✅ |
| PDF / HTML | reports | ✅ |

## Simulators

| Target | Versions | Native project/model | What is provided | Platform |
|--------|----------|----------------------|------------------|----------|
| Cadence Celsius EC Solver | `.equipment` observed on 2024.36 | ✅ **import** of `.equipment` (chassis, PCB, components, materials, power) · 🟡 **export** experimental, template based, non-versioned — to be validated in Celsius EC (see docs/CELSIUS_EQUIPMENT_FORMAT.md) | plus the neutral package (STEP + CSV/JSON + mapping + instructions) | Windows/macOS/Linux |
| Siemens Simcenter FLOEFD (standalone 24.06+, for Creo, 25.x, 26.x) | any with STEP import | ⛔ project (.efdprj/FWP) not written/read; API automation not implemented (would require the official API on Windows with a licence) | same neutral package; lids are separate bodies `Lid_*` | Windows/macOS/Linux |
| Siemens Simcenter STAR-CCM+ | any with STEP import | ⛔ `.sim` not written; Java macros not generated (not verified against a specific version) | same neutral package (STEP parts named as components) | Windows/macOS/Linux |

Result, mesh and solver files of these products are never treated as CAD.

## Platforms

| Platform | Status |
|----------|--------|
| Linux x86-64 | development platform; all tests executed |
| Windows 11 / 10 x64 | dependencies available as native wheels (cadquery-ocp `win_amd64`, PySide6 `win_amd64` verified on PyPI); build script + CI job provided; **not executed in development** |
| macOS Intel x86-64 | cadquery-ocp `macosx_11_0_x86_64`; PySide6 ≥6.10 needs macOS 14+, PySide6 6.9 supports macOS 12+ (resolved automatically by the `>=6.8,<7` range); **minimum macOS 12**; build script + CI job; not executed in development |
| macOS Apple Silicon arm64 | cadquery-ocp `macosx_11_0_arm64` (native, no Rosetta); build script refuses a non-arm64 Python; not executed in development |
| macOS Universal 2 | ⛔ not possible: OCP/OCCT binaries are single-architecture (the script checks and explains) |
