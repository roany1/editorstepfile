"""Defeaturing operations built on OCCT ``BRepAlgoAPI_Defeaturing``.

Removing the faces of a feature lets OCCT extend the neighbouring faces and
rebuild a closed, valid solid: a removed hole is *filled with material*, a
removed fillet becomes a sharp edge. Every result is checked with
BRepCheck_Analyzer; when a batch removal fails, the faces are retried one
feature at a time and unresolvable features are reported, never silently
dropped.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
from OCP.TopoDS import TopoDS_Shape

from tcad.defeaturing.features import Feature, recognize_chamfers, recognize_fillets, recognize_holes
from tcad.utils import occ

log = logging.getLogger(__name__)


class DefeatureError(RuntimeError):
    pass


@dataclass
class DefeatureResult:
    shape: TopoDS_Shape
    removed: list[Feature] = field(default_factory=list)
    failed: list[tuple[Feature, str]] = field(default_factory=list)
    volume_before: float = 0.0
    volume_after: float = 0.0
    faces_before: int = 0
    faces_after: int = 0

    @property
    def volume_change(self) -> float:
        return self.volume_after - self.volume_before

    def summary(self) -> dict:
        return {
            "removed": len(self.removed),
            "failed": [(f.describe(), msg) for f, msg in self.failed],
            "volume_before": self.volume_before,
            "volume_after": self.volume_after,
            "faces_before": self.faces_before,
            "faces_after": self.faces_after,
        }


def remove_faces(shape: TopoDS_Shape, faces: list, parallel: bool = True) -> DefeatureResult:
    """Remove the given faces and heal the solid. Raises DefeatureError."""
    if not faces:
        return DefeatureResult(shape, volume_before=occ.volume(shape), volume_after=occ.volume(shape),
                               faces_before=len(occ.faces(shape)), faces_after=len(occ.faces(shape)))
    algo = BRepAlgoAPI_Defeaturing()
    algo.SetShape(shape)
    for f in faces:
        algo.AddFaceToRemove(f)
    algo.SetRunParallel(parallel)
    algo.SetToFillHistory(False)
    algo.Build()
    if not algo.IsDone():
        raise DefeatureError("OCCT defeaturing could not rebuild the solid")
    out = algo.Shape()
    if out.IsNull() or not occ.is_valid(out):
        raise DefeatureError("Defeaturing produced an invalid solid")
    if len(occ.solids(out)) != len(occ.solids(shape)):
        raise DefeatureError("Defeaturing changed the number of solids")
    remaining = occ.faces(out)
    if any(any(f.IsSame(r) for r in remaining) for f in faces):
        raise DefeatureError("OCCT could not remove the feature (faces still present)")
    return DefeatureResult(out, volume_before=occ.volume(shape), volume_after=occ.volume(out),
                           faces_before=len(occ.faces(shape)), faces_after=len(occ.faces(out)))


def remove_features(shape: TopoDS_Shape, features: list[Feature]) -> DefeatureResult:
    """Remove features, batch first, then one-by-one fallback."""
    v0, f0 = occ.volume(shape), len(occ.faces(shape))
    if not features:
        return DefeatureResult(shape, volume_before=v0, volume_after=v0, faces_before=f0, faces_after=f0)
    try:
        res = remove_faces(shape, [f for ft in features for f in ft.faces])
        res.removed = list(features)
        return res
    except DefeatureError as exc:
        log.info("Batch defeaturing failed (%s); retrying feature by feature", exc)
    cur = shape
    removed, failed = [], []
    for ft in features:
        # faces must be looked up in the *current* shape: earlier removals
        # rebuild the solid, so match by geometry (same face may still exist)
        live = [f for f in occ.faces(cur) if any(f.IsSame(g) for g in ft.faces)]
        if len(live) != len(ft.faces):
            failed.append((ft, "feature modified by a previous removal"))
            continue
        try:
            cur = remove_faces(cur, live).shape
            removed.append(ft)
        except DefeatureError as exc:
            failed.append((ft, str(exc)))
    return DefeatureResult(cur, removed, failed, v0, occ.volume(cur), f0, len(occ.faces(cur)))


# --- convenience operations ------------------------------------------------

def remove_fillets(shape, max_radius: float = 5.0, min_radius: float = 0.0) -> DefeatureResult:
    return remove_features(shape, recognize_fillets(shape, max_radius, min_radius))


def remove_chamfers(shape, max_width: float = 3.0) -> DefeatureResult:
    return remove_features(shape, recognize_chamfers(shape, max_width))


def select_holes(holes: list[Feature], dmin: float = 0.0, dmax: float = float("inf"),
                 max_depth: float = float("inf"), through: bool | None = None) -> list[Feature]:
    out = []
    for h in holes:
        p = h.params
        if not (dmin <= p["diameter"] <= dmax):
            continue
        if p["depth"] > max_depth:
            continue
        if through is not None and p["through"] != through:
            continue
        out.append(h)
    return out


def fill_holes(shape, dmin: float = 0.0, dmax: float = float("inf"), max_depth: float = float("inf"),
               through: bool | None = None, holes: list[Feature] | None = None) -> DefeatureResult:
    """Solid hole filling: material is rebuilt, the solid stays watertight."""
    holes = holes if holes is not None else select_holes(recognize_holes(shape), dmin, dmax, max_depth, through)
    return remove_features(shape, holes)


def remove_small_faces(shape, max_area: float) -> DefeatureResult:
    faces = [f for f in occ.faces(shape) if occ.area(f) < max_area]
    feats = [Feature("small_face", [f], {"area": occ.area(f)}) for f in faces]
    return remove_features(shape, feats)


def suppress_faces(shape, faces: list) -> DefeatureResult:
    """User-selected faces ("Suppress Selected Features" / "Delete Face")."""
    return remove_features(shape, [Feature("selection", list(faces), {})])
