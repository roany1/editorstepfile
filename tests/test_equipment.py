"""Cadence Celsius EC .equipment reader/writer.

* Synthetic tests build a small model with the structure observed in a real
  Celsius EC 2024.36 file and run everywhere.
* Sample tests use a real file when available: set TCAD_EQUIPMENT_SAMPLE or put
  it at tests/data/sample.equipment (not committed: user data). The expected
  values below are those of the user's reference sample (chassis 30x15x30 mm,
  PCB 18x18x1.6 mm, U1 2 W TDP at 20 % utilisation = 0.4 W).
"""
import os
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from tcad.adapters.cadence import equipment as E
from tcad.thermal.power import budget, watts
from tcad.utils import occ

SAMPLE = Path(os.environ.get("TCAD_EQUIPMENT_SAMPLE", Path(__file__).parent / "data" / "sample.equipment"))

MODEL = """<DataDefinition label="ET Constructor" version="2024.36">
<Celsius_EC_Solver_Project id="1-100">
<Identification>
<Name>Celsius EC Solver Project</Name>
</Identification>
<SolutionEnclosureLink/>
<ChassisLink>
<Chassis id="1-101">
<Identification>
<Model>Chassis</Model>
<Reference_Designator>CH1</Reference_Designator>
</Identification>
<Geometry>
<Height>20 mm</Height>
<Width>100 mm</Width>
<Depth>80 mm</Depth>
</Geometry>
<Placement>
<X_Location>0 mm</X_Location>
<Y_Location>0 mm</Y_Location>
<Z_Location>0 mm</Z_Location>
<Orientation>
<Angle>0 degrees</Angle>
<Angle_1>0 degrees</Angle_1>
</Orientation>
</Placement>
<Sides>
<Chassis_Side id="1-102">
<Construction>
<Thickness>1 mm</Thickness>
<Modelling_Level>Thin</Modelling_Level>
<MaterialLink>1-200 </MaterialLink>
</Construction>
<Display_Options>
<Colour>232,229,194</Colour>
</Display_Options>
<Vent_Openings>
<Vent_Opening id="1-103">
<Identification>
<Name>Vent Opening</Name>
</Identification>
<Device_Characteristics>
<Flow_Direction>Inlet</Flow_Direction>
</Device_Characteristics>
<Geometry>
<Width>20 mm</Width>
<Length>10 mm</Length>
</Geometry>
<Placement>
<Side>Front</Side>
<Offset_1>5 mm</Offset_1>
<Offset_2>5 mm</Offset_2>
</Placement>
<Construction>
<Specification>Perforated</Specification>
<Perforation_Details>
<Open_Area>50 %</Open_Area>
</Perforation_Details>
</Construction>
</Vent_Opening>
</Vent_Openings>
</Chassis_Side>
</Sides>
<PCBs>
<PCB id="1-104">
<Identification>
<Model>PCB</Model>
<Reference_Designator>PCB1</Reference_Designator>
</Identification>
<Geometry>
<Shape>Rectangle</Shape>
<Thickness>1.6 mm</Thickness>
<Width>60 mm</Width>
<Depth>50 mm</Depth>
</Geometry>
<Placement>
<X_Location>20 mm</X_Location>
<Y_Location>0 mm</Y_Location>
<Height_From_Stand_Offs>No</Height_From_Stand_Offs>
<Z_Location>15 mm</Z_Location>
</Placement>
<Construction>
<Conductor_Material>1-201 </Conductor_Material>
<Dielectric_Material>1-202 </Dielectric_Material>
<Number_Of_Conductor_Layers>2</Number_Of_Conductor_Layers>
</Construction>
<Construction_Summary>
<Normal_Conductivity>0.3 W/(m K)</Normal_Conductivity>
<Planar_Conductivity>13.8 W/(m K)</Planar_Conductivity>
</Construction_Summary>
<Iteration></Iteration>
<Components>
<Component id="1-105">
<Identification>
<Model>Component</Model>
<Reference_Designator>U1</Reference_Designator>
</Identification>
<Geometry>
<Shape>Rectangle</Shape>
<Height>2 mm</Height>
<Width>10 mm</Width>
<Depth>12 mm</Depth>
</Geometry>
<Placement>
<Board_Side>Top</Board_Side>
<X_Location>5 mm</X_Location>
<Y_Location>0 mm</Y_Location>
<Z_Location>4 mm</Z_Location>
</Placement>
<Construction>
<MaterialLink>1-203 </MaterialLink>
</Construction>
<Power>
<Thermal_Design_Power>4 W</Thermal_Design_Power>
<Power_Utilisation>
<Utilisation_Time_Dependence>Constant</Utilisation_Time_Dependence>
<Utilisation>50 %</Utilisation>
</Power_Utilisation>
</Power>
</Component>
</Components>
</PCB>
</PCBs>
</Chassis>
</ChassisLink>
<Material id="1-200"><Name>Steel, Mild</Name><Conductivity><Type>Isotropic</Type><Value>63 W/(m K)</Value></Conductivity><Density><Value>7860 kg/m^3</Value></Density><Specific_Heat><Value>460 J/(kg K)</Value></Specific_Heat></Material>
<Material id="1-201"><Name>Copper, Pure</Name><Conductivity><Type>Isotropic</Type><Value>386 W/(m K)</Value></Conductivity><Density><Value>8950 kg/m^3</Value></Density><Specific_Heat><Value>380 J/(kg K)</Value></Specific_Heat></Material>
<Material id="1-202"><Name>FR4</Name><Conductivity><Type>Isotropic</Type><Value>0.3 W/(m K)</Value></Conductivity><Density><Value>1200 kg/m^3</Value></Density><Specific_Heat><Value>880 J/(kg K)</Value></Specific_Heat></Material>
<Material id="1-203"><Name>Typical Component</Name><Conductivity><Type>Isotropic</Type><Value>10 W/(m K)</Value></Conductivity><Density><Value>3000 kg/m^3</Value></Density><Specific_Heat><Value>800 J/(kg K)</Value></Specific_Heat></Material>
</Celsius_EC_Solver_Project>
<ModelVersion>
<VersionID>1-300</VersionID>
<VersionLabel>Baseline</VersionLabel>
</ModelVersion>
<CurrentVersion>Baseline</CurrentVersion></DataDefinition>
"""


def _record(chunks: list[bytes]) -> bytes:
    def qs(s):
        b = s.encode("utf-16-be")
        return struct.pack(">I", len(b)) + b

    out = qs("ET Constructor") + qs("2024.36") + struct.pack(">I", 0)
    for c in chunks:
        blob = struct.pack(">I", len(c)) + zlib.compress(c)
        out += struct.pack(">I", len(blob)) + blob
    return out


@pytest.fixture
def synthetic(tmp_path) -> Path:
    head = b'<DataDefinition label="ET Constructor" version="2024.36">\n'
    body = MODEL.encode()[len(head):]
    p = tmp_path / "synthetic.equipment"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("synthetic.equipment", _record([head, body]))
        z.writestr("Version.Hierarchy", _record([head, b"<ModelVersion/></DataDefinition>\n"]))
        z.writestr("Baseline.delta", _record([head, b"<ModelDelta/></DataDefinition>\n"]))
        z.writestr("TGStatus.xml", _record([head + b"</DataDefinition>\n"]))
    return p


def test_record_codec_roundtrip():
    data = _record([b"<a>", b"x" * 10000, b"</a>"])
    rec = E.decode_record(data)
    assert rec.label == "ET Constructor" and rec.version == "2024.36" and len(rec.chunks) == 3
    assert E.decode_record(E.encode_record(rec)).xml == rec.xml


def test_corrupt_record_rejected():
    data = bytearray(_record([b"<a/>"]))
    data[-3] ^= 0xFF
    with pytest.raises(Exception):
        E.decode_record(bytes(data))
    with pytest.raises(E.EquipmentError):
        E.decode_record(b"\x00\x00\x00\x50abc")


def test_quantities():
    assert E.to_mm("1.6 mm") == pytest.approx(1.6)
    assert E.to_mm("0.1 m") == pytest.approx(100)
    assert E.to_watt("500 mW") == pytest.approx(0.5)
    assert E.to_fraction("20 %") == pytest.approx(0.2)
    with pytest.raises(E.EquipmentError):
        E.to_mm("3 parsecs")


def test_read_synthetic(synthetic):
    pkg, doc, rep = E.read_document(synthetic)
    assert rep.objects == {"Chassis": 1, "Vent_Opening": 1, "PCB": 1, "Component": 1}
    insts = {iv.node.name: iv for iv in doc.instances()}
    pcb, u1 = occ.bounding_box(insts["PCB1"].world_shape), occ.bounding_box(insts["U1"].world_shape)
    # Celsius (X, Y-up, Z) -> tcad (X, -Z, Y)
    assert (pcb.xmin, pcb.ymin, pcb.zmin) == pytest.approx((20, -65, 0))
    assert pcb.size == pytest.approx((60, 50, 1.6))
    assert (u1.xmin, u1.ymin, u1.zmin) == pytest.approx((25, -31, 1.6))
    assert u1.size == pytest.approx((10, 12, 2))
    assert watts(doc, insts["U1"].node.id) == pytest.approx(2.0)  # 4 W x 50 %
    assert insts["U1"].definition.material_id == "eq_1-203"  # trailing space in link handled
    assert insts["CH1_Walls"].node.metadata["vents"][0]["open_area"] == pytest.approx(0.5)
    walls = occ.bounding_box(insts["CH1_Walls"].world_shape)
    assert walls.size == pytest.approx((102, 82, 22))  # thin walls drawn outside the inner box
    assert {m.name for m in E.material_records(rep, "x")} == {"Steel, Mild", "Copper, Pure", "FR4",
                                                             "Typical Component"}


def test_unchanged_rewrite_is_identical(synthetic, tmp_path):
    pkg = E.read_package(synthetic)
    out = E.write_package(pkg, tmp_path / "same.equipment", versioned=True)
    assert E.read_package(out).record.xml == pkg.record.xml  # incl. <Iteration></Iteration>, <X/>, spaces


def test_non_versioned_export(synthetic, tmp_path):
    pkg = E.read_package(synthetic)
    out = E.write_package(pkg, tmp_path / "nv.equipment")
    p2 = E.read_package(out)
    assert set(p2.members) == {"nv.equipment", "TGStatus.xml"}
    assert p2.root.find("ModelVersion") is None and p2.root.find("CurrentVersion") is None
    assert p2.record.xml.decode().startswith('<DataDefinition label="ET Constructor" version="2024.36">\n<Celsius')


def test_export_edits_power_size_and_adds_component(synthetic, tmp_path):
    from tcad.geometry import primitives as P
    from tcad.thermal import power as PW

    pkg, doc, _ = E.read_document(synthetic)
    insts = {iv.node.name: iv for iv in doc.instances()}
    PW.assign(doc, insts["U1"].node.id, 3.0)
    pcb = occ.bounding_box(insts["PCB1"].world_shape)
    board = doc.parent_of(insts["PCB1"].node.id)
    u2 = doc.add_part("U2", P.box(5, 6, 1.5, (pcb.xmin + 30, pcb.ymin + 10, pcb.zmax)), board)
    PW.assign(doc, u2.id, 1.0)
    doc.add_part("Bracket", P.box(5, 5, 5, (-50, -50, 0)))  # not on a PCB: must be reported
    new_pkg, rep = E.from_document(doc, pkg)
    assert rep.added == ["U2"] and any("Bracket" in n for n in rep.not_exported)
    out = E.write_package(new_pkg, tmp_path / "edited.equipment")
    _, doc2, rep2 = E.read_document(out)
    i2 = {iv.node.name: iv for iv in doc2.instances()}
    assert watts(doc2, i2["U1"].node.id) == pytest.approx(3.0)
    assert watts(doc2, i2["U2"].node.id) == pytest.approx(1.0)
    b = occ.bounding_box(i2["U2"].world_shape)
    assert (b.xmin, b.ymin, b.zmin) == pytest.approx((pcb.xmin + 30, pcb.ymin + 10, pcb.zmax))
    assert b.size == pytest.approx((5, 6, 1.5))
    ids = [e.get("id") for e in new_pkg.project.iter() if e.get("id")]
    assert len(ids) == len(set(ids))  # new object id is unique


def test_export_removes_deleted_component(synthetic, tmp_path):
    pkg, doc, _ = E.read_document(synthetic)
    u1 = next(iv for iv in doc.instances() if iv.node.name == "U1")
    doc.remove_node(u1.node.id)
    new_pkg, rep = E.from_document(doc, pkg)
    assert rep.removed == ["U1"]
    assert not [c for c in new_pkg.project.iter("Component") if c.get("id")]


def test_cad_io_import_hook(synthetic):
    from tcad.geometry.cad_io import import_file

    doc = import_file(synthetic)
    assert doc.metadata["equipment_source"] == str(synthetic)
    assert len(doc.instances()) == 3


def test_not_equipment_rejected(tmp_path):
    p = tmp_path / "bad.equipment"
    p.write_text("hello")
    with pytest.raises(E.EquipmentError):
        E.read_package(p)


@pytest.mark.skipif(not SAMPLE.is_file(), reason="real Celsius EC sample not available")
def test_real_sample():
    pkg, doc, rep = E.read_document(SAMPLE)
    assert pkg.version == "2024.36"
    for n, b in pkg.members.items():
        if not n.endswith(".png"):
            assert E.roundtrip_bytes_check(b), n
    assert rep.objects == {"Chassis": 1, "Vent_Opening": 4, "PCB": 1, "Component": 1}
    insts = {iv.node.name: iv for iv in doc.instances()}
    assert occ.bounding_box(insts["PCB1"].world_shape).size == pytest.approx((18, 18, 1.6))
    # Celsius stores the PCB surface area: 2*18*18 + 4*18*1.6 = 763.2 mm^2
    assert occ.area(insts["PCB1"].world_shape) == pytest.approx(763.2)
    assert occ.area(insts["U1"].world_shape) == pytest.approx(225.14536650591, rel=1e-9)
    assert budget(doc).total == pytest.approx(0.4)  # PCB Total_Power stored in the file


@pytest.mark.skipif(not SAMPLE.is_file(), reason="real Celsius EC sample not available")
def test_real_sample_rewrite_identical(tmp_path):
    pkg = E.read_package(SAMPLE)
    out = E.write_package(pkg, tmp_path / "r.equipment", versioned=True)
    assert E.read_package(out).record.xml == pkg.record.xml
