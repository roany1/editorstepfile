"""Smart Fastener Removal: recognition, hole association and removal modes.

Recognition combines **name / part-number rules** and **geometric
evidence** computed on the exact B-Rep:

* axisymmetry: share of the surface area lying on surfaces of revolution
  (cylinder, cone, torus, sphere) about one common axis, plus planar faces
  normal to that axis;
* hexagonal prism flats (6 planar faces parallel to the axis) -> nut/bolt;
* proportions: length / outer diameter, central bore;
* relative size w.r.t. the whole assembly.

Each candidate gets a confidence in [0, 1] and a list of human-readable
reasons; nothing is removed without the user's confirmation (the UI shows
the list with check boxes). Protected components, components with an
assigned heat load and components whose geometry is too large are never
proposed automatically.

Removal modes
-------------
1. ``remove``           – delete the component only.
2. ``remove_fill``      – delete it and fill the coaxial holes in the parts
                          it fastened (exact solid filling).
3. ``simplify``         – replace with a plain cylinder enclosing the
                          fastener (geometric simplification).
4. ``thermal_equiv``    – replace with a cylinder of equal volume on the
                          same axis, keeping material and mass (thermal
                          capacity) of the original.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus

from tcad.core.model import Document
from tcad.defeaturing.features import Axis, _axis_of, is_concave_revolution, recognize_holes
from tcad.utils import occ

CATEGORIES = ["screw", "bolt", "nut", "washer", "rivet", "pin", "dowel", "circlip", "bushing", "spacer",
              "insert", "thread", "fastener"]

# (regex, category, weight). Multilingual: EN / IT / DE / FR + standards.
NAME_RULES: list[tuple[str, str, float]] = [
    (r"\b(screw|vite|viti|schraube|vis)\b", "screw", 0.9),
    (r"\b(bolt|bullone|bulloni|sechskantschraube)\b", "bolt", 0.9),
    (r"\b(nut|dado|dadi|mutter|[eé]crou)\b", "nut", 0.9),
    (r"\b(washer|rondella|rondelle|rondelle|scheibe|unterlegscheibe)\b", "washer", 0.9),
    (r"\b(rivet|rivetto|rivetti|niete)\b", "rivet", 0.9),
    (r"\b(pin|perno|perni|stift)\b", "pin", 0.7),
    (r"\b(dowel|spina|spine|passstift)\b", "dowel", 0.8),
    (r"\b(seeger|circlip|snap ?ring|anello elastico|sicherungsring)\b", "circlip", 0.9),
    (r"\b(bushing|bush|boccola|boccole|buchse)\b", "bushing", 0.7),
    (r"\b(spacer|standoff|stand-off|distanziale|distanziali|abstandshalter|colonnetta)\b", "spacer", 0.8),
    (r"\b(insert|inserto|helicoil|pem)\b", "insert", 0.7),
    (r"\b(thread|filetto|filettatura)\b", "thread", 0.6),
    (r"\b(iso|din|uni|en)[ _-]?(4762|4014|4017|4032|4035|7089|7090|7091|912|933|931|934|125|127|7380|7984|10642|1207|1580|7045|7046|2338|8734|471|472|6912)\b",
     "fastener", 0.95),
    (r"\bm(1\.6|2|2\.5|3|4|5|6|8|10|12|16|20)(x\d+(\.\d+)?)?\b", "fastener", 0.5),
    (r"\b(fastener|minuteria|hardware|befestigung)\b", "fastener", 0.6),
]


@dataclass
class GeometryEvidence:
    axisymmetric: float  # 0..1 share of area on the common axis
    axis: Axis | None
    hex_flats: int
    length: float  # extent along axis
    outer_diameter: float
    has_bore: bool
    bore_diameter: float
    bbox_diagonal: float


@dataclass
class FastenerCandidate:
    definition_id: str
    node_ids: list[str]
    name: str
    part_number: str
    category: str
    confidence: float
    reasons: list[str] = field(default_factory=list)
    evidence: GeometryEvidence | None = None
    blocked: str = ""  # non-empty: cannot be auto-selected (protected, heat load, ...)

    @property
    def auto_selectable(self) -> bool:
        return not self.blocked


def name_score(text: str, rules: list[tuple[str, str, float]] | None = None) -> tuple[float, str | None, list[str]]:
    text_l = text.lower().replace("_", " ")
    best, cat, reasons = 0.0, None, []
    specific_w = 0.0
    for rx, category, w in (rules if rules is not None else NAME_RULES):
        if re.search(rx, text_l):
            reasons.append(f"name matches '{category}' rule ({w:.2f})")
            best = max(best, w)
            # a specific category (screw, nut, ...) wins over the generic one
            if cat is None or cat == "fastener" or (category != "fastener" and w > specific_w):
                if category != "fastener":
                    specific_w = w
                cat = category if (category != "fastener" or cat is None) else cat
    return best, cat, reasons


def analyse_geometry(shape) -> GeometryEvidence:
    faces = occ.faces(shape)
    total = sum(occ.area(f) for f in faces) or 1.0
    axes: list[tuple[Axis, float]] = []
    for f in faces:
        t = BRepAdaptor_Surface(f).GetType()
        if t in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Torus):
            ax = _axis_of(f)
            a = occ.area(f)
            for i, (ax0, acc) in enumerate(axes):
                if ax0.coaxial(ax, 1e-3 * max(1.0, occ.bounding_box(shape).diagonal)):
                    axes[i] = (ax0, acc + a)
                    break
            else:
                axes.append((ax, a))
    if not axes:
        bb = occ.bounding_box(shape)
        return GeometryEvidence(0.0, None, 0, 0.0, 0.0, False, 0.0, bb.diagonal if bb else 0.0)
    axis, rev_area = max(axes, key=lambda x: x[1])
    d = axis.direction
    perp_area = 0.0
    hex_flats = 0
    other = 0.0
    radii_out, radii_bore = [], []
    for f in faces:
        s = BRepAdaptor_Surface(f)
        t = s.GetType()
        a = occ.area(f)
        if t == GeomAbs_Plane:
            n = s.Plane().Axis().Direction()
            dot = abs(n.X() * d[0] + n.Y() * d[1] + n.Z() * d[2])
            if dot > 1 - 1e-6:
                perp_area += a
            elif dot < 1e-6:
                hex_flats += 1
                other += a
            else:
                other += a
        elif t == GeomAbs_Cylinder:
            ax = _axis_of(f)
            if ax.coaxial(axis, 1e-2):
                r = s.Cylinder().Radius()
                (radii_bore if is_concave_revolution(f, ax) else radii_out).append(r)
    sym = (rev_area + perp_area) / total
    # axial extent
    ts = [axis.project(occ.point_of_vertex(v)) for v in occ.vertices(shape)]
    length = (max(ts) - min(ts)) if ts else 0.0
    bb = occ.bounding_box(shape)
    # outer diameter: largest radial distance of vertices or outer radii
    rad = [axis.distance_to_point(occ.point_of_vertex(v)) for v in occ.vertices(shape)]
    od = 2 * max(rad + radii_out) if (rad or radii_out) else 0.0
    # bore must run along the whole part length to count (nut, washer, spacer)
    has_bore = bool(radii_bore)
    return GeometryEvidence(sym, axis, hex_flats, length, od, has_bore,
                            2 * min(radii_bore) if radii_bore else 0.0, bb.diagonal if bb else 0.0)


def geometry_score(ev: GeometryEvidence, assembly_diag: float, max_size: float) -> tuple[float, str | None, list[str]]:
    reasons: list[str] = []
    if ev.axis is None:
        return 0.0, None, ["no axis of revolution"]
    if ev.bbox_diagonal > max_size:
        return 0.0, None, [f"too large ({ev.bbox_diagonal:.3g} > {max_size:.3g})"]
    score = 0.0
    hex_bonus = ev.hex_flats in (6, 12)
    sym = ev.axisymmetric + (0.3 if hex_bonus else 0.0)
    if sym >= 0.85:
        score += 0.5
        reasons.append(f"axisymmetric ({ev.axisymmetric:.0%} of area)")
    elif sym >= 0.6:
        score += 0.25
        reasons.append(f"mostly axisymmetric ({ev.axisymmetric:.0%})")
    else:
        return 0.0, None, [f"not axisymmetric ({ev.axisymmetric:.0%})"]
    if hex_bonus:
        reasons.append("hexagonal flats")
    rel = ev.bbox_diagonal / assembly_diag if assembly_diag > 0 else 1.0
    if rel < 0.1:
        score += 0.3
        reasons.append(f"small w.r.t. assembly ({rel:.1%})")
    elif rel < 0.2:
        score += 0.15
    ratio = ev.length / ev.outer_diameter if ev.outer_diameter > 0 else 0
    if ev.has_bore:
        if ratio < 0.35:
            cat = "washer"
        elif hex_bonus:
            cat = "nut"
        else:
            cat = "spacer"
        score += 0.1
        reasons.append(f"central bore Ø{ev.bore_diameter:.3g}, L/D={ratio:.2f} -> {cat}")
    else:
        if ratio >= 1.2:
            cat = "bolt" if hex_bonus else "screw"
            score += 0.15
            reasons.append(f"slender, L/D={ratio:.2f} -> {cat}")
        else:
            cat = "pin" if ratio >= 0.8 else "fastener"
    return min(score, 1.0), cat, reasons


def detect_fasteners(doc: Document, max_size: float | None = None, min_confidence: float = 0.35,
                     extra_rules: list[tuple[str, str, float]] | None = None) -> list[FastenerCandidate]:
    """Return fastener candidates (one per part definition), best first."""
    all_shapes = [iv.world_shape for iv in doc.instances()]
    if not all_shapes:
        return []
    asm_bb = occ.bounding_box(occ.make_compound(all_shapes))
    asm_diag = asm_bb.diagonal if asm_bb else 0.0
    max_size = max_size if max_size is not None else max(0.15 * asm_diag, 1e-9)
    rules = NAME_RULES + list(extra_rules or [])
    out: list[FastenerCandidate] = []
    for def_id, d in doc.definitions.items():
        nodes = doc.instances_of_definition(def_id)
        if not nodes:
            continue
        text = " ".join([d.name, d.part_number] + [n.name for n in nodes[:3]])
        ns, ncat, nreasons = name_score(text, rules)
        ev = analyse_geometry(d.shape)
        gs, gcat, greasons = geometry_score(ev, asm_diag, max_size)
        if ev.bbox_diagonal > max_size:
            gs, ns = 0.0, ns * 0.3  # big parts named "bolt" are suspicious
        conf = 1 - (1 - 0.9 * ns) * (1 - 0.8 * gs)
        if conf < min_confidence:
            continue
        cat = ncat if ncat and ncat != "fastener" else (gcat or ncat or "fastener")
        blocked = []
        if any(n.protected for n in nodes):
            blocked.append("protected")
        if any(n.id in doc.thermal.get("power", {}) for n in nodes):
            blocked.append("has heat load")
        out.append(FastenerCandidate(def_id, [n.id for n in nodes], d.name, d.part_number, cat, round(conf, 3),
                                     nreasons + greasons, ev, ", ".join(blocked)))
    out.sort(key=lambda c: -c.confidence)
    return out


# ---------------------------------------------------------------------------
# hole association and removal
# ---------------------------------------------------------------------------

def _transform_axis(axis: Axis, trsf_values) -> Axis:
    from OCP.gp import gp_Dir, gp_Pnt

    t = occ.list_to_trsf(trsf_values)
    p = gp_Pnt(*axis.origin).Transformed(t)
    d = gp_Dir(*axis.direction).Transformed(t)
    return Axis((p.X(), p.Y(), p.Z()), (d.X(), d.Y(), d.Z()))


def associated_holes(doc: Document, fastener_node_id: str, tol: float = 0.05) -> list[tuple[str, object]]:
    """Holes (in other parts) coaxial with the fastener and overlapping it
    along the axis. Returns (node_id, Feature in the part's local frame)."""
    node = doc.node(fastener_node_id)
    d = doc.definition_of(node)
    ev = analyse_geometry(d.shape)
    if ev.axis is None:
        return []
    inst = {iv.node.id: iv for iv in doc.instances()}
    f_iv = inst[fastener_node_id]
    world_axis = _transform_axis(ev.axis, f_iv.world_transform)
    f_bb = occ.bounding_box(f_iv.world_shape)
    out = []
    for nid, iv in inst.items():
        if nid == fastener_node_id or iv.definition.id == d.id:
            continue
        p_bb = occ.bounding_box(iv.world_shape)
        if p_bb is None or f_bb is None or not _bb_overlap(f_bb, p_bb, tol):
            continue
        inv = occ.trsf_to_list(occ.list_to_trsf(iv.world_transform).Inverted())
        local_axis = _transform_axis(world_axis, inv)
        for h in recognize_holes(iv.definition.shape):
            hax = Axis(h.params["axis_origin"], h.params["axis_direction"])
            if hax.coaxial(local_axis, max(tol, 0.02 * h.params["diameter"]), 1e-2):
                out.append((nid, h))
    return out


def _bb_overlap(a, b, tol) -> bool:
    return not (a.xmax < b.xmin - tol or b.xmax < a.xmin - tol or a.ymax < b.ymin - tol or b.ymax < a.ymin - tol
                or a.zmax < b.zmin - tol or b.zmax < a.zmin - tol)


@dataclass
class RemovalReport:
    removed_nodes: list[str] = field(default_factory=list)
    replaced_nodes: list[str] = field(default_factory=list)
    filled_holes: list[dict] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def apply_removal(doc: Document, candidates: list[FastenerCandidate], mode: str = "remove",
                  fill_shared_definitions: bool = False) -> RemovalReport:
    """Apply a removal mode to confirmed candidates (call inside a history
    transaction). Holes are filled per part definition; if a definition is
    shared with instances that were *not* fastened at that hole, the
    instance is made unique first unless ``fill_shared_definitions``."""
    from tcad.defeaturing.defeature import DefeatureError, remove_features
    from tcad.geometry import primitives as P

    if mode not in ("remove", "remove_fill", "simplify", "thermal_equiv"):
        raise ValueError(f"Unknown removal mode {mode}")
    rep = RemovalReport()
    holes_per_node: dict[str, list] = {}
    if mode == "remove_fill":
        for c in candidates:
            for nid in c.node_ids:
                for pid, h in associated_holes(doc, nid):
                    holes_per_node.setdefault(pid, []).append(h)
    if mode in ("remove", "remove_fill"):
        for c in candidates:
            for nid in c.node_ids:
                if doc.find_node(nid) is not None:
                    doc.remove_node(nid)
                    rep.removed_nodes.append(nid)
    else:
        for c in candidates:
            d = doc.definitions.get(c.definition_id)
            if d is None:
                continue
            ev = c.evidence or analyse_geometry(d.shape)
            if ev.axis is None:
                rep.failures.append(f"{c.name}: no axis, cannot simplify")
                continue
            r_out = ev.outer_diameter / 2
            length = max(ev.length, 1e-6)
            if mode == "thermal_equiv":
                vol = occ.volume(d.shape)
                r = math.sqrt(vol / (math.pi * length))
            else:
                r = r_out
            ts = [ev.axis.project(occ.point_of_vertex(v)) for v in occ.vertices(d.shape)]
            t0 = min(ts)
            origin = tuple(ev.axis.origin[i] + t0 * ev.axis.direction[i] for i in range(3))
            d.shape = P.cylinder(r, length, origin, ev.axis.direction)
            d.metadata["simplified_from"] = d.metadata.get("simplified_from", d.name)
            d.metadata["simplification"] = mode
            rep.replaced_nodes += c.node_ids
    # fill holes
    for pid, holes in holes_per_node.items():
        node = doc.find_node(pid)
        if node is None:
            continue
        d = doc.definition_of(node)
        if len(doc.instances_of_definition(d.id)) > 1 and not fill_shared_definitions:
            d = doc.make_instance_unique(pid)
        uniq = []
        for h in holes:
            if not any(h.faces[0].IsSame(u.faces[0]) for u in uniq):
                uniq.append(h)
        try:
            res = remove_features(d.shape, uniq)
            d.shape = res.shape
            for h in res.removed:
                rep.filled_holes.append({"node": pid, "part": node.name, "hole": h.describe()})
            for h, msg in res.failed:
                rep.failures.append(f"{node.name}: {h.describe()}: {msg}")
        except DefeatureError as exc:
            rep.failures.append(f"{node.name}: {exc}")
    return rep
