# Cadence Celsius EC `.equipment` — notes from the reference sample

Source: a user-supplied model saved by Celsius EC (data definition
`ET Constructor`, version `2024.36`). No vendor specification was used;
everything below was observed and is covered by `tests/test_equipment.py`.

## Container

ZIP archive. Members (sample): `<model>.equipment` (current model),
`Version.Hierarchy`, `Pre-Baseline.delta`, `Baseline.delta`, `<version>.delta`
(edit history), `TGStatus.xml`, `thumbnail.png` (800×600 PNG).

Every member except the PNG is a Qt `QDataStream` record, big-endian:

| Field | Encoding |
|-------|----------|
| label | uint32 byte length + UTF-16BE (`ET Constructor`) |
| version | uint32 byte length + UTF-16BE (`2024.36`) |
| flag | uint32 = 0 |
| chunk × n | uint32 length + `qCompress` blob (uint32 uncompressed size + zlib stream) |

Concatenated chunks = one XML document `<DataDefinition label version>`. The
model member holds `<Celsius_EC_Solver_Project>` followed by the version list
(`<ModelVersion>` × n, `<CurrentVersion>`).

## Model XML

* Objects carry `id="A-B"` (two integers). Links to other objects are element
  texts holding an id **with a trailing space** (`<MaterialLink>1-200 </MaterialLink>`).
* Quantities are strings with units: `15 mm`, `2 W`, `386 W/(m K)`, `20 %`,
  `0 degrees`, curves as `x,y, x,y <unitX,unitY>`.
* Frame: Y up. Width = X, Height/Thickness = Y, Depth = Z — verified with the
  `Geometry/Surface_Area` values stored for the PCB (763.2 mm²) and U1.
* Component operating power = `Thermal_Design_Power` × `Power_Utilisation/Utilisation`
  (constant utilisation) — verified against the PCB `Power/Total_Power` (0.4 W).
* Observed hierarchy: `Celsius_EC_Solver_Project / ChassisLink / Chassis /
  {Chassis_Side (Vent_Opening), PCB (Conductor_Layer, Board_Connector,
  Component)}`, project-level `Material`, `Fluid`, `Environment`,
  `Solution_Control`, `Result_Plane` and display options.

## What Thermal CAD Studio does with it

| Feature | Status |
|---------|--------|
| Read container, all members | ✅ (byte-level codec, round-trip tested) |
| Chassis → walls (Thin: outside the W×H×D air box; Thick: inside) | ✅ |
| PCB → board solid, k normal/planar and layer count in metadata | ✅ |
| Component → box, material link, operating power | ✅ (placement on board assumes low-corner X/Z — consistent with the sample thumbnail, not proven) |
| Materials → material library (prefix `eq_`, source = file name) | ✅ |
| Vent openings | metadata only (side, size, offsets, open area) |
| Orientations ≠ 0, fans, heat sinks, imported geometry, other objects | ⛔ not in the sample → reported, not imported |
| Unchanged rewrite | ✅ model XML identical to the original |
| Export: powers, component sizes, materials, removed components, new components cloned from an existing one on the same PCB | 🟡 experimental — structurally tested, **not yet validated by opening in Celsius EC** |
| Export of other new objects | ⛔ reported as "not exported" |
| Version history | export writes a *non-versioned* model (Celsius states it creates a hidden baseline "on load of non-versioned model"); `versioned=True` keeps the history unchanged but should only be used for unmodified models |

## To extend support, more samples are needed

One model per object type with known values: rotated component, heat sink,
fan (with curve), TIM / thermal pad, imported STEP geometry, multiple PCBs,
stand-offs, component on the bottom side.
