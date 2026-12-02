"""Materials, power, contacts, PCB conductivity."""
import pytest

from tcad.electronics.pcb import Layer, equivalent_conductivity, via_array_conductivity
from tcad.materials.database import Material, MaterialDatabase
from tcad.thermal import contacts as C
from tcad.thermal import power


def test_material_db_seed_sources_and_no_invented_values(tmp_path):
    db = MaterialDatabase(tmp_path / "m.sqlite")
    cu = db.get("cu_pure")
    assert cu.conductivity == 401 and "Incropera" in cu.source
    fr4 = db.get("fr4_generic")
    assert fr4.conductivity is None and fr4.missing() == ["conductivity", "density", "specific_heat"]
    assert {m.category for m in db.all()} >= {"metal", "fluid", "tim", "pcb_substrate", "ceramic", "polymer"}


def test_material_validation_and_io(tmp_path):
    db = MaterialDatabase(tmp_path / "m.sqlite")
    with pytest.raises(ValueError):
        db.upsert(Material("x", "X", "user", conductivity=-1))
    db.upsert(Material("aniso", "Aniso", "user", density=1900, kx=20, ky=20, kz=0.5, specific_heat=1000))
    for ext in ("json", "csv", "xml"):
        p = tmp_path / f"lib.{ext}"
        getattr(db, f"export_{ext}")(p)
        db2 = MaterialDatabase(tmp_path / f"{ext}.sqlite")
        getattr(db2, f"import_{ext}")(p)
        m = db2.get("aniso")
        assert m.is_anisotropic and m.kz == 0.5


def test_assign_material(demo, tmp_path):
    from tcad.geometry.properties import properties

    db = MaterialDatabase(tmp_path / "m.sqlite")
    hs = next(iv for iv in demo.instances() if iv.node.name == "Heatsink")
    hs.definition.material_id = "al_pure"
    m = db.get(hs.definition.material_id)
    p = properties(hs.definition.shape, m.density)
    assert p.mass == pytest.approx(p.volume * 1e-9 * 2702)


def test_power_assign_budget_and_kinds(demo):
    cpu = next(iv for iv in demo.instances() if iv.node.name == "CPU")
    fpga = next(iv for iv in demo.instances() if iv.node.name == "FPGA")
    power.assign(demo, cpu.node.id, 45.0)
    power.assign(demo, fpga.node.id, 1e6, kind="volumetric")  # W/m^3
    power.assign(demo, cpu.node.id, 60.0, scenario="worst", case="worst")
    assert power.watts(demo, fpga.node.id) == pytest.approx(27 * 27 * 2.5 * 1e-9 * 1e6)
    assert power.budget(demo).total == pytest.approx(45.0 + 27 * 27 * 2.5 * 1e-3)
    assert power.budget(demo, "worst").total == pytest.approx(60.0)
    power.assign(demo, cpu.node.id, 10.0, duty_cycle=0.5)
    assert power.watts(demo, cpu.node.id) == pytest.approx(5.0)
    with pytest.raises(ValueError):
        power.assign(demo, cpu.node.id, -1)


def test_power_table_import(demo, tmp_path):
    p = tmp_path / "p.csv"
    p.write_text("Part Number;Name;Power [W];Scenario\nCPU-X35;;45;default\n;FPGA;12500 mW;default\n"
                 "UNKNOWN;Ghost;3;default\n;CPU;5;default\n;PCB;abc;default\n")
    rep = power.import_power_table(demo, p)
    assert [a["name"] for a in rep.assigned] == ["CPU", "FPGA", "CPU"]
    assert rep.assigned[1]["watts"] == pytest.approx(12.5)
    assert rep.unmatched[0]["name"] == "Ghost"
    assert rep.duplicates and rep.errors


def test_power_table_xlsx(demo, tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Name", "Potenza (W)"])
    ws.append(["CPU", 33])
    wb.save(tmp_path / "p.xlsx")
    rep = power.import_power_table(demo, tmp_path / "p.xlsx")
    assert rep.assigned[0]["watts"] == 33


def test_contacts_and_areas(demo):
    cs = {(c.name_a, c.name_b): c for c in C.detect_contacts(demo)}
    assert cs[("PCB", "CPU")].kind == "contact" and cs[("PCB", "CPU")].area == pytest.approx(35 * 35)
    assert cs[("CPU", "Thermal_Pad")].interface == "Component-TIM"
    assert cs[("Thermal_Pad", "Heatsink")].interface == "TIM-HeatSink"
    assert not any(c.kind == "interference" for c in cs.values())


def test_interference_detection():
    from tcad.core.model import Document
    from tcad.geometry import primitives as P

    d = Document()
    d.add_part("A", P.box(10, 10, 10))
    d.add_part("B", P.box(10, 10, 10, (8, 0, 0)))
    c = C.detect_contacts(d)[0]
    assert c.kind == "interference" and c.interference_volume == pytest.approx(200)


def test_rth_formula_and_contact_props(demo):
    assert C.layer_resistance(0.5, 3.0, 35 * 35) == pytest.approx(0.5e-3 / (3.0 * 1225e-6))
    a, b = [iv.node.id for iv in demo.instances() if iv.node.name in ("CPU", "Thermal_Pad")]
    e = C.set_contact_property(demo, a, b, tim_thickness=0.5, tim_conductivity=3.0, area=1225)
    assert e["resistance"] == pytest.approx(0.13605442, rel=1e-6)
    assert e["htc"] == pytest.approx(1 / (e["resistance"] * 1225e-6))
    with pytest.raises(ValueError):
        C.layer_resistance(0, 1, 1)


def test_pcb_equivalent_conductivity():
    layers = [Layer("Cu", 0.035, 400, 0.3, 1.0), Layer("D", 1.5, 0.3, 0.3, 0.0), Layer("Cu", 0.035, 400, 0.3, 1.0)]
    kxy, kz = equivalent_conductivity(layers)
    t = 1.57
    assert kxy == pytest.approx((2 * 0.035 * 400 + 1.5 * 0.3) / t)
    assert kz == pytest.approx(t / (2 * 0.035 / 400 + 1.5 / 0.3))
    assert kxy > 10 * kz
    k = via_array_conductivity(9, 0.3, 0.025, 25.0, 400, 0.35)
    assert 0.35 < k < 400
