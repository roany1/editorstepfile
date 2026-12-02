"""Feature recognition on exact B-Rep solids: holes, fillets, chamfers.

The recognisers are geometric (surface type, axis, angular span, adjacency,
material side) and work on any STEP/IGES/BREP solid; they do not rely on a
feature tree, which neutral formats do not carry.

Limitations (reported, not hidden):

* modelled helical threads are not recognised as threads (cosmetic threads
  are not transferred by neutral formats anyway);
* irregular (non-circular) holes are not recognised as holes; their faces
  can still be removed with "Suppress Selected Features".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopoDS import TopoDS_Shape

from tcad.utils import occ

ANG_TOL = 1e-3  # rad
TWO_PI = 2 * math.pi


@dataclass
class Axis:
    origin: tuple[float, float, float]
    direction: tuple[float, float, float]

    def distance_to_point(self, p) -> float:
        o, d = self.origin, self.direction
        v = (p[0] - o[0], p[1] - o[1], p[2] - o[2])
        cx = v[1] * d[2] - v[2] * d[1]
        cy = v[2] * d[0] - v[0] * d[2]
        cz = v[0] * d[1] - v[1] * d[0]
        return math.sqrt(cx * cx + cy * cy + cz * cz)

    def parallel(self, other: "Axis", tol: float = ANG_TOL) -> bool:
        dot = abs(sum(a * b for a, b in zip(self.direction, other.direction)))
        return dot > math.cos(tol)

    def coaxial(self, other: "Axis", dist_tol: float = 1e-3, ang_tol: float = ANG_TOL) -> bool:
        return self.parallel(other, ang_tol) and self.distance_to_point(other.origin) < dist_tol

    def project(self, p) -> float:
        return sum((p[i] - self.origin[i]) * self.direction[i] for i in range(3))


@dataclass
class Feature:
    kind: str  # hole | fillet | chamfer
    faces: list = field(repr=False, default_factory=list)
    params: dict = field(default_factory=dict)

    @property
    def n_faces(self) -> int:
        return len(self.faces)

    def describe(self) -> str:
        p = self.params
        if self.kind == "hole":
            return (f"{p.get('hole_type', 'hole')} Ø{p.get('diameter', 0):.3g} "
                    f"depth {p.get('depth', 0):.3g} ({'through' if p.get('through') else 'blind'})")
        if self.kind == "fillet":
            return f"fillet R{p.get('radius', 0):.3g}"
        if self.kind == "chamfer":
            return f"chamfer w{p.get('width', 0):.3g}"
        return self.kind


def _axis_of(face) -> Axis | None:
    s = BRepAdaptor_Surface(face)
    t = s.GetType()
    if t == GeomAbs_Cylinder:
        ax = s.Cylinder().Axis()
    elif t == GeomAbs_Cone:
        ax = s.Cone().Axis()
    elif t == GeomAbs_Torus:
        ax = s.Torus().Axis()
    elif t == GeomAbs_Sphere:
        p = s.Sphere().Location()
        return Axis((p.X(), p.Y(), p.Z()), (0.0, 0.0, 1.0))
    else:
        return None
    o, d = ax.Location(), ax.Direction()
    return Axis((o.X(), o.Y(), o.Z()), (d.X(), d.Y(), d.Z()))


def _mid_normal(face):
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    u, v = (umin + umax) / 2, (vmin + vmax) / 2
    p, n = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, p, n)
    return (p.X(), p.Y(), p.Z()), (n.X(), n.Y(), n.Z())


def is_concave_revolution(face, axis: Axis) -> bool:
    """True if the outward material normal points towards the axis, i.e. the
    face bounds a hole (material outside the cylinder)."""
    p, n = _mid_normal(face)
    t = axis.project(p)
    foot = tuple(axis.origin[i] + t * axis.direction[i] for i in range(3))
    to_axis = tuple(foot[i] - p[i] for i in range(3))
    return sum(a * b for a, b in zip(to_axis, n)) > 0


def angular_span(face) -> float:
    umin, umax, _, _ = BRepTools.UVBounds_s(face)
    return umax - umin


def _radius(face) -> float | None:
    s = BRepAdaptor_Surface(face)
    t = s.GetType()
    if t == GeomAbs_Cylinder:
        return s.Cylinder().Radius()
    if t == GeomAbs_Torus:
        return s.Torus().MinorRadius()
    if t == GeomAbs_Sphere:
        return s.Sphere().Radius()
    return None


def _face_neighbors(shape, efmap, face) -> list:
    out = []
    for e in occ.edges(face):
        for f in occ.faces_of_edge(efmap, e):
            if not f.IsSame(face) and not any(f.IsSame(o) for o in out):
                out.append(f)
    return out


def _contains(lst, face) -> bool:
    return any(face.IsSame(f) for f in lst)


# ---------------------------------------------------------------------------
# holes
# ---------------------------------------------------------------------------

def recognize_holes(shape: TopoDS_Shape, dist_tol: float = 1e-3) -> list[Feature]:
    efmap = occ.edge_face_map(shape)
    all_faces = occ.faces(shape)
    cyl = []
    for f in all_faces:
        s = BRepAdaptor_Surface(f)
        if s.GetType() == GeomAbs_Cylinder:
            ax = _axis_of(f)
            if is_concave_revolution(f, ax):
                cyl.append((f, ax, s.Cylinder().Radius()))
    used: list = []
    holes: list[Feature] = []
    for f, ax, _ in cyl:
        if _contains(used, f):
            continue
        group = [f]
        # grow: coaxial concave cylinders/cones connected by edges
        changed = True
        while changed:
            changed = False
            for g in list(group):
                for nb in _face_neighbors(shape, efmap, g):
                    if _contains(group, nb):
                        continue
                    st = BRepAdaptor_Surface(nb).GetType()
                    if st in (GeomAbs_Cylinder, GeomAbs_Cone):
                        nax = _axis_of(nb)
                        if nax.coaxial(ax, dist_tol) and is_concave_revolution(nb, nax):
                            group.append(nb)
                            changed = True
                    elif st == GeomAbs_Plane and _is_cap_face(nb, ax, group, efmap, dist_tol):
                        group.append(nb)
                        changed = True
        # require a full revolution around the axis
        span = sum(angular_span(g) for g in group if BRepAdaptor_Surface(g).GetType() == GeomAbs_Cylinder)
        radii = [_radius(g) for g in group if BRepAdaptor_Surface(g).GetType() == GeomAbs_Cylinder]
        if span < TWO_PI - 1e-2 * len(radii) and not _closes_around(group, ax):
            continue
        used.extend(group)
        holes.append(_classify_hole(group, ax, radii, efmap))
    return holes


def _closes_around(group, ax: Axis) -> bool:
    # split cylinders: per-radius spans add up to 2π
    spans: dict[float, float] = {}
    for g in group:
        if BRepAdaptor_Surface(g).GetType() == GeomAbs_Cylinder:
            r = round(_radius(g), 6)
            spans[r] = spans.get(r, 0.0) + angular_span(g)
    return any(s >= TWO_PI - 1e-2 for s in spans.values())


def _is_cap_face(face, ax: Axis, group, efmap, dist_tol) -> bool:
    """A planar face perpendicular to the axis whose edges are all circles
    coaxial with the hole: blind-hole bottom or counterbore step."""
    s = BRepAdaptor_Surface(face)
    n = s.Plane().Axis().Direction()
    if abs(abs(n.X() * ax.direction[0] + n.Y() * ax.direction[1] + n.Z() * ax.direction[2]) - 1) > 1e-6:
        return False
    for e in occ.edges(face):
        if BRep_Tool.Degenerated_s(e):
            continue
        c = BRepAdaptor_Curve(e)
        if c.GetType() != GeomAbs_Circle:
            return False
        loc = c.Circle().Location()
        if ax.distance_to_point((loc.X(), loc.Y(), loc.Z())) > dist_tol:
            return False
        # the circle must be shared with a concave coaxial revolution face
        ok = False
        for nb in occ.faces_of_edge(efmap, e):
            if nb.IsSame(face):
                continue
            if _contains(group, nb):
                ok = True
                break
            if BRepAdaptor_Surface(nb).GetType() in (GeomAbs_Cylinder, GeomAbs_Cone):
                nax = _axis_of(nb)
                if nax.coaxial(ax, dist_tol) and is_concave_revolution(nb, nax):
                    ok = True
                    break
        if not ok:
            return False
    # an outer part face also has a circular inner wire but its outer wire
    # is not circular -> rejected above. A full disc with one circle that
    # is not adjacent to a hole cylinder is rejected too.
    return True


def _classify_hole(group, ax: Axis, radii, efmap) -> Feature:
    types = [BRepAdaptor_Surface(g).GetType() for g in group]
    n_planes = sum(1 for t in types if t == GeomAbs_Plane)
    n_cones = sum(1 for t in types if t == GeomAbs_Cone)
    distinct_r = sorted({round(r, 6) for r in radii})
    # axial extent
    ts = []
    for g in group:
        for v in occ.vertices(g):
            ts.append(ax.project(occ.point_of_vertex(v)))
    if not ts:
        bb = occ.bounding_box(occ.make_compound(group))
        ts = [ax.project((bb.xmin, bb.ymin, bb.zmin)), ax.project((bb.xmax, bb.ymax, bb.zmax))]
    depth = max(ts) - min(ts)
    # blind if a bottom closes the smallest diameter (disc face or cone tip)
    blind = False
    for g, t in zip(group, types):
        if t == GeomAbs_Plane:
            circles = [e for e in occ.edges(g) if not BRep_Tool.Degenerated_s(e)]
            if len(circles) == 1:  # full disc => bottom
                blind = True
        elif t == GeomAbs_Cone:
            if any(BRep_Tool.Degenerated_s(e) for e in occ.edges(g)):
                blind = True  # drill tip
    has_tip = any(t == GeomAbs_Cone and any(BRep_Tool.Degenerated_s(e) for e in occ.edges(g))
                  for g, t in zip(group, types))
    if has_tip:
        hole_type = "drilled"
    elif len(distinct_r) > 1 and n_planes >= 1:
        hole_type = "counterbore"
    elif n_cones:
        hole_type = "countersink"
    else:
        hole_type = "cylindrical"
    rmin = min(radii) if radii else 0.0
    return Feature("hole", list(group), {
        "diameter": 2 * rmin,
        "diameters": [2 * r for r in distinct_r],
        "depth": depth,
        "through": not blind,
        "hole_type": hole_type,
        "axis_origin": ax.origin,
        "axis_direction": ax.direction,
    })


# ---------------------------------------------------------------------------
# fillets and chamfers
# ---------------------------------------------------------------------------

def recognize_fillets(shape: TopoDS_Shape, max_radius: float = 5.0, min_radius: float = 0.0) -> list[Feature]:
    """Blend faces: partial cylinders, tori and sphere patches (not full
    revolutions, which are holes/bosses) with radius in [min, max]."""
    efmap = occ.edge_face_map(shape)
    out = []
    for f in occ.faces(shape):
        s = BRepAdaptor_Surface(f)
        t = s.GetType()
        if t not in (GeomAbs_Cylinder, GeomAbs_Torus, GeomAbs_Sphere):
            continue
        r = _radius(f)
        if r is None or not (min_radius <= r <= max_radius):
            continue
        if t == GeomAbs_Cylinder and angular_span(f) >= math.pi - 1e-6:
            continue  # half or full cylinder: hole/boss portion, not a blend
        if t == GeomAbs_Cylinder and not _tangent_to_neighbors(f, efmap):
            continue
        out.append(Feature("fillet", [f], {"radius": r, "surface": occ.surface_type_name(f),
                                           "concave": is_concave_revolution(f, _axis_of(f))}))
    return out


def _normal_at(face, pnt):
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf

    proj = GeomAPI_ProjectPointOnSurf(pnt, BRep_Tool.Surface_s(face))
    if proj.NbPoints() == 0:
        return None
    u, v = proj.LowerDistanceParameters()
    p, n = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, p, n)
    if n.Magnitude() < 1e-12:
        return None
    return n.Normalized()


def _tangent_to_neighbors(face, efmap, ang_tol_deg: float = 2.0) -> bool:
    """A blend face meets at least one neighbour tangentially (G1) along an
    edge (normals compared at the edge mid-point)."""
    for e in occ.edges(face):
        if BRep_Tool.Degenerated_s(e):
            continue
        c = BRepAdaptor_Curve(e)
        mid = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
        n0 = _normal_at(face, mid)
        if n0 is None:
            continue
        for nb in occ.faces_of_edge(efmap, e):
            if nb.IsSame(face):
                continue
            n1 = _normal_at(nb, mid)
            if n1 is not None and math.degrees(n0.Angle(n1)) < ang_tol_deg:
                return True
    return False


def recognize_chamfers(shape: TopoDS_Shape, max_width: float = 3.0,
                       min_angle_deg: float = 10.0, max_angle_deg: float = 80.0) -> list[Feature]:
    """Narrow planar (or conical) faces inclined to both neighbours across
    their long edges."""
    efmap = occ.edge_face_map(shape)
    out: list[Feature] = []
    partial_cones: list[Feature] = []
    for f in occ.faces(shape):
        s = BRepAdaptor_Surface(f)
        t = s.GetType()
        if t == GeomAbs_Plane:
            width = _planar_face_width(f)
            if width is None or width > max_width:
                continue
            nbrs = [nb for nb in _face_neighbors(shape, efmap, f)
                    if BRepAdaptor_Surface(nb).GetType() == GeomAbs_Plane]
            n0 = s.Plane().Axis().Direction()
            angles = []
            for nb in nbrs:
                n1 = BRepAdaptor_Surface(nb).Plane().Axis().Direction()
                a = math.degrees(n0.Angle(n1))
                a = min(a, 180 - a)
                angles.append(a)
            inclined = [a for a in angles if min_angle_deg <= a <= max_angle_deg]
            if len(inclined) >= 2 and len(occ.edges(f)) == 4:
                out.append(Feature("chamfer", [f], {"width": width, "angles": inclined[:2]}))
        elif t == GeomAbs_Cone:
            # conical chamfer on a cylindrical edge (convex): short axial length
            ax = _axis_of(f)
            if is_concave_revolution(f, ax):
                continue  # countersink, handled as hole
            ts = [ax.project(occ.point_of_vertex(v)) for v in occ.vertices(f)]
            if ts and (max(ts) - min(ts)) <= max_width:
                full = angular_span(f) >= TWO_PI - 1e-2
                feat = Feature("chamfer", [f], {"width": max(ts) - min(ts), "conical": True})
                if full:
                    out.append(feat)
                else:
                    partial_cones.append(feat)
    # partial convex cones are chamfer transitions around blended corners:
    # keep those tangent to a planar chamfer face, then merge connected
    # chamfer faces into chains (OCCT chamfers propagate along tangent edges
    # and a chain can only be removed as a whole).
    for pc in partial_cones:
        f = pc.faces[0]
        if any(_contains(_face_neighbors(shape, efmap, f), c.faces[0]) for c in out):
            out.append(pc)
    return _merge_connected(shape, efmap, out)


def _merge_connected(shape, efmap, feats: list[Feature]) -> list[Feature]:
    n = len(feats)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        nb_i = _face_neighbors(shape, efmap, feats[i].faces[0])
        for j in range(i + 1, n):
            if _contains(nb_i, feats[j].faces[0]):
                parent[find(i)] = find(j)
    groups: dict[int, list[Feature]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(feats[i])
    merged = []
    for g in groups.values():
        if len(g) == 1:
            merged.append(g[0])
            continue
        merged.append(Feature(g[0].kind, [f for ft in g for f in ft.faces],
                              {"width": max(ft.params.get("width", 0) for ft in g), "chain": len(g)}))
    return merged


def _planar_face_width(face) -> float | None:
    obb = occ.oriented_bounding_box(face)
    if obb is None:
        return None
    dims = sorted([obb.XHSize() * 2, obb.YHSize() * 2, obb.ZHSize() * 2])
    return dims[1]  # thickness ~0, then width, then length
