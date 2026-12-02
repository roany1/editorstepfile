"""CFD pre-processing: fluid domains, leak detection, lids, fans, BCs.

The fluid regions are computed with exact Boolean operations:

    region = box(enclosure bbox + margin)  minus  union(all solids)

The result is split into connected solids. A solid touching the outer box
is *external* air; any other solid is an *internal cavity*. If an enclosure
is expected to be closed but no internal cavity is found, the inside is
connected to the outside: a **leak**. Openings can be closed with *lids*
(separate plug bodies, the part geometry is not changed) and the check
repeated.

Fan and boundary-condition data are pre-processing inputs for the external
solver; nothing here computes a flow solution.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tcad.core.model import Document
from tcad.geometry import operations as O
from tcad.geometry import primitives as P
from tcad.utils import occ


@dataclass
class FluidResult:
    external: list = field(default_factory=list)  # TopoDS_Solid
    internal: list = field(default_factory=list)
    margin: float = 0.0

    @property
    def has_internal_cavity(self) -> bool:
        return bool(self.internal)

    def volumes(self) -> dict:
        return {"external": sum(occ.volume(s) for s in self.external),
                "internal": [occ.volume(s) for s in self.internal]}


def _solids_of(doc: Document, node_ids=None):
    insts = doc.instances(visible_only=True)
    if node_ids is not None:
        keep = set()
        for nid in node_ids:
            keep |= {iv.node.id for iv in doc.instances(doc.node(nid))}
        insts = [iv for iv in insts if iv.node.id in keep]
    return [iv.world_shape for iv in insts]


def fluid_regions(doc: Document, margin: float = 0.0, node_ids=None, min_volume: float = 1e-6) -> FluidResult:
    shapes = _solids_of(doc, node_ids)
    if not shapes:
        raise ValueError("No visible solids")
    bb = occ.bounding_box(occ.make_compound(shapes))
    # a small positive margin is always used so the outer region exists
    m = max(margin, 1e-3 * bb.diagonal)
    box = P.box(bb.size[0] + 2 * m, bb.size[1] + 2 * m, bb.size[2] + 2 * m, (bb.xmin - m, bb.ymin - m, bb.zmin - m))
    fluid = O.cut(box, shapes)
    outer = occ.bounding_box(box)
    res = FluidResult(margin=m)
    tol = 1e-6 * outer.diagonal + 1e-7
    for s in occ.solids(fluid):
        if occ.volume(s) < min_volume:
            continue
        sb = occ.bounding_box(s)
        touches = (abs(sb.xmin - outer.xmin) < tol or abs(sb.ymin - outer.ymin) < tol
                   or abs(sb.zmin - outer.zmin) < tol or abs(sb.xmax - outer.xmax) < tol
                   or abs(sb.ymax - outer.ymax) < tol or abs(sb.zmax - outer.zmax) < tol)
        (res.external if touches else res.internal).append(s)
    return res


def _point_in(solid, point, tol=1e-7) -> bool:
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN

    c = BRepClass3d_SolidClassifier(solid, gp_Pnt(*point), tol)
    return c.State() == TopAbs_IN


@dataclass
class LeakResult:
    leak: bool
    region: object | None  # the fluid solid containing the probe point
    region_volume: float
    message: str


def leak_check(doc: Document, probe_point, margin: float = 0.0, node_ids=None) -> LeakResult:
    """Is the fluid at ``probe_point`` (a point inside the enclosure, in air)
    connected to the outside? Small closed pockets elsewhere (e.g. under a
    screw tip) do not affect the answer."""
    res = fluid_regions(doc, margin, node_ids)
    for s in res.external:
        if _point_in(s, probe_point):
            return LeakResult(True, s, occ.volume(s), "Probe region is connected to the exterior: leak")
    for s in res.internal:
        if _point_in(s, probe_point):
            return LeakResult(False, s, occ.volume(s), "Probe region is a closed internal cavity")
    raise ValueError("Probe point lies inside a solid, not in a fluid region")


def external_domain(doc: Document, margins=(1.0, 1.0, 1.0, 1.0, 1.0, 1.0), node_ids=None):
    """Exact external flow domain: box with per-side margins (-x,+x,-y,+y,-z,+z)
    minus all solids, without sealed internal cavities."""
    shapes = _solids_of(doc, node_ids)
    bb = occ.bounding_box(occ.make_compound(shapes))
    mx0, mx1, my0, my1, mz0, mz1 = margins
    box = P.box(bb.size[0] + mx0 + mx1, bb.size[1] + my0 + my1, bb.size[2] + mz0 + mz1,
                (bb.xmin - mx0, bb.ymin - my0, bb.zmin - mz0))
    fluid = O.cut(box, shapes)
    if min(margins) <= 0:
        return fluid
    # keep only the region(s) connected to the outer boundary: sealed
    # internal cavities belong to separate (internal) fluid regions
    outer = occ.bounding_box(box)
    tol = 1e-6 * outer.diagonal + 1e-7
    keep = []
    for s in occ.solids(fluid):
        sb = occ.bounding_box(s)
        if (abs(sb.xmin - outer.xmin) < tol or abs(sb.xmax - outer.xmax) < tol or abs(sb.ymin - outer.ymin) < tol
                or abs(sb.ymax - outer.ymax) < tol or abs(sb.zmin - outer.zmin) < tol
                or abs(sb.zmax - outer.zmax) < tol):
            keep.append(s)
    return keep[0] if len(keep) == 1 else occ.make_compound(keep)


def add_fluid_region(doc: Document, solid, name: str):
    group = next((c for c in doc.root.children if c.is_assembly and c.name == "Fluid_Domains"), None)
    if group is None:
        group = doc.add_assembly("Fluid_Domains")
    node = doc.add_part(name, solid, group, color=(0.3, 0.6, 1.0))
    node.metadata["role"] = "fluid"
    doc.definition_of(node).metadata["fluid_domain"] = True
    return node


def create_lids(doc: Document, node_id: str, holes) -> list:
    """Create plug bodies ("lids") closing the given through-openings of a
    part, without modifying the part. Each lid is the exact cylinder (or
    stack of cylinders) of the hole on its axis, placed like the part."""
    node = doc.node(node_id)
    created = []
    group = next((c for c in doc.root.children if c.is_assembly and c.name == "Lids"), None)
    if group is None:
        group = doc.add_assembly("Lids")
    world = next(iv.world_transform for iv in doc.instances() if iv.node.id == node_id)
    for i, h in enumerate(holes, 1):
        ax_o, ax_d = h.params["axis_origin"], h.params["axis_direction"]
        from tcad.defeaturing.features import Axis

        ax = Axis(ax_o, ax_d)
        ts = [ax.project(occ.point_of_vertex(v)) for f in h.faces for v in occ.vertices(f)]
        t0, t1 = min(ts), max(ts)
        origin = tuple(ax_o[k] + t0 * ax_d[k] for k in range(3))
        plug = P.cylinder(h.params["diameter"] / 2, max(t1 - t0, 1e-6), origin, ax_d)
        lid = doc.add_part(f"Lid_{node.name}_{i}", plug, group, world, color=(1.0, 0.8, 0.0))
        lid.metadata["role"] = "lid"
        lid.metadata["closes"] = node_id
        created.append(lid)
    return created


# --- fans and boundary conditions (solver inputs) ------------------------------

FAN_MODES = ("push", "pull", "push-pull")


def define_fan(doc: Document, node_id: str, direction, diameter: float, flow_rate: float | None = None,
               static_pressure: float | None = None, curve: list | None = None, rpm: float | None = None,
               mode: str = "push") -> dict:
    """Store fan data (SI: flow m^3/s, pressure Pa). ``curve`` is a list of
    [flow, pressure] points with decreasing pressure."""
    if mode not in FAN_MODES:
        raise ValueError(f"mode must be one of {FAN_MODES}")
    if diameter <= 0:
        raise ValueError("diameter must be > 0")
    if curve:
        flows = [p[0] for p in curve]
        if flows != sorted(flows):
            raise ValueError("Fan curve flow values must increase")
    doc.node(node_id)
    fans = doc.thermal.setdefault("fans", {})
    fans[node_id] = {"direction": list(direction), "diameter": diameter, "flow_rate": flow_rate,
                     "static_pressure": static_pressure, "curve": curve, "rpm": rpm, "mode": mode}
    return fans[node_id]


BC_TYPES = ("inlet", "outlet", "wall", "symmetry", "opening", "vent")


def add_boundary_condition(doc: Document, bc_type: str, node_id: str, face_index: int, **params) -> dict:
    """Attach a boundary condition to face ``face_index`` (order of
    ``occ.faces(definition.shape)``) of an instance. The face centroid and
    area are stored too, so the BC can be re-identified after edits."""
    if bc_type not in BC_TYPES:
        raise ValueError(f"bc_type must be one of {BC_TYPES}")
    node = doc.node(node_id)
    d = doc.definition_of(node)
    faces = occ.faces(d.shape)
    if not 0 <= face_index < len(faces):
        raise IndexError("face index out of range")
    f = faces[face_index]
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(f, g)
    c = g.CentreOfMass()
    bc = {"type": bc_type, "node_id": node_id, "face_index": face_index, "area": g.Mass(),
          "centroid": [c.X(), c.Y(), c.Z()], "params": params}
    doc.thermal["boundary_conditions"].append(bc)
    return bc
