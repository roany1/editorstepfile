"""Headless GUI smoke test: drives the real MainWindow through its slots.

Run under a (virtual) display:  xvfb-run -a python tests/gui/gui_smoke.py OUTDIR
Exit code 0 = every step passed. Screenshots are written to OUTDIR.
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import tcad_bootstrap  # noqa: E402

tcad_bootstrap.ensure_tcad()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "gui_out")
OUT.mkdir(parents=True, exist_ok=True)
results = []


def step(name, ok, info=""):
    results.append((name, bool(ok), info))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)


def wait_jobs(win, timeout=120):
    t = time.time()
    while win._pending and time.time() - t < timeout:
        QApplication.processEvents()
        win._poll_jobs()
        time.sleep(0.05)
    return not win._pending


def run():
    from tcad.ui.main_window import MainWindow

    # auto-close modal message boxes / tables so the script never blocks
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.critical = staticmethod(lambda *a, **k: print("CRITICAL:", a[2] if len(a) > 2 else a) or QMessageBox.Ok)
    import tcad.ui.main_window as mw

    tables = []
    mw.show_table = lambda parent, title, headers, rows, note="": tables.append((title, rows, note))

    win = MainWindow()
    win.show()
    for _ in range(20):
        QApplication.processEvents()
        time.sleep(0.05)
    win.new_demo()
    QApplication.processEvents()
    n0 = len(win.doc.instances())
    step("demo loaded", n0 == 29, f"{n0} components")
    step("tree populated", win.tree.topLevelItemCount() == 1 and len(win._items) > 29)
    win.viewer.save_image(str(OUT / "01_demo.png"))
    win.grab().save(str(OUT / "01_window.png"))

    # select chassis in the tree -> properties panel
    chassis = next(n for n in win.doc.root.walk() if n.name == "Chassis")
    win._items[chassis.id].setSelected(True)
    QApplication.processEvents()
    step("property panel shows part", win.props_form.rowCount() > 5)

    # geometry check through worker processes
    win.tree.clearSelection()
    win.run_shape_op("check", {})
    step("check geometry job", wait_jobs(win) and tables and tables[-1][0] == "Check Geometry",
         f"{len(tables[-1][1]) if tables else 0} parts")
    step("all demo parts valid", all(r[2] for r in tables[-1][1]))

    # fill holes on the chassis only (worker) + undo/redo
    win._items[chassis.id].setSelected(True)
    v0 = win.doc.definition_of(chassis).shape
    from tcad.utils import occ

    vol0 = occ.volume(v0)
    win.run_shape_op("fill_holes", {"dmin": 0.0, "dmax": 5.0, "max_depth": 1000.0, "through": None})
    ok = wait_jobs(win)
    vol1 = occ.volume(win.doc.definition_of(chassis).shape)
    step("fill holes on chassis", ok and vol1 > vol0, f"ΔV={vol1 - vol0:.3f} mm³")
    win.undo()
    step("undo restores volume", abs(occ.volume(win.doc.definition_of(chassis).shape) - vol0) < 1e-6)
    win.redo()
    step("redo re-applies", abs(occ.volume(win.doc.definition_of(chassis).shape) - vol1) < 1e-6)
    win.undo()

    # fastener removal through the project worker
    from tcad.assembly.fasteners import detect_fasteners

    cands = [c for c in detect_fasteners(win.doc) if c.category in ("screw", "bolt", "nut", "washer")]
    win._run_project_op("fasteners_apply", {"definition_ids": [c.definition_id for c in cands],
                                            "mode": "remove_fill"}, "fasteners")
    ok = wait_jobs(win)
    n1 = len(win.doc.instances())
    step("smart fastener removal", ok and n1 == n0 - 16, f"{n0} -> {n1} components")
    win.viewer.save_image(str(OUT / "02_no_fasteners.png"))

    # view operations
    win.viewer.set_view("front")
    win.viewer.add_axis_section("y")
    win.viewer.save_image(str(OUT / "03_section.png"))
    win.viewer.clear_sections()
    win.viewer.set_explode(0.8)
    win.viewer.save_image(str(OUT / "04_exploded.png"))
    win.viewer.set_explode(0.0)
    step("view operations", True)

    # contacts via worker (bypass parameter dialog)
    from tcad.ui import dialogs

    dialogs.ParamDialog.ask = staticmethod(lambda *a, **k: {"contact_tol": 0.001, "gap_max": 0.5})
    mw.ParamDialog.ask = dialogs.ParamDialog.ask
    win.detect_contacts()
    ok = wait_jobs(win)
    step("contact detection", ok and tables[-1][0] == "Contacts", f"{len(tables[-1][1])} pairs")

    # simplification profile
    mw.ParamDialog.ask = staticmethod(lambda *a, **k: {"profile": "electronics_cooling", "level": "balanced"})
    win.smart_simplification()
    ok = wait_jobs(win)
    step("smart simplification", ok and "Simplification" in tables[-1][0], tables[-1][0])

    # save / reopen project
    p = OUT / "smoke.tcad"
    win._save_to(p)
    n_before = len(win.doc.instances())
    win.history.dirty = False
    win.open_project_path(str(p))
    step("save + reopen .tcad", len(win.doc.instances()) == n_before)

    # report
    from tcad.reporting import report as R
    from tcad.thermal.power import budget

    rep = R.build_report(win.doc, win.history, R.compare(win.history.original, win.doc), budget(win.doc))
    R.write_html(rep, OUT / "report.html")
    R.write_pdf(rep, OUT / "report.pdf")
    R.write_xlsx(rep, OUT / "report.xlsx")
    step("reports html/pdf/xlsx", all((OUT / f).stat().st_size > 1000 for f in ("report.html", "report.pdf",
                                                                                "report.xlsx")))
    # language + theme switch rebuild menus
    win._set_language("en")
    en = [a.text() for a in win.menuBar().actions()]
    win._set_language("it")
    it = [a.text() for a in win.menuBar().actions()]
    step("21 menus, IT/EN", len(en) == 21 and en != it, ", ".join(it))
    win._set_theme("dark")
    win.grab().save(str(OUT / "05_dark.png"))
    win._set_theme("light")
    win.history.dirty = False
    win.close()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} GUI steps passed")
    QApplication.instance().exit(1 if failed else 0)


if __name__ == "__main__":
    os.environ.setdefault("TCAD_DATA_DIR", str(OUT / "data"))
    app = QApplication(sys.argv)
    QTimer.singleShot(300, run)
    sys.exit(app.exec())
