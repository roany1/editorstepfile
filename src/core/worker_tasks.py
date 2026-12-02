"""Heavy geometry tasks executed in a separate process.

OCCT calls hold the Python GIL, so a Qt thread would freeze the UI. These
top-level functions run in a ``spawn`` process pool; they exchange exact
geometry through BREP files and whole documents through ``.tcad`` files, so
nothing is approximated by the transfer.
"""

from __future__ import annotations

import tempfile
from pathlib import Path


def _read(path: str):
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    s = TopoDS_Shape()
    if not BRepTools.Read_s(s, path, BRep_Builder()):
        raise RuntimeError(f"cannot read {path}")
    return s


def _write(shape, workdir: str, stem: str) -> str:
    from OCP.BRepTools import BRepTools

    p = str(Path(workdir) / f"{stem}.brep")
    if not BRepTools.Write_s(shape, p):
        raise RuntimeError("cannot write result")
    return p


def task_import(path: str, workdir: str) -> dict:
    from tcad.core.history import HistoryManager
    from tcad.core.project_io import save_project
    from tcad.geometry.cad_io import import_file

    doc = import_file(path)
    out = Path(workdir) / "import.tcad"
    save_project(out, doc, HistoryManager(doc))
    return {"project": str(out), "components": len(doc.instances())}


def task_shape_op(brep_path: str, op: str, params: dict, workdir: str) -> dict:
    """Run a single-shape operation; returns {'brep': path, 'summary': {...}}."""
    from tcad.defeaturing import defeature as D
    from tcad.healing import repair as R
    from tcad.healing.diagnostics import check_geometry
    from tcad.utils import occ

    shape = _read(brep_path)
    summary: dict = {}
    if op == "fill_holes":
        res = D.fill_holes(shape, params.get("dmin", 0.0), params.get("dmax", float("inf")),
                           params.get("max_depth", float("inf")), params.get("through"))
        shape, summary = res.shape, res.summary()
    elif op == "remove_fillets":
        res = D.remove_fillets(shape, params.get("max_radius", 5.0), params.get("min_radius", 0.0))
        shape, summary = res.shape, res.summary()
    elif op == "remove_chamfers":
        res = D.remove_chamfers(shape, params.get("max_width", 3.0))
        shape, summary = res.shape, res.summary()
    elif op == "remove_small_faces":
        res = D.remove_small_faces(shape, params.get("max_area", 1.0))
        shape, summary = res.shape, res.summary()
    elif op == "repair":
        res = R.repair_pipeline(shape, params.get("sew_tolerance", 1e-3))
        shape = res.shape
        summary = {"before": res.before.to_dict(), "after": res.after.to_dict(), "steps": res.steps}
    elif op == "sew":
        shape = R.sew_faces(shape, params.get("tolerance", 1e-3))
    elif op == "fix":
        shape = R.fix_shape(shape)
    elif op == "shell_to_solid":
        shape = R.shell_to_solid(shape)
    elif op == "fix_tolerances":
        shape = R.fix_tolerances(shape, params.get("tmin", 1e-7), params.get("tmax", 1e-3))
    elif op == "merge_coplanar":
        from tcad.geometry.operations import unify_faces

        shape = unify_faces(shape)
    elif op == "check":
        return {"brep": None, "summary": check_geometry(shape, self_intersection=params.get("self_intersection",
                                                                                              False)).to_dict()}
    else:
        raise ValueError(f"Unknown operation {op}")
    summary.setdefault("valid", occ.is_valid(shape))
    return {"brep": _write(shape, workdir, Path(brep_path).stem + "_out"), "summary": summary}


def task_project_op(project_path: str, op: str, params: dict, workdir: str) -> dict:
    from tcad.core.project_io import load_project

    doc, _, _ = load_project(project_path)
    if op == "contacts":
        from tcad.thermal.contacts import detect_contacts

        return {"contacts": [c.to_dict() for c in detect_contacts(doc, params.get("contact_tol", 1e-3),
                                                                   params.get("gap_max", 0.5))]}
    if op == "fluid_regions":
        from tcad.cfd.domain import fluid_regions

        res = fluid_regions(doc, params.get("margin", 0.0))
        return {"external": [_write(s, workdir, f"ext_{i}") for i, s in enumerate(res.external)],
                "internal": [_write(s, workdir, f"int_{i}") for i, s in enumerate(res.internal)]}
    if op == "leak_check":
        from tcad.cfd.domain import leak_check

        r = leak_check(doc, tuple(params["probe"]), params.get("margin", 0.0))
        return {"leak": r.leak, "message": r.message, "volume": r.region_volume,
                "region": _write(r.region, workdir, "probe_region") if r.region is not None else None}
    if op in ("simplify", "fasteners_apply"):
        from dataclasses import asdict

        from tcad.core.history import HistoryManager
        from tcad.core.project_io import save_project

        if op == "simplify":
            from tcad.core.simplification import run_profile

            log = asdict(run_profile(doc, params["profile"], params.get("level", "balanced"),
                                     custom_operations=params.get("operations")))
        else:
            from tcad.assembly.fasteners import apply_removal, detect_fasteners

            wanted = set(params["definition_ids"])
            cands = [c for c in detect_fasteners(doc, min_confidence=0.0) if c.definition_id in wanted]
            rep = apply_removal(doc, cands, params.get("mode", "remove"),
                                params.get("fill_shared_definitions", False))
            log = asdict(rep)
        out = str(Path(workdir) / f"{op}_result.tcad")
        save_project(out, doc, HistoryManager(doc))
        return {"project": out, "log": log}
    raise ValueError(f"Unknown project operation {op}")


def new_workdir() -> str:
    return tempfile.mkdtemp(prefix="tcad-job-")
