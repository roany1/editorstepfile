# Architecture (developer manual)

## Principles

1. **Exact geometry end-to-end.** Shapes are OCCT `TopoDS_Shape` B-Rep; nothing
   is tessellated except for display and mesh exports.
2. **Engine ≠ GUI ≠ adapters.** `tcad.core/geometry/defeaturing/healing/thermal/cfd`
   never import Qt; the GUI (`tcad.ui`, `tcad.viewer`) drives them; simulator
   adapters (`tcad.adapters`) only read the document.
3. **Every change is a transaction.** `HistoryManager.transaction()` snapshots the
   document, runs the operation, rolls back on any exception and logs the
   outcome.
4. **Honest capabilities.** Unsupported features raise explicit errors or are
   reported as "not implemented"; there are no placeholder buttons.

## Package layout (`src/` is importable as `tcad`)

| Package | Responsibility |
|---------|----------------|
| `core/model.py` | `Document`, `PartDefinition` (shape in local frame), `AssemblyNode` (assembly or instance with 3×4 transform), instance resolution, editing primitives, snapshots |
| `core/history.py` | transactions, undo/redo stacks, checkpoints, original model, persistent operation log |
| `core/project_io.py` | `.tcad` format v1 (zip of JSON + BREP), atomic save, migration, archive validation |
| `core/jobs.py`, `core/worker_tasks.py` | cancellable process pool; geometry exchanged as BREP / `.tcad` files |
| `core/simplification.py` | profile-driven batch simplification, critical items, change warnings |
| `geometry/cad_io.py` | XCAF STEP/IGES import-export, BREP/STL/glTF |
| `geometry/primitives.py`, `operations.py`, `properties.py` | primitives, booleans, transforms, offsets, measurements, geometric signatures |
| `defeaturing/features.py` | recognition of holes, fillets, chamfer chains (surface type, axes, angular span, tangency, material side) |
| `defeaturing/defeature.py` | removal with `BRepAlgoAPI_Defeaturing`, validity checks, batch → per-feature fallback |
| `assembly/fasteners.py` | fastener classification, confidence, hole association, removal modes |
| `healing/` | diagnostics (`BRepCheck_Analyzer`, topology maps, `BOPAlgo_CheckerSI`) and repair (`ShapeFix`, `BRepBuilderAPI_Sewing`, ...) |
| `materials/database.py` | SQLite material library, validation, JSON/CSV/XML |
| `thermal/power.py`, `thermal/contacts.py` | heat loads and budgets; contacts, areas, Rth |
| `electronics/pcb.py` | layered-board equivalent conductivity, via regions |
| `cfd/domain.py` | fluid regions, probe leak check, external domain, lids, fans, BCs |
| `adapters/interop.py` | neutral packages for Cadence EC / FLOEFD / STAR-CCM+ |
| `reporting/report.py` | comparison and HTML/PDF/XLSX/CSV/JSON reports |
| `viewer/occ_viewer.py` | V3d/AIS viewer widget |
| `ui/` | main window, dialogs, i18n |

## Data model

```
Document
 ├─ definitions: {def_id: PartDefinition(shape, name, part_number, color, material_id, metadata)}
 ├─ root: AssemblyNode(id, name, transform, children[...])
 │          └─ leaf AssemblyNode(definition_id=def_id)   ← instance
 └─ thermal: {power: {node_id: {scenario: {...}}}, contacts: [...], fans: {...},
              boundary_conditions: [...], scenarios: [...]}
```

Instances sharing a definition share geometry (STEP instancing is preserved).
`Document.make_instance_unique()` gives one instance its own definition when the
user chooses "only this instance".

## Responsiveness

OCCT calls do **not** release the Python GIL (verified), so a Qt thread would
freeze the UI. Heavy operations (import, defeaturing, repair, contacts, fluid
regions, fastener removal, simplification) run in a `spawn` process pool:
the GUI writes BREP/`.tcad` inputs, the worker returns result files, and the
GUI applies them inside a history transaction. *Cancel* terminates the worker
processes; the model is untouched until a result is applied.

## Extending

* New shape operation: add a function returning a new shape (raise on failure),
  add a case in `worker_tasks.task_shape_op`, a menu entry calling
  `MainWindow.run_shape_op`, and a test.
* New simplification profile: edit `simplification_profiles.yaml` (user copy in
  the data directory overrides the packaged one).
* New fastener naming rule: pass `extra_rules` to `detect_fasteners` or extend
  `NAME_RULES`.

## Testing

* `pytest tests` — engine tests with numeric checks (volumes, areas, counts).
* `tests/gui/gui_smoke.py` — drives the real `MainWindow` under a (virtual)
  display.
* `scripts/run_tests.py` — runs both and writes `docs/VALIDATION_REPORT.md`.
