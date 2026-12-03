# Thermal CAD Studio Professional

**Engineering CAD Editor & Thermal Simulation Preprocessor** — Developed by Roany Romano.

An offline desktop application that turns complex CAD assemblies into simplified,
geometrically valid and physically representative models for thermal, CFD and
electronics-cooling simulation. Geometry stays exact B-Rep (Open CASCADE
Technology) from import to STEP export.

## Status (v0.1.0)

Legend: ✅ implemented and covered by automated tests · 🟡 implemented, partial
(limits stated) · ⛔ not implemented (no fake buttons in the UI).

| Area | Status |
|------|--------|
| STEP AP203/214/242 import, assembly tree, names, colours, placements, shared instances (XCAF) | ✅ |
| STEP (AP214/AP242), IGES, BREP export; STL / glTF-GLB export; IGES/BREP/STL import | ✅ |
| OBJ / PLY, Parasolid XT, native CAD formats | ⛔ (not in the bundled OCP build / need licensed SDKs) |
| Qt 6 GUI: 21 menus, tree, property manager, console, progress + cancel, IT/EN, light/dark, HiDPI | ✅ |
| 3D viewer: rotate/pan/zoom, view cube, XYZ triad, standard views, ortho/persp, shaded/wire/edges, transparency, colours, sections (X/Y/Z/custom, multiple), exploded view, hide/show/isolate, selection by component/solid/face/edge/vertex, rubber band, tree ↔ 3D sync | ✅ (GUI smoke-tested headless) |
| Assembly manager: delete, duplicate, rename, group, move, replace, export part/sub-assembly, search (name/PN/volume/size/material), identical/repeated parts, protection, edit one instance vs all | ✅ |
| Smart Fastener Removal (name rules + B-Rep evidence, confidence, review dialog, 4 modes incl. hole filling) | ✅ |
| Smart Hole Filling (through, blind, counterbore, countersink, drilled; diameter/depth filters; associated holes) | ✅ exact solid filling · 🟡 threaded/irregular holes not recognised automatically |
| Defeaturing: fillets, chamfers (incl. tangent chains), small faces, small bodies, selected faces, merge coplanar | ✅ · ⛔ grooves/logos/text recognition |
| Geometry healing: check, watertight, self-intersections, non-manifold, sewing, ShapeFix, shell→solid, tolerances, duplicates | ✅ |
| Direct modelling: booleans, split, move/rotate/scale/mirror, offset planar face, shell, thicken, primitives, BB/OBB | ✅ · 🟡 offset limited to planar faces |
| Materials (SQLite, sourced values, anisotropy, JSON/CSV/XML) | ✅ |
| Power manager (W, W/m³, W/m², scenarios, duty cycle, profiles, CSV/XLSX import with checks) | ✅ |
| Thermal contacts (detection, nominal area, gaps, interferences, interface roles, Rth = t/(kA)) | ✅ |
| PCB equivalent conductivity (in-plane / through-plane), thermal via region | ✅ · ⛔ IDF/ODB++/IPC-2581/IDX readers |
| CFD: leak check with probe point, internal cavities, external domain, lids, fans, BCs (solver inputs) | ✅ |
| Smart Thermal Simplification (12 profiles × 3 levels, critical items, change warnings) | ✅ |
| `.tcad` open project format (zip: BREP + JSON), atomic save, backup, migration, safe loading | ✅ |
| Undo/redo, transactions with rollback, checkpoints, restore original, persistent history | ✅ |
| Reports HTML / PDF / XLSX / CSV / JSON, original vs modified comparison | ✅ |
| Cadence Celsius EC `.equipment` | ✅ import (chassis, PCB, components, materials, power) · 🟡 export experimental (template based, to be validated in Celsius EC) |
| FLOEFD / STAR-CCM+ | 🟡 neutral interoperability package (STEP + CSV/JSON + mapping + instructions) · ⛔ native formats, Java macros, API automation |
| Electronics compact models (DELPHI CTM, two-resistor, nodal network) | ⛔ (block replacement with OBB only) |
| Background processing (process pool, cancellable), autosave, crash recovery | ✅ |
| Windows x64 / macOS Intel / macOS arm64 installers | 🟡 scripts + CI provided; **not built or run in the development environment (Linux)** — see BUILD_*.md |

The exact list of executed tests and their results is in
[`docs/VALIDATION_REPORT.md`](docs/VALIDATION_REPORT.md).

## Quick start

```bash
python3.12 -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python main.py --demo           # opens the demonstration enclosure
python main.py model.step       # import a CAD file
python main.py --self-test      # headless engine check
python scripts/run_tests.py     # full test suite + validation report
```

## Documentation

* [USER_MANUAL.md](USER_MANUAL.md) – how to use every menu
* [ARCHITECTURE.md](ARCHITECTURE.md) – developer manual
* [FORMAT_COMPATIBILITY.md](FORMAT_COMPATIBILITY.md) – formats and simulator compatibility matrix
* [docs/TCAD_FORMAT.md](docs/TCAD_FORMAT.md) – `.tcad` project format specification
* [BUILD_WINDOWS.md](BUILD_WINDOWS.md), [BUILD_MACOS_INTEL.md](BUILD_MACOS_INTEL.md), [BUILD_MACOS_ARM64.md](BUILD_MACOS_ARM64.md)

## Privacy

Fully offline: no network access, no telemetry, no cloud services. Files are
never uploaded. Imported scripts are never executed.
