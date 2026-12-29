"""Coloured 3D models of parts that KiCad has no model for (`cad` container).

    from boardkit import part_models as pm

    pm.save(folder / "XIAO_ESP32C6.step", pm.xiao_esp32c6(socket_height=5.0))
    pm.save(folder / "Sensor.step", [(pm.block(3, 3, 1), pm.CHARCOAL)])

A model is a list of (solid, colour). It stands centred on z = 0, the board's surface; y points up, against KiCad's.
Keep the STEP files in the project's library: its layouts refer to them, and part heights are measured on them.
Models of parts that several projects use belong here, others in the project.
"""

from pathlib import Path

import cadquery as cq

Part = tuple[cq.Workplane, cq.Color]

# Linear values: raytraced they look right, although viewers without colour management show them dark
CHARCOAL = cq.Color(0.11, 0.11, 0.13)
LABEL = cq.Color(0.22, 0.22, 0.25)
BLACK = cq.Color(0.06, 0.06, 0.08)
BLACK_BOARD = cq.Color(0.025, 0.025, 0.03)
SILVER = cq.Color(0.46, 0.48, 0.52)
ALUMINIUM = cq.Color(0.56, 0.58, 0.62)
SHIELD = cq.Color(0.50, 0.51, 0.54)
GOLD = cq.Color(0.75, 0.60, 0.18)
COPPER = cq.Color(0.55, 0.26, 0.10)
IVORY = cq.Color(0.76, 0.74, 0.68)
WHITE = cq.Color(0.82, 0.82, 0.84)
LED_LENS = cq.Color(0.68, 0.72, 0.65)
GREEN_TERMINAL = cq.Color(0.08, 0.46, 0.20)
GREEN_FUSE = cq.Color(0.08, 0.30, 0.15)
ORANGE = cq.Color(0.88, 0.36, 0.06)
BLUE = cq.Color(0.05, 0.12, 0.42)


def save(path: Path, parts: list[Part]) -> None:
    assembly = cq.Assembly()
    for index, (solid, colour) in enumerate(parts):
        assembly.add(solid, name=f"p{index}", color=colour)
    assembly.export(str(path), exportType="STEP")


def block(w: float, d: float, h: float, at: tuple[float, float, float] = (0, 0, 0)) -> cq.Workplane:
    """A box centred on `at`, standing on its z."""
    return cq.Workplane("XY").box(w, d, h, centered=(True, True, False)).translate(at)


def merged(solids: list[cq.Workplane]) -> cq.Workplane:
    """Solids of one colour as one part."""
    return cq.Workplane("XY").newObject([cq.Compound.makeCompound([s.val() for s in solids])])


def xiao_esp32c6(socket_height: float) -> list[Part]:
    """XIAO ESP32C6 on its pin header and sockets; z = 0 is the underside of its own board.

    Board 1.2 thick, shield 2.1 and 4.5 overall are caliper measurements
    (github.com/saudadez21/seeed-xiao-esp32c6-cad); the USB-C receptacle is the
    8.9 x 7.3 x 3.2 MTCONN UBF31-0171 of Seeed's own KiCad project."""
    header = 2.5
    board_h, overall, overhang = 1.2, 4.5, 1.37
    w, d = 17.8, 21.0
    pin_y = [2.54 * k for k in range(-3, 4)]

    board = block(w, d, board_h).edges("|Z").fillet(1.8)
    pads = [block(2.0, 1.7, 0.04, (side * (w / 2 - 1.0), y, z)) for side in (-1, 1) for y in pin_y for z in (-0.04, board_h)]
    edges = [block(0.04, 1.7, board_h, (side * (w / 2 + 0.02), y, 0)) for side in (-1, 1) for y in pin_y]
    shield = block(10.5, 12.65, 2.1, (0, -3.0, board_h)).faces(">Z").edges().fillet(0.3)

    shell_w, shell_d, shell_h = 8.9, 7.3, overall - board_h
    front = d / 2 + overhang
    opening = block(shell_w - 0.6, 6.2, shell_h - 0.6, (0, front - 3.1, board_h + 0.3)).edges("|Y").fillet(0.9)
    usb = block(shell_w, shell_d, shell_h, (0, front - shell_d / 2, board_h)).edges("|Y").fillet(1.2).cut(opening)
    tongue = block(6.7, 4.5, 0.7, (0, front - 0.8 - 2.25 - 0.6, board_h + shell_h / 2 - 0.35))
    buttons = [block(2.0, 2.6, 0.6, (x, 7.6, board_h)) for x in (-6.0, 6.0)]
    plungers = [block(0.9, 1.2, 0.25, (x, 7.6, board_h + 0.6)) for x in (-6.0, 6.0)]
    antenna = block(7.0, 1.6, 0.03, (0, -d / 2 + 0.7 + 0.1, board_h))

    strip = header + socket_height
    plastic = [block(2.5, 17.8, h, (x, 0, z)) for x in (-7.62, 7.62)
               for h, z in ((header - 0.05, -header + 0.05), (socket_height, -strip))]
    pins = [block(0.64, 0.64, board_h + 0.8, (x, y, 0)) for x in (-7.62, 7.62) for y in pin_y]
    return [(board, BLACK_BOARD), (merged([*pads, *edges, *pins, antenna]), GOLD), (merged([shield, *plungers]), SHIELD),
            (usb, ALUMINIUM), (merged([tongue, *plastic, *buttons]), BLACK)]


def ws2812b_mini_v6() -> list[Part]:
    """3.5 x 3.5 x 1.9 body with its 0.8 chamfer at pin 3: KiCad (+1.75, +1.75), here (+1.75, -1.75)."""
    half, cut = 1.75, 0.8
    corner = cq.Workplane("XY").moveTo(half - cut, -half).lineTo(half, -half).lineTo(half, -half + cut).close().extrude(1.9)
    lens = cq.Workplane("XY").circle(1.25).extrude(0.02).translate((0, 0, 1.9))
    return [(block(2 * half, 2 * half, 1.9).cut(corner), WHITE), (lens, LED_LENS)]


def fuse_1812() -> list[Part]:
    w, d, h = 4.5, 3.2, 1.2
    caps = [block(0.8, d + 0.04, h + 0.04, (side * (w / 2 - 0.4), 0, 0)) for side in (-1, 1)]
    return [(block(w, d, h), GREEN_FUSE), *((cap, SILVER) for cap in caps)]


def fpc_connector(w: float, d: float, h: float) -> list[Part]:
    latch = block(w * 0.84, d * 0.45, 0.35, (0, -d * 0.15, h - 0.35))
    return [(block(w, d, h - 0.35), IVORY), (latch, CHARCOAL)]


def screw_terminal(poles: int, pitch: float, size: tuple[float, float, float], screw_d: float) -> list[Part]:
    """Terminal block with wire entries in the front (-y) and slotted screws in the top."""
    w, d, h = size
    axes = [pitch * (k - (poles - 1) / 2) for k in range(poles)]
    entry_w, entry_h = pitch * 0.68, h * 0.42
    body = block(w, d, h).edges(">Z and <Y").chamfer(1.2)
    metal = []
    for x in axes:
        body = body.cut(block(entry_w, 3.0, entry_h, (x, -d / 2 + 1.5, 0.8)))
        body = body.cut(cq.Workplane("XY").circle(screw_d / 2 + 0.2).extrude(1.2).translate((x, 0, h - 1.2)))
        screw = cq.Workplane("XY").circle(screw_d / 2).extrude(0.8).translate((x, 0, h - 1.2))
        metal += [screw.cut(block(screw_d, 0.45, 0.4, (x, 0, h - 0.7))), block(entry_w, 0.4, entry_h, (x, -d / 2 + 2.6, 0.8))]
    return [(body, GREEN_TERMINAL), (merged(metal), SILVER)]
