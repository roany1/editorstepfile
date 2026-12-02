"""Thermal Contact Manager.

* Geometric contact detection between part instances (exact distance with
  BRepExtrema), nominal contact area of coplanar touching faces (exact
  boolean common of the faces), gaps and interpenetrations.
* Interface classification (PCB-Component, Component-TIM, TIM-HeatSink,
  HeatSink-Chassis) from component roles.
* Thermal resistance of a homogeneous layer: Rth = t / (k A).

A *geometric* contact is not a *thermal* contact: the real conductance
depends on pressure, roughness, flatness and assembly, which the user
supplies (resistance, conductance or contact heat transfer coefficient).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.GeomAbs import GeomAbs_Plane
from OCP.TopAbs import TopAbs_REVERSED

from tcad.core.model import Document
from tcad.geometry.properties import min_distance
from tcad.utils import occ

ROLE_KEYWORDS = {
    "pcb": ["pcb", "board", "scheda", "pwb"],
    "tim": ["tim", "thermal pad", "thermal_pad", "pad", "grease", "gap filler", "pasta termica"],
    "heatsink": ["heatsink", "heat sink", "dissipatore", "cooler", "heat_sink"],
    "chassis": ["chassis", "enclosure", "housing", "case", "telaio", "contenitore", "lid", "coperchio"],
    "fan": ["fan", "ventola"],
    "component": ["cpu", "gpu", "fpga", "soc", "asic", "ram", "dram", "flash", "bga", "mosfet", "igbt", "diode",
                  "diodo", "capacitor", "condensatore", "resistor", "resistenza", "inductor", "induttore",
                  "transformer", "trasformatore", "relay", "relè", "connector", "connettore", "ic", "chip", "module"],
}

INTERFACES = {
    frozenset({"pcb", "component"}): "PCB-Component",
    frozenset({"component", "tim"}): "Component-TIM",
    frozenset({"tim", "heatsink"}): "TIM-HeatSink",
    frozenset({"heatsink", "chassis"}): "HeatSink-Chassis",
    frozenset({"component", "heatsink"}): "Component-HeatSink",
    frozenset({"pcb", "chassis"}): "PCB-Chassis",
}


def role_of(name: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    n = name.lower().replace("_", " ")
    for role in ("tim", "heatsink", "pcb", "fan", "chassis", "component"):
        for kw in ROLE_KEYWORDS[role]:
            if (f" {kw} " in f" {n} ") or n.startswith(kw):
                return role
    return "other"


@dataclass
class ContactInfo:
    a: str
    b: str
    name_a: str
    name_b: str
    kind: str  # contact | gap | interference
    distance: float
    area: float  # nominal contact area (mm^2) of coplanar touching faces
    interference_volume: float
    interface: str

    def to_dict(self) -> dict:
        return asdict(self)


def _bb_close(a, b, tol) -> bool:
    return not (a.xmax < b.xmin - tol or b.xmax < a.xmin - tol or a.ymax < b.ymin - tol or b.ymax < a.ymin - tol
                or a.zmax < b.zmin - tol or b.zmax < a.zmin - tol)


def _plane_info(face):
    s = BRepAdaptor_Surface(face)
    if s.GetType() != GeomAbs_Plane:
        return None
    pl = s.Plane()
    n = pl.Axis().Direction()
    if face.Orientation() == TopAbs_REVERSED:
        n.Reverse()
    p = pl.Location()
    return (n.X(), n.Y(), n.Z()), (p.X(), p.Y(), p.Z())


def contact_area(shape_a, shape_b, tol: float = 1e-3) -> float:
    """Area shared by coplanar, opposite-facing planar faces (mm^2)."""
    fa = [(f, _plane_info(f)) for f in occ.faces(shape_a)]
    fb = [(f, _plane_info(f)) for f in occ.faces(shape_b)]
    fa = [x for x in fa if x[1]]
    fb = [x for x in fb if x[1]]
    bb_b = occ.bounding_box(shape_b)
    total = 0.0
    for f1, (n1, p1) in fa:
        bb1 = occ.bounding_box(f1)
        if not _bb_close(bb1, bb_b, tol):
            continue
        for f2, (n2, p2) in fb:
            if sum(a * b for a, b in zip(n1, n2)) > -1 + 1e-6:
                continue  # not opposite
            d = abs(sum((p2[i] - p1[i]) * n1[i] for i in range(3)))
            if d > tol:
                continue
            if not _bb_close(bb1, occ.bounding_box(f2), tol):
                continue
            op = BRepAlgoAPI_Common(f1, f2)
            if op.IsDone():
                total += occ.area(op.Shape())
    return total


def interference_volume(a, b) -> float:
    op = BRepAlgoAPI_Common(a, b)
    if not op.IsDone():
        return 0.0
    return max(0.0, occ.volume(op.Shape()))


def detect_contacts(doc: Document, contact_tol: float = 1e-3, gap_max: float = 0.5,
                    node_ids: list[str] | None = None) -> list[ContactInfo]:
    insts = [iv for iv in doc.instances() if node_ids is None or iv.node.id in node_ids]
    shapes = {iv.node.id: iv.world_shape for iv in insts}
    bbs = {k: occ.bounding_box(v) for k, v in shapes.items()}
    out = []
    for i, ia in enumerate(insts):
        for ib in insts[i + 1:]:
            a, b = ia.node.id, ib.node.id
            if bbs[a] is None or bbs[b] is None or not _bb_close(bbs[a], bbs[b], gap_max):
                continue
            try:
                dist = min_distance(shapes[a], shapes[b]).distance
            except RuntimeError:
                continue
            if dist > gap_max:
                continue
            ra = role_of(ia.node.name, ia.node.metadata.get("role"))
            rb = role_of(ib.node.name, ib.node.metadata.get("role"))
            interface = INTERFACES.get(frozenset({ra, rb}), f"{ra}-{rb}")
            if dist <= contact_tol:
                iv_vol = interference_volume(shapes[a], shapes[b])
                if iv_vol > contact_tol ** 2:
                    kind, area = "interference", 0.0
                else:
                    kind, area = "contact", contact_area(shapes[a], shapes[b], contact_tol)
            else:
                kind, area, iv_vol = "gap", 0.0, 0.0
            out.append(ContactInfo(a, b, ia.node.name, ib.node.name, kind, dist, area, iv_vol, interface))
    return out


# --- thermal resistance -------------------------------------------------------

def layer_resistance(thickness_mm: float, conductivity: float, area_mm2: float) -> float:
    """Rth = t / (k A)  [K/W] for t in mm, k in W/(m K), A in mm^2."""
    if thickness_mm <= 0 or conductivity <= 0 or area_mm2 <= 0:
        raise ValueError("thickness, conductivity and area must be > 0")
    return (thickness_mm * 1e-3) / (conductivity * area_mm2 * 1e-6)


def conductance_from_resistance(rth: float) -> float:
    if rth <= 0:
        raise ValueError("Rth must be > 0")
    return 1.0 / rth


def htc_from_resistance(rth: float, area_mm2: float) -> float:
    """Contact heat-transfer coefficient h = 1 / (Rth A)  [W/(m^2 K)]."""
    if rth <= 0 or area_mm2 <= 0:
        raise ValueError("Rth and area must be > 0")
    return 1.0 / (rth * area_mm2 * 1e-6)


def set_contact_property(doc: Document, a: str, b: str, **props) -> dict:
    """Store user-supplied thermal contact data for the pair (a, b).

    Accepted keys: resistance (K/W), conductance (W/K), htc (W/m^2K),
    tim_thickness (mm), tim_conductivity (W/mK), area (mm^2), note.
    If TIM thickness, conductivity and area are given, Rth is computed.
    """
    allowed = {"resistance", "conductance", "htc", "tim_thickness", "tim_conductivity", "area", "note",
               "interface"}
    bad = set(props) - allowed
    if bad:
        raise ValueError(f"Unknown contact properties {bad}")
    if {"tim_thickness", "tim_conductivity", "area"} <= set(props) and "resistance" not in props:
        props["resistance"] = layer_resistance(props["tim_thickness"], props["tim_conductivity"], props["area"])
    if "resistance" in props and "area" in props and "htc" not in props:
        props["htc"] = htc_from_resistance(props["resistance"], props["area"])
    if "resistance" in props and "conductance" not in props:
        props["conductance"] = conductance_from_resistance(props["resistance"])
    for c in doc.thermal["contacts"]:
        if {c["a"], c["b"]} == {a, b}:
            c.update(props)
            return c
    entry = {"a": a, "b": b, **props}
    doc.thermal["contacts"].append(entry)
    return entry


def radius_equivalent(area_mm2: float) -> float:
    return math.sqrt(area_mm2 / math.pi)
