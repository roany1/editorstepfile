"""CAD import / export based on Open CASCADE XDE (XCAF).

Supported (verified by automated tests, see ``tests/test_cad_io.py``):

========  ======  ======  ===============================================
Format    Import  Export  Notes
========  ======  ======  ===============================================
STEP      yes     yes     AP203/AP214/AP242 read; AP214 (default) or AP242
                          written. Assembly tree, names, colours,
                          placements and shared instances preserved.
IGES      yes     yes     via IGESCAF (names/colours when present).
BREP      yes     yes     OCCT native, single shape (split into bodies).
STL       yes     yes     mesh only: imported as faceted B-Rep, flagged
                          ``mesh_based``; not suitable for exact editing.
glTF/GLB  no      yes     visualisation only (tessellated).
EQUIPMENT yes     (*)     Cadence Celsius EC model; (*) export through
                          ``tcad.adapters.cadence.equipment`` (template based).
========  ======  ======  ===============================================

OBJ/PLY, Parasolid XT and native proprietary formats are **not** available
in the bundled OCP build; they are reported as unsupported rather than
emulated.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable

from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESCAFControl import IGESCAFControl_Reader, IGESCAFControl_Writer
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.StlAPI import StlAPI_Reader, StlAPI_Writer
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape
from OCP.XCAFDoc import (
    XCAFDoc_ColorGen,
    XCAFDoc_ColorSurf,
    XCAFDoc_ColorTool,
    XCAFDoc_DocumentTool,
    XCAFDoc_ShapeTool,
)

from tcad.core.model import AssemblyNode, Document, PartDefinition
from tcad.utils import occ

log = logging.getLogger(__name__)

MAX_IMPORT_BYTES = int(os.environ.get("TCAD_MAX_IMPORT_BYTES", str(4 * 1024**3)))

IMPORT_FORMATS = {
    ".step": "STEP", ".stp": "STEP", ".iges": "IGES", ".igs": "IGES",
    ".brep": "BREP", ".brp": "BREP", ".stl": "STL", ".equipment": "EQUIPMENT",
}
EXPORT_FORMATS = {
    ".step": "STEP", ".stp": "STEP", ".iges": "IGES", ".igs": "IGES",
    ".brep": "BREP", ".stl": "STL", ".glb": "GLB", ".gltf": "GLTF",
}
UNSUPPORTED = {
    ".obj": "OBJ: writer/reader not included in the bundled OCP build",
    ".ply": "PLY: writer/reader not included in the bundled OCP build",
    ".x_t": "Parasolid XT: requires a licensed Parasolid SDK",
    ".x_b": "Parasolid XB: requires a licensed Parasolid SDK",
    ".prt": "Native CAD part: requires an official vendor adapter",
    ".asm": "Native CAD assembly: requires an official vendor adapter",
    ".sldprt": "SolidWorks: requires an official vendor adapter",
    ".catpart": "CATIA: requires an official vendor adapter",
}


class CadIOError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _new_xcaf_doc() -> TDocStd_Document:
    return TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))


def _label_name(label: TDF_Label) -> str:
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString()
    return ""


def _label_entry(label: TDF_Label) -> str:
    s = TCollection_AsciiString()
    TDF_Tool.Entry_s(label, s)
    return s.ToCString()


def _label_color(label: TDF_Label) -> tuple[float, float, float] | None:
    col = Quantity_Color()
    for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
        if XCAFDoc_ColorTool.GetColor_s(label, kind, col):
            return (col.Red(), col.Green(), col.Blue())
    return None


def _check_input(path: Path) -> None:
    if not path.is_file():
        raise CadIOError(f"File not found: {path}")
    size = path.stat().st_size
    if size == 0:
        raise CadIOError(f"File is empty: {path}")
    if size > MAX_IMPORT_BYTES:
        raise CadIOError(f"File exceeds the configured import limit ({size} > {MAX_IMPORT_BYTES} bytes)")


def _set_name(label: TDF_Label, name: str) -> None:
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(name or "unnamed"))


# --------------------------------------------------------------------------
# XCAF -> Document
# --------------------------------------------------------------------------

def _xcaf_to_document(xdoc: TDocStd_Document, doc: Document, parent: AssemblyNode, source: str) -> int:
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(xdoc.Main())
    by_entry: dict[str, PartDefinition] = {}
    count = 0

    def definition_for(label: TDF_Label) -> PartDefinition:
        nonlocal count
        entry = _label_entry(label)
        d = by_entry.get(entry)
        if d is None:
            shape = XCAFDoc_ShapeTool.GetShape_s(label)
            name = _label_name(label) or f"Part_{len(by_entry) + 1}"
            d = doc.add_definition(name, shape, color=_label_color(label))
            d.metadata.update({"source": source, "source_label": entry})
            by_entry[entry] = d
        return d

    def visit(label: TDF_Label, parent_node: AssemblyNode, location: list[float],
              instance_name: str | None, instance_color) -> None:
        nonlocal count
        if XCAFDoc_ShapeTool.IsAssembly_s(label):
            node = doc.add_assembly(instance_name or _label_name(label) or "Assembly", parent_node, location)
            node.metadata["source_label"] = _label_entry(label)
            comps = occ.LabelSequence()
            XCAFDoc_ShapeTool.GetComponents_s(label, comps, False)
            for i in range(1, comps.Length() + 1):
                comp = comps.Value(i)
                ref = TDF_Label()
                if not XCAFDoc_ShapeTool.GetReferredShape_s(comp, ref):
                    continue
                loc = XCAFDoc_ShapeTool.GetLocation_s(comp)
                visit(ref, node, occ.trsf_to_list(loc.Transformation()), _label_name(comp) or None,
                      _label_color(comp))
        else:
            d = definition_for(label)
            name = instance_name or d.name
            if name.startswith("=>[") or not name:  # OCCT auto-generated component name
                name = f"{parent_node.name}_body{len(parent_node.children) + 1}"
                if d.name.startswith("=>[") or d.name.startswith("Part_"):
                    d.name = name
            node = doc.add_instance(parent_node, d, name, location)
            if instance_color is not None and instance_color != d.color:
                node.color = instance_color
            count += 1

    free = occ.LabelSequence()
    shape_tool.GetFreeShapes(free)
    for i in range(1, free.Length() + 1):
        label = free.Value(i)
        shape = XCAFDoc_ShapeTool.GetShape_s(label)
        # top-level shapes may carry their own location
        loc = occ.trsf_to_list(shape.Location().Transformation())
        visit(label, parent, loc, None, None)
    return count


def import_file(path: str | os.PathLike, doc: Document | None = None) -> Document:
    """Import a CAD file into ``doc`` (or a new document) and return it."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in UNSUPPORTED:
        raise CadIOError(f"Unsupported format: {UNSUPPORTED[ext]}")
    if ext not in IMPORT_FORMATS:
        raise CadIOError(f"Unknown file extension {ext!r}")
    _check_input(path)
    occ.silence_occt_messages()
    if IMPORT_FORMATS[ext] == "EQUIPMENT":
        return _import_equipment(path, doc)
    doc = doc or Document(path.stem)
    if not doc.root.children:
        doc.root.name = path.stem
        doc.name = path.stem
    fmt = IMPORT_FORMATS[ext]
    if fmt in ("STEP", "IGES"):
        xdoc = _new_xcaf_doc()
        reader = STEPCAFControl_Reader() if fmt == "STEP" else IGESCAFControl_Reader()
        reader.SetColorMode(True)
        reader.SetNameMode(True)
        reader.SetLayerMode(True)
        status = reader.ReadFile(str(path))
        if status != IFSelect_RetDone:
            raise CadIOError(f"{fmt} reader failed on {path.name} (status {status})")
        if not reader.Transfer(xdoc):
            raise CadIOError(f"{fmt} transfer failed for {path.name}")
        n = _xcaf_to_document(xdoc, doc, doc.root, path.name)
        if n == 0:
            raise CadIOError(f"No geometry found in {path.name}")
        # collapse a single top-level assembly into the root
        if len(doc.root.children) == 1 and doc.root.children[0].is_assembly:
            top = doc.root.children[0]
            if all(abs(a - b) < 1e-12 for a, b in zip(top.transform, occ.IDENTITY)):
                doc.root.children = top.children
                doc.root.name = top.name or doc.root.name
    elif fmt == "BREP":
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, str(path), BRep_Builder()) or shape.IsNull():
            raise CadIOError(f"Invalid BREP file {path.name}")
        _add_bodies(doc, shape, path.stem, {"source": path.name})
    elif fmt == "STL":
        mesh = TopoDS_Shape()
        if not StlAPI_Reader().Read(mesh, str(path)) or mesh.IsNull():
            raise CadIOError(f"Invalid STL file {path.name}")
        sew = BRepBuilderAPI_Sewing(1e-6)
        sew.Add(mesh)
        sew.Perform()
        shape = sew.SewedShape()
        from tcad.healing.repair import shell_to_solid

        try:
            shape = shell_to_solid(shape)
        except Exception:  # keep the sewn shell
            pass
        _add_bodies(doc, shape, path.stem, {"source": path.name, "mesh_based": True}, split=False)
        log.warning("%s imported from a mesh: faceted geometry, exact CAD edits are limited.", path.name)
    doc.source_files.append({"path": str(path), "format": fmt, "size": path.stat().st_size})
    doc.notify("import")
    return doc


def _import_equipment(path: Path, doc: Document | None) -> Document:
    """Cadence Celsius EC .equipment (see tcad.adapters.cadence.equipment)."""
    from tcad.adapters.cadence.equipment import EquipmentError, read_document

    if doc is not None and doc.root.children:
        raise CadIOError("A .equipment model is opened as a new document (the current one is not empty)")
    try:
        _pkg, new_doc, rep = read_document(path)
    except EquipmentError as exc:
        raise CadIOError(str(exc)) from exc
    for w in rep.warnings:
        log.warning("%s: %s", path.name, w)
    new_doc.metadata["equipment_source"] = str(path)
    new_doc.metadata["equipment_import_warnings"] = rep.warnings
    new_doc.source_files.append({"path": str(path), "format": "EQUIPMENT", "size": path.stat().st_size})
    new_doc.notify("import")
    return new_doc


def _add_bodies(doc: Document, shape: TopoDS_Shape, stem: str, meta: dict, split: bool = True) -> None:
    bodies = occ.solids(shape) if split else []
    if len(bodies) <= 1:
        node = doc.add_part(stem, shape)
        doc.definition_of(node).metadata.update(meta)
        return
    for i, b in enumerate(bodies, 1):
        node = doc.add_part(f"{stem}_Body_{i}", b)
        doc.definition_of(node).metadata.update(meta)


# --------------------------------------------------------------------------
# Document -> XCAF
# --------------------------------------------------------------------------

def build_xcaf(doc: Document, node_ids: Iterable[str] | None = None,
               visible_only: bool = False) -> tuple[TDocStd_Document, list[TDF_Label]]:
    """Create an XCAF document mirroring ``doc`` (or a subset of nodes).

    Shared definitions become shared XCAF part labels, so instancing is
    preserved in STEP output.
    """
    xdoc = _new_xcaf_doc()
    st = XCAFDoc_DocumentTool.ShapeTool_s(xdoc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(xdoc.Main())
    part_labels: dict[str, TDF_Label] = {}

    def part_label(d: PartDefinition) -> TDF_Label:
        lab = part_labels.get(d.id)
        if lab is None:
            lab = st.AddShape(d.shape, False, False)
            _set_name(lab, d.name)
            if d.color:
                ct.SetColor(lab, Quantity_Color(*d.color, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
            part_labels[d.id] = lab
        return lab

    def assembly_label(node: AssemblyNode) -> TDF_Label | None:
        lab = st.NewShape()
        _set_name(lab, node.name)
        n_comp = 0
        for child in node.children:
            if visible_only and not child.visible:
                continue
            if child.is_assembly:
                sub = assembly_label(child)
                if sub is None:
                    continue
                target = sub
            else:
                d = doc.definition_of(child)
                if d is None:
                    continue
                target = part_label(d)
            comp = st.AddComponent(lab, target, TopLoc_Location(occ.list_to_trsf(child.transform)))
            _set_name(comp, child.name)
            if child.color:
                ct.SetColor(comp, Quantity_Color(*child.color, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
            n_comp += 1
        if n_comp == 0:
            st.RemoveShape(lab, False)
            return None
        return lab

    roots: list[TDF_Label] = []
    if node_ids is None:
        lab = assembly_label(doc.root)
        if lab is not None:
            roots.append(lab)
    else:
        wrapper = AssemblyNode(id="export", name=doc.root.name)
        for nid in node_ids:
            node = doc.node(nid)
            copy_node = AssemblyNode.from_dict(node.to_dict())
            copy_node.transform = occ.multiply(doc._world_of_parent(node), node.transform)
            wrapper.children.append(copy_node)
        lab = assembly_label(wrapper)
        if lab is not None:
            roots.append(lab)
    st.UpdateAssemblies()
    if not roots:
        raise CadIOError("Nothing to export")
    return xdoc, roots


def export_file(doc: Document, path: str | os.PathLike, node_ids: Iterable[str] | None = None,
                schema: str = "AP214", visible_only: bool = False,
                linear_deflection: float = 0.1, angular_deflection: float = 0.5) -> Path:
    """Export the document (or the given nodes) to ``path``.

    Writes to a temporary file first and renames it atomically.
    """
    path = Path(path)
    ext = path.suffix.lower()
    if ext in UNSUPPORTED:
        raise CadIOError(f"Unsupported format: {UNSUPPORTED[ext]}")
    fmt = EXPORT_FORMATS.get(ext)
    if fmt is None:
        raise CadIOError(f"Unknown export extension {ext!r}")
    occ.silence_occt_messages()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp-export" + path.suffix)
    try:
        if fmt == "STEP":
            xdoc, _ = build_xcaf(doc, node_ids, visible_only)
            schema_codes = {"AP203": 3, "AP214": 4, "AP242": 5}  # OCCT write.step.schema
            if schema not in schema_codes:
                raise CadIOError(f"Unknown STEP schema {schema}")
            # the first writer of a process initialises OCCT's static
            # parameters with defaults: create it *before* setting them
            w = STEPCAFControl_Writer()
            Interface_Static.SetIVal_s("write.step.schema", schema_codes[schema])
            Interface_Static.SetCVal_s("write.step.unit", "MM")
            w.SetColorMode(True)
            w.SetNameMode(True)
            w.SetLayerMode(True)
            if not w.Transfer(xdoc, STEPControl_AsIs):
                raise CadIOError("STEP transfer failed")
            if w.Write(str(tmp)) != IFSelect_RetDone:
                raise CadIOError("STEP write failed")
        elif fmt == "IGES":
            xdoc, _ = build_xcaf(doc, node_ids, visible_only)
            w = IGESCAFControl_Writer()
            w.SetColorMode(True)
            w.SetNameMode(True)
            if not w.Transfer(xdoc):
                raise CadIOError("IGES transfer failed")
            if not w.Write(str(tmp)):
                raise CadIOError("IGES write failed")
        else:
            shape = world_compound(doc, node_ids, visible_only)
            if fmt == "BREP":
                if not BRepTools.Write_s(shape, str(tmp)):
                    raise CadIOError("BREP write failed")
            elif fmt == "STL":
                BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)
                w = StlAPI_Writer()
                w.ASCIIMode = False
                if not w.Write(shape, str(tmp)):
                    raise CadIOError("STL write failed")
            elif fmt in ("GLB", "GLTF"):
                _export_gltf(doc, tmp, node_ids, visible_only, fmt == "GLB", linear_deflection, angular_deflection)
        os.replace(tmp, path)
        if fmt == "GLTF":
            bin_tmp = tmp.with_suffix(".bin")
            if bin_tmp.exists():
                os.replace(bin_tmp, path.with_suffix(".bin"))
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


def _export_gltf(doc, tmp: Path, node_ids, visible_only, binary: bool, lin: float, ang: float) -> None:
    from OCP.Message import Message_ProgressRange
    from OCP.RWGltf import RWGltf_CafWriter

    import OCP.collections as C

    for iv in doc.instances(visible_only=visible_only):
        BRepMesh_IncrementalMesh(iv.definition.shape, lin, False, ang, True)
    xdoc, _ = build_xcaf(doc, node_ids, visible_only)
    writer = RWGltf_CafWriter(TCollection_AsciiString(str(tmp)), binary)
    info = C.IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString()
    if not writer.Perform(xdoc, info, Message_ProgressRange()):
        raise CadIOError("glTF write failed")


def world_compound(doc: Document, node_ids: Iterable[str] | None = None, visible_only: bool = False) -> TopoDS_Shape:
    shapes = []
    if node_ids is None:
        shapes = [iv.world_shape for iv in doc.instances(visible_only=visible_only)]
    else:
        for nid in node_ids:
            shapes += [iv.world_shape for iv in doc.instances(doc.node(nid), visible_only)]
    if not shapes:
        raise CadIOError("Nothing to export")
    return occ.make_compound(shapes)
