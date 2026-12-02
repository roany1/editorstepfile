"""Geometry repair (ShapeFix, sewing, shell-to-solid, tolerance limits).

Each function returns a new shape plus, through :func:`repair_pipeline`, a
before/after diagnostic report.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.ShapeFix import ShapeFix_Shape, ShapeFix_ShapeTolerance, ShapeFix_Solid, ShapeFix_Wireframe
from OCP.ShapeUpgrade import ShapeUpgrade_RemoveInternalWires
from OCP.TopoDS import TopoDS_Shape

from tcad.healing.diagnostics import GeometryReport, check_geometry
from tcad.utils import occ


class RepairError(RuntimeError):
    pass


def fix_shape(shape: TopoDS_Shape, precision: float = 1e-6, max_tol: float = 1e-2) -> TopoDS_Shape:
    """General ShapeFix_Shape pass (wires, edges, faces, shells, solids)."""
    sf = ShapeFix_Shape(shape)
    sf.SetPrecision(precision)
    sf.SetMinTolerance(precision)
    sf.SetMaxTolerance(max_tol)
    sf.Perform()
    out = sf.Shape()
    if out.IsNull():
        raise RepairError("ShapeFix produced an empty shape")
    return out


def sew_faces(shape: TopoDS_Shape, tolerance: float = 1e-3) -> TopoDS_Shape:
    """Stitch faces / close gaps up to ``tolerance``."""
    sew = BRepBuilderAPI_Sewing(tolerance)
    sew.Add(shape)
    sew.Perform()
    out = sew.SewedShape()
    if out.IsNull():
        raise RepairError("Sewing failed")
    return out


def shell_to_solid(shape: TopoDS_Shape) -> TopoDS_Shape:
    """Convert closed shells into correctly oriented solids."""
    shells = occ.shells(shape)
    if not shells:
        raise RepairError("No shell to convert")
    out = []
    for sh in shells:
        mk = BRepBuilderAPI_MakeSolid(sh)
        if not mk.IsDone():
            raise RepairError("MakeSolid failed")
        sf = ShapeFix_Solid(mk.Solid())
        sf.Perform()
        out.append(sf.Solid())
    return out[0] if len(out) == 1 else occ.make_compound(out)


def fix_tolerances(shape: TopoDS_Shape, tmin: float = 1e-7, tmax: float = 1e-3) -> TopoDS_Shape:
    """Clamp vertex/edge/face tolerances into [tmin, tmax] (in place on a copy)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

    copy = BRepBuilderAPI_Copy(shape, True, False).Shape()
    ShapeFix_ShapeTolerance().LimitTolerance(copy, tmin, tmax)
    return copy


def fix_small_edges(shape: TopoDS_Shape, precision: float = 1e-3) -> TopoDS_Shape:
    wf = ShapeFix_Wireframe(shape)
    wf.SetPrecision(precision)
    wf.ModeDropSmallEdges = True
    wf.FixSmallEdges()
    wf.FixWireGaps()
    return wf.Shape()


def remove_internal_wires(shape: TopoDS_Shape, min_area: float) -> TopoDS_Shape:
    """Remove internal wires (small holes in faces) with area below ``min_area``."""
    r = ShapeUpgrade_RemoveInternalWires(shape)
    r.MinArea = min_area
    r.RemoveFaceMode = True
    r.Perform()
    return r.GetResult()


def remove_duplicate_bodies(shape: TopoDS_Shape, tol: float = 1e-6) -> tuple[TopoDS_Shape, int]:
    """Drop solids that are geometrically identical and coincident."""
    from tcad.geometry.properties import geometric_signature

    kept, keys, removed = [], set(), 0
    for s in occ.solids(shape):
        bb = occ.bounding_box(s)
        key = (geometric_signature(s), tuple(round(v / max(tol, 1e-9)) * tol for v in (bb.xmin, bb.ymin, bb.zmin)))
        if key in keys:
            removed += 1
            continue
        keys.add(key)
        kept.append(s)
    if removed == 0:
        return shape, 0
    return (kept[0] if len(kept) == 1 else occ.make_compound(kept)), removed


@dataclass
class RepairResult:
    shape: TopoDS_Shape
    before: GeometryReport
    after: GeometryReport
    steps: list[str] = field(default_factory=list)

    @property
    def improved(self) -> bool:
        return len(self.after.issues) <= len(self.before.issues)


def repair_pipeline(shape: TopoDS_Shape, sew_tolerance: float = 1e-3, precision: float = 1e-6,
                    max_tol: float = 1e-2) -> RepairResult:
    """Automatic repair: diagnose -> sew (if open) -> ShapeFix -> make solids
    -> clamp tolerances -> diagnose. The result is only accepted if it is a
    valid B-Rep; otherwise :class:`RepairError` is raised and the caller keeps
    the original."""
    before = check_geometry(shape)
    steps: list[str] = []
    cur = shape
    if before.free_edges or before.open_shells or (before.n_faces and not before.n_solids):
        cur = sew_faces(cur, sew_tolerance)
        steps.append(f"sewing (tol {sew_tolerance})")
    cur = fix_shape(cur, precision, max_tol)
    steps.append("ShapeFix_Shape")
    if not occ.solids(cur) and occ.shells(cur):
        try:
            cur = shell_to_solid(cur)
            steps.append("shell -> solid")
        except RepairError:
            pass
    cur = fix_tolerances(cur, precision, max_tol)
    steps.append(f"tolerance clamp [{precision}, {max_tol}]")
    after = check_geometry(cur)
    if not after.valid:
        raise RepairError("Repair did not produce a valid B-Rep; original kept")
    return RepairResult(cur, before, after, steps)
