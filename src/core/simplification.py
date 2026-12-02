"""Smart Thermal Simplification: profile-driven batch defeaturing.

1. :func:`critical_items` lists thermally critical components (heat loads,
   heat sinks, fans, TIMs, PCBs, protected parts). They are never modified
   automatically.
2. :func:`run_profile` applies the profile operations to every other part
   definition, per definition (shared instances stay shared), and returns a
   detailed log including volume and area changes, so changes that may
   significantly alter thermal behaviour are flagged (default: > 2 % volume
   or > 5 % wetted area per part).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tcad.core.model import Document
from tcad.thermal.contacts import role_of
from tcad.utils import occ

PROFILES_FILE = Path(__file__).resolve().parents[1] / "resources" / "simplification_profiles.yaml"
CRITICAL_ROLES = {"heatsink", "fan", "tim", "pcb"}
LENGTH_KEYS = {"dmax", "max_depth", "max_radius", "max_width"}
AREA_KEYS = {"max_area"}


def load_profiles(path: Path | None = None) -> dict:
    """Load profiles: explicit path > user override
    (``<user data dir>/simplification_profiles.yaml``) > packaged default."""
    candidates = [path] if path else []
    try:
        from tcad.utils.paths import user_data_dir

        candidates.append(user_data_dir() / "simplification_profiles.yaml")
    except Exception:  # pragma: no cover
        pass
    candidates.append(PROFILES_FILE)
    for p in candidates:
        if p is not None and Path(p).is_file():
            with open(p, encoding="utf-8") as fh:
                data = yaml.safe_load(fh)
            if not isinstance(data, dict) or "profiles" not in data or "levels" not in data:
                raise ValueError(f"Invalid simplification profile file: {p}")
            return data
    raise FileNotFoundError("simplification_profiles.yaml not found")


def scaled_operations(profile: dict, level: str, levels: dict) -> list[dict]:
    f = float(levels[level])
    ops = []
    for op in profile.get("operations", []):
        (name, params), = op.items()
        params = dict(params or {})
        for k in list(params):
            if k in LENGTH_KEYS and params[k] is not None:
                params[k] = params[k] * f
            elif k in AREA_KEYS and params[k] is not None:
                params[k] = params[k] * f * f
        ops.append({name: params})
    return ops


@dataclass
class CriticalItem:
    node_id: str
    name: str
    reason: str


def critical_items(doc: Document) -> list[CriticalItem]:
    out = []
    for iv in doc.instances():
        n = iv.node
        reasons = []
        if n.protected:
            reasons.append("protected")
        if n.id in doc.thermal.get("power", {}):
            reasons.append("heat load assigned")
        role = role_of(n.name, n.metadata.get("role"))
        if role in CRITICAL_ROLES:
            reasons.append(f"role: {role}")
        if n.metadata.get("role") in ("lid", "fluid"):
            reasons.append(f"role: {n.metadata['role']}")
        if reasons:
            out.append(CriticalItem(n.id, n.name, ", ".join(reasons)))
    return out


@dataclass
class SimplificationLog:
    profile: str
    level: str
    operations: list[dict] = field(default_factory=list)
    part_changes: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped_critical: list[str] = field(default_factory=list)
    fastener_report: dict = field(default_factory=dict)


def run_profile(doc: Document, profile_key: str, level: str = "balanced", profiles: dict | None = None,
                custom_operations: list[dict] | None = None, vol_warn: float = 0.02,
                area_warn: float = 0.05) -> SimplificationLog:
    from tcad.assembly.fasteners import apply_removal, detect_fasteners
    from tcad.defeaturing import defeature as D

    cfg = profiles or load_profiles()
    prof = cfg["profiles"][profile_key]
    ops = custom_operations if custom_operations is not None else scaled_operations(prof, level, cfg["levels"])
    log = SimplificationLog(prof.get("label", profile_key), level, copy.deepcopy(ops))
    crit = critical_items(doc)
    crit_ids = {c.node_id for c in crit}
    log.skipped_critical = [f"{c.name} ({c.reason})" for c in crit]
    keep_openings = bool(prof.get("keep_openings"))

    for op in ops:
        (name, params), = op.items()
        if name == "remove_fasteners":
            cands = [c for c in detect_fasteners(doc) if c.confidence >= params.get("min_confidence", 0.6)
                     and c.auto_selectable and not (set(c.node_ids) & crit_ids)]
            rep = apply_removal(doc, cands, params.get("mode", "remove_fill"))
            log.fastener_report = {"removed": len(rep.removed_nodes), "replaced": len(rep.replaced_nodes),
                                   "filled_holes": len(rep.filled_holes), "failures": rep.failures}
            log.warnings += rep.failures
            continue
        # per-definition shape operations
        done_defs = set()
        for iv in doc.instances():
            d = iv.definition
            if d.id in done_defs:
                continue
            if any(n.id in crit_ids for n in doc.instances_of_definition(d.id)):
                continue
            if d.metadata.get("mesh_based"):
                log.warnings.append(f"{d.name}: mesh-based geometry skipped")
                continue
            done_defs.add(d.id)
            v0, a0 = occ.volume(d.shape), occ.area(d.shape)
            try:
                if name == "fill_holes":
                    through = params.get("through")
                    if keep_openings and through is None:
                        through = False
                    res = D.fill_holes(d.shape, 0.0, params.get("dmax", float("inf")),
                                       params.get("max_depth", float("inf")), through)
                elif name == "remove_fillets":
                    res = D.remove_fillets(d.shape, params.get("max_radius", 1.0))
                elif name == "remove_chamfers":
                    res = D.remove_chamfers(d.shape, params.get("max_width", 1.0))
                elif name == "remove_small_faces":
                    res = D.remove_small_faces(d.shape, params.get("max_area", 0.1))
                elif name == "merge_coplanar":
                    from tcad.geometry.operations import unify_faces

                    new = unify_faces(d.shape)
                    res = D.DefeatureResult(new, volume_before=v0, volume_after=occ.volume(new),
                                            faces_before=len(occ.faces(d.shape)), faces_after=len(occ.faces(new)))
                else:
                    log.warnings.append(f"unknown operation {name}")
                    break
            except Exception as exc:  # explicit: report and continue
                log.warnings.append(f"{d.name}: {name} failed: {exc}")
                continue
            if res.removed or name == "merge_coplanar":
                d.shape = res.shape
            for ft, msg in res.failed:
                log.warnings.append(f"{d.name}: {ft.describe()} not removed: {msg}")
            v1, a1 = occ.volume(d.shape), occ.area(d.shape)
            if res.removed or abs(v1 - v0) > 1e-9:
                change = {"part": d.name, "operation": name, "features": len(res.removed),
                          "volume_before": v0, "volume_after": v1, "area_before": a0, "area_after": a1,
                          "faces_before": res.faces_before, "faces_after": res.faces_after}
                log.part_changes.append(change)
                if v0 > 0 and abs(v1 - v0) / v0 > vol_warn:
                    log.warnings.append(f"{d.name}: volume changed by {100 * (v1 - v0) / v0:+.1f}% "
                                        f"({name}) - check thermal mass")
                if a0 > 0 and abs(a1 - a0) / a0 > area_warn:
                    log.warnings.append(f"{d.name}: surface area changed by {100 * (a1 - a0) / a0:+.1f}% "
                                        f"({name}) - check convective/radiative area")
    return log
