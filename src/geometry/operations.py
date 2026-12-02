"""Direct modelling operations on exact B-Rep shapes.

Every function returns a *new* shape and raises :class:`GeometryError` if
OCCT fails or produces an invalid result, so callers running inside a
history transaction get an automatic rollback.
"""

from __future__ import annotations

import math

from OCP.BRepAlgoAPI import (
    BRepAlgoAPI_Common,
    BRepAlgoAPI_Cut,
    BRepAlgoAPI_Fuse,
    BRepAlgoAPI_Splitter,
)
from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform, BRepBuilderAPI_Transform
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_GTrsf, gp_Pnt, gp_Trsf, gp_Vec
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopoDS import TopoDS_Shape

import OCP.collections as C

from tcad.utils import occ


class GeometryError(RuntimeError):
    pass


def _check(shape: TopoDS_Shape, what: str, require_valid: bool = True) -> TopoDS_Shape:
    if shape is None or shape.IsNull():
        raise GeometryError(f"{what}: empty result")
    if require_valid and not occ.is_valid(shape):
        raise GeometryError(f"{what}: result is not a valid B-Rep")
    return shape


def _list(shapes) -> "C.List_TopoDS_Shape":
    lst = C.List_TopoDS_Shape()
    for s in shapes:
        lst.Append(s)
    return lst


def _boolean(op_cls, args, tools, what: str, fuzzy: float = 0.0) -> TopoDS_Shape:
    op = op_cls()
    op.SetArguments(_list(args))
    op.SetTools(_list(tools))
    op.SetRunParallel(True)
    if fuzzy > 0:
        op.SetFuzzyValue(fuzzy)
    op.Build()
    if not op.IsDone():
        raise GeometryError(f"{what} failed")
    return _check(op.Shape(), what)


def fuse(shapes: list[TopoDS_Shape], unify: bool = True, fuzzy: float = 0.0) -> TopoDS_Shape:
    if len(shapes) < 2:
        raise GeometryError("Union needs at least two bodies")
    result = _boolean(BRepAlgoAPI_Fuse, shapes[:1], shapes[1:], "Boolean union", fuzzy)
    return unify_faces(result) if unify else result


def cut(target: TopoDS_Shape, tools: list[TopoDS_Shape], fuzzy: float = 0.0) -> TopoDS_Shape:
    return _boolean(BRepAlgoAPI_Cut, [target], tools, "Boolean subtraction", fuzzy)


def common(a: TopoDS_Shape, b: list[TopoDS_Shape], fuzzy: float = 0.0) -> TopoDS_Shape:
    return _boolean(BRepAlgoAPI_Common, [a], b, "Boolean intersection", fuzzy)


def split(shape: TopoDS_Shape, tools: list[TopoDS_Shape]) -> TopoDS_Shape:
    sp = BRepAlgoAPI_Splitter()
    sp.SetArguments(_list([shape]))
    sp.SetTools(_list(tools))
    sp.Build()
    if not sp.IsDone():
        raise GeometryError("Split failed")
    return _check(sp.Shape(), "Split")


def split_by_plane(shape: TopoDS_Shape, origin, normal) -> TopoDS_Shape:
    from tcad.geometry.primitives import plane

    bb = occ.bounding_box(shape)
    size = (bb.diagonal * 4) if bb else 1e4
    return split(shape, [plane(size, size, origin, normal)])


def unify_faces(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Merge coplanar / same-domain faces and edges (ShapeUpgrade_UnifySameDomain)."""
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    u.Build()
    return _check(u.Shape(), "Merge coplanar faces")


def _apply_trsf(shape: TopoDS_Shape, t: gp_Trsf, what: str) -> TopoDS_Shape:
    return _check(BRepBuilderAPI_Transform(shape, t, True).Shape(), what)


def translate(shape, dx: float, dy: float, dz: float) -> TopoDS_Shape:
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(dx, dy, dz))
    return _apply_trsf(shape, t, "Move")


def rotate(shape, angle_deg: float, axis_origin=(0, 0, 0), axis_dir=(0, 0, 1)) -> TopoDS_Shape:
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(gp_Pnt(*axis_origin), gp_Dir(*axis_dir)), math.radians(angle_deg))
    return _apply_trsf(shape, t, "Rotate")


def scale(shape, factor: float, center=(0, 0, 0)) -> TopoDS_Shape:
    if factor <= 0:
        raise GeometryError("Scale factor must be > 0")
    t = gp_Trsf()
    t.SetScale(gp_Pnt(*center), factor)
    return _apply_trsf(shape, t, "Scale")


def scale_non_uniform(shape, fx: float, fy: float, fz: float) -> TopoDS_Shape:
    if min(fx, fy, fz) <= 0:
        raise GeometryError("Scale factors must be > 0")
    g = gp_GTrsf()
    g.SetValue(1, 1, fx)
    g.SetValue(2, 2, fy)
    g.SetValue(3, 3, fz)
    return _check(BRepBuilderAPI_GTransform(shape, g, True).Shape(), "Non-uniform scale")


def mirror(shape, plane_origin=(0, 0, 0), plane_normal=(1, 0, 0)) -> TopoDS_Shape:
    t = gp_Trsf()
    t.SetMirror(gp_Ax2(gp_Pnt(*plane_origin), gp_Dir(*plane_normal)))
    return _apply_trsf(shape, t, "Mirror")


def extrude(face_or_wire, vector) -> TopoDS_Shape:
    return _check(BRepPrimAPI_MakePrism(face_or_wire, gp_Vec(*vector)).Shape(), "Extrude")


def revolve(face, axis_origin, axis_dir, angle_deg: float = 360.0) -> TopoDS_Shape:
    ax = gp_Ax1(gp_Pnt(*axis_origin), gp_Dir(*axis_dir))
    return _check(BRepPrimAPI_MakeRevol(face, ax, math.radians(angle_deg)).Shape(), "Revolve")


def shell(solid, faces_to_remove: list, thickness: float, tol: float = 1e-3) -> TopoDS_Shape:
    """Hollow a solid (negative thickness = material inside)."""
    mk = BRepOffsetAPI_MakeThickSolid()
    mk.MakeThickSolidByJoin(solid, _list(faces_to_remove), thickness, tol)
    mk.Build()
    if not mk.IsDone():
        raise GeometryError("Shell failed")
    return _check(mk.Shape(), "Shell")


def thicken(face_or_shell, thickness: float) -> TopoDS_Shape:
    mk = BRepOffsetAPI_MakeThickSolid()
    mk.MakeThickSolidBySimple(face_or_shell, thickness)
    mk.Build()
    if not mk.IsDone():
        raise GeometryError("Thicken failed")
    return _check(mk.Shape(), "Thicken")


def delete_faces(shape, faces_to_delete: list) -> TopoDS_Shape:
    """Delete faces and heal the gap (OCCT defeaturing)."""
    from tcad.defeaturing.defeature import remove_faces

    return remove_faces(shape, faces_to_delete).shape


def offset_face(shape, face, distance: float) -> TopoDS_Shape:
    """Move a planar face along its normal by ``distance`` (adds/removes a slab).

    Implemented as an exact extrusion of the face followed by a boolean.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_REVERSED

    s = BRepAdaptor_Surface(face)
    if s.GetType() != GeomAbs_Plane:
        raise GeometryError("Offset Face currently supports planar faces only")
    n = s.Plane().Axis().Direction()
    if face.Orientation() == TopAbs_REVERSED:
        n.Reverse()
    vec = gp_Vec(n.X(), n.Y(), n.Z()) * distance
    if distance > 0:
        slab = BRepPrimAPI_MakePrism(face, vec).Shape()
        return fuse([shape, slab])
    slab = BRepPrimAPI_MakePrism(face, vec).Shape()
    return cut(shape, [slab])
