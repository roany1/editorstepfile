"""Application start-up (CLI parsing, logging, crash recovery, main window).

Usage::

    python main.py [file.step|file.tcad] [--demo] [--lang it|en]
    python main.py --version
    python main.py --self-test        # headless engine check, exit code 0/1

Developed by Roany Romano.
"""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import sys
from pathlib import Path


def _setup_logging() -> None:
    from tcad.utils.paths import log_dir

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_dir() / "thermalcad.log", encoding="utf-8"), logging.StreamHandler()],
    )


def self_test() -> int:
    """Quick engine check usable on any platform/build (no GUI)."""
    from tcad.defeaturing.defeature import fill_holes
    from tcad.geometry.cad_io import export_file, import_file
    from tcad.utils import occ
    from tcad.utils.demo_models import demo_assembly, test_plate
    import tempfile

    plate = test_plate()
    res = fill_holes(plate)
    ok = occ.is_valid(res.shape) and len(res.removed) == 3
    doc = demo_assembly()
    with tempfile.TemporaryDirectory() as td:
        p = export_file(doc, Path(td) / "demo.step")
        d2 = import_file(p)
        ok &= len(d2.instances()) == len(doc.instances())
    # background process pool (the fragile part of frozen builds)
    from OCP.BRepTools import BRepTools

    from tcad.core import worker_tasks
    from tcad.core.jobs import JobRunner

    jr = JobRunner(max_workers=1)
    try:
        wd = jr.workdir()
        src = str(Path(wd) / "plate.brep")
        BRepTools.Write_s(plate, src)
        r = jr.submit(worker_tasks.task_shape_op, src, "fill_holes", {}, wd).result(timeout=300)
        ok &= r["summary"]["removed"] == 3 and r["summary"]["valid"]
    finally:
        jr.shutdown()
    print("SELF-TEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def gui_self_test(image: str, timeout: float = 60.0) -> int:
    """Start the real main window, wait for the 3D view, load the demo
    assembly and save a rendered image. Exit codes: 0 ok, 1 failure in the
    application, 2 the native window works but OpenGL is not usable (e.g. a
    CI machine without a GPU driver)."""
    import time

    from PySide6.QtWidgets import QApplication, QMessageBox

    from tcad.ui.main_window import MainWindow

    for name in ("question", "information", "warning", "critical"):
        setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: (
            print(f"[dialog {_n}] {a[2] if len(a) > 2 else ''}"), QMessageBox.Yes)[1]))
    app = QApplication.instance() or QApplication(sys.argv)
    win = MainWindow()
    win.resize(1280, 800)
    win.show()
    t0 = time.time()
    while not (win.viewer._ready or win.viewer.init_error) and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.05)
    report = Path(str(image) + ".txt")

    def done(code: int, text: str) -> int:
        print(text)
        report.write_text(f"{text}\nexit={code}\n", encoding="utf-8")  # windowed builds have no console
        return code

    if win.viewer.init_error:
        code = 2 if win.viewer.init_stage == "OpenGL view" else 1
        win.history.dirty = False
        win.close()
        return done(code, f"GUI-SELF-TEST viewer error: {win.viewer.init_error}")
    if not win.viewer._ready:
        return done(1, "GUI-SELF-TEST FAILED: 3D view not initialised within timeout")
    win.new_demo()
    for _ in range(40):
        app.processEvents()
        time.sleep(0.05)
    ok = len(win.doc.instances()) == 29 and win.viewer.save_image(str(Path(image).resolve()))
    ok = ok and Path(image).is_file() and Path(image).stat().st_size > 10_000
    win.history.dirty = False
    win.close()
    return done(0 if ok else 1, f"GUI-SELF-TEST {'PASSED' if ok else 'FAILED'} {image}")


def main() -> int:
    multiprocessing.freeze_support()
    from tcad import APP_NAME, __version__

    ap = argparse.ArgumentParser(prog="thermalcad", description=APP_NAME)
    ap.add_argument("file", nargs="?", help="CAD file or .tcad project to open")
    ap.add_argument("--demo", action="store_true", help="open the demonstration assembly")
    ap.add_argument("--lang", choices=["it", "en"])
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--gui-self-test", metavar="IMAGE", help="open the GUI, load the demo, save a 3D image, exit "
                                                             "(0 = ok, 1 = error, 2 = no usable OpenGL)")
    args = ap.parse_args()
    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    from tcad.utils.occ import silence_occt_messages

    silence_occt_messages()
    if args.self_test:
        return self_test()

    if args.gui_self_test:
        return gui_self_test(args.gui_self_test)
    _setup_logging()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from tcad.utils.paths import autosave_dir, user_data_dir

    QApplication.setApplicationName(APP_NAME)
    app = QApplication(sys.argv)
    icon = Path(__file__).resolve().parents[1] / "assets" / "icon.svg"
    if not icon.is_file():
        icon = Path(getattr(sys, "_MEIPASS", ".")) / "assets" / "icon.svg"
    if icon.is_file():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon)))
    from tcad.ui.main_window import MainWindow

    if args.lang:
        from PySide6.QtCore import QSettings

        QSettings("Roany Romano", "ThermalCADStudio").setValue("language", args.lang)
    win = MainWindow()
    win.show()

    # crash recovery: a lock file left by an unclean exit + an autosave
    lock = user_data_dir() / "session.lock"
    autosave = autosave_dir() / "autosave.tcad"
    if lock.exists() and autosave.exists():
        if QMessageBox.question(win, APP_NAME, "The previous session did not close normally.\n"
                                               "Recover the last autosave?") == QMessageBox.Yes:
            QTimer.singleShot(0, lambda: win._safe(lambda: win.open_project_path(str(autosave))))
    lock.write_text(str(os.getpid()))

    if args.demo:
        QTimer.singleShot(0, lambda: win._safe(win.new_demo))
    elif args.file:
        f = args.file
        if f.lower().endswith(".tcad"):
            QTimer.singleShot(0, lambda: win._safe(lambda: win.open_project_path(f)))
        else:
            QTimer.singleShot(0, lambda: win._safe(lambda: win.import_path(f)))
    code = app.exec()
    try:
        lock.unlink()
    except OSError:
        pass
    return code

