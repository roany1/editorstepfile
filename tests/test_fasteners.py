"""Smart Fastener Removal: recognition, confidence, modes, hole filling."""
import pytest

from tcad.assembly import fasteners as F
from tcad.utils import occ


def test_detects_all_hardware(demo):
    c = {x.name: x for x in F.detect_fasteners(demo)}
    expect = {"ISO 4762 M3x8 Socket Head Screw": "screw", "ISO 4762 M3x12 Socket Head Screw": "screw",
              "ISO 4017 M4x16 Hex Bolt": "bolt", "ISO 7089 Washer M4": "washer", "ISO 4032 Hex Nut M4": "nut",
              "Spacer M3 6x7": "spacer"}
    for name, cat in expect.items():
        assert c[name].category == cat and c[name].confidence > 0.8
    for structural in ("Chassis", "Lid", "PCB", "Heatsink", "CPU"):
        assert structural not in c


def test_geometry_only_recognition(demo):
    for d in demo.definitions.values():
        d.name = "PART"
        d.part_number = ""
    for n in demo.root.walk():
        n.name = "X"
    cands = F.detect_fasteners(demo)
    cats = {demo.definitions[c.definition_id].id: c.category for c in cands}
    assert len(cands) >= 5  # screws, bolt, washer, nut, spacer from shape alone
    assert all(c.confidence < 0.9 for c in cands)  # lower confidence without names
    assert "washer" in cats.values() and "nut" in cats.values()


def test_protected_and_powered_are_blocked(demo):
    from tcad.thermal import power

    screw = next(n for n in demo.root.walk() if n.name == "Lid_Screw_1")
    screw.protected = True
    bolt = next(n for n in demo.root.walk() if n.name == "Bolt_1")
    power.assign(demo, bolt.id, 1.0)
    c = {x.name: x for x in F.detect_fasteners(demo)}
    assert "protected" in c["ISO 4762 M3x8 Socket Head Screw"].blocked
    assert "heat load" in c["ISO 4017 M4x16 Hex Bolt"].blocked


def test_associated_holes(demo):
    screw = next(n for n in demo.root.walk() if n.name == "Lid_Screw_1")
    holes = F.associated_holes(demo, screw.id)
    parts = sorted(demo.node(n).name for n, _ in holes)
    assert parts == ["Chassis", "Lid"]


def test_remove_screw_only(demo):
    c = [x for x in F.detect_fasteners(demo) if "M3x8" in x.name]
    rep = F.apply_removal(demo, c, "remove")
    assert len(rep.removed_nodes) == 4
    assert len(demo.instances()) == 25


def test_remove_and_fill(demo):
    lid = next(iv for iv in demo.instances() if iv.node.name == "Lid")
    v0 = occ.volume(lid.definition.shape)
    c = [x for x in F.detect_fasteners(demo) if "M3x8" in x.name]
    rep = F.apply_removal(demo, c, "remove_fill")
    assert not rep.failures
    v1 = occ.volume(demo.definition_of(demo.node(lid.node.id)).shape)
    assert v1 - v0 == pytest.approx(4 * 3.141592653589793 * 1.7 ** 2 * 2, rel=1e-6)
    assert len([h for h in rep.filled_holes if h["part"] == "Chassis"]) == 4


@pytest.mark.parametrize("mode", ["simplify", "thermal_equiv"])
def test_replacement_modes(demo, mode):
    c = [x for x in F.detect_fasteners(demo) if "M4x16" in x.name]
    d = demo.definitions[c[0].definition_id]
    v0 = occ.volume(d.shape)
    F.apply_removal(demo, c, mode)
    assert len(occ.faces(d.shape)) == 3  # plain cylinder
    if mode == "thermal_equiv":
        assert occ.volume(d.shape) == pytest.approx(v0, rel=1e-9)
    else:
        assert occ.volume(d.shape) > v0
