# Changelog

## 0.2.0 — Cadence Celsius EC `.equipment`

### Added
- Reader for Celsius EC `.equipment` models (ZIP + Qt QDataStream + qCompress
  XML): chassis, PCBs, components, materials, operating power, vents (metadata).
  Available from File ▸ Import CAD and Cadence Equipment ▸ Import .equipment.
- Experimental template-based writer (powers, sizes, materials, removed and new
  components on an existing PCB), non-versioned output; unchanged rewrite is
  identical to the original model XML.
- docs/CELSIUS_EQUIPMENT_FORMAT.md, tests/test_equipment.py (synthetic model +
  optional real sample via TCAD_EQUIPMENT_SAMPLE).

## 0.1.0 — first engineering release (development build)

### Added
- Core: document model with part definitions / instances, persistent UUIDs,
  transactional history (undo, redo, rollback, checkpoints, restore original).
- CAD I/O on OCCT XCAF: STEP (AP203/214/242 in, AP214/AP242 out), IGES, BREP,
  STL, glTF/GLB export; assembly tree, names, colours, placements, instancing.
- 3D viewer (V3d/AIS in Qt) and main window with 21 menus, IT/EN, light/dark.
- Feature recognition (holes, fillets, chamfer chains) and defeaturing with
  BRepAlgoAPI_Defeaturing; Smart Fastener Removal with 4 modes.
- Geometry healing and diagnostics (BRepCheck, ShapeFix, sewing, CheckerSI).
- Direct modelling (booleans, split, transforms, shell, thicken, offset face).
- Materials database (SQLite) with cited data; power manager; thermal contacts;
  PCB equivalent conductivity.
- CFD preprocessing: probe-point leak check, internal cavities, external domain,
  lids, fans, boundary conditions.
- Smart Thermal Simplification profiles; neutral interoperability packages for
  Cadence Celsius EC, Siemens FLOEFD, STAR-CCM+.
- `.tcad` project format v1 with migration from v0, atomic save, safe loading.
- Reports (HTML, PDF, XLSX, CSV, JSON) and original/modified comparison.
- Process-based cancellable background jobs; autosave and crash recovery.
- Test suite (pytest), headless GUI smoke test, validation report generator.
- Build scripts (PyInstaller, Inno Setup, DMG, signing/notarisation hooks), SBOM, CI.
