"""Measurement and mass-property tools (exact, B-Rep based)."""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopoDS import TopoDS_Shape

from tcad.utils import occ


@dataclass
class ShapeProperties:
    volume: float
    area: float
    bbox_size: tuple[float, float, float]
    bbox_min: tuple[float, float, float]
    center_of_mass: tuple[float, float, float] | None
    n_solids: int
    n_shells: int
    n_faces: int
    n_edges: int
    n_vertices: int
    valid: bool
    mass: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def properties(shape: TopoDS_Shape, density: float | None = None) -> ShapeProperties:
    """``density`` in kg/m^3 with geometry in mm gives mass in kg."""
    bb = occ.bounding_box(shape)
    vol = occ.volume(shape)
    n_solids = len(occ.solids(shape))
    return ShapeProperties(
        volume=vol,
        area=occ.area(shape),
        bbox_size=bb.size if bb else (0.0, 0.0, 0.0),
        bbox_min=(bb.xmin, bb.ymin, bb.zmin) if bb else (0.0, 0.0, 0.0),
        center_of_mass=occ.center_of_mass(shape) if n_solids else None,
        n_solids=n_solids,
        n_shells=len(occ.shells(shape)),
        n_faces=len(occ.faces(shape)),
        n_edges=len(occ.edges(shape)),
        n_vertices=len(occ.vertices(shape)),
        valid=occ.is_valid(shape),
        mass=(vol * 1e-9 * density) if density is not None else None,
    )


@dataclass
class DistanceResult:
    distance: float
    point_a: tuple[float, float, float]
    point_b: tuple[float, float, float]


def min_distance(a: TopoDS_Shape, b: TopoDS_Shape) -> DistanceResult:
    d = BRepExtrema_DistShapeShape(a, b)
    d.Perform()
    if not d.IsDone() or d.NbSolution() == 0:
        raise RuntimeError("Distance computation failed")
    pa, pb = d.PointOnShape1(1), d.PointOnShape2(1)
    return DistanceResult(d.Value(), (pa.X(), pa.Y(), pa.Z()), (pb.X(), pb.Y(), pb.Z()))


def angle_between_faces(f1, f2) -> float:
    """Angle in degrees between two planar faces' normals."""
    s1, s2 = BRepAdaptor_Surface(f1), BRepAdaptor_Surface(f2)
    if s1.GetType() != GeomAbs_Plane or s2.GetType() != GeomAbs_Plane:
        raise ValueError("Angle measurement requires two planar faces")
    n1 = s1.Plane().Axis().Direction()
    n2 = s2.Plane().Axis().Direction()
    return math.degrees(n1.Angle(n2))


def radius_of(sub) -> float:
    """Radius of a cylindrical face or a circular edge."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

    if sub.ShapeType() == TopAbs_FACE:
        s = BRepAdaptor_Surface(sub)
        if s.GetType() == GeomAbs_Cylinder:
            return s.Cylinder().Radius()
    elif sub.ShapeType() == TopAbs_EDGE:
        c = BRepAdaptor_Curve(sub)
        if c.GetType() == GeomAbs_Circle:
            return c.Circle().Radius()
    raise ValueError("Selected element is not circular")


def geometric_signature(shape: TopoDS_Shape, digits: int = 3) -> str:
    """Placement-independent signature used to find identical components:
    rounded volume, area, sorted bounding-box extents of the OBB and the
    face/edge counts."""
    obb = occ.oriented_bounding_box(shape)
    dims = sorted([obb.XHSize(), obb.YHSize(), obb.ZHSize()]) if obb else [0, 0, 0]
    data = (
        round(occ.volume(shape), digits),
        round(occ.area(shape), digits),
        tuple(round(2 * d, digits - 1) for d in dims),
        len(occ.faces(shape)),
        len(occ.edges(shape)),
    )
    return hashlib.sha1(repr(data).encode()).hexdigest()[:16]
