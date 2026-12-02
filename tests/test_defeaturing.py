"""Hole recognition/filling, fillets, chamfers (numeric verification)."""
import math

import pytest

from tcad.defeaturing import defeature as D
from tcad.defeaturing.features import recognize_chamfers, recognize_fillets, recognize_holes
from tcad.utils import occ
from tcad.utils.demo_models import PLATE


def test_hole_recognition(plate):
    holes = recognize_holes(plate)
    assert len(holes) == 3
    kinds = sorted((h.params["hole_type"], h.params["through"], round(h.params["diameter"], 6)) for h in holes)
    assert kinds == [("counterbore", True, 5.5), ("cylindrical", False, 4.0), ("cylindrical", True, 6.0)]
    blind = next(h for h in holes if not h.params["through"])
    assert blind.params["depth"] == pytest.approx(PLATE["blind_depth"])


def test_fill_through_hole_exact_volume(plate):
    res = D.fill_holes(plate, dmin=5.9, dmax=6.1)
    assert len(res.removed) == 1 and occ.is_valid(res.shape)
    assert res.volume_change == pytest.approx(math.pi * 3 ** 2 * 10, rel=1e-6)
    assert len(occ.solids(res.shape)) == 1


def test_fill_blind_hole_exact_volume(plate):
    res = D.fill_holes(plate, through=False)
    assert len(res.removed) == 1
    assert res.volume_change == pytest.approx(math.pi * 2 ** 2 * 5, rel=1e-6)


def test_fill_counterbore(plate):
    holes = [h for h in recognize_holes(plate) if h.params["hole_type"] == "counterbore"]
    res = D.fill_holes(plate, holes=holes)
    expected = math.pi * 2.75 ** 2 * 7 + math.pi * 5 ** 2 * 3
    assert res.volume_change == pytest.approx(expected, rel=1e-6)


def test_result_is_watertight(plate):
    from tcad.healing.diagnostics import check_geometry

    r = check_geometry(D.fill_holes(plate).shape)
    assert r.valid and r.watertight and r.free_edges == 0


def test_fillet_recognition_and_removal(plate):
    f = recognize_fillets(plate, max_radius=5)
    assert len(f) == 4 and all(x.params["radius"] == pytest.approx(3.0) for x in f)
    res = D.remove_fillets(plate, 5)
    assert len(res.removed) == 4 and occ.is_valid(res.shape) and res.volume_change > 0
    assert recognize_fillets(res.shape, 5) == []


def test_fillet_threshold_respected(plate):
    assert D.remove_fillets(plate, max_radius=2.0).removed == []


def test_chamfer_chain_removal(plate):
    ch = recognize_chamfers(plate, 3.0)
    assert len(ch) == 1 and ch[0].n_faces == 8  # chamfer propagated along the tangent fillet loop
    res = D.remove_chamfers(plate, 3.0)
    assert len(res.removed) == 1 and occ.is_valid(res.shape)
    assert res.volume_change > 300  # ~1.125 mm² section x ~310 mm loop


def test_removal_failure_is_reported_not_silent(plate):
    from tcad.defeaturing.features import Feature

    outer = max(occ.faces(plate), key=occ.area)  # removing the main face cannot be healed
    res = D.remove_features(plate, [Feature("bogus", [outer], {})])
    assert res.removed == [] and len(res.failed) == 1
    assert res.shape.IsSame(plate)


def test_small_faces():
    from tcad.geometry import primitives as P

    res = D.remove_small_faces(P.box(10, 10, 10), max_area=1.0)
    assert res.removed == []
