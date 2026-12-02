# `.tcad` project format — version 1

A ZIP archive (deflate). All JSON is UTF-8. Lengths in mm.

| Member | Content |
|--------|---------|
| `manifest.json` | `{"format": "thermal-cad-studio-project", "schema_version": 1, "app_version", "created", "saved", "geometry_kernel", "units"}` |
| `document.json` | see below |
| `geometry/<definition_id>.brep` | current geometry of each part definition, OCCT BRep text format |
| `original/document.json`, `original/<id>.brep` | model right after import (optional) |
| `history.json` | list of `{operation, targets[], parameters{}, status, message, before{}, after{}, timestamp}` |
| `materials.json` | snapshot of the materials referenced by the project |
| `reports/<name>.json` | validation reports (optional) |
| `sources/<file>` | copy of imported source files (optional) |

`document.json`:

```json
{
  "name": "Demo", "units": "mm",
  "root": {"id": "<uuid>", "name": "...", "definition_id": null,
           "transform": [r11,r12,r13,tx, r21,r22,r23,ty, r31,r32,r33,tz],
           "visible": true, "protected": false, "color": [r,g,b] | null,
           "metadata": {"role": "pcb", ...}, "children": [ ... ]},
  "definitions": {"<id>": {"id", "name", "part_number", "color", "material_id", "metadata"}},
  "thermal": {
    "power": {"<node_id>": {"<scenario>": {"kind": "total|volumetric|surface", "value": 1.0,
              "case": "nominal|realistic|worst", "duty_cycle": null, "profile": [[t, factor]], "source": "..."}}},
    "contacts": [{"a": "<node_id>", "b": "<node_id>", "resistance": 0.1, "conductance": 10,
                  "htc": 8000, "tim_thickness": 0.5, "tim_conductivity": 3, "area": 1225, "note": ""}],
    "fans": {"<node_id>": {"direction": [0,1,0], "diameter": 40, "flow_rate": 0.006,
             "static_pressure": 40, "curve": [[q, p]], "rpm": 5000, "mode": "push"}},
    "boundary_conditions": [{"type": "inlet", "node_id": "...", "face_index": 3, "area": 1.0,
                             "centroid": [x,y,z], "params": {}}],
    "scenarios": ["default"]
  },
  "source_files": [{"path", "format", "size"}], "metadata": {}
}
```

A node is an assembly when `definition_id` is null, otherwise an instance of
that definition. World placement = product of transforms from the root.

## Versioning

`schema_version` increases on incompatible changes. Readers apply the chain of
migrations (`core/project_io.py: MIGRATIONS`) and refuse files newer than they
understand. v0 → v1 moved `power` under `thermal`.

## Safety

Loaders must reject absolute paths, `..` components, members larger than 2 GiB,
more than 200 000 members, and suspicious compression ratios; no content is
ever executed.
