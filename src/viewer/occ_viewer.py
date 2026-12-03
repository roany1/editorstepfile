"""OpenGL 3D viewer: Open CASCADE V3d/AIS embedded in a Qt widget.

Mouse: left-drag rotate, middle-drag (or Shift+left) pan, wheel zoom at
cursor, click select (Ctrl/Shift = add/toggle), right-drag rubber-band
selection. HiDPI aware (device pixel ratio). Display modes, sections,
exploded view, hide/show/isolate, per-object colour and transparency.

Exploded view, colours and transparency only change the *presentation*;
the exact B-Rep geometry of the document is never altered by the viewer.
"""

from __future__ import annotations

import logging
import sys

from OCP.AIS import AIS_InteractiveContext, AIS_Shape, AIS_ViewCube
from OCP.Aspect import Aspect_DisplayConnection, Aspect_GFM_VER, Aspect_TOTP_LEFT_LOWER, Aspect_TOTP_RIGHT_UPPER
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.Graphic3d import (
    Graphic3d_Camera,
    Graphic3d_ClipPlane,
    Graphic3d_TMF_TriedronPers,
    Graphic3d_TransformPers,
)
from OCP.collections import Vec2_int as Graphic3d_Vec2i
from OCP.OpenGl import OpenGl_GraphicDriver
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.TopLoc import TopLoc_Location
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHAPE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.V3d import (
    V3d_Viewer,
    V3d_XnegYnegZpos,
    V3d_Xneg,
    V3d_Xpos,
    V3d_Yneg,
    V3d_Ypos,
    V3d_Zneg,
    V3d_Zpos,
)
from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QRubberBand, QWidget

from tcad.core.model import Document

log = logging.getLogger(__name__)

SELECTION_MODES = {"component": TopAbs_SHAPE, "solid": TopAbs_SOLID, "face": TopAbs_FACE, "edge": TopAbs_EDGE,
                   "vertex": TopAbs_VERTEX}
VIEWS = {"iso": V3d_XnegYnegZpos, "front": V3d_Yneg, "back": V3d_Ypos, "right": V3d_Xpos, "left": V3d_Xneg,
         "top": V3d_Zpos, "bottom": V3d_Zneg}


def _color(rgb) -> Quantity_Color:
    return Quantity_Color(float(rgb[0]), float(rgb[1]), float(rgb[2]), Quantity_TOC_RGB)


def _native_handle(wid: int):
    """Wrap a native window handle (HWND / NSView*) in a PyCapsule, the type
    the OCP bindings expect for ``WNT_Window`` and ``Cocoa_Window``."""
    import ctypes

    new_capsule = ctypes.pythonapi.PyCapsule_New
    new_capsule.restype = ctypes.py_object
    new_capsule.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return new_capsule(ctypes.c_void_p(int(wid)), None, None)


def _make_window(display, wid: int):
    if sys.platform.startswith("linux"):
        from OCP.Xw import Xw_Window

        return Xw_Window(display, wid)
    if sys.platform == "win32":
        from OCP.WNT import WNT_Window

        return WNT_Window(_native_handle(wid))
    if sys.platform == "darwin":
        from OCP.Cocoa import Cocoa_Window

        return Cocoa_Window(_native_handle(wid))
    raise RuntimeError(f"Unsupported platform {sys.platform}")


class OccViewer(QWidget):
    selectionChanged = Signal(list)  # [(node_id, sub_shape_or_None), ...]
    initialized = Signal()
    failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_PaintOnScreen)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(200, 200)
        self._display = Aspect_DisplayConnection()
        self._driver = OpenGl_GraphicDriver(self._display, False)
        self.viewer = V3d_Viewer(self._driver)
        self.viewer.SetDefaultLights()
        self.viewer.SetLightOn()
        self.context = AIS_InteractiveContext(self.viewer)
        self.context.SetDisplayMode(1, True)  # shaded
        self.context.SetAutomaticHilight(True)
        self.view = self.viewer.CreateView()
        self._window = None
        self._ready = False
        self.init_error = ""
        self.init_stage = ""
        self.document: Document | None = None
        self.ais_by_node: dict[str, AIS_Shape] = {}
        self.node_by_ais: dict[int, str] = {}
        self._hidden: set[str] = set()
        self._selection_mode = "component"
        self._display_mode = "shaded_edges"
        self._clip_planes: list[Graphic3d_ClipPlane] = []
        self._explode = 0.0
        self._drag_start: QPoint | None = None
        self._drag_button = None
        self._rubber = QRubberBand(QRubberBand.Rectangle, self)
        self.view_cube: AIS_ViewCube | None = None

    # --- Qt plumbing --------------------------------------------------------
    def paintEngine(self):  # noqa: N802 - Qt API
        return None

    def _dpr(self) -> float:
        return self.devicePixelRatioF()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._ready or self.init_error:
            return
        try:
            self._init_native_view()
        except Exception as exc:  # keep the application usable without 3D
            self.init_error = f"[{self.init_stage}] {type(exc).__name__}: {exc}"
            log.error("3D viewer could not be initialised: %s", self.init_error)
            self.failed.emit(self.init_error)

    def _init_native_view(self) -> None:
        self.init_stage = "native window"
        self._window = _make_window(self._display, int(self.winId()))
        self.init_stage = "OpenGL view"
        self.view.SetWindow(self._window)
        if not self._window.IsMapped():
            self._window.Map()
        self.set_background(getattr(self, "_theme", "light"))
        self.view.TriedronDisplay(Aspect_TOTP_LEFT_LOWER, _color((0.1, 0.1, 0.1)), 0.08)
        self.view.SetProj(V3d_XnegYnegZpos)
        self._init_view_cube()
        self._ready = True
        self.initialized.emit()
        if self.document is not None:
            self.show_document(self.document)

    def _init_view_cube(self) -> None:
        cube = AIS_ViewCube()
        cube.SetSize(55)
        cube.SetBoxColor(_color((0.85, 0.85, 0.9)))
        cube.SetTransformPersistence(Graphic3d_TransformPers(
            Graphic3d_TMF_TriedronPers, Aspect_TOTP_RIGHT_UPPER, Graphic3d_Vec2i(90, 90)))
        self.context.Display(cube, False)
        self.view_cube = cube

    def _redraw(self) -> None:
        if self._ready:
            self.view.Redraw()

    def set_background(self, theme: str) -> None:
        self._theme = theme
        if not self._window:
            return
        top, bottom = (((0.30, 0.32, 0.36), (0.12, 0.13, 0.15)) if theme == "dark"
                       else ((0.85, 0.88, 0.93), (0.55, 0.6, 0.68)))
        self.view.SetBgGradientColors(_color(top), _color(bottom), Aspect_GFM_VER, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._ready:
            self._redraw()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._ready:
            self.view.MustBeResized()

    def sizeHint(self) -> QSize:
        return QSize(900, 650)

    # --- document display -------------------------------------------------------
    def show_document(self, doc: Document, fit: bool = True) -> None:
        self.document = doc
        if not self._ready:
            return
        for ais in self.ais_by_node.values():
            self.context.Remove(ais, False)
        self.ais_by_node.clear()
        self.node_by_ais.clear()
        for iv in doc.instances():
            ais = AIS_Shape(iv.world_shape)
            color = iv.node.color or iv.definition.color or (0.7, 0.72, 0.75)
            ais.SetColor(_color(color))
            transparency = iv.node.metadata.get("transparency")
            if transparency:
                ais.SetTransparency(float(transparency))
            self.ais_by_node[iv.node.id] = ais
            self.node_by_ais[id(ais)] = iv.node.id
            visible = iv.node.visible and iv.node.id not in self._hidden and all(
                doc.node(p).visible for p in iv.path)
            if visible:
                self.context.Display(ais, False)
        self._apply_display_mode()
        self._apply_selection_mode()
        self._apply_explode()
        if fit:
            self.fit_all()
        self._redraw()

    def refresh(self) -> None:
        if self.document is not None:
            self.show_document(self.document, fit=False)

    # --- display styles ----------------------------------------------------------
    def set_display_mode(self, mode: str) -> None:
        if mode not in ("shaded", "wireframe", "shaded_edges"):
            raise ValueError(mode)
        self._display_mode = mode
        self._apply_display_mode()
        self._redraw()

    def _apply_display_mode(self) -> None:
        for ais in self.ais_by_node.values():
            ais.Attributes().SetFaceBoundaryDraw(self._display_mode == "shaded_edges")
            self.context.SetDisplayMode(ais, 0 if self._display_mode == "wireframe" else 1, False)
            self.context.Redisplay(ais, False)

    def set_transparency(self, node_ids, value: float) -> None:
        for nid in node_ids:
            ais = self.ais_by_node.get(nid)
            if ais is not None:
                self.context.SetTransparency(ais, float(value), False)
        self._redraw()

    def set_color(self, node_ids, rgb) -> None:
        for nid in node_ids:
            ais = self.ais_by_node.get(nid)
            if ais is not None:
                self.context.SetColor(ais, _color(rgb), False)
        self._redraw()

    def set_projection(self, perspective: bool) -> None:
        cam = self.view.Camera()
        cam.SetProjectionType(Graphic3d_Camera.Projection_Perspective if perspective
                              else Graphic3d_Camera.Projection_Orthographic)
        self._redraw()

    # --- views -------------------------------------------------------------------
    def set_view(self, name: str) -> None:
        self.view.SetProj(VIEWS[name])
        self.fit_all()

    def fit_all(self) -> None:
        if self._ready:
            self.view.FitAll(0.05, False)
            self.view.ZFitAll()
            self._redraw()

    def zoom(self, factor: float) -> None:
        self.view.SetZoom(factor, True)

    # --- visibility ----------------------------------------------------------------
    def hide(self, node_ids) -> None:
        for nid in node_ids:
            self._hidden.add(nid)
            ais = self.ais_by_node.get(nid)
            if ais is not None:
                self.context.Erase(ais, False)
        self._redraw()

    def show_nodes(self, node_ids) -> None:
        for nid in node_ids:
            self._hidden.discard(nid)
            ais = self.ais_by_node.get(nid)
            if ais is not None:
                self.context.Display(ais, False)
        self._apply_selection_mode()
        self._redraw()

    def show_all(self) -> None:
        self.show_nodes(list(self.ais_by_node))

    def isolate(self, node_ids) -> None:
        keep = set(node_ids)
        self.hide([n for n in self.ais_by_node if n not in keep])
        self.show_nodes(list(keep))
        self.fit_all()

    # --- sections ------------------------------------------------------------------
    def add_section(self, origin, normal, capping: bool = True) -> Graphic3d_ClipPlane:
        plane = Graphic3d_ClipPlane(gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
        plane.SetCapping(capping)
        plane.SetCappingColor(_color((0.9, 0.3, 0.2)))
        plane.SetOn(True)
        self.view.AddClipPlane(plane)
        self._clip_planes.append(plane)
        self._redraw()
        return plane

    def add_axis_section(self, axis: str, offset: float | None = None) -> None:
        normals = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
        center = [0.0, 0.0, 0.0]
        if self.document is not None:
            from tcad.utils import occ

            shapes = [iv.world_shape for iv in self.document.instances()]
            if shapes:
                center = list(occ.bounding_box(occ.make_compound(shapes)).center)
        idx = "xyz".index(axis)
        if offset is not None:
            center[idx] = offset
        # OCCT clips the half-space *in front* of the plane normal: flip so the
        # +axis half is removed and the section faces the viewer.
        n = tuple(-v for v in normals[axis])
        self.add_section(tuple(center), n)

    def clear_sections(self) -> None:
        for p in self._clip_planes:
            self.view.RemoveClipPlane(p)
        self._clip_planes.clear()
        self._redraw()

    # --- exploded view (presentation only) --------------------------------------------
    def set_explode(self, factor: float) -> None:
        self._explode = max(0.0, factor)
        self._apply_explode()
        self._redraw()

    def _apply_explode(self) -> None:
        if self.document is None or not self.ais_by_node:
            return
        from tcad.utils import occ

        insts = {iv.node.id: iv for iv in self.document.instances()}
        shapes = [iv.world_shape for iv in insts.values()]
        if not shapes:
            return
        c0 = occ.bounding_box(occ.make_compound(shapes)).center
        for nid, ais in self.ais_by_node.items():
            t = gp_Trsf()
            if self._explode > 0 and nid in insts:
                bb = occ.bounding_box(insts[nid].world_shape)
                c = bb.center if bb else c0
                t.SetTranslation(gp_Vec(*(self._explode * (c[i] - c0[i]) for i in range(3))))
            self.context.SetLocation(ais, TopLoc_Location(t))

    # --- selection --------------------------------------------------------------------
    def set_selection_mode(self, mode: str) -> None:
        if mode not in SELECTION_MODES:
            raise ValueError(mode)
        self._selection_mode = mode
        self._apply_selection_mode()

    def _apply_selection_mode(self) -> None:
        mode = AIS_Shape.SelectionMode_s(SELECTION_MODES[self._selection_mode])
        for ais in self.ais_by_node.values():
            self.context.Deactivate(ais)
            self.context.Activate(ais, mode, False)

    def select_nodes(self, node_ids, emit: bool = False) -> None:
        """Highlight whole components (used to sync from the assembly tree)."""
        self.context.ClearSelected(False)
        for nid in node_ids:
            ais = self.ais_by_node.get(nid)
            if ais is not None and self.context.IsDisplayed(ais):
                self.context.AddOrRemoveSelected(ais, False)
        self.context.UpdateCurrentViewer()
        if emit:
            self.selectionChanged.emit(self.selected())

    def selected(self) -> list:
        out = []
        self.context.InitSelected()
        while self.context.MoreSelected():
            ais = self.context.SelectedInteractive()
            nid = self._node_for(ais)
            sub = self.context.SelectedShape() if self._selection_mode != "component" else None
            if nid is not None:
                out.append((nid, sub))
            self.context.NextSelected()
        return out

    def _node_for(self, ais) -> str | None:
        for nid, a in self.ais_by_node.items():
            if a is ais or (hasattr(ais, "IsEqual") and ais.IsEqual(a)) or a == ais:
                return nid
        return None

    # --- mouse ------------------------------------------------------------------------
    def _pt(self, pos) -> tuple[int, int]:
        r = self._dpr()
        return int(pos.x() * r), int(pos.y() * r)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self.setFocus()
        self._drag_start = e.position().toPoint()
        self._drag_button = e.button()
        x, y = self._pt(e.position())
        if e.button() == Qt.LeftButton and not (e.modifiers() & Qt.ShiftModifier and e.modifiers() & Qt.AltModifier):
            self.view.StartRotation(x, y)
        elif e.button() == Qt.RightButton:
            self._rubber.setGeometry(QRect(self._drag_start, QSize()))
            self._rubber.show()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        x, y = self._pt(e.position())
        if self._drag_start is None:
            self.context.MoveTo(x, y, self.view, True)
            return
        btn = self._drag_button
        if btn == Qt.LeftButton and not (e.modifiers() & Qt.ShiftModifier):
            self.view.Rotation(x, y)
        elif btn == Qt.MiddleButton or (btn == Qt.LeftButton and e.modifiers() & Qt.ShiftModifier):
            last = getattr(self, "_last_pan", None) or self._pt(self._drag_start)
            self.view.Pan(x - last[0], last[1] - y)
            self._last_pan = (x, y)
        elif btn == Qt.RightButton:
            self._rubber.setGeometry(QRect(self._drag_start, e.position().toPoint()).normalized())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        start = self._drag_start
        self._drag_start = None
        self._last_pan = None
        if start is None:
            return
        moved = (e.position().toPoint() - start).manhattanLength() > 4
        from OCP.AIS import AIS_SelectionScheme_Replace, AIS_SelectionScheme_XOR

        scheme = AIS_SelectionScheme_XOR if e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier) \
            else AIS_SelectionScheme_Replace
        if e.button() == Qt.RightButton and moved:
            self._rubber.hide()
            r = self._rubber.geometry()
            x0, y0 = self._pt(r.topLeft())
            x1, y1 = self._pt(r.bottomRight())
            self.context.SelectRectangle(Graphic3d_Vec2i(x0, y0), Graphic3d_Vec2i(x1, y1), self.view, scheme)
            self.context.UpdateCurrentViewer()
            self.selectionChanged.emit(self.selected())
        elif e.button() == Qt.RightButton:
            self._rubber.hide()
        elif e.button() == Qt.LeftButton and not moved:
            x, y = self._pt(e.position())
            self.context.MoveTo(x, y, self.view, True)
            if self._handle_view_cube_click():
                return
            self.context.SelectDetected(scheme)
            self.context.UpdateCurrentViewer()
            self.selectionChanged.emit(self.selected())

    def _handle_view_cube_click(self) -> bool:
        if not self.context.HasDetected() or self.view_cube is None:
            return False
        det = self.context.DetectedInteractive()
        if det is None or not (det is self.view_cube or det == self.view_cube):
            return False
        from OCP.AIS import AIS_ViewCubeOwner

        owner = AIS_ViewCubeOwner.DownCast_s(self.context.DetectedOwner()) if hasattr(
            AIS_ViewCubeOwner, "DownCast_s") else None
        if owner is not None:
            self.view.SetProj(owner.MainOrientation())
            self.fit_all()
            return True
        return False

    def wheelEvent(self, e) -> None:  # noqa: N802
        x, y = self._pt(e.position())
        delta = e.angleDelta().y()
        self.view.StartZoomAtPoint(x, y)
        self.view.ZoomAtPoint(x, y, x + int(delta / 8), y + int(delta / 8))

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self.context.ClearSelected(True)
            self.selectionChanged.emit([])
        else:
            super().keyPressEvent(e)

    # --- export image -------------------------------------------------------------
    def save_image(self, path: str) -> bool:
        if not self._ready:
            return False
        self._redraw()
        return bool(self.view.Dump(path))
