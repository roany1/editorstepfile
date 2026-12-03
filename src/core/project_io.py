"""The ``.tcad`` project format (version 1) – fully documented, open.

A ``.tcad`` file is a ZIP archive::

    manifest.json            format id, schema version, app version, dates
    document.json            assembly tree, definitions metadata, thermal data
    geometry/<def_id>.brep   current exact geometry of each part definition
    original/<def_id>.brep   geometry right after import (if recorded)
    original/document.json   tree right after import (if recorded)
    history.json             operation log (type, targets, parameters, status)
    materials.json           materials referenced by the project (snapshot)
    reports/*.json           validation reports
    sources/<name>           optional copy of the imported source files

The format never depends on commercial simulators and can be rebuilt with
OCCT alone. Saving is atomic (write to a temporary file in the same folder,
fsync, rename) and the previous file is kept as ``.tcad.bak``. Loading
validates every archive member (no absolute paths, no ``..``, size and
compression-ratio limits) and never executes content.

See ``docs/TCAD_FORMAT.md`` for the JSON schemas.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape

from tcad import __version__
from tcad.core.history import HistoryEntry, HistoryManager
from tcad.core.model import AssemblyNode, Document, PartDefinition

FORMAT_ID = "thermal-cad-studio-project"
SCHEMA_VERSION = 1
MAX_MEMBER_BYTES = 2 * 1024**3
MAX_TOTAL_BYTES = 8 * 1024**3
MAX_MEMBERS = 200_000
MAX_RATIO = 200


class ProjectError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# migrations: {from_version: fn(manifest, document_json) -> (manifest, document_json)}
# ---------------------------------------------------------------------------

def _migrate_0_to_1(manifest: dict, docj: dict) -> tuple[dict, dict]:
    # v0 (pre-release) stored thermal data under "power" at top level
    thermal = docj.setdefault("thermal", {})
    if "power" in docj:
        thermal["power"] = docj.pop("power")
    thermal.setdefault("power", {})
    thermal.setdefault("contacts", [])
    thermal.setdefault("boundary_conditions", [])
    thermal.setdefault("scenarios", ["default"])
    manifest["schema_version"] = 1
    return manifest, docj


MIGRATIONS = {0: _migrate_0_to_1}


def migrate(manifest: dict, docj: dict) -> tuple[dict, dict]:
    v = int(manifest.get("schema_version", 0))
    if v > SCHEMA_VERSION:
        raise ProjectError(f"Project schema v{v} is newer than this application (v{SCHEMA_VERSION})")
    while v < SCHEMA_VERSION:
        manifest, docj = MIGRATIONS[v](manifest, docj)
        v = int(manifest["schema_version"])
    return manifest, docj


# ---------------------------------------------------------------------------

def _shape_to_bytes(shape: TopoDS_Shape, tmpdir: Path, name: str) -> Path:
    p = tmpdir / name
    if not BRepTools.Write_s(shape, str(p)):
        raise ProjectError(f"Cannot serialise geometry {name}")
    return p


def _shape_from_file(path: Path) -> TopoDS_Shape:
    s = TopoDS_Shape()
    if not BRepTools.Read_s(s, str(path), BRep_Builder()) or s.IsNull():
        raise ProjectError(f"Corrupt geometry {path.name}")
    return s


def _doc_json(doc: Document) -> dict:
    return {
        "name": doc.name,
        "units": doc.units,
        "root": doc.root.to_dict(),
        "definitions": {
            k: {"id": d.id, "name": d.name, "part_number": d.part_number,
                "color": list(d.color) if d.color else None, "material_id": d.material_id, "metadata": d.metadata}
            for k, d in doc.definitions.items()
        },
        "thermal": doc.thermal,
        "source_files": doc.source_files,
        "metadata": doc.metadata,
    }


def save_project(path: str | os.PathLike, doc: Document, history: HistoryManager | None = None,
                 materials: list[dict] | None = None, reports: dict[str, dict] | None = None,
                 embed_sources: bool = False) -> Path:
    path = Path(path)
    if path.suffix.lower() != ".tcad":
        path = path.with_suffix(".tcad")
    path.parent.mkdir(parents=True, exist_ok=True)
    now = _dt.datetime.now().isoformat(timespec="seconds")
    manifest = {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "app_version": __version__,
        "saved": now,
        "created": doc.metadata.get("created", now),
        "geometry_kernel": "Open CASCADE Technology (BRep text format)",
        "units": doc.units,
    }
    doc.metadata.setdefault("created", now)
    with tempfile.TemporaryDirectory(prefix="tcad-save-") as td:
        tdp = Path(td)
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))
                zf.writestr("document.json", json.dumps(_doc_json(doc), indent=1))
                for k, d in doc.definitions.items():
                    zf.write(_shape_to_bytes(d.shape, tdp, f"{k}.brep"), f"geometry/{k}.brep")
                if history is not None:
                    zf.writestr("history.json", json.dumps([e.to_dict() for e in history.log], indent=1))
                    if history.original is not None:
                        snap = history.original
                        zf.writestr("original/document.json", json.dumps({
                            "root": snap["root"].to_dict(),
                            "definitions": {k: {"name": d.name, "part_number": d.part_number,
                                                "color": list(d.color) if d.color else None}
                                            for k, d in snap["definitions"].items()},
                        }))
                        for k, d in snap["definitions"].items():
                            zf.write(_shape_to_bytes(d.shape, tdp, f"orig_{k}.brep"), f"original/{k}.brep")
                zf.writestr("materials.json", json.dumps(materials or [], indent=1))
                for name, rep in (reports or {}).items():
                    zf.writestr(f"reports/{_safe_name(name)}.json", json.dumps(rep, indent=1, default=str))
                if embed_sources:
                    for src in doc.source_files:
                        sp = Path(src["path"])
                        if sp.is_file():
                            zf.write(sp, f"sources/{_safe_name(sp.name)}")
            with open(tmp, "r+b") as fh:  # Windows: fsync needs a writable handle
                os.fsync(fh.fileno())
            if path.exists():
                shutil.copy2(path, path.with_suffix(".tcad.bak"))
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
    if history is not None:
        history.dirty = False
    return path


def _safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:120]


def _validate_archive(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > MAX_MEMBERS:
        raise ProjectError("Archive has too many members")
    total = 0
    for i in infos:
        p = PurePosixPath(i.filename)
        if p.is_absolute() or ".." in p.parts or i.filename.startswith(("/", "\\")) or ":" in p.parts[0]:
            raise ProjectError(f"Unsafe path in archive: {i.filename}")
        if i.file_size > MAX_MEMBER_BYTES:
            raise ProjectError(f"Archive member too large: {i.filename}")
        if i.compress_size and i.file_size / max(i.compress_size, 1) > MAX_RATIO and i.file_size > 10 * 1024**2:
            raise ProjectError(f"Suspicious compression ratio: {i.filename}")
        total += i.file_size
    if total > MAX_TOTAL_BYTES:
        raise ProjectError("Archive too large once extracted")


def load_project(path: str | os.PathLike) -> tuple[Document, HistoryManager, dict]:
    """Return (document, history manager, extras{materials, reports, manifest})."""
    path = Path(path)
    if not path.is_file():
        raise ProjectError(f"File not found: {path}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ProjectError(f"Not a .tcad project: {exc}") from exc
    with zf, tempfile.TemporaryDirectory(prefix="tcad-load-") as td:
        _validate_archive(zf)
        names = set(zf.namelist())
        if "manifest.json" not in names or "document.json" not in names:
            raise ProjectError("Missing manifest.json or document.json")
        manifest = json.loads(zf.read("manifest.json"))
        if manifest.get("format") != FORMAT_ID:
            raise ProjectError("Unknown project format")
        docj = json.loads(zf.read("document.json"))
        manifest, docj = migrate(manifest, docj)
        tdp = Path(td)

        def read_shape(member: str) -> TopoDS_Shape:
            out = tdp / PurePosixPath(member).name
            out.write_bytes(zf.read(member))
            try:
                return _shape_from_file(out)
            finally:
                out.unlink()

        doc = Document(docj.get("name", path.stem))
        doc.units = docj.get("units", "mm")
        doc.root = AssemblyNode.from_dict(docj["root"])
        for k, dj in docj["definitions"].items():
            member = f"geometry/{k}.brep"
            if member not in names:
                raise ProjectError(f"Missing geometry for definition {dj.get('name')}")
            doc.definitions[k] = PartDefinition(id=k, name=dj["name"], shape=read_shape(member),
                                                part_number=dj.get("part_number", ""),
                                                color=tuple(dj["color"]) if dj.get("color") else None,
                                                material_id=dj.get("material_id"),
                                                metadata=dj.get("metadata") or {})
        doc.thermal = docj.get("thermal") or doc.thermal
        doc.source_files = docj.get("source_files") or []
        doc.metadata = docj.get("metadata") or {}
        history = HistoryManager(doc)
        if "history.json" in names:
            for e in json.loads(zf.read("history.json")):
                history.log.append(HistoryEntry(**e))
        if "original/document.json" in names:
            oj = json.loads(zf.read("original/document.json"))
            odefs = {}
            for k, dj in oj["definitions"].items():
                member = f"original/{k}.brep"
                if member in names:
                    odefs[k] = PartDefinition(id=k, name=dj["name"], shape=read_shape(member),
                                              part_number=dj.get("part_number", ""),
                                              color=tuple(dj["color"]) if dj.get("color") else None)
            history.original = {"name": doc.name, "units": doc.units, "definitions": odefs,
                                "root": AssemblyNode.from_dict(oj["root"]),
                                "thermal": {"power": {}, "contacts": [], "boundary_conditions": [],
                                            "scenarios": ["default"]},
                                "metadata": {}}
        extras = {"manifest": manifest,
                  "materials": json.loads(zf.read("materials.json")) if "materials.json" in names else [],
                  "reports": {n[8:-5]: json.loads(zf.read(n)) for n in names
                              if n.startswith("reports/") and n.endswith(".json")}}
    history.dirty = False
    return doc, history, extras
