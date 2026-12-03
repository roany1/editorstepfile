"""Main application window.

Layout: menu bar (21 menus), tool bar, central OCCT viewer, Assembly Tree
(left), Property Manager (right), Console (bottom), status bar with
progress and Cancel.

Every action listed in the menus is implemented. Features that are not
implemented are *not* shown as working commands: the simulator menus
contain an explicit "Native support status" entry instead.
"""

from __future__ import annotations

import logging
import os
import tempfile
import traceback
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QColorDialog,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QCheckBox,
    QComboBox,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from tcad import APP_AUTHOR, APP_NAME, __version__
from tcad.core.history import HistoryManager
from tcad.core.model import Document
from tcad.ui.dialogs import FastenerDialog, MaterialDialog, ParamDialog, TableDialog, show_table
from tcad.ui.i18n import set_language, tr
from tcad.utils import occ
from tcad.viewer.occ_viewer import OccViewer

log = logging.getLogger("tcad")

CAD_FILTER = ("CAD files (*.step *.stp *.iges *.igs *.brep *.brp *.stl *.equipment);;"
              "Cadence Celsius EC (*.equipment);;All files (*)")
EXPORT_FILTER = ("STEP AP242 (*.step);;STEP AP214 (*.stp);;IGES (*.iges);;BREP (*.brep);;STL (*.stl);;"
                 "glTF binary (*.glb)")


class _QtLogHandler(logging.Handler):
    def __init__(self, widget: QPlainTextEdit) -> None:
        super().__init__()
        self.widget = widget
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S"))

    def emit(self, record) -> None:
        try:
            self.widget.appendPlainText(self.format(record))
        except RuntimeError:  # widget deleted at shutdown
            pass


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings(APP_AUTHOR, "ThermalCADStudio")
        set_language(self.settings.value("language", "it"))
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1500, 950)
        self.doc = Document()
        self.history = HistoryManager(self.doc)
        self.project_path: Path | None = None
        self.checkpoints: list[str] = []
        self._jobs = None
        self._pending: list = []
        self._materials = None
        self._last_contacts: list = []

        self.viewer = OccViewer(self)
        self.setCentralWidget(self.viewer)
        self._build_docks()
        self._build_status()
        self._build_menus()
        self._build_toolbar()
        self.viewer.selectionChanged.connect(self._on_viewer_selection)
        self.viewer.failed.connect(self._on_viewer_failed)
        self._apply_theme(self.settings.value("theme", "light"))
        self._attach_document(self.doc)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_timer.start(int(self.settings.value("autosave_minutes", 5)) * 60_000)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._poll_jobs)
        self._poll.start(150)
        log.info("%s %s ready (offline, no telemetry).", APP_NAME, __version__)

    def _on_viewer_failed(self, message: str) -> None:
        QMessageBox.warning(self, APP_NAME, "The 3D view could not be started on this system "
                                            "(OpenGL / graphics driver).\nAll other functions remain "
                                            f"available.\n\nDetails: {message}")

    # ------------------------------------------------------------------ infra
    @property
    def jobs(self):
        if self._jobs is None:
            from tcad.core.jobs import JobRunner

            self._jobs = JobRunner()
        return self._jobs

    @property
    def materials(self):
        if self._materials is None:
            from tcad.materials.database import MaterialDatabase

            self._materials = MaterialDatabase()
        return self._materials

    def _build_docks(self) -> None:
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Component", "Type"])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_context_menu)
        self.dock_tree = QDockWidget(tr("Assembly Tree"), self)
        self.dock_tree.setObjectName("tree")
        self.dock_tree.setWidget(self.tree)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_tree)

        self.props = QWidget()
        self.props_form = QFormLayout(self.props)
        self.dock_props = QDockWidget(tr("Properties"), self)
        self.dock_props.setObjectName("props")
        self.dock_props.setWidget(self.props)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_props)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(5000)
        self.dock_console = QDockWidget(tr("Console"), self)
        self.dock_console.setObjectName("console")
        self.dock_console.setWidget(self.console)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_console)
        handler = _QtLogHandler(self.console)
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

    def _build_status(self) -> None:
        self.status_label = QLabel(tr("Ready"))
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.cancel_btn = QPushButton(tr("Cancel"))
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self.cancel_jobs)
        sb = self.statusBar()
        sb.addWidget(self.status_label, 1)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.cancel_btn)

    # ------------------------------------------------------------------ menus
    def _act(self, menu: QMenu, text: str, slot, shortcut=None, checkable=False, checked=False, tip="") -> QAction:
        a = QAction(tr(text), self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if checkable:
            a.setCheckable(True)
            a.setChecked(checked)
        if tip:
            a.setStatusTip(tip)
        a.triggered.connect(lambda *_: self._safe(slot))
        menu.addAction(a)
        return a

    def _safe(self, slot) -> None:
        try:
            slot()
        except Exception as exc:  # every failure is reported, never swallowed
            log.error("%s", exc)
            log.debug(traceback.format_exc())
            QMessageBox.critical(self, APP_NAME, f"{type(exc).__name__}: {exc}")
        finally:
            self._refresh_actions()

    def _build_menus(self) -> None:
        mb = self.menuBar()
        mb.clear()
        m = mb.addMenu(tr("File"))
        self._act(m, "New", self.new_document, QKeySequence.New)
        self._act(m, "New demo assembly", self.new_demo)
        self._act(m, "Open project...", self.open_project, QKeySequence.Open)
        self._act(m, "Import CAD...", self.import_cad, "Ctrl+I")
        m.addSeparator()
        self._act(m, "Save", self.save_project, QKeySequence.Save)
        self._act(m, "Save as...", self.save_project_as, QKeySequence.SaveAs)
        m.addSeparator()
        self._act(m, "Export model...", self.export_model, "Ctrl+E")
        self._act(m, "Export selected...", self.export_selected)
        m.addSeparator()
        self._act(m, "Quit", self.close, QKeySequence.Quit)

        m = mb.addMenu(tr("Edit"))
        self.a_undo = self._act(m, "Undo", self.undo, QKeySequence.Undo)
        self.a_redo = self._act(m, "Redo", self.redo, QKeySequence.Redo)
        m.addSeparator()
        self._act(m, "Delete", self.delete_selected, QKeySequence.Delete)
        self._act(m, "Rename...", self.rename_selected, "F2")
        self._act(m, "Duplicate", self.duplicate_selected, "Ctrl+D")
        m.addSeparator()
        self._act(m, "Create checkpoint...", self.create_checkpoint)
        self._act(m, "Rollback to checkpoint...", self.rollback_checkpoint)
        self._act(m, "Restore original model", self.restore_original)
        self._act(m, "History log", self.show_history)

        m = mb.addMenu(tr("View"))
        self._act(m, "Fit all", self.viewer.fit_all, "F")
        for key, label, sc in (("iso", "Isometric", "0"), ("front", "Front", "1"), ("back", "Back", "2"),
                               ("left", "Left", "3"), ("right", "Right", "4"), ("top", "Top", "5"),
                               ("bottom", "Bottom", "6")):
            self._act(m, label, partial(self.viewer.set_view, key), sc)
        m.addSeparator()
        self.a_persp = self._act(m, "Perspective", lambda: self.viewer.set_projection(self.a_persp.isChecked()),
                                 checkable=True)
        for mode, label in (("shaded", "Shaded"), ("wireframe", "Wireframe"), ("shaded_edges", "Shaded with edges")):
            self._act(m, label, partial(self.viewer.set_display_mode, mode))
        self._act(m, "Transparency...", self.set_transparency)
        self._act(m, "Color...", self.set_color)
        m.addSeparator()
        for ax in "xyz":
            self._act(m, f"Section {ax.upper()}", partial(self.viewer.add_axis_section, ax))
        self._act(m, "Custom section...", self.custom_section)
        self._act(m, "Clear sections", self.viewer.clear_sections)
        self._act(m, "Exploded view...", self.exploded_view)
        m.addSeparator()
        self._act(m, "Hide", self.hide_selected, "H")
        self._act(m, "Show", self.show_selected)
        self._act(m, "Isolate", self.isolate_selected, "I")
        self._act(m, "Show all", self.show_all, "Shift+H")
        self._act(m, "Save screenshot...", self.save_screenshot)

        m = mb.addMenu(tr("Selection"))
        for mode, label, sc in (("component", "Select components", "Alt+1"), ("solid", "Select solids", "Alt+2"),
                                ("face", "Select faces", "Alt+3"), ("edge", "Select edges", "Alt+4"),
                                ("vertex", "Select vertices", "Alt+5")):
            self._act(m, label, partial(self.set_selection_mode, mode), sc)
        m.addSeparator()
        self._act(m, "Select all", self.select_all, QKeySequence.SelectAll)
        self._act(m, "Clear selection", self.clear_selection, "Esc")
        self._act(m, "Find...", self.find_components, QKeySequence.Find)
        self._act(m, "Select identical", self.select_identical)

        m = mb.addMenu(tr("Assembly"))
        self._act(m, "Group into sub-assembly...", self.group_selected, "Ctrl+G")
        self._act(m, "Move to sub-assembly...", self.move_selected)
        self._act(m, "Make instance unique", self.make_unique)
        self._act(m, "Protect", partial(self.set_protected, True))
        self._act(m, "Unprotect", partial(self.set_protected, False))
        self._act(m, "Replace component...", self.replace_component)
        self._act(m, "Find repeated components", self.find_repeated)
        self._act(m, "Smart Fastener Removal...", self.fastener_removal, "Ctrl+Shift+F")

        m = mb.addMenu(tr("Geometry"))
        for shape in ("Box", "Cylinder", "Sphere", "Cone"):
            self._act(m, f"Create {shape}...", partial(self.create_primitive, shape.lower()))
        self._act(m, "Create Bounding Box of selection", partial(self.create_bbox, False))
        self._act(m, "Create Oriented Bounding Box of selection", partial(self.create_bbox, True))
        m.addSeparator()
        self._act(m, "Boolean Union", partial(self.boolean, "union"))
        self._act(m, "Boolean Subtraction (first - others)", partial(self.boolean, "cut"))
        self._act(m, "Boolean Intersection", partial(self.boolean, "common"))
        self._act(m, "Split Body by plane...", self.split_body)
        m.addSeparator()
        self._act(m, "Move...", partial(self.transform, "move"))
        self._act(m, "Rotate...", partial(self.transform, "rotate"))
        self._act(m, "Scale...", partial(self.transform, "scale"))
        self._act(m, "Mirror...", partial(self.transform, "mirror"))
        self._act(m, "Offset selected planar face...", self.offset_face)
        self._act(m, "Delete selected faces (heal)", self.suppress_faces)

        m = mb.addMenu(tr("Defeaturing"))
        self._act(m, "Remove Fillets...", partial(self.shape_op_dialog, "remove_fillets"))
        self._act(m, "Remove Chamfers...", partial(self.shape_op_dialog, "remove_chamfers"))
        self._act(m, "Remove Small Faces...", partial(self.shape_op_dialog, "remove_small_faces"))
        self._act(m, "Remove Small Bodies...", self.remove_small_bodies)
        self._act(m, "Suppress Selected Features (faces)", self.suppress_faces)
        self._act(m, "Merge Coplanar Faces", partial(self.run_shape_op, "merge_coplanar", {}))
        self._act(m, "Smart Thermal Simplification...", self.smart_simplification, "Ctrl+Shift+S")

        m = mb.addMenu(tr("Hole Management"))
        self._act(m, "Recognize holes", self.recognize_holes)
        self._act(m, "Fill holes...", partial(self.shape_op_dialog, "fill_holes"))
        self._act(m, "Fill selected hole (pick a hole face)", self.fill_selected_hole)

        m = mb.addMenu(tr("Repair"))
        self._act(m, "Check Geometry", partial(self.run_shape_op, "check", {}))
        self._act(m, "Check (with self-intersections)", partial(self.run_shape_op, "check",
                                                                 {"self_intersection": True}))
        self._act(m, "Automatic Repair", partial(self.run_shape_op, "repair", {}))
        self._act(m, "Stitch Faces / Close Gaps...", self.sew_dialog)
        self._act(m, "Fix Shape (ShapeFix)", partial(self.run_shape_op, "fix", {}))
        self._act(m, "Convert Shell to Solid", partial(self.run_shape_op, "shell_to_solid", {}))
        self._act(m, "Fix Tolerances", partial(self.run_shape_op, "fix_tolerances", {}))
        self._act(m, "Detect Overlapping Bodies", self.detect_contacts)

        m = mb.addMenu(tr("Electronics"))
        self._act(m, "Set component role...", self.set_role)
        self._act(m, "Replace with equivalent block (OBB, same volume info)", self.replace_with_block)
        self._act(m, "Create PCB...", self.create_pcb)
        self._act(m, "PCB equivalent conductivity...", self.pcb_conductivity)

        m = mb.addMenu(tr("Materials"))
        self._act(m, "Material library...", self.material_library)
        self._act(m, "Assign material to selection...", self.assign_material)

        m = mb.addMenu(tr("Thermal"))
        self._act(m, "Assign heat load...", self.assign_power)
        self._act(m, "Import power table (CSV/XLSX)...", self.import_power)
        self._act(m, "Power budget", self.show_budget)
        self._act(m, "Detect contacts / gaps / interferences", self.detect_contacts)
        self._act(m, "Set contact / TIM properties (pick 2 parts)...", self.set_contact)
        self._act(m, "Rth calculator (t / k·A)...", self.rth_calculator)

        m = mb.addMenu(tr("CFD"))
        self._act(m, "Leak check (internal probe point)...", self.leak_check)
        self._act(m, "Extract internal fluid volumes", self.extract_internal_fluid)
        self._act(m, "Create external fluid domain...", self.external_domain)
        self._act(m, "Create lids for through-openings of selection", self.create_lids)
        self._act(m, "Define fan (selected component)...", self.define_fan)
        self._act(m, "Add boundary condition (selected face)...", self.add_bc)

        for menu_name, target in (("Cadence Equipment", "cadence_ec"), ("Siemens FLOEFD", "floefd"),
                                  ("STAR-CCM+", "starccm")):
            m = mb.addMenu(tr(menu_name))
            if target == "cadence_ec":
                self._act(m, "Import .equipment...", self.import_equipment)
                self._act(m, "Export .equipment (experimental, template based)...", self.export_equipment)
            self._act(m, "Export interoperability package...", partial(self.export_interop, target))
            self._act(m, "Simplify with target profile...", partial(self.smart_simplification, target))
            self._act(m, "Native support status", partial(self.native_status, target))

        m = mb.addMenu(tr("Validation"))
        self._act(m, "Validate model", self.validate_model)
        self._act(m, "Compare with original", self.compare_original)

        m = mb.addMenu(tr("Export"))
        self._act(m, "Report (HTML/PDF/XLSX/CSV/JSON)...", self.export_report)
        self._act(m, "Generic interoperability package...", partial(self.export_interop, "generic"))
        self._act(m, "Export model...", self.export_model)

        m = mb.addMenu(tr("Tools"))
        self._act(m, "Measure selection", self.measure, "M")
        self._act(m, "Minimum distance (2 selections)", self.measure_distance)

        m = mb.addMenu(tr("Settings"))
        self._act(m, "Light theme", partial(self._set_theme, "light"))
        self._act(m, "Dark theme", partial(self._set_theme, "dark"))
        self._act(m, "Italiano", partial(self._set_language, "it"))
        self._act(m, "English", partial(self._set_language, "en"))
        self._act(m, "Autosave interval...", self.autosave_settings)

        m = mb.addMenu(tr("Help"))
        self._act(m, "User manual", partial(self._open_doc, "USER_MANUAL.md"))
        self._act(m, "Format compatibility", partial(self._open_doc, "FORMAT_COMPATIBILITY.md"))
        self._act(m, "About", self.about)

    def _build_toolbar(self) -> None:
        tb = self.addToolBar("Main")
        tb.setObjectName("main_toolbar")
        for text, slot in (("Import", self.import_cad), ("Save", self.save_project), ("Undo", self.undo),
                           ("Redo", self.redo), ("Fit", self.viewer.fit_all), ("Iso", lambda: self.viewer.set_view("iso")),
                           ("Hide", self.hide_selected), ("Show all", self.show_all),
                           ("Fasteners", self.fastener_removal), ("Fill holes", lambda: self.shape_op_dialog("fill_holes")),
                           ("Check", lambda: self.run_shape_op("check", {}))):
            a = QAction(tr(text), self)
            a.triggered.connect(lambda *_, s=slot: self._safe(s))
            tb.addAction(a)
        tb.addSeparator()
        self.sel_combo = QComboBox()
        for mode in ("component", "solid", "face", "edge", "vertex"):
            self.sel_combo.addItem(mode)
        self.sel_combo.currentTextChanged.connect(self.set_selection_mode)
        tb.addWidget(QLabel(" Selection: "))
        tb.addWidget(self.sel_combo)

    def _refresh_actions(self) -> None:
        self.a_undo.setEnabled(self.history.can_undo())
        self.a_redo.setEnabled(self.history.can_redo())
        dirty = "*" if self.history.dirty else ""
        name = self.project_path.name if self.project_path else self.doc.name
        self.setWindowTitle(f"{name}{dirty} — {APP_NAME} {__version__}")

    # ------------------------------------------------------------------ theme / language
    def _apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        app.setStyle("Fusion")
        self.viewer.set_background(theme)
        if theme == "dark":
            p = QPalette()
            for role, c in ((QPalette.Window, "#2b2d31"), (QPalette.WindowText, "#e6e6e6"), (QPalette.Base, "#1f2023"),
                            (QPalette.AlternateBase, "#2b2d31"), (QPalette.Text, "#e6e6e6"),
                            (QPalette.Button, "#35373c"), (QPalette.ButtonText, "#e6e6e6"),
                            (QPalette.Highlight, "#3d7bd9"), (QPalette.HighlightedText, "#ffffff"),
                            (QPalette.ToolTipBase, "#35373c"), (QPalette.ToolTipText, "#e6e6e6")):
                p.setColor(role, QColor(c))
            app.setPalette(p)
        else:
            app.setPalette(app.style().standardPalette())

    def _set_theme(self, theme: str) -> None:
        self.settings.setValue("theme", theme)
        self._apply_theme(theme)

    def _set_language(self, lang: str) -> None:
        self.settings.setValue("language", lang)
        set_language(lang)
        self._build_menus()
        self.dock_tree.setWindowTitle(tr("Assembly Tree"))
        self.dock_props.setWindowTitle(tr("Properties"))
        self.dock_console.setWindowTitle(tr("Console"))

    # ------------------------------------------------------------------ document
    def _attach_document(self, doc: Document, history: HistoryManager | None = None) -> None:
        self.doc = doc
        self.history = history or HistoryManager(doc)
        doc.subscribe(self._on_doc_changed)
        self.viewer.show_document(doc)
        self._rebuild_tree()
        self._refresh_actions()

    def _on_doc_changed(self, what: str) -> None:
        self.viewer.refresh()
        self._rebuild_tree()
        self._refresh_actions()

    def _rebuild_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items: dict[str, QTreeWidgetItem] = {}

        def add(node, parent_item):
            d = self.doc.definition_of(node)
            if node.is_assembly:
                kind = "Assembly"
            else:
                n_inst = len(self.doc.instances_of_definition(node.definition_id))
                kind = f"Part ×{n_inst}" if n_inst > 1 else "Part"
                if d is not None and d.metadata.get("mesh_based"):
                    kind += " (mesh)"
            if node.protected:
                kind += " 🔒"
            it = QTreeWidgetItem([node.name, kind])
            it.setData(0, Qt.UserRole, node.id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if node.visible else Qt.Unchecked)
            self._items[node.id] = it
            if parent_item is None:
                self.tree.addTopLevelItem(it)
            else:
                parent_item.addChild(it)
            for c in node.children:
                add(c, it)

        add(self.doc.root, None)
        if len(self._items) <= 200:
            self.tree.expandAll()
        else:
            self.tree.expandToDepth(1)
        self.tree.resizeColumnToContents(0)
        self.tree.blockSignals(False)

    def _on_tree_item_changed(self, item, column) -> None:
        if column != 0:
            return
        nid = item.data(0, Qt.UserRole)
        node = self.doc.find_node(nid)
        if node is None:
            return
        visible = item.checkState(0) == Qt.Checked
        if node.visible != visible:
            node.visible = visible
            self.viewer.refresh()

    def selected_node_ids(self) -> list[str]:
        return [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]

    def selected_part_ids(self) -> list[str]:
        """Leaf instances under the selected tree nodes."""
        out = []
        for nid in self.selected_node_ids():
            node = self.doc.find_node(nid)
            if node is None:
                continue
            for iv in self.doc.instances(node):
                if iv.node.id not in out:
                    out.append(iv.node.id)
        return out

    def _on_tree_selection(self) -> None:
        ids = self.selected_part_ids()
        self.viewer.select_nodes(ids)
        self._show_properties()

    def _on_viewer_selection(self, sel: list) -> None:
        self._viewer_selection = sel
        self.tree.blockSignals(True)
        self.tree.clearSelection()
        for nid, _ in sel:
            it = self._items.get(nid)
            if it is not None:
                it.setSelected(True)
                self.tree.scrollToItem(it)
        self.tree.blockSignals(False)
        self._show_properties()
        subs = [s for _, s in sel if s is not None]
        if subs:
            self._report_subshapes(subs)

    def _report_subshapes(self, subs) -> None:
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX

        for s in subs[:5]:
            t = s.ShapeType()
            if t == TopAbs_FACE:
                log.info("Face: %s, area %.6g mm²", occ.surface_type_name(occ.faces(s)[0]), occ.area(s))
            elif t == TopAbs_EDGE:
                log.info("Edge: length %.6g mm", occ.length(s))
            elif t == TopAbs_VERTEX:
                log.info("Vertex: (%.6g, %.6g, %.6g)", *occ.point_of_vertex(occ.vertices(s)[0]))

    def _clear_props(self) -> None:
        while self.props_form.rowCount():
            self.props_form.removeRow(0)

    def _show_properties(self) -> None:
        self._clear_props()
        ids = self.selected_node_ids()
        if len(ids) != 1:
            self.props_form.addRow(QLabel(f"{len(ids)} item(s) selected"))
            return
        node = self.doc.find_node(ids[0])
        if node is None:
            return
        name = QLineEdit(node.name)
        name.editingFinished.connect(lambda: self._safe(lambda: self._rename(node.id, name.text())))
        self.props_form.addRow("Name", name)
        self.props_form.addRow("ID", QLabel(node.id))
        prot = QCheckBox()
        prot.setChecked(node.protected)
        prot.toggled.connect(lambda v: self._safe(lambda: self._set_protected_ids([node.id], v)))
        self.props_form.addRow("Protected", prot)
        if node.is_assembly:
            insts = self.doc.instances(node)
            self.props_form.addRow("Type", QLabel("Assembly"))
            self.props_form.addRow("Components", QLabel(str(len(insts))))
            return
        d = self.doc.definition_of(node)
        pn = QLineEdit(d.part_number)
        pn.editingFinished.connect(lambda: self._safe(lambda: self._set_part_number(d.id, pn.text())))
        self.props_form.addRow("Part number", pn)
        self.props_form.addRow("Definition", QLabel(f"{d.name}  (×{len(self.doc.instances_of_definition(d.id))})"))
        mat = self.materials.get(d.material_id) if d.material_id else None
        self.props_form.addRow("Material", QLabel(mat.name if mat else (d.material_id or "—")))
        from tcad.geometry.properties import properties

        density = mat.density if mat else None
        p = properties(d.shape, density)
        self.props_form.addRow("Volume", QLabel(f"{p.volume:.6g} mm³"))
        self.props_form.addRow("Area", QLabel(f"{p.area:.6g} mm²"))
        self.props_form.addRow("BBox", QLabel(" × ".join(f"{v:.4g}" for v in p.bbox_size) + " mm"))
        self.props_form.addRow("Solids/Faces/Edges", QLabel(f"{p.n_solids} / {p.n_faces} / {p.n_edges}"))
        self.props_form.addRow("Valid B-Rep", QLabel("yes" if p.valid else "NO"))
        if p.mass is not None:
            self.props_form.addRow("Mass", QLabel(f"{p.mass:.6g} kg"))
        from tcad.thermal.contacts import role_of
        from tcad.thermal.power import watts

        self.props_form.addRow("Role", QLabel(role_of(node.name, node.metadata.get("role"))))
        w = watts(self.doc, node.id)
        if w:
            self.props_form.addRow("Heat load", QLabel(f"{w:.6g} W"))
        if d.metadata.get("mesh_based"):
            self.props_form.addRow(QLabel("⚠ mesh-based geometry: exact CAD edits limited"))

    # ------------------------------------------------------------------ jobs
    def _busy(self, text: str, on: bool) -> None:
        self.status_label.setText(text if on else tr("Ready"))
        self.progress.setVisible(on)
        self.cancel_btn.setVisible(on)

    def submit(self, label: str, fn, args: tuple, on_done) -> None:
        fut = self.jobs.submit(fn, *args)
        self._pending.append((label, fut, on_done))
        self._busy(f"{tr('Working...')} {label}", True)
        log.info("Started: %s", label)

    def submit_group(self, label: str, calls: list[tuple], on_all_done) -> None:
        """Run several jobs; ``on_all_done`` receives the list of results."""
        futs = [self.jobs.submit(fn, *args) for fn, args in calls]
        self._pending.append((label, futs, on_all_done))
        self._busy(f"{tr('Working...')} {label} ({len(futs)})", True)
        log.info("Started: %s (%d jobs)", label, len(futs))

    def _poll_jobs(self) -> None:
        still = []
        for label, fut, cb in self._pending:
            futs = fut if isinstance(fut, list) else [fut]
            if not all(f.done() for f in futs):
                still.append((label, fut, cb))
                continue
            try:
                results = [f.result() for f in futs]
                self._safe(lambda: cb(results if isinstance(fut, list) else results[0]))
                log.info("Finished: %s", label)
            except Exception as exc:
                log.error("%s failed: %s", label, exc)
                QMessageBox.critical(self, APP_NAME, f"{label} failed:\n{exc}")
        self._pending = still
        if not still and self.progress.isVisible():
            self._busy("", False)

    def cancel_jobs(self) -> None:
        if self._jobs is not None:
            self._jobs.cancel_all()
        n = len(self._pending)
        self._pending = []
        self._busy("", False)
        log.warning("Cancelled %d running operation(s); the model was not modified.", n)

    # ------------------------------------------------------------------ File
    def _confirm_discard(self) -> bool:
        if not self.history.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "Discard unsaved changes?", QMessageBox.Yes | QMessageBox.No)
        return r == QMessageBox.Yes

    def new_document(self) -> None:
        if self._confirm_discard():
            self.project_path = None
            self._attach_document(Document())

    def new_demo(self) -> None:
        if not self._confirm_discard():
            return
        from tcad.utils.demo_models import demo_assembly

        doc = demo_assembly()
        h = HistoryManager(doc)
        h.mark_original()
        self.project_path = None
        self._attach_document(doc, h)
        log.info("Demo assembly created: %d components", len(doc.instances()))

    def import_cad(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Import CAD..."), self.settings.value("last_dir", ""),
                                              CAD_FILTER)
        if not path:
            return
        self.settings.setValue("last_dir", str(Path(path).parent))
        self.import_path(path)

    def import_path(self, path: str) -> None:
        from tcad.core import worker_tasks as W

        if not self._confirm_discard():
            return
        wd = self.jobs.workdir()

        def done(res):
            from tcad.core.project_io import load_project

            doc, _, _ = load_project(res["project"])
            doc.name = Path(path).stem
            doc.root.name = doc.root.name or doc.name
            h = HistoryManager(doc)
            h.mark_original()
            self.project_path = None
            self._attach_document(doc, h)
            if doc.metadata.get("equipment_materials"):
                self._register_equipment_materials(doc, Path(path).name)
            bad = [d.name for d in doc.definitions.values() if not occ.is_valid(d.shape)]
            log.info("Imported %s: %d components, %d definitions", Path(path).name, len(doc.instances()),
                     len(doc.definitions))
            if bad:
                log.warning("%d part(s) with invalid geometry: %s", len(bad), ", ".join(bad[:10]))

        self.submit(f"import {Path(path).name}", W.task_import, (path, wd), done)

    def open_project(self) -> None:
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Open project..."), self.settings.value("last_dir", ""),
                                              "Thermal CAD project (*.tcad)")
        if path:
            self.open_project_path(path)

    def open_project_path(self, path: str) -> None:
        from tcad.core.project_io import load_project

        doc, h, extras = load_project(path)
        self.project_path = Path(path)
        self._attach_document(doc, h)
        log.info("Opened %s (schema v%s)", path, extras["manifest"].get("schema_version"))

    def save_project(self) -> None:
        if self.project_path is None:
            return self.save_project_as()
        self._save_to(self.project_path)

    def save_project_as(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Save as..."), f"{self.doc.name}.tcad",
                                              "Thermal CAD project (*.tcad)")
        if path:
            self._save_to(Path(path))

    def _save_to(self, path: Path) -> None:
        from dataclasses import asdict

        from tcad.core.project_io import save_project

        used = {d.material_id for d in self.doc.definitions.values() if d.material_id}
        mats = [asdict(m) for m in (self.materials.get(i) for i in used) if m]
        self.project_path = save_project(path, self.doc, self.history, mats)
        log.info("Saved %s", self.project_path)
        self._refresh_actions()

    def _export_dialog(self) -> tuple[str, str] | None:
        path, flt = QFileDialog.getSaveFileName(self, tr("Export model..."), self.doc.name, EXPORT_FILTER)
        if not path:
            return None
        ext_by_filter = {"AP242": ".step", "AP214": ".stp", "IGES": ".iges", "BREP": ".brep", "STL": ".stl",
                         "glTF": ".glb"}
        if not Path(path).suffix:
            path += next(v for k, v in ext_by_filter.items() if k in flt)
        schema = "AP242" if "AP242" in flt else "AP214"
        return path, schema

    def export_model(self) -> None:
        from tcad.geometry.cad_io import export_file

        r = self._export_dialog()
        if r:
            p = export_file(self.doc, r[0], schema=r[1], visible_only=True)
            log.info("Exported %s", p)

    def export_selected(self) -> None:
        from tcad.geometry.cad_io import export_file

        ids = self.selected_node_ids()
        if not ids:
            raise ValueError("Select components or sub-assemblies to export")
        r = self._export_dialog()
        if r:
            p = export_file(self.doc, r[0], node_ids=ids, schema=r[1])
            log.info("Exported %d item(s) to %s", len(ids), p)

    # ------------------------------------------------------------------ Edit
    def undo(self) -> None:
        e = self.history.undo()
        if e:
            log.info("Undo: %s", e.operation)

    def redo(self) -> None:
        e = self.history.redo()
        if e:
            log.info("Redo: %s", e.operation)

    def delete_selected(self) -> None:
        ids = [i for i in self.selected_node_ids() if i != self.doc.root.id]
        if not ids:
            return
        prot = [self.doc.node(i).name for i in ids if self.doc.node(i).protected]
        if prot:
            raise PermissionError(f"Protected components cannot be deleted: {', '.join(prot)}")
        with self.history.transaction("delete", ids):
            for i in ids:
                if self.doc.find_node(i) is not None:
                    self.doc.remove_node(i)
        log.info("Deleted %d item(s)", len(ids))

    def _rename(self, nid: str, name: str) -> None:
        node = self.doc.node(nid)
        if name and name != node.name:
            with self.history.transaction("rename", [nid], {"name": name}):
                node.name = name

    def rename_selected(self) -> None:
        ids = self.selected_node_ids()
        if len(ids) != 1:
            raise ValueError("Select one item to rename")
        node = self.doc.node(ids[0])
        name, ok = QInputDialog.getText(self, tr("Rename..."), "Name", text=node.name)
        if ok:
            self._rename(node.id, name)

    def duplicate_selected(self) -> None:
        ids = self.selected_node_ids()
        with self.history.transaction("duplicate", ids):
            for i in ids:
                self.doc.duplicate_node(i)

    def create_checkpoint(self) -> None:
        name, ok = QInputDialog.getText(self, "Checkpoint", "Name", text=f"checkpoint {len(self.checkpoints) + 1}")
        if ok and name:
            self.history.checkpoint(name)
            self.checkpoints.append(name)
            log.info("Checkpoint '%s' created", name)

    def rollback_checkpoint(self) -> None:
        names = list(self.history.checkpoints)
        if not names:
            raise ValueError("No checkpoint available")
        name, ok = QInputDialog.getItem(self, "Rollback", "Checkpoint", names, len(names) - 1, False)
        if ok:
            self.history.rollback(name)

    def restore_original(self) -> None:
        if QMessageBox.question(self, APP_NAME, "Restore the model as imported? (undoable)") == QMessageBox.Yes:
            self.history.restore_original()

    def show_history(self) -> None:
        rows = [[e.timestamp, e.operation, e.status, len(e.targets), str(e.parameters), e.message]
                for e in self.history.log]
        show_table(self, "History", ["Time", "Operation", "Status", "Targets", "Parameters", "Message"], rows)

    # ------------------------------------------------------------------ View
    def set_transparency(self) -> None:
        ids = self.selected_part_ids()
        v, ok = QInputDialog.getDouble(self, "Transparency", "0 = opaque, 1 = invisible", 0.6, 0.0, 1.0, 2)
        if ok:
            for i in ids:
                self.doc.node(i).metadata["transparency"] = v
            self.viewer.set_transparency(ids, v)

    def set_color(self) -> None:
        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select components first")
        c = QColorDialog.getColor(parent=self)
        if c.isValid():
            rgb = (c.redF(), c.greenF(), c.blueF())
            with self.history.transaction("color", ids, {"rgb": rgb}):
                for i in ids:
                    self.doc.node(i).color = rgb

    def custom_section(self) -> None:
        v = ParamDialog.ask(self, "Section plane", [
            ("ox", "Origin X", "float", 0.0), ("oy", "Origin Y", "float", 0.0), ("oz", "Origin Z", "float", 0.0),
            ("nx", "Normal X", "float", 0.0), ("ny", "Normal Y", "float", 0.0), ("nz", "Normal Z", "float", 1.0)])
        if v:
            self.viewer.add_section((v["ox"], v["oy"], v["oz"]), (v["nx"], v["ny"], v["nz"]))

    def exploded_view(self) -> None:
        v, ok = QInputDialog.getDouble(self, "Exploded view", "Explode factor (0 = off)", 0.5, 0.0, 5.0, 2)
        if ok:
            self.viewer.set_explode(v)

    def hide_selected(self) -> None:
        self.viewer.hide(self.selected_part_ids())

    def show_selected(self) -> None:
        self.viewer.show_nodes(self.selected_part_ids())

    def isolate_selected(self) -> None:
        self.viewer.isolate(self.selected_part_ids())

    def show_all(self) -> None:
        for n in self.doc.root.walk():
            n.visible = True
        self.viewer.show_all()
        self.viewer.refresh()
        self._rebuild_tree()

    def save_screenshot(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Screenshot", f"{self.doc.name}.png", "PNG (*.png)")
        if path and self.viewer.save_image(path):
            log.info("Image saved: %s", path)

    # ------------------------------------------------------------------ Selection
    def set_selection_mode(self, mode: str) -> None:
        self.viewer.set_selection_mode(mode)
        if self.sel_combo.currentText() != mode:
            self.sel_combo.setCurrentText(mode)
        log.info("Selection mode: %s", mode)

    def select_all(self) -> None:
        self.tree.selectAll()

    def clear_selection(self) -> None:
        self.tree.clearSelection()
        self.viewer.select_nodes([])

    def _select_ids(self, ids) -> None:
        self.tree.clearSelection()
        for i in ids:
            it = self._items.get(i)
            if it:
                it.setSelected(True)

    def find_components(self) -> None:
        mats = [("", "(any)")] + [(m.id, m.name) for m in self.materials.all()]
        v = ParamDialog.ask(self, tr("Find..."), [
            ("text", "Name / part number contains", "str", ""),
            ("vmin", "Volume min [mm³]", "float", 0.0, (0, 1e15, 3)),
            ("vmax", "Volume max [mm³] (0 = no limit)", "float", 0.0, (0, 1e15, 3)),
            ("dmax", "Max bbox size [mm] (0 = no limit)", "float", 0.0, (0, 1e9, 3)),
            ("material", "Material", "choice", "", mats)])
        if not v:
            return
        hits = []
        t = v["text"].lower()
        for iv in self.doc.instances():
            d = iv.definition
            if t and t not in iv.node.name.lower() and t not in d.part_number.lower() and t not in d.name.lower():
                continue
            if v["material"] and d.material_id != v["material"]:
                continue
            vol = occ.volume(d.shape)
            if vol < v["vmin"] or (v["vmax"] > 0 and vol > v["vmax"]):
                continue
            if v["dmax"] > 0 and max(occ.bounding_box(d.shape).size) > v["dmax"]:
                continue
            hits.append(iv.node.id)
        self._select_ids(hits)
        log.info("Find: %d match(es)", len(hits))

    def select_identical(self) -> None:
        from tcad.geometry.properties import geometric_signature

        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select a component first")
        ref = {geometric_signature(self.doc.definition_of(self.doc.node(i)).shape) for i in ids}
        hits = [iv.node.id for iv in self.doc.instances() if geometric_signature(iv.definition.shape) in ref]
        self._select_ids(hits)
        log.info("Identical components: %d", len(hits))

    # ------------------------------------------------------------------ Assembly
    def group_selected(self) -> None:
        ids = self.selected_node_ids()
        name, ok = QInputDialog.getText(self, "Group", "Sub-assembly name", text="Group")
        if ok and name:
            with self.history.transaction("group", ids, {"name": name}):
                self.doc.group_nodes(ids, name)

    def move_selected(self) -> None:
        ids = self.selected_node_ids()
        targets = [(n.id, " / ".join(self.doc.path_names(n.id))) for n in self.doc.root.walk() if n.is_assembly]
        v = ParamDialog.ask(self, "Move to", [("target", "Target sub-assembly", "choice", targets[0][0], targets)])
        if v:
            with self.history.transaction("move", ids, {"target": v["target"]}):
                for i in ids:
                    self.doc.move_node(i, v["target"])

    def make_unique(self) -> None:
        ids = self.selected_part_ids()
        with self.history.transaction("make_unique", ids):
            for i in ids:
                self.doc.make_instance_unique(i)

    def _set_protected_ids(self, ids, value: bool) -> None:
        with self.history.transaction("protect" if value else "unprotect", ids):
            for i in ids:
                for n in self.doc.node(i).walk():
                    n.protected = value

    def set_protected(self, value: bool) -> None:
        self._set_protected_ids(self.selected_node_ids(), value)

    def _set_part_number(self, def_id: str, pn: str) -> None:
        d = self.doc.definitions[def_id]
        if pn != d.part_number:
            with self.history.transaction("part_number", [def_id], {"pn": pn}):
                d.part_number = pn

    def replace_component(self) -> None:
        from tcad.geometry.cad_io import import_file

        ids = self.selected_part_ids()
        if len(ids) != 1:
            raise ValueError("Select one component to replace")
        path, _ = QFileDialog.getOpenFileName(self, "Replacement geometry", "", CAD_FILTER)
        if not path:
            return
        tmp = import_file(path)
        shapes = [iv.world_shape for iv in tmp.instances()]
        shape = shapes[0] if len(shapes) == 1 else occ.make_compound(shapes)
        all_inst = QMessageBox.question(self, "Replace", "Replace the geometry for ALL instances of this part?")
        with self.history.transaction("replace", ids, {"file": path}):
            d = self.doc.definition_of(self.doc.node(ids[0])) if all_inst == QMessageBox.Yes \
                else self.doc.make_instance_unique(ids[0])
            d.shape = shape
            d.metadata["replaced_from"] = path

    def find_repeated(self) -> None:
        from tcad.geometry.properties import geometric_signature

        groups: dict[str, list] = {}
        for d in self.doc.definitions.values():
            groups.setdefault(geometric_signature(d.shape), []).append(d)
        rows = []
        for sig, defs in groups.items():
            n = sum(len(self.doc.instances_of_definition(d.id)) for d in defs)
            if n > 1:
                rows.append([", ".join(sorted({d.name for d in defs}))[:120], n, len(defs), sig])
        rows.sort(key=lambda r: -r[1])
        show_table(self, "Repeated components", ["Component(s)", "Instances", "Definitions", "Signature"], rows,
                   "Geometrically identical parts (volume, area, OBB size, topology counts).")

    def fastener_removal(self) -> None:
        from tcad.assembly.fasteners import detect_fasteners
        from tcad.core import worker_tasks as W

        cands = detect_fasteners(self.doc)
        if not cands:
            QMessageBox.information(self, APP_NAME, "No fastener candidate found.")
            return
        dlg = FastenerDialog(cands, self)
        if dlg.exec() != TableDialog.Accepted:
            return
        chosen = [cands[r] for r in dlg.checked_rows()]
        blocked = [c.name for c in chosen if c.blocked]
        if blocked and QMessageBox.question(self, APP_NAME, "Some selected items are protected or carry a heat load:"
                                            f"\n{', '.join(blocked)}\nProceed anyway?") != QMessageBox.Yes:
            chosen = [c for c in chosen if not c.blocked]
        if not chosen:
            return
        mode = dlg.mode.currentData()
        self._run_project_op("fasteners_apply", {"definition_ids": [c.definition_id for c in chosen], "mode": mode},
                             f"fastener removal ({mode})")

    def _run_project_op(self, op: str, params: dict, label: str, on_log=None) -> None:
        from tcad.core import worker_tasks as W
        from tcad.core.project_io import load_project, save_project

        wd = self.jobs.workdir()
        src = Path(wd) / "input.tcad"
        save_project(src, self.doc)

        def done(res):
            new_doc, _, _ = load_project(res["project"])
            with self.history.transaction(op, parameters=params) as entry:
                self.doc.restore(new_doc.snapshot())
                entry.after = {"log": _short(res["log"])}
            log.info("%s: %s", label, _short(res["log"]))
            if on_log:
                on_log(res["log"])

        self.submit(label, W.task_project_op, (str(src), op, params, wd), done)

    # ------------------------------------------------------------------ Geometry
    def _add_shape(self, name: str, shape, color=(0.6, 0.8, 0.6)) -> None:
        with self.history.transaction("create", parameters={"name": name}):
            self.doc.add_part(name, shape, color=color)

    def create_primitive(self, kind: str) -> None:
        from tcad.geometry import primitives as P

        o = [("x", "X", "float", 0.0), ("y", "Y", "float", 0.0), ("z", "Z", "float", 0.0)]
        pos = (0, 1e9, 4)
        specs = {
            "box": [("dx", "DX", "float", 10.0, pos), ("dy", "DY", "float", 10.0, pos), ("dz", "DZ", "float", 10.0, pos)],
            "cylinder": [("r", "Radius", "float", 5.0, pos), ("h", "Height", "float", 10.0, pos)],
            "sphere": [("r", "Radius", "float", 5.0, pos)],
            "cone": [("r1", "Radius 1", "float", 5.0, pos), ("r2", "Radius 2", "float", 0.0, pos),
                     ("h", "Height", "float", 10.0, pos)],
        }
        v = ParamDialog.ask(self, f"Create {kind}", specs[kind] + o)
        if not v:
            return
        org = (v["x"], v["y"], v["z"])
        shape = {"box": lambda: P.box(v["dx"], v["dy"], v["dz"], org),
                 "cylinder": lambda: P.cylinder(v["r"], v["h"], org),
                 "sphere": lambda: P.sphere(v["r"], org),
                 "cone": lambda: P.cone(v["r1"], v["r2"], v["h"], org)}[kind]()
        self._add_shape(kind.capitalize(), shape)

    def create_bbox(self, oriented: bool) -> None:
        from tcad.geometry import primitives as P

        shapes = [iv.world_shape for iv in self.doc.instances() if iv.node.id in self.selected_part_ids()]
        if not shapes:
            raise ValueError("Select components first")
        comp = occ.make_compound(shapes)
        self._add_shape("OBB" if oriented else "BoundingBox",
                        P.oriented_bounding_box_solid(comp) if oriented else P.bounding_box_solid(comp),
                        (0.9, 0.9, 0.3))

    def boolean(self, op: str) -> None:
        from tcad.geometry import operations as O

        ids = self.selected_part_ids()
        if len(ids) < 2:
            raise ValueError("Select at least two components (the first is the target)")
        insts = {iv.node.id: iv for iv in self.doc.instances()}
        shapes = [insts[i].world_shape for i in ids]
        result = {"union": lambda: O.fuse(shapes), "cut": lambda: O.cut(shapes[0], shapes[1:]),
                  "common": lambda: O.common(shapes[0], shapes[1:])}[op]()
        first = self.doc.node(ids[0])
        with self.history.transaction(f"boolean_{op}", ids):
            for i in ids:
                self.doc.remove_node(i)
            self.doc.add_part(f"{first.name}_{op}", result, color=(0.7, 0.7, 0.8))

    def split_body(self) -> None:
        from tcad.geometry import operations as O

        ids = self.selected_part_ids()
        if len(ids) != 1:
            raise ValueError("Select one component")
        v = ParamDialog.ask(self, "Split by plane (world coordinates)", [
            ("ox", "Origin X", "float", 0.0), ("oy", "Origin Y", "float", 0.0), ("oz", "Origin Z", "float", 0.0),
            ("nx", "Normal X", "float", 0.0), ("ny", "Normal Y", "float", 0.0), ("nz", "Normal Z", "float", 1.0)])
        if not v:
            return
        iv = next(i for i in self.doc.instances() if i.node.id == ids[0])
        res = O.split_by_plane(iv.world_shape, (v["ox"], v["oy"], v["oz"]), (v["nx"], v["ny"], v["nz"]))
        parts = occ.solids(res)
        with self.history.transaction("split", ids, v):
            parent = self.doc.parent_of(ids[0])
            name = iv.node.name
            self.doc.remove_node(ids[0])
            for k, s in enumerate(parts, 1):
                self.doc.add_part(f"{name}_split{k}", s, parent if parent is not None else None)
        log.info("Split into %d bodies", len(parts))

    def transform(self, kind: str) -> None:
        ids = self.selected_node_ids()
        if not ids:
            raise ValueError("Select components or sub-assemblies")
        from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
        import math

        if kind == "move":
            v = ParamDialog.ask(self, "Move", [("dx", "dX", "float", 0.0), ("dy", "dY", "float", 0.0),
                                               ("dz", "dZ", "float", 0.0)])
            if not v:
                return
            t = gp_Trsf()
            t.SetTranslation(gp_Vec(v["dx"], v["dy"], v["dz"]))
        elif kind == "rotate":
            v = ParamDialog.ask(self, "Rotate", [("a", "Angle [deg]", "float", 90.0),
                                                 ("ox", "Axis origin X", "float", 0.0), ("oy", "Y", "float", 0.0),
                                                 ("oz", "Z", "float", 0.0), ("dx", "Axis dir X", "float", 0.0),
                                                 ("dy", "Y", "float", 0.0), ("dz", "Z", "float", 1.0)])
            if not v:
                return
            t = gp_Trsf()
            t.SetRotation(gp_Ax1(gp_Pnt(v["ox"], v["oy"], v["oz"]), gp_Dir(v["dx"], v["dy"], v["dz"])),
                          math.radians(v["a"]))
        elif kind == "mirror":
            v = ParamDialog.ask(self, "Mirror (creates a mirrored copy of the geometry)", [
                ("ox", "Plane origin X", "float", 0.0), ("oy", "Y", "float", 0.0), ("oz", "Z", "float", 0.0),
                ("nx", "Normal X", "float", 1.0), ("ny", "Y", "float", 0.0), ("nz", "Z", "float", 0.0)])
            if not v:
                return
            from tcad.geometry import operations as O

            with self.history.transaction("mirror", ids, v):
                for iv in [i for i in self.doc.instances() if i.node.id in self.selected_part_ids()]:
                    m = O.mirror(iv.world_shape, (v["ox"], v["oy"], v["oz"]), (v["nx"], v["ny"], v["nz"]))
                    self.doc.add_part(iv.node.name + "_mirror", m, color=iv.definition.color)
            return
        else:  # scale (geometry change: per definition)
            v = ParamDialog.ask(self, "Scale (geometry of the selected parts' definitions)",
                                [("f", "Factor", "float", 1.0, (1e-6, 1e6, 6))])
            if not v:
                return
            from tcad.geometry import operations as O

            with self.history.transaction("scale", ids, v):
                for d in self._selected_definitions(ask=True):
                    d.shape = O.scale(d.shape, v["f"])
            return
        # placement change: compose world transform on the nodes
        with self.history.transaction(kind, ids, v):
            for i in ids:
                node = self.doc.node(i)
                parent_world = occ.list_to_trsf(occ.multiply(self.doc._world_of_parent(node), occ.IDENTITY))
                local = occ.list_to_trsf(node.transform)
                # new_local = inv(P) * T * P * local
                new_local = parent_world.Inverted().Multiplied(t).Multiplied(parent_world).Multiplied(local)
                node.transform = occ.trsf_to_list(new_local)

    def _selected_definitions(self, ask: bool = True) -> list:
        """Definitions of the selected parts. If a definition is shared with
        unselected instances, ask whether to modify all instances or only the
        selected ones (which are then made unique)."""
        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select one or more components")
        by_def: dict[str, list[str]] = {}
        for i in ids:
            by_def.setdefault(self.doc.node(i).definition_id, []).append(i)
        shared = [k for k, sel in by_def.items() if len(self.doc.instances_of_definition(k)) > len(sel)]
        all_instances = True
        if shared and ask:
            all_instances = QMessageBox.question(
                self, APP_NAME, f"{len(shared)} selected part(s) are shared with other instances.\n"
                "Yes = modify ALL instances, No = only the selected instances.") == QMessageBox.Yes
        defs = []
        for k, sel in by_def.items():
            if k in shared and not all_instances:
                for i in sel:
                    defs.append(self.doc.make_instance_unique(i))
            else:
                defs.append(self.doc.definitions[k])
        prot = [d.name for d in defs if any(n.protected for n in self.doc.instances_of_definition(d.id))]
        if prot:
            raise PermissionError(f"Protected components: {', '.join(prot)}")
        return defs

    def offset_face(self) -> None:
        from tcad.geometry import operations as O

        face, nid = self._single_face()
        dist, ok = QInputDialog.getDouble(self, "Offset face", "Distance [mm] (+ adds material)", 1.0, -1e6, 1e6, 4)
        if not ok:
            return
        with self.history.transaction("offset_face", [nid], {"distance": dist}):
            d = self.doc.make_instance_unique(nid)
            local_face = self._to_local_face(nid, face, d.shape)
            d.shape = O.offset_face(d.shape, local_face, dist)

    def _single_face(self):
        from OCP.TopAbs import TopAbs_FACE

        sel = [(n, s) for n, s in getattr(self, "_viewer_selection", []) if s is not None and
               s.ShapeType() == TopAbs_FACE]
        if len(sel) != 1:
            raise ValueError("Switch to face selection and pick exactly one face")
        return sel[0][1], sel[0][0]

    def _to_local_face(self, nid: str, world_face, def_shape):
        """Map a picked (world placed) face to the face of the definition."""
        for f in occ.faces(def_shape):
            if f.IsPartner(world_face):
                return f
        # fallback: geometric match by centroid & area
        from OCP.TopLoc import TopLoc_Location

        iv = next(i for i in self.doc.instances() if i.node.id == nid)
        inv = TopLoc_Location(occ.list_to_trsf(iv.world_transform).Inverted())
        lf = world_face.Moved(inv)
        for f in occ.faces(def_shape):
            if f.IsPartner(lf):
                return f
        raise ValueError("Picked face not found in part definition")

    def suppress_faces(self) -> None:
        from OCP.TopAbs import TopAbs_FACE

        from tcad.defeaturing.defeature import suppress_faces

        sel = [(n, s) for n, s in getattr(self, "_viewer_selection", []) if s is not None and
               s.ShapeType() == TopAbs_FACE]
        if not sel:
            raise ValueError("Switch to face selection and pick the faces to remove")
        by_node: dict[str, list] = {}
        for n, f in sel:
            by_node.setdefault(n, []).append(f)
        with self.history.transaction("suppress_faces", list(by_node)):
            for nid, fs in by_node.items():
                d = self.doc.definition_of(self.doc.node(nid))
                local = [self._to_local_face(nid, f, d.shape) for f in fs]
                res = suppress_faces(d.shape, local)
                if res.failed:
                    raise RuntimeError(f"OCCT could not remove the selected faces: {res.failed[0][1]}")
                d.shape = res.shape
        log.info("Removed %d face(s); shared instances updated", len(sel))

    # ------------------------------------------------------------------ shape ops through workers
    OP_DIALOGS = {
        "remove_fillets": ("Remove fillets", [("min_radius", "Min radius [mm]", "float", 0.0, (0, 1e6, 4)),
                                              ("max_radius", "Max radius [mm]", "float", 3.0, (0, 1e6, 4))]),
        "remove_chamfers": ("Remove chamfers", [("max_width", "Max width [mm]", "float", 2.0, (0, 1e6, 4))]),
        "remove_small_faces": ("Remove small faces", [("max_area", "Max area [mm²]", "float", 0.5, (0, 1e9, 6))]),
        "fill_holes": ("Fill holes (solid material)", [
            ("dmin", "Min diameter [mm]", "float", 0.0, (0, 1e6, 4)),
            ("dmax", "Max diameter [mm]", "float", 10.0, (0, 1e6, 4)),
            ("max_depth", "Max depth [mm]", "float", 1000.0, (0, 1e9, 4)),
            ("through", "Hole type", "choice", None, [(None, "all"), (True, "through only"), (False, "blind only")])]),
    }

    def shape_op_dialog(self, op: str) -> None:
        title, spec = self.OP_DIALOGS[op]
        v = ParamDialog.ask(self, title, spec, "Applied to the selected components (or all if none is selected). "
                                               "Protected components are skipped.")
        if v is not None:
            self.run_shape_op(op, v)

    def run_shape_op(self, op: str, params: dict) -> None:
        from OCP.BRepTools import BRepTools

        from tcad.core import worker_tasks as W

        if self.selected_part_ids():
            defs = self._selected_definitions(ask=op != "check")
        else:
            defs = [d for d in self.doc.definitions.values()
                    if not any(n.protected for n in self.doc.instances_of_definition(d.id))]
        if not defs:
            raise ValueError("Nothing to process")
        wd = self.jobs.workdir()
        calls = []
        for d in defs:
            p = str(Path(wd) / f"{d.id}.brep")
            BRepTools.Write_s(d.shape, p)
            calls.append((W.task_shape_op, (p, op, params, wd)))
        def_ids = [d.id for d in defs]

        def done(results):
            from tcad.core.worker_tasks import _read

            if op == "check":
                rows = []
                for did, r in zip(def_ids, results):
                    s = r["summary"]
                    rows.append([self.doc.definitions[did].name, "OK" if s["ok"] else "ISSUES", s["valid"],
                                 s["watertight"], s["n_solids"], s["n_faces"], s["free_edges"],
                                 s["non_manifold_edges"], s["self_intersections"], "; ".join(s["issues"])])
                show_table(self, "Check Geometry", ["Part", "Result", "Valid", "Watertight", "Solids", "Faces",
                                                    "Free edges", "Non-manifold", "Self-int.", "Issues"], rows)
                return
            changed = 0
            with self.history.transaction(op, def_ids, params) as entry:
                summaries = {}
                for did, r in zip(def_ids, results):
                    if did not in self.doc.definitions:
                        continue
                    s = r["summary"]
                    summaries[self.doc.definitions[did].name] = _short(s)
                    if r["brep"] and (s.get("removed", 1) or op not in ("fill_holes", "remove_fillets",
                                                                         "remove_chamfers", "remove_small_faces")):
                        self.doc.set_definition_shape(did, _read(r["brep"]))
                        changed += 1
                    for f in s.get("failed", []) or []:
                        log.warning("%s: %s", self.doc.definitions[did].name, f)
                entry.after = summaries
            log.info("%s: %d part(s) modified", op, changed)

        self.submit_group(op, calls, done)

    def sew_dialog(self) -> None:
        tol, ok = QInputDialog.getDouble(self, "Sew", "Tolerance [mm]", 0.01, 1e-7, 10.0, 6)
        if ok:
            self.run_shape_op("sew", {"tolerance": tol})

    def remove_small_bodies(self) -> None:
        vmax, ok = QInputDialog.getDouble(self, "Remove small bodies", "Max volume [mm³]", 1.0, 0, 1e12, 4)
        if not ok:
            return
        hits = [iv.node.id for iv in self.doc.instances() if occ.volume(iv.definition.shape) <= vmax
                and not iv.node.protected]
        if not hits:
            log.info("No body below %.6g mm³", vmax)
            return
        names = ", ".join(self.doc.node(h).name for h in hits[:20])
        if QMessageBox.question(self, APP_NAME, f"Remove {len(hits)} component(s)?\n{names}") == QMessageBox.Yes:
            with self.history.transaction("remove_small_bodies", hits, {"vmax": vmax}):
                for h in hits:
                    self.doc.remove_node(h)

    def recognize_holes(self) -> None:
        from tcad.defeaturing.features import recognize_holes

        rows = []
        targets = self.selected_part_ids() or [iv.node.id for iv in self.doc.instances()]
        seen = set()
        for i in targets:
            d = self.doc.definition_of(self.doc.node(i))
            if d.id in seen:
                continue
            seen.add(d.id)
            for h in recognize_holes(d.shape):
                p = h.params
                rows.append([d.name, p["hole_type"], p["diameter"], " / ".join(f"{x:.4g}" for x in p["diameters"]),
                             p["depth"], "through" if p["through"] else "blind", h.n_faces])
        show_table(self, "Holes", ["Part", "Type", "Ø min", "Diameters", "Depth", "Kind", "Faces"], rows,
                   f"{len(rows)} hole(s) recognised.")

    def fill_selected_hole(self) -> None:
        from tcad.defeaturing.defeature import remove_features
        from tcad.defeaturing.features import recognize_holes

        face, nid = self._single_face()
        with self.history.transaction("fill_selected_hole", [nid]):
            d = self.doc.make_instance_unique(nid) if QMessageBox.question(
                self, APP_NAME, "Fill this hole only in the selected instance?") == QMessageBox.Yes \
                else self.doc.definition_of(self.doc.node(nid))
            lf = self._to_local_face(nid, face, d.shape)
            hole = next((h for h in recognize_holes(d.shape) if any(f.IsSame(lf) for f in h.faces)), None)
            if hole is None:
                raise ValueError("The picked face does not belong to a recognised hole")
            res = remove_features(d.shape, [hole])
            if res.failed:
                raise RuntimeError(res.failed[0][1])
            d.shape = res.shape
        log.info("Filled %s", hole.describe())

    def smart_simplification(self, preset: str | None = None) -> None:
        from tcad.core.simplification import critical_items, load_profiles

        cfg = load_profiles()
        profs = [(k, v.get("label", k)) for k, v in cfg["profiles"].items()]
        default = preset if preset in cfg["profiles"] else "electronics_cooling"
        v = ParamDialog.ask(self, "Smart Thermal Simplification", [
            ("profile", "Profile", "choice", default, profs),
            ("level", "Level", "choice", "balanced", [(k, k.capitalize()) for k in cfg["levels"]])],
            "Thresholds and operations: config/simplification_profiles.yaml (fully customisable).")
        if not v:
            return
        crit = critical_items(self.doc)
        msg = "\n".join(f"• {c.name}: {c.reason}" for c in crit[:25]) or "none"
        if QMessageBox.question(self, APP_NAME, f"Critical items (kept unchanged):\n{msg}\n\nProceed?") \
                != QMessageBox.Yes:
            return

        def show_log(lg):
            rows = [[c["part"], c["operation"], c["features"], c["volume_before"], c["volume_after"],
                     c["faces_before"], c["faces_after"]] for c in lg["part_changes"]]
            note = "Warnings:\n" + "\n".join(lg["warnings"][:30]) if lg["warnings"] else "No warnings."
            show_table(self, f"Simplification — {lg['profile']} ({lg['level']})",
                       ["Part", "Operation", "Features", "Vol. before", "Vol. after", "Faces before", "Faces after"],
                       rows, note)

        self._run_project_op("simplify", {"profile": v["profile"], "level": v["level"]},
                             f"simplification {v['profile']}", show_log)

    # ------------------------------------------------------------------ Electronics
    def set_role(self) -> None:
        roles = [(r, r) for r in ("component", "pcb", "tim", "heatsink", "fan", "chassis", "fluid", "lid", "other")]
        v = ParamDialog.ask(self, "Component role", [("role", "Role", "choice", "component", roles)])
        if v:
            ids = self.selected_part_ids()
            with self.history.transaction("set_role", ids, v):
                for i in ids:
                    self.doc.node(i).metadata["role"] = v["role"]

    def replace_with_block(self) -> None:
        from tcad.geometry import primitives as P

        defs = self._selected_definitions()
        with self.history.transaction("replace_with_block", [d.id for d in defs]):
            for d in defs:
                v0 = occ.volume(d.shape)
                d.metadata["equivalent_of"] = {"volume": v0, "area": occ.area(d.shape)}
                d.shape = P.oriented_bounding_box_solid(d.shape)
        log.info("Replaced %d part(s) with oriented blocks (original volume kept in metadata)", len(defs))

    def create_pcb(self) -> None:
        from tcad.geometry import primitives as P

        v = ParamDialog.ask(self, "Create PCB", [
            ("lx", "Length X [mm]", "float", 100.0, (0.01, 1e5, 3)), ("ly", "Width Y [mm]", "float", 80.0, (0.01, 1e5, 3)),
            ("t", "Thickness [mm]", "float", 1.6, (0.01, 100, 3)), ("x", "X", "float", 0.0), ("y", "Y", "float", 0.0),
            ("z", "Z", "float", 0.0)])
        if v:
            with self.history.transaction("create_pcb", parameters=v):
                n = self.doc.add_part("PCB", P.box(v["lx"], v["ly"], v["t"], (v["x"], v["y"], v["z"])),
                                      color=(0.0, 0.45, 0.15))
                n.metadata["role"] = "pcb"

    def pcb_conductivity(self) -> None:
        from tcad.electronics.pcb import Layer, equivalent_conductivity

        v = ParamDialog.ask(self, "PCB equivalent conductivity", [
            ("n_cu", "Copper layers", "int", 4, (1, 64)),
            ("t_cu", "Copper thickness per layer [µm]", "float", 35.0, (1, 1000, 2)),
            ("cov", "Copper coverage per layer [%]", "float", 50.0, (0, 100, 1)),
            ("t_board", "Board thickness [mm]", "float", 1.6, (0.05, 20, 3)),
            ("k_cu", "k copper [W/mK]", "float", 401.0, (1, 1000, 1)),
            ("k_d", "k dielectric [W/mK] (from datasheet)", "float", 0.3, (0.01, 50, 3))],
            "Parallel (in-plane) / series (through-plane) layer model. Copper k from the material library "
            "(Incropera A.1); dielectric k must come from the laminate datasheet.")
        if not v:
            return
        t_cu = v["t_cu"] * 1e-3
        t_d = (v["t_board"] - v["n_cu"] * t_cu) / max(v["n_cu"] - 1, 1)
        if t_d <= 0:
            raise ValueError("Copper thickness exceeds board thickness")
        layers = []
        for i in range(v["n_cu"]):
            layers.append(Layer(f"Cu{i + 1}", t_cu, v["k_cu"], v["k_d"], v["cov"] / 100))
            if i < v["n_cu"] - 1:
                layers.append(Layer(f"D{i + 1}", t_d, v["k_d"], v["k_d"], 0.0))
        kxy, kz = equivalent_conductivity(layers)
        QMessageBox.information(self, "PCB", f"In-plane k = {kxy:.4g} W/(m·K)\nThrough-plane k = {kz:.4g} W/(m·K)")
        log.info("PCB equivalent conductivity: k_xy=%.4g, k_z=%.4g W/mK", kxy, kz)

    # ------------------------------------------------------------------ Materials / thermal
    def material_library(self) -> None:
        MaterialDialog(self.materials, self).exec()

    def assign_material(self) -> None:
        mats = [(m.id, f"{m.name}" + ("" if m.is_complete_for_conduction else "  [incomplete data]"))
                for m in self.materials.all()]
        v = ParamDialog.ask(self, "Assign material", [("mid", "Material", "choice", mats[0][0], mats)])
        if not v:
            return
        defs = self._selected_definitions()
        with self.history.transaction("assign_material", [d.id for d in defs], v):
            for d in defs:
                d.material_id = v["mid"]
        m = self.materials.get(v["mid"])
        if m.missing():
            log.warning("Material %s has missing data: %s (enter datasheet values)", m.name, ", ".join(m.missing()))

    def assign_power(self) -> None:
        from tcad.thermal import power

        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select components first")
        v = ParamDialog.ask(self, "Heat load", [
            ("value", "Value", "float", 1.0, (0, 1e12, 6)),
            ("kind", "Type", "choice", "total", [("total", "Total power [W] (per component)"),
                                                 ("volumetric", "Volumetric [W/m³]"), ("surface", "Surface flux [W/m²]")]),
            ("scenario", "Scenario", "str", "default"),
            ("case", "Case", "choice", "nominal", [(c, c) for c in power.CASES]),
            ("duty", "Duty cycle [0-1] (1 = continuous)", "float", 1.0, (0, 1, 3))])
        if v:
            with self.history.transaction("assign_power", ids, v):
                for i in ids:
                    power.assign(self.doc, i, v["value"], v["kind"], v["scenario"] or "default", v["case"],
                                 None if v["duty"] >= 1 else v["duty"])

    def import_power(self) -> None:
        from tcad.thermal import power

        path, _ = QFileDialog.getOpenFileName(self, "Power table", "", "Tables (*.csv *.xlsx *.xlsm)")
        if not path:
            return
        with self.history.transaction("import_power", parameters={"file": path}):
            rep = power.import_power_table(self.doc, path)
        rows = [[a["row"], a["name"], a["watts"], a["scenario"], "assigned" + (f" (split /{a['split']})"
                                                                              if a["split"] > 1 else "")]
                for a in rep.assigned]
        rows += [[u["row"], u["name"] or u["part_number"] or u["cad_id"], u["watts"], "", "UNMATCHED"]
                 for u in rep.unmatched]
        note = "\n".join(rep.errors + rep.duplicates + rep.unit_warnings) or "No issue."
        show_table(self, "Power import", ["Row", "Component", "W", "Scenario", "Status"], rows, note)

    def show_budget(self) -> None:
        from tcad.thermal.power import budget

        for sc in self.doc.thermal.get("scenarios", ["default"]):
            b = budget(self.doc, sc)
            rows = [[r["name"], r["watts"], r["kind"], r["value"], r["case"], r.get("duty_cycle"), r.get("source")]
                    for r in b.rows]
            show_table(self, f"Power budget — {sc}: {b.total:.6g} W",
                       ["Component", "W", "Type", "Value", "Case", "Duty", "Source"], rows, "\n".join(b.warnings))

    def detect_contacts(self) -> None:
        from tcad.core import worker_tasks as W
        from tcad.core.project_io import save_project

        v = ParamDialog.ask(self, "Contact detection", [
            ("contact_tol", "Contact tolerance [mm]", "float", 0.001, (0, 10, 6)),
            ("gap_max", "Report gaps up to [mm]", "float", 0.5, (0, 1000, 4))])
        if not v:
            return
        wd = self.jobs.workdir()
        src = Path(wd) / "contacts.tcad"
        save_project(src, self.doc)

        def done(res):
            cs = res["contacts"]
            self._last_contacts = cs
            rows = [[c["name_a"], c["name_b"], c["kind"], c["distance"], c["area"], c["interference_volume"],
                     c["interface"]] for c in cs]
            n_int = sum(1 for c in cs if c["kind"] == "interference")
            show_table(self, "Contacts", ["A", "B", "Type", "Distance", "Contact area mm²", "Interference mm³",
                                          "Interface"], rows,
                       f"{len(cs)} pair(s); {n_int} interference(s). Geometric contact ≠ thermal contact: assign "
                       "resistance/TIM data with Thermal ▸ Set contact properties.")

        self.submit("contact detection", W.task_project_op, (str(src), "contacts", v, wd), done)

    def set_contact(self) -> None:
        from tcad.thermal.contacts import contact_area, set_contact_property

        ids = self.selected_part_ids()
        if len(ids) != 2:
            raise ValueError("Select exactly two components")
        insts = {iv.node.id: iv for iv in self.doc.instances()}
        area = contact_area(insts[ids[0]].world_shape, insts[ids[1]].world_shape)
        v = ParamDialog.ask(self, "Thermal contact", [
            ("mode", "Definition", "choice", "tim", [("tim", "TIM layer (t, k, A)"), ("rth", "Resistance Rth [K/W]"),
                                                       ("htc", "Contact HTC [W/m²K]")]),
            ("t", "TIM thickness [mm]", "float", 0.5, (0, 100, 4)), ("k", "TIM conductivity [W/mK]", "float", 3.0,
                                                                      (0, 1e4, 4)),
            ("area", "Area [mm²] (detected nominal)", "float", area, (0, 1e12, 4)),
            ("rth", "Rth [K/W]", "float", 0.1, (0, 1e9, 6)), ("htc", "HTC [W/m²K]", "float", 10000.0, (0, 1e12, 3)),
            ("note", "Note (pressure, roughness, product...)", "str", "")],
            f"Nominal geometric contact area: {area:.6g} mm². Real conductance depends on pressure, roughness and "
            "assembly.")
        if not v:
            return
        props = {"area": v["area"], "note": v["note"]}
        if v["mode"] == "tim":
            props.update(tim_thickness=v["t"], tim_conductivity=v["k"])
        elif v["mode"] == "rth":
            props["resistance"] = v["rth"]
        else:
            props["htc"] = v["htc"]
            if v["area"] > 0:
                props["resistance"] = 1 / (v["htc"] * v["area"] * 1e-6)
        with self.history.transaction("set_contact", ids, v):
            c = set_contact_property(self.doc, ids[0], ids[1], **props)
        log.info("Contact %s–%s: Rth = %s K/W", self.doc.node(ids[0]).name, self.doc.node(ids[1]).name,
                 f"{c.get('resistance'):.6g}" if c.get("resistance") else "n/a")

    def rth_calculator(self) -> None:
        from tcad.thermal.contacts import layer_resistance

        v = ParamDialog.ask(self, "Rth = t / (k·A)", [("t", "Thickness t [mm]", "float", 0.5, (1e-6, 1e4, 6)),
                                                      ("k", "Conductivity k [W/mK]", "float", 3.0, (1e-6, 1e4, 6)),
                                                      ("a", "Area A [mm²]", "float", 100.0, (1e-6, 1e12, 6))])
        if v:
            r = layer_resistance(v["t"], v["k"], v["a"])
            QMessageBox.information(self, "Rth", f"Rth = {r:.6g} K/W\nConductance = {1 / r:.6g} W/K")

    # ------------------------------------------------------------------ CFD
    def leak_check(self) -> None:
        from tcad.core import worker_tasks as W
        from tcad.core.project_io import save_project

        shapes = [iv.world_shape for iv in self.doc.instances(visible_only=True)]
        c = occ.bounding_box(occ.make_compound(shapes)).center
        v = ParamDialog.ask(self, "Leak check", [("x", "Probe X", "float", c[0]), ("y", "Probe Y", "float", c[1]),
                                                 ("z", "Probe Z", "float", c[2]),
                                                 ("add", "Add the probe fluid region to the model if closed",
                                                  "bool", True)],
                            "The probe point must lie in the air inside the enclosure (not inside a solid).")
        if not v:
            return
        wd = self.jobs.workdir()
        src = Path(wd) / "leak.tcad"
        save_project(src, self.doc)

        def done(res):
            from tcad.cfd.domain import add_fluid_region
            from tcad.core.worker_tasks import _read

            if res["leak"]:
                QMessageBox.warning(self, "Leak check", res["message"] + "\nClose the openings (e.g. CFD ▸ Create "
                                                                         "lids) and run again.")
                log.warning("Leak check: %s", res["message"])
            else:
                log.info("Leak check: closed cavity, fluid volume %.6g mm³", res["volume"])
                if v["add"] and res["region"]:
                    with self.history.transaction("fluid_region"):
                        add_fluid_region(self.doc, _read(res["region"]), "Internal_Fluid")
                QMessageBox.information(self, "Leak check", f"{res['message']}\nFluid volume: {res['volume']:.6g} mm³")

        self.submit("leak check", W.task_project_op,
                    (str(src), "leak_check", {"probe": [v["x"], v["y"], v["z"]]}, wd), done)

    def extract_internal_fluid(self) -> None:
        from tcad.core import worker_tasks as W
        from tcad.core.project_io import save_project

        wd = self.jobs.workdir()
        src = Path(wd) / "fluid.tcad"
        save_project(src, self.doc)

        def done(res):
            from tcad.cfd.domain import add_fluid_region
            from tcad.core.worker_tasks import _read

            if not res["internal"]:
                QMessageBox.information(self, "Fluid", "No closed internal cavity found (openings connect the "
                                                       "inside to the outside).")
                return
            with self.history.transaction("internal_fluid"):
                for i, p in enumerate(res["internal"], 1):
                    add_fluid_region(self.doc, _read(p), f"Cavity_{i}")
            log.info("%d internal cavity/cavities added", len(res["internal"]))

        self.submit("fluid regions", W.task_project_op, (str(src), "fluid_regions", {}, wd), done)

    def external_domain(self) -> None:
        from tcad.cfd.domain import add_fluid_region, external_domain

        v = ParamDialog.ask(self, "External domain margins [mm]", [
            (k, k, "float", 50.0, (0, 1e6, 3)) for k in ("-X", "+X", "-Y", "+Y", "-Z", "+Z")])
        if v:
            dom = external_domain(self.doc, tuple(v[k] for k in ("-X", "+X", "-Y", "+Y", "-Z", "+Z")))
            with self.history.transaction("external_domain", parameters=v):
                n = add_fluid_region(self.doc, dom, "External_Domain")
                n.metadata["transparency"] = 0.85

    def create_lids(self) -> None:
        from tcad.cfd.domain import create_lids
        from tcad.defeaturing.features import recognize_holes

        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select the part(s) whose through-openings must be closed")
        total = 0
        with self.history.transaction("create_lids", ids):
            for i in ids:
                holes = [h for h in recognize_holes(self.doc.definition_of(self.doc.node(i)).shape)
                         if h.params["through"]]
                total += len(create_lids(self.doc, i, holes))
        log.info("%d lid(s) created (parts unchanged)", total)

    def define_fan(self) -> None:
        from tcad.cfd.domain import FAN_MODES, define_fan

        ids = self.selected_part_ids()
        if len(ids) != 1:
            raise ValueError("Select one fan component")
        v = ParamDialog.ask(self, "Fan", [
            ("dx", "Flow direction X", "float", 0.0), ("dy", "Y", "float", 1.0), ("dz", "Z", "float", 0.0),
            ("d", "Diameter [mm]", "float", 40.0, (0.01, 1e5, 3)), ("q", "Max flow [m³/s] (0 = unknown)", "float", 0.0,
                                                                   (0, 1e3, 6)),
            ("p", "Max static pressure [Pa] (0 = unknown)", "float", 0.0, (0, 1e6, 3)),
            ("rpm", "RPM (0 = unknown)", "float", 0.0, (0, 1e6, 0)),
            ("mode", "Configuration", "choice", "push", [(m, m) for m in FAN_MODES]),
            ("curve", "Curve 'q1:p1; q2:p2; ...' (optional)", "str", "")],
            "Fan data are solver inputs from the fan datasheet; no flow is computed here.")
        if not v:
            return
        curve = None
        if v["curve"].strip():
            curve = [[float(a), float(b)] for a, b in (pt.split(":") for pt in v["curve"].split(";") if pt.strip())]
        with self.history.transaction("define_fan", ids, v):
            define_fan(self.doc, ids[0], (v["dx"], v["dy"], v["dz"]), v["d"], v["q"] or None, v["p"] or None, curve,
                       v["rpm"] or None, v["mode"])

    def add_bc(self) -> None:
        from tcad.cfd.domain import BC_TYPES, add_boundary_condition

        face, nid = self._single_face()
        d = self.doc.definition_of(self.doc.node(nid))
        lf = self._to_local_face(nid, face, d.shape)
        idx = next(i for i, f in enumerate(occ.faces(d.shape)) if f.IsSame(lf))
        v = ParamDialog.ask(self, "Boundary condition", [
            ("type", "Type", "choice", "inlet", [(t, t) for t in BC_TYPES]),
            ("value", "Value (velocity m/s, pressure Pa, T K... as documented)", "str", ""),
            ("note", "Note", "str", "")])
        if v:
            with self.history.transaction("add_bc", [nid], v):
                add_boundary_condition(self.doc, v["type"], nid, idx, value=v["value"], note=v["note"])

    # ------------------------------------------------------------------ adapters / validation / export
    def export_interop(self, target: str) -> None:
        from tcad.adapters.interop import TARGETS, export_package

        folder = QFileDialog.getExistingDirectory(self, f"Package folder — {TARGETS[target]}")
        if not folder:
            return
        out = export_package(self.doc, Path(folder) / f"{self.doc.name}_{target}_package", target, self.materials)
        log.info("Interoperability package written: %s", out)
        QMessageBox.information(self, APP_NAME, f"Package written to:\n{out}\n\nSee README.txt inside.")

    # ------------------------------------------------------------------ Cadence .equipment
    def _register_equipment_materials(self, doc, source_name: str) -> None:
        from tcad.adapters.cadence.equipment import ImportReport, material_records

        rep = ImportReport(materials=doc.metadata["equipment_materials"])
        n = 0
        for m in material_records(rep, source_name):
            try:
                self.materials.upsert(m)
                n += 1
            except ValueError as exc:
                log.warning("Material %s not added to the library: %s", m.name, exc)
        log.info("%d material(s) from %s added to the library (prefix eq_)", n, source_name)

    def import_equipment(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Cadence Celsius EC model",
                                              self.settings.value("last_dir", ""), "Celsius EC (*.equipment)")
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.import_path(path)

    def export_equipment(self) -> None:
        from tcad.adapters.cadence import equipment as E

        template = self.doc.metadata.get("equipment_source")
        if not template or not Path(template).is_file():
            QMessageBox.information(self, APP_NAME, "Export to .equipment edits an existing Celsius EC model used "
                                                    "as template (the format has no public specification).\n"
                                                    "Choose the .equipment to use as template.")
            template, _ = QFileDialog.getOpenFileName(self, "Template .equipment", "", "Celsius EC (*.equipment)")
            if not template:
                return
        pkg = E.read_package(template)
        # material values edited in the library are written back
        for m in self.doc.metadata.get("equipment_materials", []):
            dbm = self.materials.get(f"eq_{m['equipment_id']}")
            if dbm is not None:
                m.update(density=dbm.density, specific_heat=dbm.specific_heat)
                if m["conductivity_type"] == "Isotropic":
                    m["conductivity"] = dbm.conductivity
        new_pkg, rep = E.from_document(self.doc, pkg)
        path, _ = QFileDialog.getSaveFileName(self, "Export .equipment", f"{self.doc.name}_tcad.equipment",
                                              "Celsius EC (*.equipment)")
        if not path:
            return
        if not path.lower().endswith(".equipment"):
            path += ".equipment"
        E.write_package(new_pkg, path)
        rows = [[n, "updated"] for n in rep.updated] + [[n, "added"] for n in rep.added] + \
               [[n, "removed"] for n in rep.removed] + [[n, "NOT exported"] for n in rep.not_exported]
        show_table(self, "Export .equipment", ["Item", "Result"], rows,
                   f"Written: {path}\nEXPERIMENTAL: open it in Celsius EC and check the model before use. "
                   "The file is non-versioned (Celsius creates a new baseline on load).\n" + "\n".join(rep.warnings))
        log.info("Exported %s (%d updated, %d added, %d removed, %d not exported)", path, len(rep.updated),
                 len(rep.added), len(rep.removed), len(rep.not_exported))

    def native_status(self, target: str) -> None:
        from tcad.adapters.interop import NATIVE_STATUS, TARGETS

        QMessageBox.information(self, TARGETS[target], NATIVE_STATUS[target])

    def validate_model(self) -> None:
        from tcad.healing.diagnostics import check_geometry
        from tcad.thermal.contacts import role_of

        rows = []
        for d in self.doc.definitions.values():
            r = check_geometry(d.shape)
            mat = self.materials.get(d.material_id) if d.material_id else None
            n_inst = len(self.doc.instances_of_definition(d.id))
            issues = list(r.issues)
            if not d.material_id:
                issues.append("no material")
            elif mat is None:
                issues.append("material not in library")
            elif mat.missing():
                issues.append("material data missing: " + ", ".join(mat.missing()))
            if d.metadata.get("mesh_based"):
                issues.append("mesh-based")
            rows.append([d.name, n_inst, "OK" if not issues else "CHECK", r.valid, r.watertight, "; ".join(issues)])
        for iv in self.doc.instances():
            if role_of(iv.node.name, iv.node.metadata.get("role")) == "component" and \
                    iv.node.id not in self.doc.thermal.get("power", {}):
                rows.append([iv.node.name, 1, "INFO", "", "", "electronic component without heat load"])
        show_table(self, "Validation", ["Part", "Instances", "Status", "Valid B-Rep", "Watertight", "Issues"], rows,
                   "Run Thermal ▸ Detect contacts to check interferences between bodies.")

    def compare_original(self) -> None:
        from tcad.reporting.report import compare

        c = compare(self.history.original, self.doc)
        if c["original"] is None:
            raise ValueError("No original model recorded (import a CAD file or create the demo first)")
        keys = ("components", "definitions", "solids", "faces", "edges", "volume", "area", "invalid_definitions")
        rows = [[k, c["original"][k], c["current"][k], c["reduction"].get(k)] for k in keys]
        rows += [["removed", n, "", ""] for n in c["removed"]]
        rows += [["modified", m["name"], f"V {m['volume_before']:.6g} → {m['volume_after']:.6g}",
                  f"faces {m['faces_before']} → {m['faces_after']}"] for m in c["modified"]]
        show_table(self, "Comparison with original", ["Metric", "Original", "Modified", "Reduction %"], rows, c["note"])

    def export_report(self) -> None:
        from tcad.reporting import report as R
        from tcad.thermal.power import budget

        path, flt = QFileDialog.getSaveFileName(self, "Report", f"{self.doc.name}_report.html",
                                                "HTML (*.html);;PDF (*.pdf);;Excel (*.xlsx);;CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        img = Path(tempfile.mkdtemp(prefix="tcad-img-")) / "view.png"
        imgs = [str(img)] if self.viewer.save_image(str(img)) else []
        rep = R.build_report(self.doc, self.history, R.compare(self.history.original, self.doc), budget(self.doc),
                             self._last_contacts or None, self.materials, imgs)
        ext = Path(path).suffix.lower() or ".html"
        {".html": R.write_html, ".pdf": R.write_pdf, ".xlsx": R.write_xlsx, ".csv": R.write_csv,
         ".json": R.write_json}[ext](rep, path)
        log.info("Report written: %s", path)

    # ------------------------------------------------------------------ Tools
    def measure(self) -> None:
        from tcad.geometry.properties import properties

        sel = getattr(self, "_viewer_selection", [])
        subs = [s for _, s in sel if s is not None]
        if subs:
            self._report_subshapes(subs)
            return
        ids = self.selected_part_ids()
        if not ids:
            raise ValueError("Select something to measure")
        insts = {iv.node.id: iv for iv in self.doc.instances()}
        tot_v = tot_a = 0.0
        tot_m = 0.0
        for i in ids:
            d = insts[i].definition
            mat = self.materials.get(d.material_id) if d.material_id else None
            p = properties(insts[i].world_shape, mat.density if mat else None)
            tot_v += p.volume
            tot_a += p.area
            tot_m += p.mass or 0.0
            log.info("%s: V=%.6g mm³ A=%.6g mm² bbox=%s CoM=%s%s", insts[i].node.name, p.volume, p.area,
                     " × ".join(f"{x:.4g}" for x in p.bbox_size),
                     "(" + ", ".join(f"{x:.4g}" for x in p.center_of_mass) + ")" if p.center_of_mass else "-",
                     f" m={p.mass:.6g} kg" if p.mass is not None else "")
        bb = occ.bounding_box(occ.make_compound([insts[i].world_shape for i in ids]))
        log.info("Total: V=%.6g mm³ A=%.6g mm² mass=%.6g kg bbox %s mm", tot_v, tot_a, tot_m,
                 " × ".join(f"{x:.4g}" for x in bb.size))

    def measure_distance(self) -> None:
        from tcad.geometry.properties import min_distance

        sel = getattr(self, "_viewer_selection", [])
        insts = {iv.node.id: iv for iv in self.doc.instances()}
        shapes = [s if s is not None else insts[n].world_shape for n, s in sel]
        if len(shapes) != 2:
            ids = self.selected_part_ids()
            shapes = [insts[i].world_shape for i in ids]
        if len(shapes) != 2:
            raise ValueError("Select exactly two items")
        r = min_distance(shapes[0], shapes[1])
        log.info("Minimum distance = %.6g mm between (%.4g, %.4g, %.4g) and (%.4g, %.4g, %.4g)", r.distance,
                 *r.point_a, *r.point_b)
        QMessageBox.information(self, "Distance", f"{r.distance:.6g} mm")

    # ------------------------------------------------------------------ settings / help
    def autosave_settings(self) -> None:
        v, ok = QInputDialog.getInt(self, "Autosave", "Interval [minutes] (0 = off)",
                                    int(self.settings.value("autosave_minutes", 5)), 0, 240)
        if ok:
            self.settings.setValue("autosave_minutes", v)
            self._autosave_timer.stop()
            if v:
                self._autosave_timer.start(v * 60_000)

    def _autosave(self) -> None:
        if not self.history.dirty or not self.doc.instances():
            return
        try:
            from tcad.core.project_io import save_project
            from tcad.utils.paths import autosave_dir

            p = save_project(autosave_dir() / "autosave.tcad", self.doc)
            self.history.dirty = True  # autosave does not count as a user save
            log.info("Autosaved to %s", p)
        except Exception as exc:
            log.warning("Autosave failed: %s", exc)

    def _open_doc(self, name: str) -> None:
        import sys

        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        p = base / name
        if not p.exists():
            p = base / "docs" / name
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def about(self) -> None:
        import OCP
        import PySide6

        QMessageBox.about(self, APP_NAME, f"<b>{APP_NAME}</b> {__version__}<br/>Engineering CAD Editor & Thermal "
                                          f"Simulation Preprocessor<br/>Developed by {APP_AUTHOR}<br/><br/>"
                                          f"Geometry kernel: Open CASCADE Technology (OCP {getattr(OCP, '__version__', '')})"
                                          f"<br/>GUI: Qt / PySide6 {PySide6.__version__}<br/>Runs fully offline.")

    def _tree_context_menu(self, pos) -> None:
        m = QMenu(self)
        for text, slot in (("Rename...", self.rename_selected), ("Delete", self.delete_selected),
                           ("Duplicate", self.duplicate_selected), ("Hide", self.hide_selected),
                           ("Isolate", self.isolate_selected), ("Show all", self.show_all),
                           ("Group into sub-assembly...", self.group_selected), ("Make instance unique", self.make_unique),
                           ("Protect", lambda: self.set_protected(True)), ("Unprotect", lambda: self.set_protected(False)),
                           ("Assign material to selection...", self.assign_material),
                           ("Assign heat load...", self.assign_power), ("Export selected...", self.export_selected),
                           ("Measure selection", self.measure)):
            a = m.addAction(tr(text))
            a.triggered.connect(lambda *_, s=slot: self._safe(s))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def closeEvent(self, e) -> None:  # noqa: N802
        if not self._confirm_discard():
            e.ignore()
            return
        if self._jobs is not None:
            self._jobs.shutdown()
        e.accept()


def _short(obj, limit: int = 400) -> str:
    s = str(obj)
    return s if len(s) <= limit else s[:limit] + "…"
