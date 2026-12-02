"""STEP/IGES/BREP/STL import-export, assemblies, names, transforms, instancing."""
import math

import pytest

from tcad.core.model import Document
from tcad.geometry import cad_io
from tcad.geometry import primitives as P
from tcad.utils import occ


def tree_signature(node):
    return (node.name, node.is_assembly, [round(v, 6) for v in node.transform],
            [tree_signature(c) for c in node.children])


def test_step_roundtrip_preserves_tree_names_transforms(demo, tmp_path):
    p = cad_io.export_file(demo, tmp_path / "demo.step")
    d2 = cad_io.import_file(p)
    assert tree_signature(d2.root)[3] == tree_signature(demo.root)[3]
    assert len(d2.instances()) == len(demo.instances()) == 29


def test_step_preserves_shared_instances(demo, tmp_path):
    p = cad_io.export_file(demo, tmp_path / "demo.step")
    d2 = cad_io.import_file(p)
    assert len(d2.definitions) == len(demo.definitions) == 14
    fans = [iv for iv in d2.instances() if iv.node.name.startswith("Fan_")]
    assert len(fans) == 2 and fans[0].definition is fans[1].definition


def test_step_preserves_volume_and_world_positions(demo, tmp_path):
    p = cad_io.export_file(demo, tmp_path / "demo.stp", schema="AP242")
    d2 = cad_io.import_file(p)
    by_name = {iv.node.name: iv for iv in d2.instances()}
    for iv in demo.instances():
        other = by_name[iv.node.name]
        assert math.isclose(occ.volume(iv.world_shape), occ.volume(other.world_shape), rel_tol=1e-6)
        a, b = occ.bounding_box(iv.world_shape), occ.bounding_box(other.world_shape)
        assert all(abs(x - y) < 1e-4 for x, y in zip(a.center, b.center))


def test_step_exports_editable_solids(demo, tmp_path):
    p = cad_io.export_file(demo, tmp_path / "x.step")
    d2 = cad_io.import_file(p)
    for d in d2.definitions.values():
        assert occ.solids(d.shape), d.name
        assert occ.is_valid(d.shape), d.name


def test_step_colors_roundtrip(demo, tmp_path):
    d2 = cad_io.import_file(cad_io.export_file(demo, tmp_path / "c.step"))
    pcb = next(iv for iv in d2.instances() if iv.node.name == "PCB")
    assert pcb.definition.color is not None
    assert abs(pcb.definition.color[1] - 0.45) < 0.02


def test_export_selected_subassembly(demo, tmp_path):
    board = next(n for n in demo.root.walk() if n.name == "PCB_Assembly")
    d2 = cad_io.import_file(cad_io.export_file(demo, tmp_path / "board.step", node_ids=[board.id]))
    names = sorted(iv.node.name for iv in d2.instances())
    assert names == sorted(["PCB", "CPU", "FPGA", "Thermal_Pad", "Heatsink"])
    # world placement of the sub-assembly is kept
    cpu_a = next(iv for iv in demo.instances() if iv.node.name == "CPU")
    cpu_b = next(iv for iv in d2.instances() if iv.node.name == "CPU")
    assert occ.bounding_box(cpu_a.world_shape).center == pytest.approx(occ.bounding_box(cpu_b.world_shape).center,
                                                                     abs=1e-6)


@pytest.mark.parametrize("ext", ["iges", "brep"])
def test_iges_brep_roundtrip_volume(demo, tmp_path, ext):
    p = cad_io.export_file(demo, tmp_path / f"m.{ext}")
    d2 = cad_io.import_file(p)
    v1 = sum(occ.volume(iv.world_shape) for iv in demo.instances())
    v2 = sum(occ.volume(iv.world_shape) for iv in d2.instances())
    assert math.isclose(v1, v2, rel_tol=1e-6)


def test_stl_is_flagged_mesh_based(tmp_path):
    d = Document("cube")
    d.add_part("Cube", P.box(10, 10, 10))
    d2 = cad_io.import_file(cad_io.export_file(d, tmp_path / "c.stl"))
    defn = next(iter(d2.definitions.values()))
    assert defn.metadata.get("mesh_based") is True
    assert math.isclose(occ.volume(defn.shape), 1000.0, rel_tol=1e-3)


def test_gltf_export(demo, tmp_path):
    p = cad_io.export_file(demo, tmp_path / "v.glb")
    assert p.stat().st_size > 1000 and p.read_bytes()[:4] == b"glTF"


def test_invalid_files_are_rejected(tmp_path):
    bad = tmp_path / "bad.step"
    bad.write_text("this is not a STEP file")
    with pytest.raises(cad_io.CadIOError):
        cad_io.import_file(bad)
    empty = tmp_path / "empty.step"
    empty.write_bytes(b"")
    with pytest.raises(cad_io.CadIOError):
        cad_io.import_file(empty)
    with pytest.raises(cad_io.CadIOError):
        cad_io.import_file(tmp_path / "missing.step")
    xt = tmp_path / "part.x_t"
    xt.write_text("x")
    with pytest.raises(cad_io.CadIOError, match="Parasolid"):
        cad_io.import_file(xt)


def test_import_size_limit(tmp_path, monkeypatch):
    p = tmp_path / "big.step"
    p.write_text("ISO-10303-21;" + "x" * 100)
    monkeypatch.setattr(cad_io, "MAX_IMPORT_BYTES", 10)
    with pytest.raises(cad_io.CadIOError, match="limit"):
        cad_io.import_file(p)


@pytest.mark.parametrize("schema,token", [("AP203", "CONFIG_CONTROL_DESIGN"), ("AP214", "AUTOMOTIVE_DESIGN"),
                                          ("AP242", "AP242")])
def test_step_schemas(demo, tmp_path, schema, token):
    p = cad_io.export_file(demo, tmp_path / f"{schema}.step", schema=schema)
    header = p.read_text(errors="ignore")[:3000]
    assert "FILE_SCHEMA" in header and token in header.upper()
    assert len(cad_io.import_file(p).instances()) == 29
