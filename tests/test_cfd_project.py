"""CFD domains, leak detection, lids, project format, simplification, reports, interop."""
import json
import zipfile

import pytest

from tcad.cfd import domain as CFD
from tcad.core import project_io
from tcad.core.history import HistoryManager
from tcad.core.model import Document
from tcad.defeaturing.features import recognize_holes
from tcad.geometry import operations as O
from tcad.geometry import primitives as P
from tcad.utils import occ


@pytest.fixture
def box_enclosure():
    d = Document("Box")
    shell = O.cut(P.box(100, 100, 100), [P.box(90, 90, 90, (5, 5, 5))])
    n = d.add_part("Enclosure", shell)
    return d, n


def test_internal_fluid_volume(box_enclosure):
    d, _ = box_enclosure
    r = CFD.leak_check(d, (50, 50, 50))
    assert not r.leak and r.region_volume == pytest.approx(90 ** 3)


def test_leak_and_lids(box_enclosure):
    d, n = box_enclosure
    holed = O.cut(d.definition_of(n).shape, [P.cylinder(10, 20, (50, 50, -5))])
    d.definition_of(n).shape = holed
    assert CFD.leak_check(d, (50, 50, 50)).leak
    lids = CFD.create_lids(d, n.id, [h for h in recognize_holes(holed) if h.params["through"]])
    assert len(lids) == 1
    assert occ.volume(d.definition_of(n).shape) == pytest.approx(occ.volume(holed))  # part unchanged
    r = CFD.leak_check(d, (50, 50, 50))
    assert not r.leak and r.region_volume == pytest.approx(90 ** 3)


def test_probe_inside_solid_is_rejected(box_enclosure):
    d, _ = box_enclosure
    with pytest.raises(ValueError):
        CFD.leak_check(d, (2, 2, 2))


def test_demo_enclosure_leaks_through_openings(demo):
    assert CFD.leak_check(demo, (100, 75, 30)).leak


def test_external_domain(box_enclosure):
    d, _ = box_enclosure
    dom = CFD.external_domain(d, (10,) * 6)
    assert occ.volume(dom) == pytest.approx(120 ** 3 - (100 ** 3 - 90 ** 3) - 90 ** 3, rel=1e-9)


def test_fan_and_bc(demo):
    fan = next(n for n in demo.root.walk() if n.name == "Fan_1")
    CFD.define_fan(demo, fan.id, (0, 1, 0), 40, 0.006, 40, [[0, 40], [0.006, 0]], 5000, "push")
    with pytest.raises(ValueError):
        CFD.define_fan(demo, fan.id, (0, 1, 0), 40, mode="blow")
    bc = CFD.add_boundary_condition(demo, "inlet", fan.id, 0, velocity=2.0)
    assert bc["area"] > 0 and demo.thermal["fans"][fan.id]["rpm"] == 5000


def test_project_roundtrip_and_original(demo, tmp_path):
    from tcad.thermal import power

    h = HistoryManager(demo)
    h.mark_original()
    cpu = next(n for n in demo.root.walk() if n.name == "CPU")
    with h.transaction("power"):
        power.assign(demo, cpu.id, 45)
    with h.transaction("delete"):
        demo.remove_node(next(n for n in demo.root.walk() if n.name == "Lid").id)
    p = project_io.save_project(tmp_path / "p.tcad", demo, h)
    d2, h2, extras = project_io.load_project(p)
    assert len(d2.instances()) == 28 and d2.thermal["power"][cpu.id]["default"]["value"] == 45
    assert [e.operation for e in h2.log] == ["power", "delete"]
    for a, b in zip(sorted(demo.instances(), key=lambda i: i.node.id), sorted(d2.instances(), key=lambda i: i.node.id)):
        assert occ.volume(a.world_shape) == pytest.approx(occ.volume(b.world_shape))
    h2.restore_original()
    assert len(d2.instances()) == 29
    # atomic save keeps a backup
    project_io.save_project(p, d2, h2)
    assert (tmp_path / "p.tcad.bak").exists()


def test_project_rejects_malicious_archives(tmp_path):
    p = tmp_path / "evil.tcad"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("manifest.json", json.dumps({"format": project_io.FORMAT_ID, "schema_version": 1}))
        z.writestr("../escape.txt", "x")
    with pytest.raises(project_io.ProjectError, match="Unsafe"):
        project_io.load_project(p)
    q = tmp_path / "notzip.tcad"
    q.write_text("hello")
    with pytest.raises(project_io.ProjectError):
        project_io.load_project(q)


def test_project_migration_from_v0(demo, tmp_path):
    p = project_io.save_project(tmp_path / "a.tcad", demo)
    q = tmp_path / "v0.tcad"
    with zipfile.ZipFile(p) as zin, zipfile.ZipFile(q, "w") as zout:
        for i in zin.infolist():
            data = zin.read(i.filename)
            if i.filename == "manifest.json":
                m = json.loads(data)
                m["schema_version"] = 0
                data = json.dumps(m)
            elif i.filename == "document.json":
                dj = json.loads(data)
                dj["power"] = {"x": {"default": {"kind": "total", "value": 1}}}
                del dj["thermal"]
                data = json.dumps(dj)
            zout.writestr(i, data)
    d2, _, extras = project_io.load_project(q)
    assert extras["manifest"]["schema_version"] == 1 and "x" in d2.thermal["power"]


def test_newer_schema_is_refused(demo, tmp_path):
    p = project_io.save_project(tmp_path / "a.tcad", demo)
    q = tmp_path / "future.tcad"
    with zipfile.ZipFile(p) as zin, zipfile.ZipFile(q, "w") as zout:
        for i in zin.infolist():
            data = zin.read(i.filename)
            if i.filename == "manifest.json":
                data = json.dumps({**json.loads(data), "schema_version": 99})
            zout.writestr(i, data)
    with pytest.raises(project_io.ProjectError, match="newer"):
        project_io.load_project(q)


def test_simplification_keeps_critical_items(demo):
    from tcad.core.simplification import critical_items, run_profile
    from tcad.thermal import power

    cpu = next(n for n in demo.root.walk() if n.name == "CPU")
    power.assign(demo, cpu.id, 40)
    hs = next(iv for iv in demo.instances() if iv.node.name == "Heatsink")
    hs_shape = hs.definition.shape
    crit = {c.name for c in critical_items(demo)}
    assert {"CPU", "Heatsink", "Thermal_Pad", "PCB", "Fan_1", "Fan_2"} <= crit
    log = run_profile(demo, "electronics_cooling", "balanced")
    assert hs.definition.shape is hs_shape  # untouched
    assert log.fastener_report["removed"] > 0
    names = {iv.node.name for iv in demo.instances()}
    assert "CPU" in names and not any(n.startswith("Lid_Screw") for n in names)


def test_report_and_comparison(demo, tmp_path):
    from tcad.assembly.fasteners import apply_removal, detect_fasteners
    from tcad.reporting import report as R

    h = HistoryManager(demo)
    h.mark_original()
    with h.transaction("fasteners"):
        apply_removal(demo, [c for c in detect_fasteners(demo) if c.category == "screw"], "remove_fill")
    c = R.compare(h.original, demo)
    assert c["original"]["components"] == 29 and c["current"]["components"] == 21
    assert c["reduction"]["components"] == pytest.approx(100 * 8 / 29)
    assert len(c["modified"]) >= 3  # chassis, lid, pcb (+ standoffs)
    rep = R.build_report(demo, h, c, target="floefd")
    for fn, ext in ((R.write_html, "html"), (R.write_json, "json"), (R.write_csv, "csv"), (R.write_xlsx, "xlsx")):
        assert fn(rep, tmp_path / f"r.{ext}").stat().st_size > 200
    assert "NOT IMPLEMENTED" in rep["target_compatibility"]


@pytest.mark.parametrize("target", ["generic", "cadence_ec", "floefd", "starccm"])
def test_interop_package(demo, tmp_path, target):
    from tcad.adapters.interop import export_package
    from tcad.geometry.cad_io import import_file
    from tcad.materials.database import MaterialDatabase

    out = export_package(demo, tmp_path / target, target, MaterialDatabase(tmp_path / "m.sqlite"))
    for f in ("geometry.step", "components.csv", "materials.csv", "power.csv", "contacts.csv",
              "boundary_conditions.json", "structure.json", "target_mapping.json", "metadata.json", "README.txt"):
        assert (out / f).exists(), f
    assert len(import_file(out / "geometry.step").instances()) == 29
    meta = json.loads((out / "metadata.json").read_text())
    assert meta["components"] == 29
