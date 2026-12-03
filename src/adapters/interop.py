"""Neutral interoperability packages for commercial thermal/CFD solvers.

Native project formats of Cadence Celsius EC Solver, Siemens Simcenter
FLOEFD and Siemens STAR-CCM+ are proprietary. No official specification,
SDK or authorised sample was available while developing this module, so
**no native file is written**. Instead a documented package is produced
that every target can consume through its supported, public import paths
(STEP geometry + tabular data):

    <package>/
      geometry.step            simplified exact geometry (AP242 or AP214)
      components.csv           one row per instance: cad_id, path, name,
                               part_number, role, material, power per
                               scenario, volume, area, bbox, centroid
      materials.csv            materials used (with data source)
      power.csv                heat loads per instance and scenario
      contacts.csv             thermal contacts / TIM data
      boundary_conditions.json fans and boundary conditions (SI units)
      structure.json           assembly tree with persistent ids
      target_mapping.json      proposed target-specific object types
      metadata.json            app version, units, schema, target, date
      README.txt               step-by-step reconstruction instructions

``target_mapping.json`` only *proposes* how each component could be
represented in the target (e.g. Celsius EC "PCB", "Heat Source"); it is a
neutral JSON document, not a Celsius/FLOEFD/STAR-CCM+ format.
"""

from __future__ import annotations

import csv
import datetime as _dt
import json
from pathlib import Path

from tcad import __version__
from tcad.core.model import Document
from tcad.geometry.cad_io import export_file
from tcad.thermal.contacts import role_of
from tcad.thermal.power import watts
from tcad.utils import occ

TARGETS = {
    "generic": "Generic thermal/CFD solver",
    "cadence_ec": "Cadence Celsius EC Solver",
    "floefd": "Siemens Simcenter FLOEFD",
    "starccm": "Siemens Simcenter STAR-CCM+",
}

NATIVE_STATUS = {
    "cadence_ec": "Native .equipment: IMPORT available (Chassis, PCB, Components, materials, power; format "
                  "derived from a user-supplied Celsius EC 2024.36 sample, no vendor specification). EXPORT "
                  "EXPERIMENTAL: edits an existing .equipment used as template (powers, sizes, materials, "
                  "added/removed components) and writes a non-versioned model; must be validated by opening it "
                  "in Celsius EC. Other object types and the Python scripting API are not implemented.",
    "floefd": "Native project (.efdprj/FWP) read/write: NOT IMPLEMENTED (requires the official FLOEFD API on "
              "Windows with a licence). Use the interoperability package; geometry via STEP.",
    "starccm": "Native .sim write: NOT IMPLEMENTED (no official interface verified). Java macros: NOT "
               "GENERATED (not verified against a specific STAR-CCM+ version). Use STEP + CSV.",
}

# proposed object type per role and target (documentation aid, not a format)
ROLE_MAPPING = {
    "cadence_ec": {"pcb": "PCB", "component": "Heat Source / Block", "heatsink": "Heat Sink",
                   "fan": "Fan", "tim": "Thermal Interface Material", "chassis": "Enclosure",
                   "fluid": "Fluid region", "lid": "Obstruction", "other": "Obstruction"},
    "floefd": {"pcb": "PCB (Two-Resistor / Detailed via EDA Bridge)", "component": "Solid + Heat Source",
               "heatsink": "Solid", "fan": "Fan (boundary)", "tim": "Contact Resistance or Solid",
               "chassis": "Solid", "fluid": "Fluid subdomain", "lid": "Lid (CAD)", "other": "Solid"},
    "starccm": {"pcb": "Solid region (anisotropic)", "component": "Solid region + heat source",
                "heatsink": "Solid region", "fan": "Fan interface / momentum source", "tim": "Contact interface",
                "chassis": "Solid region", "fluid": "Fluid region", "lid": "Part", "other": "Solid region"},
    "generic": {},
}


def export_package(doc: Document, folder: str | Path, target: str = "generic", materials_db=None,
                   step_schema: str = "AP242", visible_only: bool = True) -> Path:
    if target not in TARGETS:
        raise ValueError(f"Unknown target {target}")
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    export_file(doc, out / "geometry.step", schema=step_schema, visible_only=visible_only)
    scenarios = doc.thermal.get("scenarios", ["default"])
    insts = doc.instances(visible_only=visible_only)
    used_materials = set()
    with open(out / "components.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["cad_id", "definition_id", "path", "name", "part_number", "role", "material_id",
                    *[f"power_W[{s}]" for s in scenarios], "volume_mm3", "area_mm2", "bbox_min_mm",
                    "bbox_max_mm", "centroid_mm"])
        for iv in insts:
            s = iv.world_shape
            bb = occ.bounding_box(s)
            mat = iv.definition.material_id or ""
            if mat:
                used_materials.add(mat)
            vol = occ.volume(s)
            w.writerow([iv.node.id, iv.definition.id, "/".join(doc.path_names(iv.node.id)), iv.node.name,
                        iv.definition.part_number, role_of(iv.node.name, iv.node.metadata.get("role")), mat,
                        *[f"{watts(doc, iv.node.id, sc):.6g}" for sc in scenarios], f"{vol:.6g}",
                        f"{occ.area(s):.6g}",
                        " ".join(f"{v:.6g}" for v in (bb.xmin, bb.ymin, bb.zmin)) if bb else "",
                        " ".join(f"{v:.6g}" for v in (bb.xmax, bb.ymax, bb.zmax)) if bb else "",
                        " ".join(f"{v:.6g}" for v in occ.center_of_mass(s)) if vol > 0 else ""])
    with open(out / "materials.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "name", "density_kg_m3", "k_W_mK", "kx", "ky", "kz", "cp_J_kgK", "emissivity", "source"])
        for mid in sorted(used_materials):
            m = materials_db.get(mid) if materials_db is not None else None
            if m is None:
                w.writerow([mid, "", "", "", "", "", "", "", "", "NOT FOUND in material library"])
            else:
                w.writerow([m.id, m.name, m.density, m.conductivity, m.kx, m.ky, m.kz, m.specific_heat,
                            m.emissivity, m.source])
    names = {iv.node.id: iv.node.name for iv in insts}
    with open(out / "power.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["cad_id", "name", "scenario", "kind", "value", "power_W", "case", "duty_cycle", "source"])
        for nid, per in doc.thermal.get("power", {}).items():
            if nid not in names:
                continue
            for sc, a in per.items():
                w.writerow([nid, names[nid], sc, a["kind"], a["value"], f"{watts(doc, nid, sc):.6g}", a.get("case"),
                            a.get("duty_cycle"), a.get("source")])
    with open(out / "contacts.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        keys = ["resistance", "conductance", "htc", "tim_thickness", "tim_conductivity", "area", "interface", "note"]
        w.writerow(["cad_id_a", "name_a", "cad_id_b", "name_b", *keys])
        for c in doc.thermal.get("contacts", []):
            w.writerow([c["a"], names.get(c["a"], ""), c["b"], names.get(c["b"], ""), *[c.get(k, "") for k in keys]])
    (out / "boundary_conditions.json").write_text(json.dumps({
        "units": {"length": "mm", "flow_rate": "m^3/s", "pressure": "Pa"},
        "fans": doc.thermal.get("fans", {}),
        "boundary_conditions": doc.thermal.get("boundary_conditions", []),
    }, indent=2))
    (out / "structure.json").write_text(json.dumps(doc.root.to_dict(), indent=1))
    mapping = ROLE_MAPPING.get(target, {})
    (out / "target_mapping.json").write_text(json.dumps({
        "note": "Proposed representation in the target solver. Neutral JSON, not a native format.",
        "target": TARGETS[target],
        "components": [{"cad_id": iv.node.id, "name": iv.node.name,
                        "role": role_of(iv.node.name, iv.node.metadata.get("role")),
                        "proposed_object": mapping.get(role_of(iv.node.name, iv.node.metadata.get("role")), "")}
                       for iv in insts],
    }, indent=1))
    (out / "metadata.json").write_text(json.dumps({
        "generator": f"Thermal CAD Studio Professional {__version__}",
        "target": TARGETS[target], "native_support": NATIVE_STATUS.get(target, "n/a"),
        "units": doc.units, "step_schema": step_schema, "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "components": len(insts), "scenarios": scenarios,
    }, indent=2))
    (out / "README.txt").write_text(_readme(target), encoding="utf-8")
    return out


def _readme(target: str) -> str:
    common = """Thermal CAD Studio Professional - interoperability package
==========================================================

Contents: see metadata.json. Lengths in mm; power in W; materials in SI.
Component identity: the 'cad_id' column is the persistent instance id; the
STEP product/instance names match the 'name' column.

"""
    steps = {
        "generic": """1. Import geometry.step in the solver (exact B-Rep).
2. Assign materials using components.csv (material_id) and materials.csv.
3. Create heat sources from power.csv (power_W per scenario).
4. Create contact resistances from contacts.csv.
5. Create fans / boundary conditions from boundary_conditions.json.
""",
        "cadence_ec": """Target: Cadence Celsius EC Solver.
Native Equipment files are NOT written by this package (see metadata.json).
1. Import geometry.step through the solver's supported STEP import.
2. Use target_mapping.json as a checklist: create PCB, heat sources, heat
   sinks, fans and TIMs for the listed cad_id / names.
3. Enter materials (materials.csv), powers (power.csv) and contact data
   (contacts.csv).
""",
        "floefd": """Target: Siemens Simcenter FLOEFD (standalone or CAD-embedded).
The FLOEFD project is NOT generated (see metadata.json).
1. Import geometry.step (or open it in the host CAD) - check 'Check Geometry'
   in FLOEFD for fluid volume detection; lids are already separate bodies
   named 'Lid_*'.
2. Engineering database: create materials from materials.csv.
3. Heat sources from power.csv, contact resistances from contacts.csv,
   fans from boundary_conditions.json (curve: flow m^3/s vs pressure Pa).
""",
        "starccm": """Target: Siemens Simcenter STAR-CCM+.
No .sim file and no Java macro are generated (see metadata.json).
1. Import geometry.step as parts; 'name' column = part names.
2. Assign parts to regions (fluid parts are named in components.csv role
   'fluid'), materials from materials.csv, heat sources from power.csv.
""",
    }
    return common + steps[target]
