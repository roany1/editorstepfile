"""Cadence Celsius EC Solver ``.equipment`` files — read and (experimental) write.

How the format was established
------------------------------
From a user-supplied sample created with Celsius EC (data-definition label
"ET Constructor", version "2024.36"). Nothing here comes from a vendor
specification; every rule below was observed in that file and is checked by
the tests. Fields that the sample does not exercise are left untouched.

Container (verified byte by byte)
    A ZIP archive. Each member except ``thumbnail.png`` is a Qt
    ``QDataStream`` record (big-endian)::

        QString label      uint32 byte length + UTF-16BE text ("ET Constructor")
        QString version    idem ("2024.36")
        uint32  0
        QByteArray chunk*  uint32 length + qCompress data
                           (uint32 uncompressed size + zlib stream)

    The decompressed chunks, concatenated, form one XML document
    ``<DataDefinition label=... version=...>``.

Members
    ``<name>.equipment`` current model; ``Version.Hierarchy`` and ``*.delta``
    version history (edit operations); ``TGStatus.xml``; ``thumbnail.png``.

Model XML (observed)
    Objects are elements with an ``id="A-B"`` attribute (Chassis, PCB,
    Component, Conductor_Layer, Material, Vent_Opening, ...). Quantities are
    text with units ("15 mm", "2 W", "386 W/(m K)", "20 %"). Celsius uses a
    Y-up frame: Width = X, Height/Thickness = Y, Depth = Z (verified against
    the Surface_Area values stored in the file). Component operating power =
    Thermal_Design_Power x Utilisation (verified against the PCB Total_Power).

Mapping to Thermal CAD Studio (Z-up)
    point_tcad = (X, -Z, Y). Boxes keep their size; original values are kept
    in node metadata so that an export can write them back unchanged.

Limitations (explicit)
    * Placement of components on a board assumes X/Z are the low corner in
      board coordinates (consistent with the sample's thumbnail, not proven).
    * Non-zero orientations are not applied (a warning is reported).
    * Vent openings are imported as metadata, not cut into the chassis.
    * "Thin" chassis sides are drawn outside the W x H x D box (they take no
      internal space in Celsius); "Thick" sides inside.
    * Writing is template based: it edits an existing ``.equipment`` (powers,
      materials, sizes/positions, removal of components, new components cloned
      from an existing one on the same PCB). Other new objects are reported as
      not exported. The written package is *non-versioned* (history removed),
      which Celsius handles by creating a new baseline on load. Written files
      must be validated by opening them in Celsius EC.
"""

from __future__ import annotations

import copy
import re
import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from tcad.core.model import AssemblyNode, Document

MAX_MEMBER_BYTES = 512 * 1024**2
MAX_MEMBERS = 10_000


class EquipmentError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# QDataStream member codec
# ---------------------------------------------------------------------------

@dataclass
class Record:
    label: str
    version: str
    flag: int
    chunks: list[bytes]

    @property
    def xml(self) -> bytes:
        return b"".join(self.chunks)


def decode_record(data: bytes) -> Record:
    p = 0

    def u32() -> int:
        nonlocal p
        if p + 4 > len(data):
            raise EquipmentError("Truncated record")
        v = struct.unpack(">I", data[p:p + 4])[0]
        p += 4
        return v

    def qstring() -> str:
        nonlocal p
        n = u32()
        if n == 0xFFFFFFFF:
            return ""
        if n > 4096 or p + n > len(data):
            raise EquipmentError("Invalid string in record header")
        s = data[p:p + n].decode("utf-16-be")
        p += n
        return s

    label, version, flag = qstring(), qstring(), u32()
    chunks = []
    while p < len(data):
        n = u32()
        blob = data[p:p + n]
        if len(blob) != n or n < 4:
            raise EquipmentError("Truncated compressed chunk")
        p += n
        size = struct.unpack(">I", blob[:4])[0]
        if size > MAX_MEMBER_BYTES:
            raise EquipmentError("Chunk too large")
        out = zlib.decompressobj().decompress(blob[4:], size + 1)
        if len(out) != size:
            raise EquipmentError("Chunk size mismatch")
        chunks.append(out)
    return Record(label, version, flag, chunks)


def encode_record(rec: Record) -> bytes:
    def qstring(s: str) -> bytes:
        b = s.encode("utf-16-be")
        return struct.pack(">I", len(b)) + b

    out = [qstring(rec.label), qstring(rec.version), struct.pack(">I", rec.flag)]
    for c in rec.chunks:
        blob = struct.pack(">I", len(c)) + zlib.compress(c, 6)
        out.append(struct.pack(">I", len(blob)) + blob)
    return b"".join(out)


# ---------------------------------------------------------------------------
# package
# ---------------------------------------------------------------------------

@dataclass
class EquipmentPackage:
    members: dict[str, bytes]  # raw ZIP member bytes, in original order
    model_member: str
    record: Record  # decoded model member
    root: ET.Element = field(repr=False, default=None)

    @property
    def version(self) -> str:
        return self.record.version

    @property
    def project(self) -> ET.Element:
        p = self.root.find("Celsius_EC_Solver_Project")
        if p is None:
            raise EquipmentError("No <Celsius_EC_Solver_Project> in model")
        return p


_EMPTY_MARK = "__tcad_open_empty__"


def _mark_open_empty(xml: bytes) -> bytes:
    """``<X></X>`` and ``<X/>`` parse to the same element; mark the first form
    so it can be written back exactly as in the original file."""
    return re.sub(rb"<([A-Za-z_][\w.\-]*)([^<>]*?)></\1>",
                  lambda m: b"<" + m.group(1) + m.group(2) + b" " + _EMPTY_MARK.encode() + b'="1"></'
                  + m.group(1) + b">", xml)


def _restore_open_empty(xml: str) -> str:
    xml = re.sub(r"<([A-Za-z_][\w.\-]*)([^<>]*?) " + _EMPTY_MARK + r'="1"/>', r"<\1\2></\1>", xml)
    return xml.replace(" " + _EMPTY_MARK + '="1"', "")


def read_package(path: str | Path) -> EquipmentPackage:
    path = Path(path)
    if not zipfile.is_zipfile(path):
        raise EquipmentError(f"{path.name} is not a Celsius EC .equipment archive")
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise EquipmentError("Too many archive members")
        members = {}
        for i in infos:
            n = i.filename
            if "/" in n or "\\" in n or ".." in n or i.file_size > MAX_MEMBER_BYTES:
                raise EquipmentError(f"Unsafe archive member {n!r}")
            members[n] = zf.read(n)
    candidates = [n for n in members if n.lower().endswith(".equipment")]
    if len(candidates) != 1:
        raise EquipmentError(f"Expected one model member *.equipment, found {candidates}")
    rec = decode_record(members[candidates[0]])
    if rec.label != "ET Constructor":
        raise EquipmentError(f"Unexpected data definition {rec.label!r}")
    try:
        root = ET.fromstring(_mark_open_empty(rec.xml))
    except ET.ParseError as exc:
        raise EquipmentError(f"Model XML is not well formed: {exc}") from exc
    return EquipmentPackage(members, candidates[0], rec, root)


def write_package(pkg: EquipmentPackage, path: str | Path, versioned: bool = False) -> Path:
    """Write ``pkg`` (its current ``root``) to ``path``.

    ``versioned=False`` (default) drops the version history (``*.delta``,
    ``Version.Hierarchy``, ``ModelVersion``/``CurrentVersion`` elements) so the
    model is loaded as a non-versioned model."""
    path = Path(path)
    root = copy.deepcopy(pkg.root)
    if not versioned:
        for tag in ("ModelVersion", "CurrentVersion"):
            for e in root.findall(tag):
                root.remove(e)
    xml = ET.tostring(root, encoding="unicode", short_empty_elements=True)
    xml = re.sub(r"<([A-Za-z_][\w.\-]*)((?:\s+[^<>]*?)?)\s/>", r"<\1\2/>", xml)  # Celsius style: <Tag/>
    xml = _restore_open_empty(xml)
    # keep the original two-chunk style: header line + body
    head = f'<DataDefinition label="{pkg.record.label}" version="{pkg.record.version}">\n'
    body = xml[xml.index(">") + 1:]
    if pkg.record.xml.endswith(b"\n") and not body.endswith("\n"):
        body += "\n"  # the root's trailing newline is not kept by ElementTree
    rec = Record(pkg.record.label, pkg.record.version, pkg.record.flag,
                 [(head + body.lstrip("\n")).encode("utf-8")])
    model_name = path.stem + ".equipment"
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(model_name, encode_record(rec))
        for n, data in pkg.members.items():
            if n == pkg.model_member:
                continue
            if not versioned and (n.endswith(".delta") or n == "Version.Hierarchy"):
                continue
            zf.writestr(n, data)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# quantities
# ---------------------------------------------------------------------------

_NUM = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$")
_LEN = {"mm": 1.0, "m": 1000.0, "cm": 10.0, "in": 25.4, "ft": 304.8, "um": 1e-3, "mil": 0.0254}
_POW = {"W": 1.0, "mW": 1e-3, "kW": 1e3}


def quantity(text: str | None) -> tuple[float, str] | None:
    if text is None:
        return None
    m = _NUM.match(text)
    if not m:
        return None
    return float(m.group(1)), m.group(2)


def to_mm(text: str | None, default: float = 0.0) -> float:
    q = quantity(text)
    if q is None:
        return default
    v, u = q
    if u not in _LEN:
        raise EquipmentError(f"Unsupported length unit {u!r} in {text!r}")
    return v * _LEN[u]


def to_watt(text: str | None, default: float = 0.0) -> float:
    q = quantity(text)
    if q is None:
        return default
    v, u = q
    if u not in _POW:
        raise EquipmentError(f"Unsupported power unit {u!r} in {text!r}")
    return v * _POW[u]


def to_fraction(text: str | None, default: float = 1.0) -> float:
    q = quantity(text)
    if q is None:
        return default
    v, u = q
    return v / 100.0 if u == "%" else v


def fmt(value: float, unit: str) -> str:
    return f"{value:.15g} {unit}"


def _num(text: str | None) -> float | None:
    q = quantity(text)
    return q[0] if q else None


# ---------------------------------------------------------------------------
# frame conversion
# ---------------------------------------------------------------------------

def box_celsius_to_tcad(low, size):
    """Celsius low corner (X, Y, Z) and size (W, H, D) -> tcad origin/size."""
    x, y, z = low
    w, h, d = size
    return (x, -(z + d), y), (w, d, h)


def translation(x, y, z) -> list[float]:
    return [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z]


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------

@dataclass
class ImportReport:
    objects: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    materials: list[dict] = field(default_factory=list)
    total_power: float = 0.0


def _orientation_is_identity(e: ET.Element) -> bool:
    o = e.find("Placement/Orientation")
    if o is None:
        return True
    angles = [_num(o.findtext(k)) or 0.0 for k in ("Angle", "Angle_1", "Angle_2", "Angle_3")]
    return all(abs(a) < 1e-12 for a in angles)


def _rgb(e: ET.Element):
    t = e.findtext("Display_Options/Colour")
    try:
        r, g, b = (int(v) / 255.0 for v in t.split(","))
        return (r, g, b)
    except Exception:
        return None


def _materials(project: ET.Element) -> dict[str, dict]:
    out = {}
    for m in project.iter("Material"):
        mid = m.get("id")
        if not mid:
            continue
        ctype = m.findtext("Conductivity/Type") or "Isotropic"
        rec = {
            "equipment_id": mid,
            "name": m.findtext("Name") or mid,
            "density": _num(m.findtext("Density/Value")),
            "specific_heat": _num(m.findtext("Specific_Heat/Value")),
            "emissivity": _num(m.findtext("Heat_Radiation_Properties/Surface_Emissivity/Value")),
            "conductivity_type": ctype,
        }
        if ctype == "Isotropic":
            rec["conductivity"] = _num(m.findtext("Conductivity/Value"))
        else:
            rec["kx"], rec["ky"], rec["kz"] = (_num(m.findtext(f"Conductivity/K{i}")) for i in (1, 2, 3))
            rec["normal"] = _num(m.findtext("Conductivity/Normal"))
            rec["planar"] = _num(m.findtext("Conductivity/Planar"))
        out[mid] = rec
    return out


def component_power(e: ET.Element) -> float:
    """Operating power of a Component (W): TDP x utilisation for constant
    utilisation (rule verified on the sample); total power otherwise."""
    p = e.find("Power")
    if p is None:
        return 0.0
    tdp = to_watt(p.findtext("Thermal_Design_Power"))
    util = to_fraction(p.findtext("Power_Utilisation/Utilisation"), 1.0)
    if (p.findtext("Power_Utilisation/Utilisation_Time_Dependence") or "Constant") != "Constant":
        return tdp  # time dependent: report TDP (warning issued by caller)
    return tdp * util


def to_document(pkg: EquipmentPackage, name: str | None = None) -> tuple[Document, ImportReport]:
    from tcad.geometry import primitives as P
    from tcad.geometry import operations as O
    from tcad.thermal import power as PW

    project = pkg.project
    rep = ImportReport()
    mats = _materials(project)
    rep.materials = list(mats.values())
    doc = Document(name or Path(pkg.model_member).stem)
    doc.metadata["source_format"] = f"Celsius EC .equipment ({pkg.version})"

    def count(tag):
        rep.objects[tag] = rep.objects.get(tag, 0) + 1

    def link(e: ET.Element, path: str) -> str | None:
        t = e.findtext(path)
        return t.strip() if t and t.strip() else None  # links carry a trailing space

    def material_id(e: ET.Element, path: str) -> str | None:
        mid = link(e, path)
        return f"eq_{mid}" if mid and mid in mats else None

    for ch in project.findall("ChassisLink/Chassis"):
        count("Chassis")
        w = to_mm(ch.findtext("Geometry/Width"))
        h = to_mm(ch.findtext("Geometry/Height"))
        d = to_mm(ch.findtext("Geometry/Depth"))
        low = tuple(to_mm(ch.findtext(f"Placement/{k}_Location")) for k in "XYZ")
        if not _orientation_is_identity(ch):
            rep.warnings.append(f"Chassis {ch.get('id')}: orientation not applied")
        sides = [s for s in ch.iter("Chassis_Side") if s.get("id")]
        t = max([to_mm(s.findtext("Construction/Thickness"), 0.0) for s in sides] or [0.0])
        org, size = box_celsius_to_tcad(low, (w, h, d))
        thin = all((s.findtext("Construction/Modelling_Level") or "Thin") == "Thin" for s in sides)
        if t > 0 and thin:
            # "Thin" sides take no internal space: the W x H x D box is the
            # inner (air) volume and the wall thickness is modelled outside
            inner = P.box(*size, origin=org)
            outer = P.box(size[0] + 2 * t, size[1] + 2 * t, size[2] + 2 * t,
                          origin=(org[0] - t, org[1] - t, org[2] - t))
            shape = O.cut(outer, [inner])
        elif t > 0 and t * 2 < min(size):
            outer = P.box(*size, origin=org)
            inner = P.box(size[0] - 2 * t, size[1] - 2 * t, size[2] - 2 * t,
                          origin=(org[0] + t, org[1] + t, org[2] + t))
            shape = O.cut(outer, [inner])
        else:
            shape = P.box(*size, origin=org)
        asm = doc.add_assembly(ch.findtext("Identification/Reference_Designator") or "Chassis")
        asm.metadata.update({"equipment_id": ch.get("id"), "equipment_tag": "Chassis"})
        side_mat = next((link(s, "Construction/MaterialLink") for s in sides
                         if link(s, "Construction/MaterialLink") in mats), None)
        node = doc.add_part(f"{asm.name}_Walls", shape, asm, color=_rgb(sides[0]) if sides else None,
                            material_id=f"eq_{side_mat}" if side_mat else None)
        node.metadata.update({"equipment_id": ch.get("id"), "equipment_tag": "Chassis", "role": "chassis",
                              "equipment_size": [w, h, d], "equipment_low": list(low),
                              "wall_thickness": t, "wall_model": "thin (outside)" if thin else "thick (inside)"})
        if sides and (sides[0].findtext("Display_Options/Render_Style") or "") == "Transparent":
            # same look as in Celsius EC (render style and transparency stored in the file)
            node.metadata["transparency"] = to_fraction(sides[0].findtext("Display_Options/Transparency"), 0.7)
        vents = []
        for v in ch.iter("Vent_Opening"):
            if not v.get("id"):
                continue
            count("Vent_Opening")
            vents.append({"id": v.get("id"), "side": v.findtext("Placement/Side"),
                          "flow": v.findtext("Device_Characteristics/Flow_Direction"),
                          "width_mm": to_mm(v.findtext("Geometry/Width")),
                          "length_mm": to_mm(v.findtext("Geometry/Length")),
                          "offset_1_mm": to_mm(v.findtext("Placement/Offset_1")),
                          "offset_2_mm": to_mm(v.findtext("Placement/Offset_2")),
                          "specification": v.findtext("Construction/Specification"),
                          "open_area": to_fraction(v.findtext("Construction/Perforation_Details/Open_Area"), 1.0)})
        if vents:
            node.metadata["vents"] = vents
            rep.warnings.append(f"{len(vents)} vent opening(s) imported as metadata (not cut into the walls)")

        for pcb in ch.iter("PCB"):
            if not pcb.get("id"):
                continue
            count("PCB")
            pw = to_mm(pcb.findtext("Geometry/Width"))
            pd = to_mm(pcb.findtext("Geometry/Depth"))
            pt = to_mm(pcb.findtext("Geometry/Thickness"))
            plow = (low[0] + to_mm(pcb.findtext("Placement/X_Location")),
                    low[1] + to_mm(pcb.findtext("Placement/Y_Location")),
                    low[2] + to_mm(pcb.findtext("Placement/Z_Location")))
            if (pcb.findtext("Placement/Height_From_Stand_Offs") or "No") == "Yes":
                plow = (plow[0], low[1] + to_mm(pcb.findtext("Placement/Stand_Off_Height")), plow[2])
            if (pcb.findtext("Geometry/Shape") or "Rectangle") != "Rectangle":
                rep.warnings.append(f"PCB {pcb.get('id')}: non-rectangular shape imported as its bounding box")
            if not _orientation_is_identity(pcb):
                rep.warnings.append(f"PCB {pcb.get('id')}: orientation not applied")
            org, size = box_celsius_to_tcad(plow, (pw, pt, pd))
            board = doc.add_assembly(pcb.findtext("Identification/Reference_Designator") or "PCB", asm)
            board.metadata.update({"equipment_id": pcb.get("id"), "equipment_tag": "PCB_Assembly"})
            pnode = doc.add_part(board.name, P.box(*size, origin=org), board, color=_rgb(pcb),
                                 part_number=pcb.findtext("Identification/Model") or "",
                                 material_id=material_id(pcb, "Construction/Dielectric_Material"))
            kn = _num(pcb.findtext("Construction_Summary/Normal_Conductivity"))
            kp = _num(pcb.findtext("Construction_Summary/Planar_Conductivity"))
            pnode.metadata.update({"equipment_id": pcb.get("id"), "equipment_tag": "PCB", "role": "pcb",
                                   "equipment_low": list(plow), "equipment_size": [pw, pt, pd],
                                   "pcb_k_normal": kn, "pcb_k_planar": kp,
                                   "pcb_layers": int(_num(pcb.findtext("Construction/Number_Of_Conductor_Layers"))
                                                     or 0)})
            board_top = plow[1] + pt
            for c in pcb.iter("Component"):
                if not c.get("id"):
                    continue
                count("Component")
                cw = to_mm(c.findtext("Geometry/Width"))
                chh = to_mm(c.findtext("Geometry/Height"))
                cd = to_mm(c.findtext("Geometry/Depth"))
                side = c.findtext("Placement/Board_Side") or "Top"
                cx = plow[0] + to_mm(c.findtext("Placement/X_Location"))
                cz = plow[2] + to_mm(c.findtext("Placement/Z_Location"))
                cy = (board_top + to_mm(c.findtext("Placement/Y_Location"))) if side == "Top" \
                    else (plow[1] - to_mm(c.findtext("Placement/Y_Location")) - chh)
                if not _orientation_is_identity(c):
                    rep.warnings.append(f"Component {c.get('id')}: orientation not applied")
                if (c.findtext("Geometry/Shape") or "Rectangle") != "Rectangle":
                    rep.warnings.append(f"Component {c.get('id')}: non-rectangular shape imported as a box")
                org, size = box_celsius_to_tcad((cx, cy, cz), (cw, chh, cd))
                ref = c.findtext("Identification/Reference_Designator") or c.get("id")
                cnode = doc.add_part(ref, P.box(*size, origin=org), board, color=_rgb(c) or (0.2, 0.2, 0.2),
                                     part_number=c.findtext("Identification/Model") or "",
                                     material_id=material_id(c, "Construction/MaterialLink"))
                cnode.metadata.update({"equipment_id": c.get("id"), "equipment_tag": "Component",
                                       "role": "component", "equipment_low_board": [
                                           to_mm(c.findtext("Placement/X_Location")),
                                           to_mm(c.findtext("Placement/Y_Location")),
                                           to_mm(c.findtext("Placement/Z_Location"))],
                                       "equipment_size": [cw, chh, cd]})
                if (c.findtext("Power/Power_Utilisation/Utilisation_Time_Dependence") or "Constant") != "Constant":
                    rep.warnings.append(f"Component {ref}: time-dependent utilisation, TDP imported")
                w = component_power(c)
                if w > 0:
                    PW.assign(doc, cnode.id, w, source=f"{Path(pkg.model_member).name}:{c.get('id')}")
                    rep.total_power += w
    unknown = sorted({e.tag for e in project.iter() if e.get("id")} -
                     {"Celsius_EC_Solver_Project", "Chassis", "Chassis_Side", "Vent_Opening", "PCB", "Component",
                      "Conductor_Layer", "Board_Connector", "Material", "Fluid", "Environment", "Solution_Control",
                      "Result_Plane", "EnhancedLegendBound", "LegendScaling", "Surface_Temperature_Options",
                      "Streamline_Options", "Result_Plane_Options", "Transient_Options", "GIF_Options",
                      "Spin_Options", "Movie_Options", "General_Animation_Options", "Enhanced_View_Control"})
    if unknown:
        rep.warnings.append("Object types not imported (not present in the reference sample): " + ", ".join(unknown))
    doc.metadata["equipment_materials"] = rep.materials
    return doc, rep


def material_records(rep: ImportReport, source_name: str):
    """Material entries for the material library (values as stored in the file)."""
    from tcad.materials.database import Material

    out = []
    for m in rep.materials:
        kw = dict(density=m.get("density") or None, specific_heat=m.get("specific_heat") or None,
                  emissivity=m.get("emissivity"))
        if m["conductivity_type"] == "Isotropic":
            kw["conductivity"] = m.get("conductivity") or None
        else:
            kw.update(kx=m.get("kx") or None, ky=m.get("ky") or None, kz=m.get("kz") or None)
        out.append(Material(f"eq_{m['equipment_id']}", m["name"], "imported",
                            source=f"Imported from {source_name} (Celsius EC material data)", **kw))
    return out


# ---------------------------------------------------------------------------
# export (template based, experimental)
# ---------------------------------------------------------------------------

@dataclass
class ExportReport:
    updated: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    not_exported: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _set(e: ET.Element, path: str, text: str) -> None:
    node = e.find(path)
    if node is None:
        raise EquipmentError(f"Field {path} not found in <{e.tag} id={e.get('id')}>")
    node.text = text


def _new_id(root: ET.Element, prefix: str) -> str:
    seconds = [int(m.group(1)) for m in (re.match(r"\d+-(\d+)$", e.get("id") or "") for e in root.iter()) if m]
    return f"{prefix}-{max(seconds or [1_000_000_000]) + 1}"


def _set_power(c: ET.Element, watts: float, rep: ExportReport, ref: str) -> None:
    util = to_fraction(c.findtext("Power/Power_Utilisation/Utilisation"), 1.0)
    if util <= 0:
        _set(c, "Power/Power_Utilisation/Utilisation", "100 %")
        util = 1.0
        rep.warnings.append(f"{ref}: utilisation was 0 %, set to 100 %")
    _set(c, "Power/Thermal_Design_Power", fmt(watts / util, "W"))


def from_document(doc: Document, template: EquipmentPackage) -> tuple[EquipmentPackage, ExportReport]:
    """Return a new package: ``template`` edited to match ``doc``."""
    from tcad.thermal.power import watts
    from tcad.utils import occ

    pkg = EquipmentPackage(dict(template.members), template.model_member, template.record,
                           copy.deepcopy(template.root))
    project = pkg.project
    rep = ExportReport()
    by_id = {e.get("id"): e for e in project.iter() if e.get("id")}
    parent_of = {c: p for p in project.iter() for c in p}
    insts = {iv.node.id: iv for iv in doc.instances()}
    present = {iv.node.metadata.get("equipment_id") for iv in insts.values()}

    # removed components
    for eid, e in list(by_id.items()):
        if e.tag == "Component" and eid not in present:
            parent_of[e].remove(e)
            rep.removed.append(e.findtext("Identification/Reference_Designator") or eid)

    mats = {e.get("id"): e for e in project.iter("Material") if e.get("id")}
    for iv in insts.values():
        md = iv.node.metadata
        eid = md.get("equipment_id")
        tag = md.get("equipment_tag")
        size = occ.bounding_box(iv.world_shape).size
        cel_size = (size[0], size[2], size[1])  # (W, H, D)
        if eid in by_id and tag == "Component":
            c = by_id[eid]
            ref = iv.node.name
            _set_power(c, watts(doc, iv.node.id), rep, ref)
            old = md.get("equipment_size")
            if old and any(abs(a - b) > 1e-6 for a, b in zip(old, cel_size)):
                for k, v in zip(("Width", "Height", "Depth"), cel_size):
                    _set(c, f"Geometry/{k}", fmt(v, "mm"))
            _set(c, "Identification/Reference_Designator", ref)
            rep.updated.append(ref)
        elif eid in by_id and tag in ("PCB", "Chassis"):
            rep.updated.append(iv.node.name)
        elif eid is None and md.get("role", "component") == "component":
            # new component: clone an existing component of the PCB it sits on
            pcb_node = _host_pcb(doc, iv)
            if pcb_node is None:
                rep.not_exported.append(f"{iv.node.name}: not on an imported PCB")
                continue
            pcb_el = by_id[pcb_node.metadata["equipment_id"]]
            tmpl = next((x for x in pcb_el.iter("Component") if x.get("id")), None)
            if tmpl is None:
                rep.not_exported.append(f"{iv.node.name}: PCB has no component to use as template")
                continue
            new = copy.deepcopy(tmpl)
            new.set("id", _new_id(project, tmpl.get("id").split("-")[0]))
            for sub in new.iter():
                if sub is not new and sub.get("id"):
                    rep.not_exported.append(f"{iv.node.name}: template component has sub-objects")
                    break
            else:
                pbb = pcb_node.metadata
                bb = occ.bounding_box(iv.world_shape)
                plow = pbb["equipment_low"]
                # tcad -> celsius: X = x, Y = z, Z = -(y_max)
                cx, cy, cz = bb.xmin, bb.zmin, -bb.ymax
                _set(new, "Identification/Reference_Designator", iv.node.name)
                for k, v in zip(("Width", "Height", "Depth"), cel_size):
                    _set(new, f"Geometry/{k}", fmt(v, "mm"))
                _set(new, "Placement/X_Location", fmt(cx - plow[0], "mm"))
                _set(new, "Placement/Y_Location", fmt(max(0.0, cy - (plow[1] + pbb["equipment_size"][1])), "mm"))
                _set(new, "Placement/Z_Location", fmt(cz - plow[2], "mm"))
                _set_power(new, watts(doc, iv.node.id), rep, iv.node.name)
                parent_of[tmpl].insert(list(parent_of[tmpl]).index(tmpl) + 1, new)
                rep.added.append(iv.node.name)
        elif eid is None:
            rep.not_exported.append(f"{iv.node.name}: role {md.get('role')!r} has no verified Celsius object type")

    # material values edited in the document metadata are written back
    for m in doc.metadata.get("equipment_materials", []):
        e = mats.get(m["equipment_id"])
        if e is None:
            continue
        if m.get("density"):
            _set(e, "Density/Value", fmt(m["density"], "kg/m^3"))
        if m.get("specific_heat"):
            _set(e, "Specific_Heat/Value", fmt(m["specific_heat"], "J/(kg K)"))
        if m["conductivity_type"] == "Isotropic" and m.get("conductivity"):
            _set(e, "Conductivity/Value", fmt(m["conductivity"], "W/(m K)"))
    if rep.not_exported:
        rep.warnings.append(f"{len(rep.not_exported)} item(s) not exported (see list)")
    return pkg, rep


def _host_pcb(doc: Document, iv) -> AssemblyNode | None:
    from tcad.utils import occ

    bb = occ.bounding_box(iv.world_shape)
    for other in doc.instances():
        if other.node.metadata.get("equipment_tag") != "PCB":
            continue
        pb = occ.bounding_box(other.world_shape)
        if pb.xmin - 1e-6 <= bb.xmin and bb.xmax <= pb.xmax + 1e-6 and pb.ymin - 1e-6 <= bb.ymin \
                and bb.ymax <= pb.ymax + 1e-6 and abs(bb.zmin - pb.zmax) < 1e-3:
            return other.node
    return None


def summary(pkg: EquipmentPackage) -> dict:
    from collections import Counter

    return {"version": pkg.version, "model_member": pkg.model_member,
            "members": list(pkg.members),
            "objects": dict(Counter(e.tag for e in pkg.project.iter() if e.get("id")))}


def read_document(path: str | Path):
    pkg = read_package(path)
    doc, rep = to_document(pkg, Path(path).stem)
    return pkg, doc, rep


def roundtrip_bytes_check(data: bytes) -> bool:
    """decode(encode(decode(x))) == decode(x) — used by tests."""
    r = decode_record(data)
    return decode_record(encode_record(r)).xml == r.xml


__all__ = ["EquipmentPackage", "EquipmentError", "read_package", "write_package", "to_document",
           "from_document", "read_document", "decode_record", "encode_record", "material_records", "summary"]

