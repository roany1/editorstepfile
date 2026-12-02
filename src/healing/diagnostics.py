"""Geometry diagnostics (Check Geometry / Solid validity / Watertight ...).

Uses BRepCheck_Analyzer, topology maps and BOPAlgo_CheckerSI.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopoDS import TopoDS_Shape

from tcad.utils import occ


@dataclass
class GeometryReport:
    valid: bool
    n_solids: int
    n_shells: int
    n_faces: int
    n_edges: int
    open_shells: int
    free_edges: int
    non_manifold_edges: int
    degenerated_edges: int
    small_edges: int
    small_faces: int
    inverted_solids: int
    disconnected_bodies: int
    max_tolerance: float
    volume: float
    self_intersections: int | None = None
    watertight: bool = False
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.valid and self.watertight and not self.issues

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ok"] = self.ok
        return d


def check_geometry(shape: TopoDS_Shape, small_edge: float = 1e-3, small_face: float = 1e-4,
                   self_intersection: bool = False) -> GeometryReport:
    if shape is None or shape.IsNull():
        raise ValueError("Null shape")
    valid = bool(BRepCheck_Analyzer(shape).IsValid())
    solids = occ.solids(shape)
    shells = occ.shells(shape)
    faces = occ.faces(shape)
    edges = occ.edges(shape)
    efmap = occ.edge_face_map(shape)

    free = nonman = degen = small_e = 0
    for e in edges:
        if BRep_Tool.Degenerated_s(e):
            degen += 1
            continue
        adj = occ.faces_of_edge(efmap, e)
        n = len(adj)
        if n == 1 and not BRep_Tool.IsClosed_s(e, adj[0]):
            free += 1
        elif n > 2:
            nonman += 1
        if occ.length(e) < small_edge:
            small_e += 1
    small_f = sum(1 for f in faces if occ.area(f) < small_face)
    open_shells = sum(1 for s in shells if not BRep_Tool.IsClosed_s(s))
    inverted = sum(1 for s in solids if occ.volume(s) < 0)

    issues: list[str] = []
    if not valid:
        issues.append("BRepCheck reports invalid topology/geometry")
    if open_shells:
        issues.append(f"{open_shells} open shell(s)")
    if free:
        issues.append(f"{free} free (boundary) edge(s): model is not watertight")
    if nonman:
        issues.append(f"{nonman} non-manifold edge(s)")
    if small_e:
        issues.append(f"{small_e} edge(s) shorter than {small_edge}")
    if small_f:
        issues.append(f"{small_f} face(s) smaller than {small_face}")
    if inverted:
        issues.append(f"{inverted} inside-out solid(s)")
    if not solids and faces:
        issues.append("No solid: surface/shell model only")

    n_si = None
    if self_intersection:
        n_si = detect_self_intersections(shape)
        if n_si:
            issues.append(f"{n_si} self-intersection(s)")

    return GeometryReport(
        valid=valid,
        n_solids=len(solids),
        n_shells=len(shells),
        n_faces=len(faces),
        n_edges=len(edges),
        open_shells=open_shells,
        free_edges=free,
        non_manifold_edges=nonman,
        degenerated_edges=degen,
        small_edges=small_e,
        small_faces=small_f,
        inverted_solids=inverted,
        disconnected_bodies=max(0, len(solids) - 1),
        max_tolerance=occ.tolerance_max(shape),
        volume=occ.volume(shape),
        self_intersections=n_si,
        watertight=bool(solids) and free == 0 and open_shells == 0,
        issues=issues,
    )


def detect_self_intersections(shape: TopoDS_Shape) -> int:
    """Number of sub-shape interference pairs found by BOPAlgo_CheckerSI
    (the engine of OCCT's ``bopcheck``). 0 = no self-intersection. For a
    compound, touching or overlapping bodies are reported as interferences.

    The data-structure reference is consumed inside this function so it never
    outlives the checker (avoids a dangling native reference)."""
    import OCP.collections as C
    from OCP.BOPAlgo import BOPAlgo_CheckerSI

    checker = BOPAlgo_CheckerSI()
    args = C.List_TopoDS_Shape()
    args.Append(shape)
    checker.SetArguments(args)
    checker.SetRunParallel(True)
    checker.Perform()
    n = int(checker.DS().Interferences().Size())
    if n == 0 and checker.HasErrors():
        n = 1  # the check itself failed on corrupt input: report as a problem
    return n
