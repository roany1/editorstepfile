"""Geometry comparison and project reports (HTML, PDF, XLSX, CSV, JSON).

The comparison is computed from exact B-Rep properties of the original
(post-import) and current models. Face-count reduction is reported as a
*complexity* metric only; it is not a guarantee of shorter solver run time.
"""

from __future__ import annotations

import base64
import csv
import datetime as _dt
import html
import json
from pathlib import Path

from tcad import APP_NAME, __version__
from tcad.core.model import AssemblyNode, Document
from tcad.utils import occ


def _metrics_from(definitions: dict, root: AssemblyNode) -> dict:
    doc = Document()
    doc.definitions = definitions
    doc.root = root
    return _metrics(doc)


def _metrics(doc: Document) -> dict:
    st = doc.statistics()
    errors = sum(0 if occ.is_valid(d.shape) else 1 for d in doc.definitions.values())
    return {**st, "invalid_definitions": errors}


def compare(original_snapshot: dict | None, doc: Document) -> dict:
    cur = _metrics(doc)
    cur_nodes = {iv.node.id: iv for iv in doc.instances()}
    if original_snapshot is None:
        return {"original": None, "current": cur, "removed": [], "added": [], "modified": [], "reduction": {}}
    orig = _metrics_from(original_snapshot["definitions"], original_snapshot["root"])
    odoc = Document()
    odoc.definitions = original_snapshot["definitions"]
    odoc.root = original_snapshot["root"]
    orig_nodes = {iv.node.id: iv for iv in odoc.instances()}
    removed = [orig_nodes[k].node.name for k in orig_nodes if k not in cur_nodes]
    added = [cur_nodes[k].node.name for k in cur_nodes if k not in orig_nodes]
    modified = []
    for k in set(orig_nodes) & set(cur_nodes):
        a, b = orig_nodes[k].definition.shape, cur_nodes[k].definition.shape
        if a is b or a.IsSame(b):
            continue
        va, vb = occ.volume(a), occ.volume(b)
        fa, fb = len(occ.faces(a)), len(occ.faces(b))
        modified.append({"name": cur_nodes[k].node.name, "volume_before": va, "volume_after": vb,
                         "faces_before": fa, "faces_after": fb})

    def red(key):
        o, c = orig.get(key, 0), cur.get(key, 0)
        return (1 - c / o) * 100 if o else 0.0

    return {"original": orig, "current": cur, "removed": removed, "added": added, "modified": modified,
            "reduction": {k: red(k) for k in ("components", "solids", "faces", "edges")},
            "note": "Face/edge reduction measures geometric complexity only; it does not guarantee a "
                    "proportional reduction of meshing or solver time."}


def build_report(doc: Document, history=None, comparison: dict | None = None, budget=None,
                 contacts: list | None = None, materials_db=None, images: list[str] | None = None,
                 target: str | None = None, extra_warnings: list[str] | None = None) -> dict:
    from tcad.adapters.interop import NATIVE_STATUS, TARGETS

    log = [e.to_dict() for e in history.log] if history is not None else []
    mats = []
    for d in doc.definitions.values():
        m = materials_db.get(d.material_id) if (materials_db is not None and d.material_id) else None
        mats.append({"part": d.name, "material_id": d.material_id or "", "material": m.name if m else "",
                     "missing_properties": ", ".join(m.missing()) if m else ("no material" if not d.material_id
                                                                              else "not in library")})
    warnings = list(extra_warnings or [])
    if any(r["material_id"] == "" for r in mats):
        warnings.append("Some parts have no material assigned")
    return {
        "project": doc.name,
        "software": f"{APP_NAME} {__version__}",
        "date": _dt.datetime.now().isoformat(timespec="seconds"),
        "source_files": doc.source_files,
        "operations": [e for e in log if e["operation"] not in ("checkpoint",)],
        "comparison": comparison,
        "materials": mats,
        "power_budget": ({"scenario": budget.scenario, "total_W": budget.total,
                          "rows": [{"name": r["name"], "W": r["watts"]} for r in budget.rows]} if budget else None),
        "contacts": contacts or doc.thermal.get("contacts", []),
        "images": images or [],
        "warnings": warnings,
        "target": TARGETS.get(target, target) if target else None,
        "target_compatibility": NATIVE_STATUS.get(target, "Neutral STEP + CSV package") if target else None,
    }


def write_json(report: dict, path) -> Path:
    p = Path(path)
    p.write_text(json.dumps({k: v for k, v in report.items() if k != "images"}, indent=2, default=str))
    return p


def write_csv(report: dict, path) -> Path:
    p = Path(path)
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["section", "key", "value"])
        for k in ("project", "software", "date", "target", "target_compatibility"):
            w.writerow(["info", k, report.get(k)])
        comp = report.get("comparison") or {}
        for side in ("original", "current"):
            for k, v in (comp.get(side) or {}).items():
                w.writerow([side, k, v])
        for k, v in (comp.get("reduction") or {}).items():
            w.writerow(["reduction_%", k, f"{v:.2f}"])
        for name in comp.get("removed", []):
            w.writerow(["removed_component", name, ""])
        for op in report.get("operations", []):
            w.writerow(["operation", op["operation"], op["status"]])
        for wmsg in report.get("warnings", []):
            w.writerow(["warning", "", wmsg])
    return p


def write_xlsx(report: dict, path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    for k in ("project", "software", "date", "target", "target_compatibility"):
        ws.append([k, str(report.get(k) or "")])
    comp = report.get("comparison") or {}
    ws.append([])
    ws.append(["metric", "original", "current", "reduction %"])
    for c in ws[ws.max_row]:
        c.font = bold
    for k in ("components", "definitions", "solids", "faces", "edges", "volume", "area", "invalid_definitions"):
        o = (comp.get("original") or {}).get(k)
        c = (comp.get("current") or {}).get(k)
        ws.append([k, o, c, (comp.get("reduction") or {}).get(k)])
    for title, rows, cols in (
        ("Operations", report.get("operations", []), ["timestamp", "operation", "status", "message", "parameters"]),
        ("Modified", comp.get("modified", []), ["name", "volume_before", "volume_after", "faces_before",
                                                 "faces_after"]),
        ("Materials", report.get("materials", []), ["part", "material_id", "material", "missing_properties"]),
    ):
        s = wb.create_sheet(title)
        s.append(cols)
        for c in s[1]:
            c.font = bold
        for r in rows:
            s.append([json.dumps(r.get(c), default=str) if isinstance(r.get(c), (dict, list)) else r.get(c)
                      for c in cols])
    s = wb.create_sheet("Removed")
    s.append(["component"])
    for n in comp.get("removed", []):
        s.append([n])
    if report.get("power_budget"):
        s = wb.create_sheet("Power")
        s.append(["component", "W"])
        for r in report["power_budget"]["rows"]:
            s.append([r["name"], r["W"]])
        s.append(["TOTAL", report["power_budget"]["total_W"]])
    s = wb.create_sheet("Warnings")
    for wmsg in report.get("warnings", []):
        s.append([wmsg])
    wb.save(path)
    return Path(path)


def to_html(report: dict) -> str:
    e = lambda v: html.escape(str(v))  # noqa: E731
    comp = report.get("comparison") or {}
    o, c, r = comp.get("original") or {}, comp.get("current") or {}, comp.get("reduction") or {}
    rows = "".join(
        f"<tr><td>{e(k)}</td><td>{_fmt(o.get(k))}</td><td>{_fmt(c.get(k))}</td>"
        f"<td>{_fmt(r.get(k)) + ' %' if k in r else ''}</td></tr>"
        for k in ("components", "definitions", "solids", "faces", "edges", "volume", "area", "invalid_definitions"))
    ops = "".join(f"<tr><td>{e(x['timestamp'])}</td><td>{e(x['operation'])}</td><td>{e(x['status'])}</td>"
                  f"<td>{e(x.get('message', ''))}</td></tr>" for x in report.get("operations", []))
    mod = "".join(f"<tr><td>{e(m['name'])}</td><td>{_fmt(m['volume_before'])}</td><td>{_fmt(m['volume_after'])}</td>"
                  f"<td>{m['faces_before']}</td><td>{m['faces_after']}</td></tr>" for m in comp.get("modified", []))
    mats = "".join(f"<tr><td>{e(m['part'])}</td><td>{e(m['material'] or m['material_id'])}</td>"
                   f"<td>{e(m['missing_properties'])}</td></tr>" for m in report.get("materials", []))
    pb = report.get("power_budget")
    power = ""
    if pb:
        power = "<h2>Thermal budget</h2><table><tr><th>Component</th><th>W</th></tr>" + "".join(
            f"<tr><td>{e(x['name'])}</td><td>{_fmt(x['W'])}</td></tr>" for x in pb["rows"]) + \
            f"<tr><th>Total ({e(pb['scenario'])})</th><th>{_fmt(pb['total_W'])}</th></tr></table>"
    contacts = report.get("contacts") or []
    ctab = ""
    if contacts:
        ctab = "<h2>Thermal contacts</h2><table><tr><th>A</th><th>B</th><th>Type/interface</th><th>Area mm²</th>" \
               "<th>Rth K/W</th></tr>" + "".join(
                   f"<tr><td>{e(x.get('name_a', x.get('a')))}</td><td>{e(x.get('name_b', x.get('b')))}</td>"
                   f"<td>{e(x.get('interface', x.get('kind', '')))}</td><td>{_fmt(x.get('area'))}</td>"
                   f"<td>{_fmt(x.get('resistance'))}</td></tr>" for x in contacts) + "</table>"
    imgs = ""
    for p in report.get("images", []):
        try:
            b64 = base64.b64encode(Path(p).read_bytes()).decode()
            imgs += f'<img src="data:image/png;base64,{b64}" style="max-width:100%;margin:6px 0"/>'
        except OSError:
            continue
    warns = "".join(f"<li>{e(w)}</li>" for w in report.get("warnings", []))
    removed = ", ".join(e(n) for n in comp.get("removed", [])) or "—"
    srcs = ", ".join(e(s.get("path", "")) for s in report.get("source_files", [])) or "—"
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(report['project'])} report</title>
<style>body{{font-family:Segoe UI,Helvetica,Arial,sans-serif;margin:24px;color:#222}}
table{{border-collapse:collapse;margin:8px 0 18px}}td,th{{border:1px solid #bbb;padding:4px 8px;font-size:12px}}
th{{background:#eef}}h1{{font-size:20px}}h2{{font-size:15px;margin-top:22px}}.note{{color:#666;font-size:11px}}</style>
</head><body>
<h1>{e(report['project'])} — Thermal CAD Studio report</h1>
<p>{e(report['software'])} · {e(report['date'])}<br/>Original file(s): {srcs}<br/>
Target: {e(report.get('target') or '—')} — {e(report.get('target_compatibility') or '')}</p>
<h2>Quantitative comparison</h2>
<table><tr><th>Metric</th><th>Original</th><th>Modified</th><th>Reduction</th></tr>{rows}</table>
<p class="note">{e(comp.get('note', ''))}</p>
<h2>Removed components</h2><p>{removed}</p>
<h2>Modified parts</h2><table><tr><th>Part</th><th>Vol. before</th><th>Vol. after</th><th>Faces before</th>
<th>Faces after</th></tr>{mod}</table>
<h2>Operations</h2><table><tr><th>Time</th><th>Operation</th><th>Result</th><th>Message</th></tr>{ops}</table>
<h2>Materials</h2><table><tr><th>Part</th><th>Material</th><th>Missing data</th></tr>{mats}</table>
{power}{ctab}
<h2>Images</h2>{imgs or '<p>—</p>'}
<h2>Warnings</h2><ul>{warns or '<li>none</li>'}</ul>
<p class="note">Developed by Roany Romano.</p>
</body></html>"""


def _fmt(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.6g}"
    return html.escape(str(v))


def write_html(report: dict, path) -> Path:
    p = Path(path)
    p.write_text(to_html(report), encoding="utf-8")
    return p


def write_pdf(report: dict, path) -> Path:
    """PDF through Qt's text layout engine (QTextDocument + QPdfWriter)."""
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        raise RuntimeError("PDF export requires a running Qt application")
    writer = QPdfWriter(str(path))
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(15, 15, 15, 15)))
    writer.setResolution(110)
    td = QTextDocument()
    td.setHtml(to_html(report))
    td.setPageSize(QSizeF(writer.width(), writer.height()))
    td.print_(writer)
    return Path(path)
