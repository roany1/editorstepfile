"""Generate the demonstration files in examples/:

* demo_enclosure.step      – synthetic electronics enclosure (29 components)
* test_plate.step          – plate with through/blind/counterbored holes, fillets, chamfer chain
* demo_power.csv           – power budget table for the demo (synthetic values)
* demo_enclosure.tcad      – project with materials and powers assigned

    python examples/build_demo_files.py
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import tcad_bootstrap  # noqa: E402

tcad_bootstrap.ensure_tcad()

from tcad.core.history import HistoryManager  # noqa: E402
from tcad.core.model import Document  # noqa: E402
from tcad.core.project_io import save_project  # noqa: E402
from tcad.geometry.cad_io import export_file  # noqa: E402
from tcad.thermal.power import import_power_table  # noqa: E402
from tcad.utils.demo_models import demo_assembly, test_plate  # noqa: E402


def main() -> None:
    doc = demo_assembly()
    export_file(doc, HERE / "demo_enclosure.step", schema="AP242")
    plate = Document("Test_Plate")
    plate.add_part("Test_Plate", test_plate(), color=(0.75, 0.75, 0.8))
    export_file(plate, HERE / "test_plate.step", schema="AP242")
    (HERE / "demo_power.csv").write_text(
        "Part Number;Name;Power [W];Scenario\n"
        "CPU-X35;CPU;35;default\nFPGA-27;FPGA;12;default\n"
        "CPU-X35;CPU;48;worst\nFPGA-27;FPGA;15;worst\n", encoding="utf-8")
    h = HistoryManager(doc)
    h.mark_original()
    with h.transaction("assign materials"):
        for d in doc.definitions.values():
            if d.name in ("Chassis", "Lid", "Heatsink"):
                d.material_id = "al_2024_t6" if d.name != "Heatsink" else "al_pure"
            elif d.name == "PCB":
                d.material_id = "fr4_generic"
            elif "Screw" in d.name or "Bolt" in d.name or "Nut" in d.name or "Washer" in d.name:
                d.material_id = "ss_aisi304"
            elif d.name in ("CPU", "FPGA"):
                d.material_id = "si_pure"
    with h.transaction("import power"):
        import_power_table(doc, HERE / "demo_power.csv")
    save_project(HERE / "demo_enclosure.tcad", doc, h)
    print("written:", *sorted(p.name for p in HERE.iterdir() if p.suffix in (".step", ".csv", ".tcad")))


if __name__ == "__main__":
    main()
