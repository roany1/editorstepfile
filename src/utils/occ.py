"""Thin, documented helpers around Open CASCADE (OCP bindings).

All geometry in Thermal CAD Studio stays as exact B-Rep (``TopoDS_Shape``).
These helpers never tessellate shapes except where explicitly stated
(display, STL export).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterator, Sequence

from OCP.Bnd import Bnd_Box, Bnd_OBB
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Trsf
from OCP.Message import Message, Message_Gravity
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
    TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

import OCP.collections as occ_collections

IndexedMapOfShape = occ_collections.IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
IndexedDataMapOfShapeListOfShape = (
    occ_collections.IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher
)
LabelSequence = occ_collections.Sequence_TDF_Label

_CASTERS = {
    TopAbs_FACE: TopoDS.Face,
    TopAbs_EDGE: TopoDS.Edge,
    TopAbs_SOLID: TopoDS.Solid,
    TopAbs_SHELL: TopoDS.Shell,
    TopAbs_VERTEX: TopoDS.Vertex,
    TopAbs_WIRE: TopoDS.Wire,
    TopAbs_COMPOUND: TopoDS.Compound,
}


def silence_occt_messages() -> None:
    """Raise the OCCT console printers' threshold so that translators do not
    flood stdout. Errors are still reported through Python exceptions and
    the translators' return statuses."""
    messenger = Message.DefaultMessenger_s()
    printers = messenger.Printers()
    try:
        for printer in printers:
            printer.SetTraceLevel(Message_Gravity.Message_Fail)
    except TypeError:  # pragma: no cover - binding differences
        pass


def unique_subshapes(shape: TopoDS_Shape, kind) -> list:
    """Return the topologically unique sub-shapes of ``kind`` (cast to the
    proper TopoDS subtype), in a deterministic order."""
    if shape is None or shape.IsNull():
        return []
    m = IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    cast = _CASTERS.get(kind, lambda s: s)
    return [cast(m.FindKey(i)) for i in range(1, m.Size() + 1)]


def iter_explorer(shape: TopoDS_Shape, kind) -> Iterator:
    """Iterate sub-shapes with ``TopExp_Explorer`` (may repeat shared ones)."""
    exp = TopExp_Explorer(shape, kind)
    cast = _CASTERS.get(kind, lambda s: s)
    while exp.More():
        yield cast(exp.Current())
        exp.Next()


def faces(shape):
    return unique_subshapes(shape, TopAbs_FACE)


def edges(shape):
    return unique_subshapes(shape, TopAbs_EDGE)


def solids(shape):
    return unique_subshapes(shape, TopAbs_SOLID)


def shells(shape):
    return unique_subshapes(shape, TopAbs_SHELL)


def vertices(shape):
    return unique_subshapes(shape, TopAbs_VERTEX)


def edge_face_map(shape) -> IndexedDataMapOfShapeListOfShape:
    m = IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, m)
    return m


def faces_of_edge(efmap, edge) -> list:
    if not efmap.Contains(edge):
        return []
    return [TopoDS.Face(f) for f in efmap.FindFromKey(edge)]


def make_compound(shapes: Sequence[TopoDS_Shape]) -> TopoDS_Compound:
    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)
    for s in shapes:
        if s is not None and not s.IsNull():
            builder.Add(comp, s)
    return comp


def is_valid(shape: TopoDS_Shape) -> bool:
    if shape is None or shape.IsNull():
        return False
    return bool(BRepCheck_Analyzer(shape).IsValid())


def volume(shape: TopoDS_Shape) -> float:
    if shape is None or shape.IsNull():
        return 0.0
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    return float(g.Mass())


def area(shape: TopoDS_Shape) -> float:
    if shape is None or shape.IsNull():
        return 0.0
    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, g)
    return float(g.Mass())


def length(shape: TopoDS_Shape) -> float:
    g = GProp_GProps()
    BRepGProp.LinearProperties_s(shape, g)
    return float(g.Mass())


def center_of_mass(shape: TopoDS_Shape) -> tuple[float, float, float]:
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    p = g.CentreOfMass()
    return (p.X(), p.Y(), p.Z())


@dataclass(frozen=True)
class BBox:
    xmin: float
    ymin: float
    zmin: float
    xmax: float
    ymax: float
    zmax: float

    @property
    def size(self) -> tuple[float, float, float]:
        return (self.xmax - self.xmin, self.ymax - self.ymin, self.zmax - self.zmin)

    @property
    def center(self) -> tuple[float, float, float]:
        return (
            (self.xmin + self.xmax) / 2,
            (self.ymin + self.ymax) / 2,
            (self.zmin + self.zmax) / 2,
        )

    @property
    def diagonal(self) -> float:
        return math.sqrt(sum(d * d for d in self.size))

    def as_dict(self) -> dict:
        return {
            "min": [self.xmin, self.ymin, self.zmin],
            "max": [self.xmax, self.ymax, self.zmax],
            "size": list(self.size),
        }


def bounding_box(shape: TopoDS_Shape, optimal: bool = True) -> BBox | None:
    if shape is None or shape.IsNull():
        return None
    box = Bnd_Box()
    if optimal:
        BRepBndLib.AddOptimal_s(shape, box, False, False)
    else:
        BRepBndLib.Add_s(shape, box, False)
    if box.IsVoid():
        return None
    pmin, pmax = box.CornerMin(), box.CornerMax()
    return BBox(pmin.X(), pmin.Y(), pmin.Z(), pmax.X(), pmax.Y(), pmax.Z())


def oriented_bounding_box(shape: TopoDS_Shape) -> Bnd_OBB | None:
    if shape is None or shape.IsNull():
        return None
    obb = Bnd_OBB()
    BRepBndLib.AddOBB_s(shape, obb, False, True, False)
    if obb.IsVoid():
        return None
    return obb


# --- transforms ---------------------------------------------------------

IDENTITY: tuple[float, ...] = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)


def trsf_to_list(t: gp_Trsf) -> list[float]:
    """Row-major 3x4 matrix [R | T] (12 floats)."""
    return [float(t.Value(r, c)) for r in (1, 2, 3) for c in (1, 2, 3, 4)]


def list_to_trsf(values: Sequence[float]) -> gp_Trsf:
    t = gp_Trsf()
    if values is None or len(values) != 12:
        return t
    if all(abs(a - b) < 1e-15 for a, b in zip(values, IDENTITY)):
        return t
    t.SetValues(*[float(v) for v in values])
    return t


def multiply(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """Compose two 3x4 row-major transforms: result = a * b."""
    ta = list_to_trsf(a)
    tb = list_to_trsf(b)
    return trsf_to_list(ta.Multiplied(tb))


def located(shape: TopoDS_Shape, values: Sequence[float]) -> TopoDS_Shape:
    """Return ``shape`` placed with the given transform (shared geometry)."""
    return shape.Moved(TopLoc_Location(list_to_trsf(values)))


def surface_type_name(face) -> str:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import (
        GeomAbs_BezierSurface,
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_SurfaceOfExtrusion,
        GeomAbs_SurfaceOfRevolution,
        GeomAbs_Torus,
    )

    names = {
        GeomAbs_Plane: "plane",
        GeomAbs_Cylinder: "cylinder",
        GeomAbs_Cone: "cone",
        GeomAbs_Sphere: "sphere",
        GeomAbs_Torus: "torus",
        GeomAbs_BezierSurface: "bezier",
        GeomAbs_BSplineSurface: "bspline",
        GeomAbs_SurfaceOfRevolution: "revolution",
        GeomAbs_SurfaceOfExtrusion: "extrusion",
    }
    return names.get(BRepAdaptor_Surface(face).GetType(), "other")


def tolerance_max(shape) -> float:
    from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance

    return float(ShapeAnalysis_ShapeTolerance().Tolerance(shape, 1))


def point_of_vertex(v) -> tuple[float, float, float]:
    p = BRep_Tool.Pnt_s(v)
    return (p.X(), p.Y(), p.Z())
