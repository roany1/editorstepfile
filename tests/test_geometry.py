"""Primitives, booleans, transforms, measurements, healing."""
import math

import pytest

from tcad.geometry import operations as O
from tcad.geometry import primitives as P
from tcad.geometry.properties import geometric_signature, min_distance, properties
from tcad.healing import repair as R
from tcad.healing.diagnostics import check_geometry
from tcad.utils import occ


def test_booleans_exact():
    a, b = P.box(10, 10, 10), P.box(10, 10, 10, (5, 0, 0))
    assert occ.volume(O.fuse([a, b])) == pytest.approx(1500)
    assert occ.volume(O.cut(a, [b])) == pytest.approx(500)
    assert occ.volume(O.common(a, [b])) == pytest.approx(500)
    assert len(occ.faces(O.fuse([a, b]))) == 6  # coplanar faces merged


def test_transforms():
    b = P.box(10, 20, 30)
    assert occ.bounding_box(O.translate(b, 5, 0, 0)).xmin == pytest.approx(5)
    assert occ.volume(O.scale(b, 2)) == pytest.approx(6000 * 8)
    r = occ.bounding_box(O.rotate(b, 90))
    assert r.size[0] == pytest.approx(20) and r.size[1] == pytest.approx(10)
    m = occ.bounding_box(O.mirror(b, (0, 0, 0), (1, 0, 0)))
    assert m.xmax == pytest.approx(0)
    with pytest.raises(O.GeometryError):
        O.scale(b, 0)


def test_split_and_shell():
    parts = occ.solids(O.split_by_plane(P.box(10, 10, 10), (0, 0, 4), (0, 0, 1)))
    assert sorted(round(occ.volume(s)) for s in parts) == [400, 600]
    cube = P.box(10, 10, 10)
    top = max(occ.faces(cube), key=lambda f: occ.bounding_box(f).zmin)
    hollow = O.shell(cube, [top], -1.0)
    assert occ.volume(hollow) == pytest.approx(1000 - 8 * 8 * 9)


def test_obb_and_measure():
    b = O.rotate(P.box(10, 2, 1), 30)
    assert occ.volume(P.oriented_bounding_box_solid(b)) == pytest.approx(20, rel=1e-6)
    p = properties(P.cylinder(10, 10), density=2702)
    assert p.mass == pytest.approx(math.pi * 100 * 10 * 1e-9 * 2702)
    assert min_distance(P.box(1, 1, 1), P.box(1, 1, 1, (3, 0, 0))).distance == pytest.approx(2)


def test_identical_signature_is_placement_independent():
    a = P.cylinder(2, 10)
    assert geometric_signature(a) == geometric_signature(O.translate(O.rotate(a, 33, (0, 0, 0), (1, 0, 0)), 5, 6, 7))
    assert geometric_signature(a) != geometric_signature(P.cylinder(2, 11))


def test_repair_open_shell_to_solid():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

    # 6 independent faces (no shared edges): an open, unsewn surface model
    faces = [BRepBuilderAPI_Copy(f).Shape() for f in occ.faces(P.box(10, 10, 10))]
    shell = occ.make_compound(faces)
    rep = check_geometry(shell)
    assert not rep.watertight and rep.free_edges == 24
    res = R.repair_pipeline(shell)
    assert res.after.watertight and res.after.n_solids == 1
    assert occ.volume(res.shape) == pytest.approx(1000)


def test_self_intersection_detection():
    assert check_geometry(P.box(1, 1, 1), self_intersection=True).self_intersections == 0
    overlapping = occ.make_compound([P.box(2, 2, 2), P.box(2, 2, 2, (1, 1, 1))])
    assert check_geometry(overlapping, self_intersection=True).self_intersections > 0


def test_duplicates_removed():
    b = P.box(1, 1, 1)
    shape, n = R.remove_duplicate_bodies(occ.make_compound([b, P.box(1, 1, 1), P.box(1, 1, 1, (5, 0, 0))]))
    assert n == 1 and len(occ.solids(shape)) == 2
