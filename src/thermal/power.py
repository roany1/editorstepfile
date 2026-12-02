"""Thermal Power Manager: heat loads per component and scenario.

Stored in ``Document.thermal["power"]`` as
``{node_id: {scenario: assignment_dict}}`` where an assignment is::

    {"kind": "total" | "volumetric" | "surface",
     "value": float,             # W | W/m^3 | W/m^2
     "case": "nominal" | "realistic" | "worst",
     "duty_cycle": float | None, # 0..1
     "profile": [[t_s, factor], ...] | None,  # transient multiplier
     "source": str}

Geometry is in mm; volumetric/surface loads are converted with the exact
B-Rep volume / area of the instance.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from tcad.core.model import Document
from tcad.utils import occ

KINDS = ("total", "volumetric", "surface")
CASES = ("nominal", "realistic", "worst")
_UNIT = {"w": 1.0, "mw": 1e-3, "kw": 1e3, "uw": 1e-6, "µw": 1e-6}


def assign(doc: Document, node_id: str, value: float, kind: str = "total", scenario: str = "default",
           case: str = "nominal", duty_cycle: float | None = None, profile: list | None = None,
           source: str = "manual") -> None:
    node = doc.node(node_id)
    if node.is_assembly:
        raise ValueError("Heat loads are assigned to part instances")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if case not in CASES:
        raise ValueError(f"case must be one of {CASES}")
    if value < 0:
        raise ValueError("Power must be >= 0 (use boundary conditions for sinks)")
    if duty_cycle is not None and not 0 <= duty_cycle <= 1:
        raise ValueError("Duty cycle must be within [0, 1]")
    if profile:
        ts = [p[0] for p in profile]
        if ts != sorted(ts):
            raise ValueError("Profile times must be increasing")
    if scenario not in doc.thermal["scenarios"]:
        doc.thermal["scenarios"].append(scenario)
    doc.thermal["power"].setdefault(node_id, {})[scenario] = {
        "kind": kind, "value": float(value), "case": case, "duty_cycle": duty_cycle,
        "profile": profile, "source": source,
    }


def watts(doc: Document, node_id: str, scenario: str = "default", average: bool = True) -> float:
    a = doc.thermal["power"].get(node_id, {}).get(scenario)
    if not a:
        return 0.0
    if a["kind"] == "total":
        w = a["value"]
    else:
        iv = next(i for i in doc.instances() if i.node.id == node_id)
        if a["kind"] == "volumetric":
            w = a["value"] * occ.volume(iv.definition.shape) * 1e-9
        else:
            w = a["value"] * occ.area(iv.definition.shape) * 1e-6
    if average and a.get("duty_cycle") is not None:
        w *= a["duty_cycle"]
    return w


@dataclass
class Budget:
    scenario: str
    total: float
    rows: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def budget(doc: Document, scenario: str = "default") -> Budget:
    rows, total = [], 0.0
    names = {iv.node.id: iv.node.name for iv in doc.instances()}
    for nid, per in doc.thermal["power"].items():
        if scenario not in per:
            continue
        w = watts(doc, nid, scenario)
        total += w
        rows.append({"node_id": nid, "name": names.get(nid, "?"), "watts": w, **per[scenario]})
    warnings = []
    missing = [r["name"] for r in rows if r["name"] == "?"]
    if missing:
        warnings.append(f"{len(missing)} heat load(s) reference removed components")
    return Budget(scenario, total, sorted(rows, key=lambda r: -r["watts"]), warnings)


# --- table import ----------------------------------------------------------

HEADER_SYNONYMS = {
    "part_number": ["part number", "part_number", "pn", "p/n", "codice", "part no", "partnumber"],
    "name": ["name", "nome", "component", "componente", "refdes", "reference"],
    "cad_id": ["cad id", "cad_id", "id", "uuid", "identificativo"],
    "power": ["power", "potenza", "dissipation", "pd", "heat", "watts"],
    "material": ["material", "materiale"],
    "tmax": ["tmax", "t max", "max temperature", "temperatura massima", "tj max", "tjmax"],
    "scenario": ["scenario", "case", "operating mode", "modalità"],
}


def _norm_header(h: str) -> tuple[str | None, float | None]:
    raw = h.strip().lower()
    m = re.search(r"[\[(]\s*([a-zµ]+)\s*[\])]", raw)
    unit = _UNIT.get(m.group(1)) if m else None
    base = re.sub(r"[\[(].*?[\])]", "", raw).strip()
    for key, syns in HEADER_SYNONYMS.items():
        if base in syns:
            return key, unit
    return None, unit


def _parse_power(text, header_factor: float | None) -> tuple[float, str | None]:
    s = str(text).strip().replace(",", ".")
    m = re.fullmatch(r"([-+]?\d*\.?\d+(?:e[-+]?\d+)?)\s*([a-zµ]*)", s, re.I)
    if not m:
        raise ValueError(f"not a number: {text!r}")
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit:
        if unit not in _UNIT:
            raise ValueError(f"unknown unit {unit!r}")
        return val * _UNIT[unit], unit
    if header_factor is None:
        return val, None  # assumed W, flagged by caller
    return val * header_factor, "header"


@dataclass
class ImportReport:
    assigned: list[dict] = field(default_factory=list)
    unmatched: list[dict] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    unit_warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def read_table(path: str | Path) -> list[dict]:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        header = [str(h or "") for h in next(it)]
        rows = [dict(zip(header, r)) for r in it if any(c is not None for c in r)]
        wb.close()
        return rows
    with open(path, newline="", encoding="utf-8-sig") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        return list(csv.DictReader(fh, dialect=dialect))


def import_power_table(doc: Document, path: str | Path, default_scenario: str = "default") -> ImportReport:
    rows = read_table(path)
    rep = ImportReport()
    if not rows:
        rep.errors.append("Empty table")
        return rep
    mapping, factors = {}, {}
    for h in rows[0].keys():
        key, f = _norm_header(h or "")
        if key and key not in mapping:
            mapping[key] = h
            factors[key] = f
    if "power" not in mapping:
        rep.errors.append("No power column found")
        return rep
    insts = doc.instances()
    by_id = {iv.node.id: iv for iv in insts}
    seen: dict[tuple[str, str], int] = {}
    units_seen: set = set()
    for i, row in enumerate(rows, start=2):
        get = lambda k: (str(row.get(mapping[k]) or "").strip() if k in mapping else "")  # noqa: E731
        try:
            w, unit = _parse_power(row.get(mapping["power"]), factors["power"])
        except ValueError as exc:
            rep.errors.append(f"row {i}: {exc}")
            continue
        units_seen.add(unit or "W(assumed)")
        if unit is None:
            rep.unit_warnings.append(f"row {i}: no unit, assumed W")
        targets = []
        cad_id, pn, name = get("cad_id"), get("part_number"), get("name")
        if cad_id and cad_id in by_id:
            targets = [cad_id]
        if not targets and pn:
            targets = [iv.node.id for iv in insts if iv.definition.part_number.lower() == pn.lower()]
        if not targets and name:
            targets = [iv.node.id for iv in insts if iv.node.name.lower() == name.lower()]
        if not targets:
            rep.unmatched.append({"row": i, "part_number": pn, "name": name, "cad_id": cad_id, "watts": w})
            continue
        scen = get("scenario") or default_scenario
        share = w / len(targets)
        for nid in targets:
            key = (nid, scen)
            if key in seen:
                rep.duplicates.append(f"row {i}: {by_id[nid].node.name} already assigned at row {seen[key]}")
            seen[key] = i
            assign(doc, nid, share, "total", scen, source=f"{Path(path).name}:{i}")
            if get("material"):
                doc.definition_of(by_id[nid].node).metadata["material_hint"] = get("material")
            if get("tmax"):
                by_id[nid].node.metadata["tmax"] = get("tmax")
            rep.assigned.append({"row": i, "node_id": nid, "name": by_id[nid].node.name, "watts": share,
                                 "scenario": scen, "split": len(targets)})
    if len(units_seen) > 1:
        rep.unit_warnings.append(f"mixed units in table: {sorted(units_seen)}")
    return rep
