"""Synthetic demonstration models (exact B-Rep, mm).

* :func:`test_plate` – a plate with known features for unit tests.
* :func:`demo_assembly` – the electronics enclosure requested for the
  validation campaign: chassis, lid, PCB, CPU, FPGA, heat sink, fans,
  thermal pad, screws, bolts, nuts, washers, standoffs, fixing holes and
  ventilation openings.

All dimensions are synthetic and documented here; they do not represent
any real product.
"""

from __future__ import annotations

import math

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Pnt, gp_Vec

from tcad.core.model import Document
from tcad.geometry import operations as O
from tcad.geometry import primitives as P
from tcad.utils import occ

# ---------------------------------------------------------------------------
# building blocks
# ---------------------------------------------------------------------------


def hex_prism(across_flats: float, height: float, z0: float = 0.0):
    r = across_flats / math.sqrt(3)  # circumradius
    poly = BRepBuilderAPI_MakePolygon()
    for i in range(6):
        a = math.radians(60 * i + 30)
        poly.Add(gp_Pnt(r * math.cos(a), r * math.sin(a), z0))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape()


def socket_head_screw(d: float = 3.0, length: float = 8.0, head_d: float = 5.5, head_h: float = 3.0,
                      socket_af: float = 2.5):
    """ISO 4762-like socket head cap screw, axis +Z, head bottom at z=0,
    shank towards -Z. Thread not modelled."""
    head = P.cylinder(head_d / 2, head_h, (0, 0, 0))
    socket = hex_prism(socket_af, head_h * 0.6, head_h * 0.4 + 1e-3)
    head = O.cut(head, [socket])
    shank = P.cylinder(d / 2, length, (0, 0, -length))
    return O.fuse([head, shank])


def hex_bolt(d: float = 4.0, length: float = 16.0, af: float = 7.0, head_h: float = 2.8):
    head = hex_prism(af, head_h)
    shank = P.cylinder(d / 2, length, (0, 0, -length))
    return O.fuse([head, shank])


def hex_nut(d: float = 4.0, af: float = 7.0, m: float = 3.2):
    return O.cut(hex_prism(af, m), [P.cylinder(d / 2, m + 2, (0, 0, -1))])


def washer(d_in: float = 4.3, d_out: float = 9.0, t: float = 0.8):
    return O.cut(P.cylinder(d_out / 2, t), [P.cylinder(d_in / 2, t + 2, (0, 0, -1))])


def standoff(d_out: float = 6.0, d_in: float = 2.5, h: float = 7.0):
    return O.cut(P.cylinder(d_out / 2, h), [P.cylinder(d_in / 2, h + 2, (0, 0, -1))])


def translation(x=0.0, y=0.0, z=0.0) -> list[float]:
    return [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z]


def rotation_x(angle_deg: float, x=0.0, y=0.0, z=0.0) -> list[float]:
    c, s = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    return [1, 0, 0, x, 0, c, -s, y, 0, s, c, z]


# ---------------------------------------------------------------------------
# test plate
# ---------------------------------------------------------------------------

PLATE = {"size": (100.0, 60.0, 10.0), "through_d": 6.0, "blind_d": 4.0, "blind_depth": 5.0,
         "cbore_d": 10.0, "cbore_depth": 3.0, "cbore_hole_d": 5.5, "fillet_r": 3.0, "chamfer": 1.5}


def test_plate():
    """Plate 100x60x10 with: 1 through hole Ø6, 1 blind hole Ø4x5,
    1 counterbored hole Ø5.5/Ø10x3, R3 fillets on the 4 vertical edges and a
    1.5 mm chamfer on one top long edge."""
    sx, sy, sz = PLATE["size"]
    plate = P.box(sx, sy, sz)
    # fillets on the 4 vertical edges
    mk = BRepFilletAPI_MakeFillet(plate)
    for e in occ.edges(plate):
        bb = occ.bounding_box(e)
        if bb.size[2] > sz - 1e-6:
            mk.Add(PLATE["fillet_r"], e)
    plate = mk.Shape()
    # chamfer on the top edge at y=0
    ch = BRepFilletAPI_MakeChamfer(plate)
    for e in occ.edges(plate):
        bb = occ.bounding_box(e)
        if bb.size[0] > 50 and abs(bb.zmin - sz) < 1e-6 and abs(bb.ymax) < 1e-6:
            ch.Add(PLATE["chamfer"], e)
    plate = ch.Shape()
    tools = [
        P.cylinder(PLATE["through_d"] / 2, sz + 2, (25, 30, -1)),
        P.cylinder(PLATE["blind_d"] / 2, PLATE["blind_depth"] + 1, (50, 30, sz - PLATE["blind_depth"])),
        P.cylinder(PLATE["cbore_hole_d"] / 2, sz + 2, (75, 30, -1)),
        P.cylinder(PLATE["cbore_d"] / 2, PLATE["cbore_depth"] + 1, (75, 30, sz - PLATE["cbore_depth"])),
    ]
    return O.cut(plate, tools)


# ---------------------------------------------------------------------------
# demo electronics assembly
# ---------------------------------------------------------------------------

CHASSIS = {"size": (200.0, 150.0, 50.0), "wall": 2.0, "floor": 3.0}
LID_SCREW_POS = [(8, 8), (192, 8), (8, 142), (192, 142)]
PCB_ORIGIN = (20.0, 20.0, 10.0)
PCB_SIZE = (160.0, 110.0, 1.6)
PCB_SCREW_POS = [(5, 5), (155, 5), (5, 105), (155, 105)]  # relative to PCB
FAN_POS = [(50.0, 30.0), (150.0, 30.0)]  # x on front wall (y=0), z centre
BOLT_POS = [(60.0, 75.0), (140.0, 75.0)]


def _chassis():
    sx, sy, sz = CHASSIS["size"]
    w, fl = CHASSIS["wall"], CHASSIS["floor"]
    body = O.cut(P.box(sx, sy, sz), [P.box(sx - 2 * w, sy - 2 * w, sz, (w, w, fl))])
    bosses = [P.cylinder(5, sz - fl, (x, y, fl)) for x, y in LID_SCREW_POS]
    body = O.fuse([body] + bosses, unify=False)
    tools = []
    # blind tapped-hole bores for lid screws (Ø3 x 10)
    tools += [P.cylinder(1.5, 11, (x, y, sz - 10)) for x, y in LID_SCREW_POS]
    # PCB standoff screw holes through the floor (Ø3.4)
    tools += [P.cylinder(1.7, fl + 2, (PCB_ORIGIN[0] + x, PCB_ORIGIN[1] + y, -1)) for x, y in PCB_SCREW_POS]
    # bolt holes through floor (Ø4.5)
    tools += [P.cylinder(2.25, fl + 2, (x, y, -1)) for x, y in BOLT_POS]
    # fan openings on the front wall (Ø36)
    tools += [P.cylinder(18, w + 2, (x, -1, z), (0, 1, 0)) for x, z in FAN_POS]
    # ventilation slots on the rear wall: 8 slots 4 x 25
    tools += [P.box(4, w + 2, 25, (40 + i * 16, sy - w - 1, 12)) for i in range(8)]
    return O.cut(body, tools)


def _lid():
    sx, sy, _ = CHASSIS["size"]
    lid = P.box(sx, sy, 2)
    tools = [P.cylinder(1.7, 4, (x, y, -1)) for x, y in LID_SCREW_POS]
    tools += [P.box(30, 3, 4, (85, 30 + i * 10, -1)) for i in range(10)]  # vent grille
    return O.cut(lid, tools)


def _pcb():
    sx, sy, sz = PCB_SIZE
    return O.cut(P.box(sx, sy, sz), [P.cylinder(1.6, sz + 2, (x, y, -1)) for x, y in PCB_SCREW_POS])


def _heatsink():
    base = P.box(50, 50, 4)
    fins = [P.box(1.5, 50, 20, (1 + i * 5.3, 0, 4)) for i in range(10)]
    hs = O.fuse([base] + fins)
    mk = BRepFilletAPI_MakeFillet(hs)
    for e in occ.edges(hs):
        bb = occ.bounding_box(e)
        if bb.size[2] > 3.9 and bb.zmax <= 4 + 1e-6 and bb.size[0] < 1e-6 and bb.size[1] < 1e-6:
            if (abs(bb.xmin) < 1e-6 or abs(bb.xmin - 50) < 1e-6) and (abs(bb.ymin) < 1e-6 or abs(bb.ymin - 50) < 1e-6):
                mk.Add(2.0, e)
    try:
        filleted = mk.Shape()
        if occ.is_valid(filleted):
            hs = filleted
    except Exception:  # keep sharp edges if OCCT cannot fillet
        pass
    return hs


def _fan():
    frame = P.box(40, 10, 40, (-20, 0, -20))
    frame = O.cut(frame, [P.cylinder(18, 12, (0, -1, 0), (0, 1, 0))] +
                  [P.cylinder(1.6, 12, (sx * 16, -1, sz * 16), (0, 1, 0)) for sx in (-1, 1) for sz in (-1, 1)])
    hub = P.cylinder(10, 10, (0, 0, 0), (0, 1, 0))
    # four struts connect the hub to the frame (one connected solid)
    struts = [P.box(10, 2, 2, (9, 4, -1)), P.box(10, 2, 2, (-19, 4, -1)),
              P.box(2, 2, 10, (-1, 4, 9)), P.box(2, 2, 10, (-1, 4, -19))]
    return O.fuse([frame, hub] + struts, unify=False)


def demo_assembly() -> Document:
    doc = Document("Demo_Electronics_Enclosure")
    root = doc.root
    sx, sy, sz = CHASSIS["size"]

    enclosure = doc.add_assembly("Enclosure", root)
    doc.add_part("Chassis", _chassis(), enclosure, color=(0.7, 0.7, 0.72), part_number="TCS-CH-001")
    doc.add_part("Lid", _lid(), enclosure, translation(0, 0, sz), color=(0.6, 0.6, 0.65), part_number="TCS-LD-001")

    board = doc.add_assembly("PCB_Assembly", root, translation(*PCB_ORIGIN))
    doc.add_part("PCB", _pcb(), board, color=(0.0, 0.45, 0.15), part_number="TCS-PCB-001")
    top = PCB_SIZE[2]
    doc.add_part("CPU", P.box(35, 35, 3), board, translation(30, 37.5, top), color=(0.15, 0.15, 0.15),
                 part_number="CPU-X35")
    doc.add_part("FPGA", P.box(27, 27, 2.5), board, translation(100, 41.5, top), color=(0.2, 0.2, 0.25),
                 part_number="FPGA-27")
    doc.add_part("Thermal_Pad", P.box(35, 35, 0.5), board, translation(30, 37.5, top + 3),
                 color=(0.9, 0.5, 0.6), part_number="TIM-PAD-05")
    doc.add_part("Heatsink", _heatsink(), board, translation(22.5, 30, top + 3.5), color=(0.8, 0.8, 0.85),
                 part_number="HS-50-AL")

    fans = doc.add_assembly("Fans", root)
    fan_def = doc.add_definition("Fan_40x40x10", _fan(), color=(0.1, 0.1, 0.1), part_number="FAN-4010")
    for i, (x, z) in enumerate(FAN_POS, 1):
        doc.add_instance(fans, fan_def, f"Fan_{i}", translation(x, CHASSIS["wall"], z))

    hw = doc.add_assembly("Hardware", root)
    screw = doc.add_definition("ISO 4762 M3x8 Socket Head Screw", socket_head_screw(3.0, 8.0),
                               color=(0.3, 0.3, 0.3), part_number="ISO4762-M3x8")
    for i, (x, y) in enumerate(LID_SCREW_POS, 1):
        doc.add_instance(hw, screw, f"Lid_Screw_{i}", translation(x, y, sz + 2))
    standoff_def = doc.add_definition("Spacer M3 6x7", standoff(6.0, 3.0, 7.0), color=(0.75, 0.6, 0.2),
                                      part_number="SPACER-M3-7")
    pcb_screw = doc.add_definition("ISO 4762 M3x12 Socket Head Screw", socket_head_screw(3.0, 12.0),
                                   color=(0.3, 0.3, 0.3), part_number="ISO4762-M3x12")
    for i, (x, y) in enumerate(PCB_SCREW_POS, 1):
        gx, gy = PCB_ORIGIN[0] + x, PCB_ORIGIN[1] + y
        doc.add_instance(hw, standoff_def, f"Standoff_{i}", translation(gx, gy, CHASSIS["floor"]))
        doc.add_instance(hw, pcb_screw, f"PCB_Screw_{i}", translation(gx, gy, PCB_ORIGIN[2] + PCB_SIZE[2]))
    bolt = doc.add_definition("ISO 4017 M4x16 Hex Bolt", hex_bolt(4.0, 16.0), color=(0.35, 0.35, 0.35),
                              part_number="ISO4017-M4x16")
    wsh = doc.add_definition("ISO 7089 Washer M4", washer(4.3, 9.0, 0.8), color=(0.6, 0.6, 0.6),
                             part_number="ISO7089-4")
    nut = doc.add_definition("ISO 4032 Hex Nut M4", hex_nut(4.0, 7.0, 3.2), color=(0.35, 0.35, 0.35),
                             part_number="ISO4032-M4")
    fl = CHASSIS["floor"]
    for i, (x, y) in enumerate(BOLT_POS, 1):
        doc.add_instance(hw, wsh, f"Washer_Top_{i}", translation(x, y, fl))
        doc.add_instance(hw, bolt, f"Bolt_{i}", translation(x, y, fl + 0.8))
        doc.add_instance(hw, wsh, f"Washer_Bottom_{i}", translation(x, y, -0.8))
        doc.add_instance(hw, nut, f"Nut_{i}", translation(x, y, -0.8 - 3.2))
    return doc
