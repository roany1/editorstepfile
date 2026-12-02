# User manual — Thermal CAD Studio Professional

## 1. Start

* `ThermalCADStudio` (installed) or `python main.py`. Options: `--demo`,
  `--lang it|en`, a `.step/.iges/.brep/.stl` file or a `.tcad` project.
* Layout: **Assembly Tree** (left; checkbox = visibility; right-click = context
  menu), **3D view** (centre), **Properties** (right; name, part number and
  protection are editable), **Console** (bottom; every operation is logged),
  status bar with progress and **Cancel**.

## 2. 3D navigation

| Action | Mouse / key |
|--------|-------------|
| Rotate | left drag |
| Pan | middle drag or Shift + left drag |
| Zoom at cursor | wheel |
| Select / add-toggle | click / Ctrl or Shift + click |
| Box selection | right drag |
| Standard views | View cube click, keys 0 (iso) 1 front 2 back 3 left 4 right 5 top 6 bottom |
| Fit all | F |
| Selection level | Alt+1 component … Alt+5 vertex (or the toolbar combo) |

## 3. Typical workflow

1. **File ▸ Import CAD** (STEP recommended). The import runs in the background;
   the original model is recorded for comparison and *Restore original*.
2. **Repair ▸ Check Geometry** — validity, watertightness, free/non-manifold
   edges per part. **Automatic Repair** if needed.
3. **Assembly ▸ Smart Fastener Removal** — review candidates (confidence and
   evidence are shown; protected parts and parts with a heat load are never
   pre-selected), choose a mode:
   1 remove · 2 remove and fill the associated holes · 3 simplified cylinder ·
   4 thermally equivalent cylinder (same volume).
4. **Hole Management ▸ Fill holes** — diameter range, depth, through/blind.
   Filling is *solid*: the material is rebuilt and the part stays watertight.
   To close an opening only for the CFD domain without changing the part use
   **CFD ▸ Create lids**.
5. **Defeaturing** — fillets (radius range), chamfers (width), small faces,
   small bodies, selected faces (face selection mode), merge coplanar faces.
   Or **Smart Thermal Simplification** with a profile and level.
6. **Materials ▸ Material library / Assign material**. Seed data carry their
   source; product-specific materials (FR4, pads, greases...) are empty on
   purpose: enter the datasheet values.
7. **Thermal ▸ Assign heat load / Import power table** (CSV or XLSX; columns
   recognised: Part Number, Name, CAD ID, Power [W|mW|kW], Material, Tmax,
   Scenario). Unmatched rows, duplicates and unit issues are reported.
   **Power budget** per scenario.
8. **Thermal ▸ Detect contacts** — contacts with nominal area, gaps,
   interferences and interface type (PCB–Component, Component–TIM, TIM–HeatSink,
   HeatSink–Chassis). **Set contact / TIM properties** for two selected parts
   (t, k, A → Rth = t/(kA), or Rth, or HTC).
9. **CFD** — **Leak check** with a probe point inside the air volume; add lids
   and repeat; **Extract internal fluid volumes**, **External fluid domain**,
   **Define fan**, **Add boundary condition** (face selection).
10. **Validation ▸ Validate model / Compare with original**.
11. **Export** — STEP AP242/AP214, IGES, BREP, STL, GLB; **interoperability
    package** for Cadence Celsius EC, FLOEFD, STAR-CCM+; **Report** (HTML, PDF,
    XLSX, CSV, JSON).
12. **File ▸ Save** — `.tcad` project (original + modified geometry, tree,
    materials, loads, contacts, BCs, history).

## 4. Editing shared parts

When an operation targets a part used by several instances, you are asked
whether to modify **all instances** or **only the selected ones** (which then
get their own copy of the geometry). *Assembly ▸ Make instance unique* does the
same explicitly.

## 5. Undo, checkpoints, recovery

Ctrl+Z / Ctrl+Y; *Edit ▸ Create checkpoint / Rollback*; *Restore original model*.
A failed operation never leaves the model half-modified (automatic rollback).
Autosave (default every 5 min, *Settings*) and crash recovery at the next start.

## 6. Limits you should know

* Mesh imports (STL) are faceted; exact CAD operations on them are limited.
* Threads modelled as helical surfaces and irregular holes are not recognised
  as holes; remove them with *Suppress Selected Features*.
* Interoperability packages are neutral (STEP + tables + instructions); no
  native Cadence/FLOEFD/STAR-CCM+ files are written (see FORMAT_COMPATIBILITY.md).
* Fan data, boundary conditions and powers are solver inputs; the application
  does not compute temperatures or flow.
* Reducing faces measures geometric complexity, not guaranteed solver speed-up.
