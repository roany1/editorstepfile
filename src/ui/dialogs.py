"""Reusable dialogs: parameter forms, result tables, fastener review,
material library."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


class ParamDialog(QDialog):
    """Build a form from a spec list of (key, label, kind, default, extra).

    kind: float | int | str | bool | choice (extra = list of (value, label))
    float extra: (min, max, decimals)."""

    def __init__(self, title: str, spec: list, parent=None, note: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._widgets = {}
        lay = QVBoxLayout(self)
        if note:
            lbl = QLabel(note)
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        form = QFormLayout()
        for key, label, kind, default, *extra in spec:
            ex = extra[0] if extra else None
            if kind == "float":
                w = QDoubleSpinBox()
                lo, hi, dec = ex or (-1e9, 1e9, 4)
                w.setRange(lo, hi)
                w.setDecimals(dec)
                w.setValue(float(default))
            elif kind == "int":
                w = QSpinBox()
                lo, hi = ex or (-10**9, 10**9)
                w.setRange(lo, hi)
                w.setValue(int(default))
            elif kind == "bool":
                w = QCheckBox()
                w.setChecked(bool(default))
            elif kind == "choice":
                w = QComboBox()
                for val, lab in ex:
                    w.addItem(lab, val)
                idx = next((i for i, (v, _) in enumerate(ex) if v == default), 0)
                w.setCurrentIndex(idx)
            else:
                w = QLineEdit(str(default or ""))
            self._widgets[key] = (kind, w)
            form.addRow(label, w)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self) -> dict:
        out = {}
        for k, (kind, w) in self._widgets.items():
            if kind in ("float", "int"):
                out[k] = w.value()
            elif kind == "bool":
                out[k] = w.isChecked()
            elif kind == "choice":
                out[k] = w.currentData()
            else:
                out[k] = w.text()
        return out

    @staticmethod
    def ask(parent, title, spec, note: str = "") -> dict | None:
        d = ParamDialog(title, spec, parent, note)
        return d.values() if d.exec() == QDialog.Accepted else None


class TableDialog(QDialog):
    def __init__(self, title: str, headers: list[str], rows: list[list], parent=None, note: str = "",
                 checkable: bool = False, checked: list[bool] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 520)
        lay = QVBoxLayout(self)
        if note:
            lbl = QLabel(note)
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        self.table = QTableWidget(len(rows), len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                it = QTableWidgetItem(_fmt(v))
                if c == 0 and checkable:
                    it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                    it.setCheckState(Qt.Checked if (checked[r] if checked else True) else Qt.Unchecked)
                self.table.setItem(r, c, it)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.resizeColumnsToContents()
        lay.addWidget(self.table)
        self.extra = QHBoxLayout()
        lay.addLayout(self.extra)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel if checkable else QDialogButtonBox.Close)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if checkable:
            for txt, state in (("All", Qt.Checked), ("None", Qt.Unchecked)):
                b = QPushButton(txt)
                b.clicked.connect(lambda _=False, s=state: self._set_all(s))
                self.extra.addWidget(b)

    def _set_all(self, state) -> None:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it.flags() & Qt.ItemIsEnabled:
                it.setCheckState(state)

    def checked_rows(self) -> list[int]:
        return [r for r in range(self.table.rowCount()) if self.table.item(r, 0).checkState() == Qt.Checked]

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "CSV", "", "CSV (*.csv)")
        if not path:
            return
        import csv

        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([self.table.horizontalHeaderItem(c).text() for c in range(self.table.columnCount())])
            for r in range(self.table.rowCount()):
                w.writerow([self.table.item(r, c).text() if self.table.item(r, c) else ""
                            for c in range(self.table.columnCount())])


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def show_table(parent, title, headers, rows, note: str = "") -> None:
    d = TableDialog(title, headers, rows, parent, note)
    b = QPushButton("Export CSV...")
    b.clicked.connect(d.export_csv)
    d.extra.addWidget(b)
    d.exec()


class FastenerDialog(TableDialog):
    MODES = [("remove", "1 - Remove component only"), ("remove_fill", "2 - Remove and fill associated holes"),
             ("simplify", "3 - Replace with simplified cylinder"),
             ("thermal_equiv", "4 - Replace with thermally equivalent cylinder (same volume)")]

    def __init__(self, candidates, parent=None) -> None:
        rows = [[c.name, c.category, c.confidence, len(c.node_ids), c.part_number, c.blocked or "",
                 "; ".join(c.reasons)] for c in candidates]
        checked = [c.auto_selectable and c.confidence >= 0.6 for c in candidates]
        super().__init__("Smart Fastener Removal", ["Component", "Category", "Confidence", "Instances",
                                                    "Part number", "Blocked", "Evidence"], rows, parent,
                         "Review the detected fasteners. Unchecked rows are kept. Protected parts and parts with "
                         "a heat load are never pre-selected.", checkable=True, checked=checked)
        self.mode = QComboBox()
        for v, lab in self.MODES:
            self.mode.addItem(lab, v)
        self.mode.setCurrentIndex(1)
        self.extra.addWidget(QLabel("Mode:"))
        self.extra.addWidget(self.mode)


class MaterialDialog(QDialog):
    COLS = ["id", "name", "category", "density", "conductivity", "kx", "ky", "kz", "specific_heat", "emissivity",
            "absorptivity", "viscosity", "t_min", "t_max", "source", "uncertainty", "notes"]

    def __init__(self, db, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Thermal Material Manager")
        self.resize(1200, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Units: kg/m³, W/(m·K), J/(kg·K), Pa·s, K. Empty = unknown (never invented). "
                             "Edit cells and press Save."))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        for txt, fn in (("Add", self._add), ("Delete", self._delete), ("Save", self._save),
                        ("Import...", self._import), ("Export...", self._export)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self._load()

    def _load(self) -> None:
        mats = self.db.all()
        self.table.setRowCount(len(mats))
        for r, m in enumerate(mats):
            for c, k in enumerate(self.COLS):
                self.table.setItem(r, c, QTableWidgetItem(_fmt(getattr(m, k))))
        self.table.resizeColumnsToContents()

    def _add(self) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(f"user_{r}"))
        self.table.setItem(r, 1, QTableWidgetItem("New material"))
        self.table.setItem(r, 2, QTableWidgetItem("user"))

    def _delete(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            mid = self.table.item(r, 0).text()
            self.db.delete(mid)
            self.table.removeRow(r)

    def _save(self) -> None:
        from tcad.materials.database import _from_strings

        errors = []
        for r in range(self.table.rowCount()):
            row = {k: (self.table.item(r, c).text() if self.table.item(r, c) else "") for c, k in enumerate(self.COLS)}
            try:
                m = _from_strings(row)
                old = self.db.get(m.id)
                m.user_defined = True if old is None else old.user_defined or _changed(old, m)
                if old is not None:
                    m.temperature_table = old.temperature_table
                self.db.upsert(m)
            except Exception as exc:
                errors.append(f"row {r + 1}: {exc}")
        if errors:
            QMessageBox.warning(self, "Materials", "\n".join(errors))
        self._load()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import materials", "", "Material library (*.json *.csv *.xml)")
        if not path:
            return
        try:
            n = {"json": self.db.import_json, "csv": self.db.import_csv, "xml": self.db.import_xml}[
                path.rsplit(".", 1)[-1].lower()](path)
            QMessageBox.information(self, "Materials", f"{n} materials imported")
        except Exception as exc:
            QMessageBox.critical(self, "Materials", str(exc))
        self._load()

    def _export(self) -> None:
        path, flt = QFileDialog.getSaveFileName(self, "Export materials", "materials.json",
                                                "JSON (*.json);;CSV (*.csv);;XML (*.xml)")
        if not path:
            return
        ext = path.rsplit(".", 1)[-1].lower()
        {"json": self.db.export_json, "csv": self.db.export_csv, "xml": self.db.export_xml}.get(
            ext, self.db.export_json)(path)


def _changed(a, b) -> bool:
    from dataclasses import asdict

    da, db_ = asdict(a), asdict(b)
    return any(da[k] != db_[k] for k in da if k not in ("user_defined", "temperature_table"))
