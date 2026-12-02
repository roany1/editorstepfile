"""Exact B-Rep primitives (dimensions in model units, default mm)."""

from __future__ import annotations

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt
from OCP.TopoDS import TopoDS_Shape

from tcad.utils import occ


def _ax(origin, direction) -> gp_Ax2:
    return gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction))


def _positive(**vals) -> None:
    for k, v in vals.items():
        if not v > 0:
            raise ValueError(f"{k} must be > 0 (got {v})")


def box(dx: float, dy: float, dz: float, origin=(0.0, 0.0, 0.0)) -> TopoDS_Shape:
    _positive(dx=dx, dy=dy, dz=dz)
    return BRepPrimAPI_MakeBox(gp_Pnt(*origin), dx, dy, dz).Shape()


def cylinder(radius: float, height: float, origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0)) -> TopoDS_Shape:
    _positive(radius=radius, height=height)
    return BRepPrimAPI_MakeCylinder(_ax(origin, direction), radius, height).Shape()


def sphere(radius: float, center=(0.0, 0.0, 0.0)) -> TopoDS_Shape:
    _positive(radius=radius)
    return BRepPrimAPI_MakeSphere(gp_Pnt(*center), radius).Shape()


def cone(r1: float, r2: float, height: float, origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0)) -> TopoDS_Shape:
    _positive(height=height)
    if r1 < 0 or r2 < 0 or (r1 == 0 and r2 == 0) or r1 == r2:
        raise ValueError("Cone radii must be >= 0, not both zero and different")
    return BRepPrimAPI_MakeCone(_ax(origin, direction), r1, r2, height).Shape()


def plane(size_u: float, size_v: float, origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0)) -> TopoDS_Shape:
    _positive(size_u=size_u, size_v=size_v)
    pln = gp_Pln(gp_Pnt(*origin), gp_Dir(*normal))
    return BRepBuilderAPI_MakeFace(pln, -size_u / 2, size_u / 2, -size_v / 2, size_v / 2).Shape()


def bounding_box_solid(shape: TopoDS_Shape, margin: float = 0.0) -> TopoDS_Shape:
    bb = occ.bounding_box(shape)
    if bb is None:
        raise ValueError("Empty shape")
    sx, sy, sz = bb.size
    return box(sx + 2 * margin, sy + 2 * margin, max(sz, 1e-6) + 2 * margin,
               (bb.xmin - margin, bb.ymin - margin, bb.zmin - margin))


def oriented_bounding_box_solid(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Exact solid box matching the OCCT oriented bounding box (Bnd_OBB)."""
    from OCP.gp import gp_Ax3, gp_Trsf
    from OCP.TopLoc import TopLoc_Location

    obb = occ.oriented_bounding_box(shape)
    if obb is None:
        raise ValueError("Empty shape")
    hx, hy, hz = obb.XHSize(), obb.YHSize(), obb.ZHSize()
    hz = max(hz, 1e-6)
    local = box(2 * hx, 2 * hy, 2 * hz, (-hx, -hy, -hz))
    c = obb.Center()
    ax3 = gp_Ax3(gp_Pnt(c.X(), c.Y(), c.Z()), gp_Dir(obb.ZDirection()), gp_Dir(obb.XDirection()))
    t = gp_Trsf()
    t.SetTransformation(ax3)  # global -> local
    return local.Moved(TopLoc_Location(t.Inverted()))
