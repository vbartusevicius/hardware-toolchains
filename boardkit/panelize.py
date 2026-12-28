"""One breakaway mouse-bite panel with every board of the variant, inside a closed 5 mm frame.

Writes hardware/releases/<release>/panel/ with the same files as a single board, plus panel_support.json (how far the
farthest edge of each board is from a tab). Every slot is 2 mm. Tabs keep 0.3 mm from copper and 1 mm from courtyards.

Spec, `tooling.panel` (optional):
    ref_offsets: {ui: 100}      added to a board's reference numbers, so designators stay R101, C101, ...
    align: bottom               boards stand in a row; which edge they share: bottom (default) or top
    separate: [rain_ring]       boards ordered on their own
    rotate: {dome: 90}          degrees counter-clockwise, before placing
    clip_silkscreen: true       cut outline artwork and hide references that touch pads or other silkscreen
    tidy_references: true       enlarge silkscreen text to the board minimum and hide references that clash
A row of boards gets its tabs by itself. Other arrangements are declared:
    frame: [124, 97.5]          outer size, mm
    positions: {main: [85, 7]}  top-left corner of each board's outline
    tabs:                       `between` is measured along the edge; `to` is a board or `frame`
      - {board: main, side: top, to: frame, between: [85, 117], count: 2}
      - {board: dome, round: {left: frame, right: power}}      a round board, held at its left and right
"""

from __future__ import annotations

import itertools
import json
import math
import re
import shutil
from pathlib import Path

import pcbnew

from boardkit import fab_outputs, jlc_parts, project, silk
from boardkit.project import run

SLOT_W = 2.0  # mm routing slot between adjacent boards
RAIL_W = 5.0  # mm breakaway rail width
TAB_H = 5.0  # mm width of each mouse-bite tab along the board edge
HOLE_DIA = 0.6  # mm NPTH mouse-bite drill diameter
HOLE_PITCH = 0.95  # mm, leaving 0.35 mm edge to edge between holes
HOLE_Y_OFFS = tuple(i * HOLE_PITCH for i in (-2, -1, 0, 1, 2))  # 5 holes per tab edge
MIN_PANEL = 70.0  # mm minimum panel width JLCPCB assembles

PLAN = project.SPEC.get("tooling", {}).get("panel", {})
BOARD_REF_OFFSET = PLAN.get("ref_offsets", {})
SEPARATE_BOARDS = tuple(PLAN.get("separate", ()))
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def offset_ref(board_name: str, ref: str) -> str:
    off = BOARD_REF_OFFSET.get(board_name, 0)
    if off == 0:
        return ref
    m = re.match(r"^([A-Za-z]+)(\d+)$", ref)
    if not m:
        return f"{board_name.upper()}_{ref}"
    return f"{m.group(1)}{int(m.group(2)) + off}"


def add_edge_line(pcb: pcbnew.BOARD, x0: float, y0: float, x1: float, y1: float) -> None:
    if abs(x0 - x1) < 1e-4 and abs(y0 - y1) < 1e-4:
        return
    seg = pcbnew.PCB_SHAPE(pcb)
    seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
    seg.SetLayer(pcbnew.Edge_Cuts)
    seg.SetWidth(pcbnew.FromMM(0.1))
    seg.SetStart(pcbnew.VECTOR2I_MM(x0, y0))
    seg.SetEnd(pcbnew.VECTOR2I_MM(x1, y1))
    pcb.Add(seg)


def add_mouse_bite_holes(pcb: pcbnew.BOARD, coords: list[tuple[float, float]]) -> None:
    """Place mouse-bite NPTH holes as individual local DNP/Excluded footprints."""
    for idx, (x_mm, y_mm) in enumerate(coords, start=1):
        fp = pcbnew.FOOTPRINT(pcb)
        fp.SetReference(f"MB{idx}")
        fp.SetValue("DNP")
        fp.Reference().SetVisible(False)
        fp.Value().SetVisible(False)
        fp.SetDNP(True)
        fp.SetExcludedFromBOM(True)
        fp.SetExcludedFromPosFiles(True)
        pad = pcbnew.PAD(fp)
        pad.SetNumber("1")
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
        pad.SetSize(pcbnew.VECTOR2I_MM(HOLE_DIA, HOLE_DIA))
        pad.SetDrillSize(pcbnew.VECTOR2I_MM(HOLE_DIA, HOLE_DIA))
        pad.SetLayerSet(pad.UnplatedHoleMask())
        fp.Add(pad)
        fp.SetPosition(pcbnew.VECTOR2I_MM(x_mm, y_mm))
        pcb.Add(fp)


def board_edge_bounds(brd: pcbnew.BOARD) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for d in brd.GetDrawings():
        if d.GetLayer() == pcbnew.Edge_Cuts and isinstance(d, pcbnew.PCB_SHAPE):
            xs.extend((round(pcbnew.ToMM(d.GetStart().x), 4), round(pcbnew.ToMM(d.GetEnd().x), 4)))
            ys.extend((round(pcbnew.ToMM(d.GetStart().y), 4), round(pcbnew.ToMM(d.GetEnd().y), 4)))
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return x0, y0, x1 - x0, y1 - y0


def box_distance(box: tuple[float, float, float, float], x: float, y: float) -> float:
    x0, y0, x1, y1 = box
    dx = max(x0 - x, x - x1, 0.0)
    dy = max(y0 - y, y - y1, 0.0)
    return (dx * dx + dy * dy) ** 0.5


def part_boxes(pcb: pcbnew.BOARD, ignore_refs: set[str] | None = None) -> list[tuple[float, float, float, float]]:
    """SMT footprint courtyard extents, falling back to pads plus 0.3 mm body overhang."""
    out = []
    ignore_refs = ignore_refs or set()
    for fp in pcb.GetFootprints():
        if (
            fp.GetReference() in ignore_refs
            or fp.GetReference().startswith(("MB", "TOOLING", "FID_"))
            or fp.GetReference() == "MOUSE_BITES"
        ):
            continue
        fp.BuildCourtyardCaches()
        bbs = []
        for side in (0, 1):
            courtyard = fp.GetCachedCourtyard(side)
            if courtyard.OutlineCount():
                bbs.append(courtyard.BBox())
        if not bbs:
            pads = list(fp.Pads())
            if not pads:
                continue
            bbs = [p.GetBoundingBox() for p in pads]
            out.append(
                (
                    min(pcbnew.ToMM(b.GetLeft()) for b in bbs) - 0.3,
                    min(pcbnew.ToMM(b.GetTop()) for b in bbs) - 0.3,
                    max(pcbnew.ToMM(b.GetRight()) for b in bbs) + 0.3,
                    max(pcbnew.ToMM(b.GetBottom()) for b in bbs) + 0.3,
                )
            )
        else:
            out.append(
                (
                    min(pcbnew.ToMM(b.GetLeft()) for b in bbs),
                    min(pcbnew.ToMM(b.GetTop()) for b in bbs),
                    max(pcbnew.ToMM(b.GetRight()) for b in bbs),
                    max(pcbnew.ToMM(b.GetBottom()) for b in bbs),
                )
            )
    return out


def copper_boxes(pcb: pcbnew.BOARD) -> list[tuple[float, float, float, float]]:
    """Axis-aligned bounds of non-zone copper. Zone copper is cleared by rule areas and refilling."""
    boxes = []
    for fp in pcb.GetFootprints():
        for pad in fp.Pads():
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                continue
            b = pad.GetBoundingBox()
            boxes.append(
                (pcbnew.ToMM(b.GetLeft()), pcbnew.ToMM(b.GetTop()), pcbnew.ToMM(b.GetRight()), pcbnew.ToMM(b.GetBottom()))
            )
    for item in pcb.GetTracks():
        b = item.GetBoundingBox()
        boxes.append(
            (pcbnew.ToMM(b.GetLeft()), pcbnew.ToMM(b.GetTop()), pcbnew.ToMM(b.GetRight()), pcbnew.ToMM(b.GetBottom()))
        )
    return boxes


def clear_of_copper(boxes, holes: list[tuple[float, float]]) -> bool:
    """Hole edge to non-zone copper at least 0.3 mm (centre distance >= radius + 0.3)."""
    need = HOLE_DIA / 2 + 0.3
    return all(box_distance(b, x, y) >= need for x, y in holes for b in boxes)


def clear_of_part_courtyards(boxes, holes: list[tuple[float, float]]) -> bool:
    """Hole edge to footprint courtyard at least 1.0 mm."""
    need = HOLE_DIA / 2 + 1.0
    return all(box_distance(b, x, y) >= need for x, y in holes for b in boxes)


def add_npth(pcb: pcbnew.BOARD, ref: str, x: float, y: float, dia: float) -> None:
    fp = pcbnew.FOOTPRINT(pcb)
    fp.SetReference(ref)
    fp.SetValue("DNP")
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    fp.SetDNP(True)
    fp.SetExcludedFromBOM(True)
    fp.SetExcludedFromPosFiles(True)
    pad = pcbnew.PAD(fp)
    pad.SetNumber("1")
    pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
    pad.SetSize(pcbnew.VECTOR2I_MM(dia, dia))
    pad.SetDrillSize(pcbnew.VECTOR2I_MM(dia, dia))
    pad.SetLayerSet(pad.UnplatedHoleMask())
    fp.Add(pad)
    fp.SetPosition(pcbnew.VECTOR2I_MM(x, y))
    pcb.Add(fp)


def add_fiducial(pcb: pcbnew.BOARD, ref: str, x: float, y: float, bottom: bool) -> None:
    fp = pcbnew.FOOTPRINT(pcb)
    fp.SetReference(ref)
    fp.SetValue("FIDUCIAL")
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    fp.SetDNP(True)
    fp.SetExcludedFromBOM(True)
    fp.SetExcludedFromPosFiles(True)
    pad = pcbnew.PAD(fp)
    pad.SetNumber("1")
    pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    pad.SetSize(pcbnew.VECTOR2I_MM(1.0, 1.0))
    pad.SetLocalSolderMaskMargin(pcbnew.FromMM(0.5))
    layers = pcbnew.LSET()
    layers.AddLayer(pcbnew.B_Cu if bottom else pcbnew.F_Cu)
    layers.AddLayer(pcbnew.B_Mask if bottom else pcbnew.F_Mask)
    pad.SetLayerSet(layers)
    fp.Add(pad)
    fp.SetPosition(pcbnew.VECTOR2I_MM(x, y))
    pcb.Add(fp)


def strip_hand_fit_courtyards(pcb: pcbnew.BOARD, refs: set[str]) -> None:
    """Remove courtyard-only graphics from post-separation hand-fit parts in the panel copy."""
    for fp in pcb.GetFootprints():
        if fp.GetReference() not in refs:
            continue
        for item in list(fp.GraphicalItems()):
            if item.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
                fp.Remove(item)
        fp.BuildCourtyardCaches()


def add_closed_frame_contour(
    pcb: pcbnew.BOARD,
    left_outer: float,
    left_inner: float,
    right_inner: float,
    right_outer: float,
    top_outer: float,
    top_inner: float,
    bottom_inner: float,
    bottom_outer: float,
    endcap: float = 0.0,
) -> None:
    """Closed rectangular 5 mm frame, optionally with small end extensions on the crossbars."""
    if endcap:
        pts = [
            (left_outer - endcap, top_outer),
            (right_outer + endcap, top_outer),
            (right_outer + endcap, top_inner),
            (right_outer, top_inner),
            (right_outer, bottom_inner),
            (right_outer + endcap, bottom_inner),
            (right_outer + endcap, bottom_outer),
            (left_outer - endcap, bottom_outer),
            (left_outer - endcap, bottom_inner),
            (left_outer, bottom_inner),
            (left_outer, top_inner),
            (left_outer - endcap, top_inner),
        ]
        for i, (x0, y0) in enumerate(pts):
            x1, y1 = pts[(i + 1) % len(pts)]
            add_edge_line(pcb, x0, y0, x1, y1)
    else:
        add_edge_line(pcb, left_outer, top_outer, right_outer, top_outer)
        add_edge_line(pcb, right_outer, top_outer, right_outer, bottom_outer)
        add_edge_line(pcb, right_outer, bottom_outer, left_outer, bottom_outer)
        add_edge_line(pcb, left_outer, bottom_outer, left_outer, top_outer)
    add_edge_line(pcb, left_inner, top_inner, right_inner, top_inner)
    add_edge_line(pcb, right_inner, top_inner, right_inner, bottom_inner)
    add_edge_line(pcb, right_inner, bottom_inner, left_inner, bottom_inner)
    add_edge_line(pcb, left_inner, bottom_inner, left_inner, top_inner)


def add_panel_features(pcb: pcbnew.BOARD, x0: float, y0: float, x1: float, y1: float, bottom_smt: bool) -> None:
    """Three non-symmetric fiducials per assembled side and four 2 mm tooling holes."""
    h = y1 - y0
    positions = [
        (x0 + 3.85, y0 + 0.22 * h),
        (x0 + 3.85, y0 + 0.78 * h),
        (x1 - 3.85, y0 + 0.50 * h),
    ]
    for side in sorted({False, bottom_smt}):
        suffix = "B" if side else "F"
        for i, (x, y) in enumerate(positions, 1):
            add_fiducial(pcb, f"FID_{suffix}{i}", x, y, side)
    for i, (x, y) in enumerate(
        (
            (x0 + RAIL_W / 2, y0 + 5.0),
            (x1 - RAIL_W / 2, y0 + 5.0),
            (x0 + RAIL_W / 2, y1 - 5.0),
            (x1 - RAIL_W / 2, y1 - 5.0),
        ),
        1,
    ):
        add_npth(pcb, f"TOOLING{i}", x, y, 2.0)


# Straight edges. `horizontal` edges lie on y = coord and run along x, the others on x = coord and run along y.


def edge_segments(pcb: pcbnew.BOARD, horizontal: bool, coord: float, lo: float = -1e6, hi: float = 1e6) -> list:
    """Edge.Cuts segments on `coord` that overlap [lo, hi]: (item, from, to)."""
    out = []
    for d in pcb.GetDrawings():
        if d.GetLayer() != pcbnew.Edge_Cuts or not isinstance(d, pcbnew.PCB_SHAPE) or d.GetShape() != pcbnew.SHAPE_T_SEGMENT:
            continue
        s, e = ((pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)) for p in (d.GetStart(), d.GetEnd()))
        across, along = (1, 0) if horizontal else (0, 1)
        if abs(s[across] - coord) < 0.08 and abs(e[across] - coord) < 0.08:
            a, b = sorted((s[along], e[along]))
            if b > lo - 0.2 and a < hi + 0.2:
                out.append((d, round(a, 4), round(b, 4)))
    return out


def edge_ranges(pcb: pcbnew.BOARD, horizontal: bool, coord: float) -> list[tuple[float, float]]:
    return sorted((a, b) for _d, a, b in edge_segments(pcb, horizontal, coord))


def covered(ranges: list[tuple[float, float]], lo: float, hi: float) -> bool:
    """The ranges, end to end, cover [lo, hi]: an outline may be split into several segments."""
    pos = lo
    for a, b in sorted(ranges):
        if b < pos - 0.05:
            continue
        if a > pos + 0.05:
            return False
        pos = max(pos, b)
        if pos >= hi - 0.05:
            return True
    return False


def add_line(pcb: pcbnew.BOARD, horizontal: bool, coord: float, a: float, b: float) -> None:
    add_edge_line(pcb, *((a, coord, b, coord) if horizontal else (coord, a, coord, b)))


def cut_edge(pcb: pcbnew.BOARD, horizontal: bool, coord: float, centre: float, hw: float) -> bool:
    """Open a mouth 2 hw wide in an edge; False when the edge does not reach 0.3 mm past it on both sides."""
    lo, hi = centre - hw, centre + hw
    segs = edge_segments(pcb, horizontal, coord, lo - 0.3, hi + 0.3)
    if not covered([(a, b) for _d, a, b in segs], lo - 0.3, hi + 0.3):
        return False
    for d, a, b in segs:
        if b < lo - 0.02 or a > hi + 0.02:
            continue
        pcb.Delete(d)
        if a < lo:
            add_line(pcb, horizontal, coord, a, min(b, lo))
        if b > hi:
            add_line(pcb, horizontal, coord, max(a, hi), b)
    return True


def add_tab_keepout(pcb: pcbnew.BOARD, horizontal: bool, coord: float, c: float) -> None:
    """No zone copper around the holes of one tab edge."""
    zone = pcbnew.ZONE(pcb)
    zone.SetIsRuleArea(True)
    zone.SetDoNotAllowTracks(False)
    zone.SetDoNotAllowVias(False)
    zone.SetDoNotAllowPads(False)
    zone.SetDoNotAllowFootprints(False)
    zone.SetDoNotAllowZoneFills(True)
    layers = pcbnew.LSET()
    for layer in pcb.GetEnabledLayers().CuStack():
        layers.AddLayer(layer)
    zone.SetLayerSet(layers)
    outline = zone.Outline()
    outline.NewOutline()
    along, across = TAB_H / 2 + 0.25, 0.85
    x, y, half_x, half_y = (c, coord, along, across) if horizontal else (coord, c, across, along)
    for px, py in ((x - half_x, y - half_y), (x + half_x, y - half_y), (x + half_x, y + half_y), (x - half_x, y + half_y)):
        outline.Append(pcbnew.FromMM(px), pcbnew.FromMM(py))
    pcb.Add(zone)


def tab_holes(horizontal: bool, coord: float, c: float) -> list[tuple[float, float]]:
    return [(c + d, coord) if horizontal else (coord, c + d) for d in HOLE_Y_OFFS]


def bridge(pcb: pcbnew.BOARD, horizontal: bool, c: float, a: float, b: float, holes: list, hole_edges) -> None:
    """A tab centred at c between two facing edges, with mouse bites on `hole_edges`."""
    hw = TAB_H / 2
    if not (cut_edge(pcb, horizontal, a, c, hw) and cut_edge(pcb, horizontal, b, c, hw)):
        raise RuntimeError(
            f"{'horizontal' if horizontal else 'vertical'} tab at {c:.2f} does not land on both edges ({a:.2f}, {b:.2f})"
        )
    for side in (c - hw, c + hw):
        add_line(pcb, not horizontal, side, a, b)
    for coord in hole_edges:
        holes += tab_holes(horizontal, coord, c)
        add_tab_keepout(pcb, horizontal, coord, c)


def pick_tab_centres(
    pcb, parts, copper, horizontal: bool, edges, lo: float, hi: float, count: int = 3, inset: float = 0.5
) -> list[float]:
    """Up to `count` tab centres on [lo, hi], spread evenly (two below 60 mm of edge, three above), whose holes on
    every edge in `edges` are clear of parts and copper. The first edge must be straight under the whole tab."""
    count = min(count, 2 if hi - lo < 60.0 else 3)
    a, b = lo + TAB_H / 2 + inset, hi - TAB_H / 2 - inset
    if b < a:
        return []
    ranges = edge_ranges(pcb, horizontal, edges[0])
    ok = []
    for i in range(int((b - a) / 0.25) + 1):
        c = round(a + i * 0.25, 4)
        holes = [h for coord in edges for h in tab_holes(horizontal, coord, c)]
        if (
            covered(ranges, c - TAB_H / 2 - 0.3, c + TAB_H / 2 + 0.3)
            and clear_of_part_courtyards(parts, holes)
            and clear_of_copper(copper, holes)
        ):
            ok.append(c)
    picks = []
    for frac in {1: (0.5,), 2: (0.25, 0.75), 3: (0.2, 0.5, 0.8)}[count]:
        choices = [c for c in ok if all(abs(c - q) >= TAB_H + 0.5 for q in picks)]
        if choices:
            picks.append(min(choices, key=lambda c: (abs(c - lo - frac * (hi - lo)), c)))
    return sorted(picks)


# A round board has no straight edge to put a tab on: its tabs end on the curved outline.


def fit_circle(points: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Centre and radius of a faceted round outline (least squares)."""
    import numpy as np

    a = np.array([[x, y, 1.0] for x, y in points])
    b = np.array([-(x * x + y * y) for x, y in points])
    d, e, f = np.linalg.lstsq(a, b, rcond=None)[0]
    return float(-d / 2), float(-e / 2), float(math.sqrt((d * d + e * e) / 4 - f))


def outside_band(x0, y0, x1, y1, lo, hi):
    """Pieces of a segment outside the horizontal band [lo, hi], and where it crosses the band's borders."""
    cuts = [((yy - y0) / (y1 - y0), yy) for yy in (lo, hi)] if abs(y1 - y0) > 1e-9 else []
    at = lambda t: (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
    ts = sorted({0.0, 1.0, *(round(t, 9) for t, _yy in cuts if 0.0 < t < 1.0)})
    pieces = [(*at(a), *at(b)) for a, b in itertools.pairwise(ts) if not lo - 1e-7 <= at((a + b) / 2)[1] <= hi + 1e-7]
    return pieces, [(yy, at(t)[0]) for t, yy in cuts if 0.0 <= t <= 1.0]


def board_segments(pcb, rect):
    """Edge.Cuts segments of the board outline in `rect`: (item, x0, y0, x1, y1)."""
    x0, y0, x1, y1 = rect
    for d in list(pcb.GetDrawings()):
        if d.GetLayer() != pcbnew.Edge_Cuts or not isinstance(d, pcbnew.PCB_SHAPE) or d.GetShape() != pcbnew.SHAPE_T_SEGMENT:
            continue
        sx, sy, ex, ey = (pcbnew.ToMM(v) for v in (d.GetStart().x, d.GetStart().y, d.GetEnd().x, d.GetEnd().y))
        if x0 - 0.2 <= (sx + ex) / 2 <= x1 + 0.2 and y0 - 0.2 <= (sy + ey) / 2 <= y1 + 0.2:
            yield d, sx, sy, ex, ey


def bridge_round(pcb, rect, neighbours, holes, parts, copper) -> list[tuple[float, float]]:
    """Two opposite tabs on a round board, at the height of its centre. `neighbours`: {side: (x, holes there too)}.
    The board's holes lie on a straight chord; returns the chord centres."""
    segments = list(board_segments(pcb, rect))
    cx, cy, radius = fit_circle([p for _d, sx, sy, ex, ey in segments for p in ((sx, sy), (ex, ey))])
    hw = TAB_H / 2
    lo, hi = cy - hw, cy + hw
    reach = math.sqrt(radius**2 - (2 * HOLE_PITCH) ** 2)
    chord = {"left": cx - reach, "right": cx + reach}
    border = {"left": {}, "right": {}}
    curved = []
    for d, sx, sy, ex, ey in segments:
        side = "left" if (sx + ex) / 2 < cx else "right"
        if abs((sx + ex) / 2 - cx) <= 4.0 or max(sy, ey) < lo - 0.02 or min(sy, ey) > hi + 0.02:
            continue
        if abs(sx - ex) < 0.02 and abs(abs(sy - ey) - TAB_H) < 0.25 and abs((sy + ey) / 2 - cy) < 0.3:
            chord[side] = sx  # the board already has a flat for the tab
            border[side] = {round(lo, 4): sx, round(hi, 4): sx}
            pcb.Delete(d)
        else:
            curved.append((d, side, outside_band(sx, sy, ex, ey, lo, hi)))
    rows = [chord["left"], chord["right"], *(x for x, both in neighbours.values() if both)]
    spots = [h for x in rows for h in tab_holes(False, x, cy)]
    if not (clear_of_copper(copper, spots) and clear_of_part_courtyards(parts, spots)):
        raise RuntimeError(f"round board tabs at y = {cy:.2f} are too close to copper or parts")
    for d, side, (pieces, crossings) in curved:
        border[side].update({round(yy, 4): xx for yy, xx in crossings})
        pcb.Delete(d)
        for piece in pieces:
            add_edge_line(pcb, *piece)
    for side, (x, _both) in neighbours.items():
        if not cut_edge(pcb, False, x, cy, hw):
            raise RuntimeError(f"the round board's {side} tab does not land on a straight edge at x = {x:.2f}")
        for yy in (lo, hi):
            arc = cx + (1 if side == "right" else -1) * math.sqrt(radius**2 - (yy - cy) ** 2)
            add_edge_line(pcb, border[side].get(round(yy, 4), arc), yy, x, yy)
    for x in rows:
        holes += tab_holes(False, x, cy)
        add_tab_keepout(pcb, False, x, cy)
    return [(chord["left"], cy), (chord["right"], cy)]


def rotate_board(brd: pcbnew.BOARD, deg: float) -> None:
    centre, angle = pcbnew.VECTOR2I_MM(0, 0), pcbnew.EDA_ANGLE(deg, pcbnew.DEGREES_T)
    for item in [*brd.GetFootprints(), *brd.GetTracks(), *brd.Zones(), *brd.GetDrawings()]:
        item.Rotate(centre, angle)


def merge_rules(panel, loaded, panel_dir, variant) -> None:
    """The panel starts from the first board's rules. A board with finer ones sets the panel minimum, and every
    board's reverse-mount cut-out rule comes along under the panel's references."""
    settings = panel.GetDesignSettings()
    settings.m_ViasMinSize = min(brd.GetDesignSettings().m_ViasMinSize for brd, *_ in loaded.values())
    dru = panel_dir / "panel.kicad_dru"
    power = re.compile(r"(\(rule power_track_width\n  \(constraint track_width \(min )([\d.]+)mm")
    widths = [
        float(m.group(2))
        for b in loaded
        for m in [power.search(project.layout_path(b, variant).with_suffix(".kicad_dru").read_text())]
        if m
    ]
    if widths:
        dru.write_text(power.sub(lambda m: f"{m.group(1)}{min(widths)}mm", dru.read_text()))
    cutouts = [offset_ref(b, r) for b in loaded for r in project.load_plan(b, variant)["frame"].get("cutout_parts", [])]
    if cutouts:
        either = " || ".join(f"A.memberOfFootprint('{r}')" for r in cutouts)
        with open(dru, "a") as f:
            f.write(
                f'(rule panel_reverse_mount_cutouts\n  (constraint edge_clearance (min 0.05mm))\n  (condition "{either}"))\n'
            )


def arrange(loaded) -> dict[str, tuple[float, float, float, float]]:
    """Outline rectangle (x0, y0, x1, y1) of every board on the panel."""
    if "positions" in PLAN:
        missing = sorted(set(loaded) - set(PLAN["positions"]))
        if missing:
            raise RuntimeError(f"tooling.panel.positions has no entry for {missing}")
        return {
            b: (*map(float, PLAN["positions"][b]), PLAN["positions"][b][0] + w, PLAN["positions"][b][1] + h)
            for b, (_brd, _x, _y, w, h) in loaded.items()
        }
    rects, right = {}, None
    _brd, _x0, first_y, _w, first_h = next(iter(loaded.values()))
    for b, (_brd, x0, _y0, w, h) in loaded.items():
        x = x0 if right is None else round(right + SLOT_W, 4)
        y = first_y if PLAN.get("align", "bottom") == "top" else round(first_y + first_h - h, 4)
        rects[b] = (x, y, x + w, y + h)
        right = x + w
    return rects


def combine(loaded, rects):
    """Move every board's items onto the first board; nets of the others get the board name as a prefix.
    Returns the panel and how far each board moved."""
    base = next(iter(loaded))
    panel, moves = loaded[base][0], {}
    for name, (src, x0, y0, _w, _h) in loaded.items():
        dx, dy = round(rects[name][0] - x0, 4), round(rects[name][1] - y0, 4)
        vec = pcbnew.VECTOR2I_MM(dx, dy)
        moves[name] = (dx, dy)
        if name == base:
            for item in [*src.GetFootprints(), *src.GetTracks(), *src.Zones(), *src.GetDrawings()] if dx or dy else []:
                item.Move(vec)
            continue
        nets = {"": panel.FindNet("")}
        for net in map(str, src.GetNetInfo().NetsByName()):
            if net:
                prefixed = f"{name.upper()}_{net}"
                if not panel.FindNet(prefixed):
                    panel.Add(pcbnew.NETINFO_ITEM(panel, prefixed))
                nets[net] = panel.FindNet(prefixed)
        for fp in list(src.GetFootprints()):
            src.Remove(fp)
            fp.SetReference(offset_ref(name, fp.GetReference()))
            for pad in fp.Pads():
                if nets.get(pad.GetNetname()):
                    pad.SetNet(nets[pad.GetNetname()])
            fp.Move(vec)
            panel.Add(fp)
        for item in [*src.GetTracks(), *src.Zones()]:
            src.Remove(item)
            if nets.get(item.GetNetname()):
                item.SetNet(nets[item.GetNetname()])
            item.Move(vec)
            panel.Add(item)
        for item in list(src.GetDrawings()):
            src.Remove(item)
            item.Move(vec)
            panel.Add(item)
    return panel, moves


class Tabs:
    """Places tabs and records what holds each board."""

    def __init__(self, panel, rects, frame, hand_refs):
        self.panel, self.rects, self.frame, self.holes = panel, rects, frame, []
        self.parts, self.copper = part_boxes(panel, hand_refs), copper_boxes(panel)
        self.held = {b: [] for b in rects}  # [(side, x, y), ...]

    def edge(self, board, side):
        rect = self.frame if board == "frame" else self.rects[board]
        return rect[("left", "top", "right", "bottom").index(side)]

    def add(self, board, side, to, lo, hi, count, holes_on_both, inset):
        """Tabs from one side of a board to the frame or to the board next to it."""
        horizontal = side in ("top", "bottom")
        ours = self.edge(board, side)
        theirs = self.edge(to, side if to == "frame" else OPPOSITE[side])
        edges = (ours, theirs) if holes_on_both else (ours,)
        for c in pick_tab_centres(self.panel, self.parts, self.copper, horizontal, edges, lo, hi, count, inset):
            bridge(self.panel, horizontal, c, ours, theirs, self.holes, edges)
            self.held[board].append((side, *((c, ours) if horizontal else (ours, c))))
            if to != "frame":
                self.held[to].append((OPPOSITE[side], *((c, theirs) if horizontal else (theirs, c))))

    def declared(self, tabs):
        for tab in tabs:
            if "round" in tab:
                ends = {
                    side: (self.edge(to, side if to == "frame" else OPPOSITE[side]), to != "frame")
                    for side, to in tab["round"].items()
                }
                points = bridge_round(self.panel, self.rects[tab["board"]], ends, self.holes, self.parts, self.copper)
                self.held[tab["board"]] += [("left", *points[0]), ("right", *points[1])]
                for side, to in tab["round"].items():
                    if to != "frame":
                        self.held[to].append((OPPOSITE[side], ends[side][0], points[0][1]))
            else:
                to = tab.get("to", "frame")
                self.add(tab["board"], tab["side"], to, *tab["between"], tab.get("count", 2), to != "frame", 0.3)

    def row(self):
        """A row of boards: the outer sides, the top and bottom crossbars, then neighbour to neighbour."""
        names = list(self.rects)
        for board, side in ((names[0], "left"), (names[-1], "right")):
            _x0, lo, _x1, hi = self.rects[board]
            spans = [
                (a, b)
                for a, b in edge_ranges(self.panel, False, self.edge(board, side))
                if b > lo + TAB_H + 1.0 and a < hi - TAB_H - 1.0
            ]
            if spans:
                self.add(board, side, "frame", *max(spans, key=lambda s: s[1] - s[0]), 3, False, 0.5)
        for side, extreme in (
            ("top", min(r[1] for r in self.rects.values())),
            ("bottom", max(r[3] for r in self.rects.values())),
        ):
            for board, (x0, _y0, x1, _y1) in self.rects.items():
                if abs(self.edge(board, side) - extreme) > 0.08:
                    continue
                for a, b in edge_ranges(self.panel, True, self.edge(board, side)):
                    a, b = max(a, x0), min(b, x1)
                    if b - a > TAB_H + 1.0:
                        self.add(board, side, "frame", a, b, 3, False, 0.5)
        for left, right in itertools.pairwise(names):
            lo = max(self.rects[left][1], self.rects[right][1])
            hi = min(self.rects[left][3], self.rects[right][3])
            self.add(left, "right", right, lo, hi, 2, True, 0.5)

    def support(self):
        """Per board: its tabs and the point of its outline farthest from one."""
        out = {}
        for board, rect in self.rects.items():
            held = self.held[board]
            samples = []
            for _d, sx, sy, ex, ey in board_segments(self.panel, rect):
                steps = int(math.hypot(ex - sx, ey - sy) / 0.25) + 1
                samples += [(sx + (ex - sx) * i / steps, sy + (ey - sy) * i / steps) for i in range(steps + 1)]
            far = max((min(math.hypot(x - tx, y - ty) for _s, tx, ty in held), x, y) for x, y in samples)
            cx, cy = (sum(h[i] for h in held) / len(held) for i in (1, 2))
            out[board] = {
                "tabs": len(held),
                "sides": sorted({s for s, _x, _y in held}),
                "max_point_to_tab_mm": round(far[0], 3),
                "farthest_point": [round(far[1], 3), round(far[2], 3)],
                "tab_centroid": [round(cx, 3), round(cy, 3)],
                "centroid_offset_mm": round(math.hypot(cx - (rect[0] + rect[2]) / 2, cy - (rect[1] + rect[3]) / 2), 3),
            }
        return out


def add_frame(panel, rects) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    """The closed frame; returns its outer and inner rectangles. A row narrower than the panel minimum only gets
    longer crossbars, so the side rails stay 5 mm wide."""
    if "frame" in PLAN:
        w, h = map(float, PLAN["frame"])
        outer = (0.0, 0.0, w, h)
        endcap = 0.0
    else:
        margin = SLOT_W + RAIL_W
        outer = (
            min(r[0] for r in rects.values()) - margin,
            min(r[1] for r in rects.values()) - margin,
            max(r[2] for r in rects.values()) + margin,
            max(r[3] for r in rects.values()) + margin,
        )
        short = MIN_PANEL - (outer[2] - outer[0])
        endcap = max(1.0, short / 2) if short > 0 else 0.0
    inner = (outer[0] + RAIL_W, outer[1] + RAIL_W, outer[2] - RAIL_W, outer[3] - RAIL_W)
    add_closed_frame_contour(panel, outer[0], inner[0], inner[2], outer[2], outer[1], inner[1], inner[3], outer[3], endcap)
    return outer, inner


def drc(path, report) -> dict:
    run("kicad-cli", "pcb", "drc", "--format", "json", "--output", str(report), str(path))
    return json.loads(report.read_text())


def tidy_references(panel, path, report) -> None:
    """Silkscreen text at least the board minimum; clashing references shrink to it, then hide."""
    smallest = panel.GetDesignSettings().m_MinSilkTextHeight
    size = pcbnew.VECTOR2I(smallest, smallest)
    for item in panel.GetDrawings():
        if (
            isinstance(item, pcbnew.PCB_TEXT)
            and item.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)
            and item.GetTextHeight() < smallest
        ):
            item.SetTextSize(size)
    pcbnew.SaveBoard(str(path), panel)
    for shrink in (True, False):
        clashing = {
            i["description"].split("Reference field of ")[1].split()[0]
            for v in drc(path, report)["violations"]
            if v["type"] in ("silk_overlap", "silk_over_copper", "silk_edge_clearance")
            for i in v["items"]
            if i["description"].startswith("Reference field of ")
        }
        for fp in filter(None, map(panel.FindFootprintByReference, clashing)):
            if shrink and fp.Reference().GetTextHeight() > smallest:
                fp.Reference().SetTextSize(size)
            else:
                fp.Reference().SetVisible(False)
        if not clashing:
            break
        pcbnew.SaveBoard(str(path), panel)


def panel_placements(panel, combined, moves, board_checks):
    """[(reference, x, y, check)] of the JLCPCB parts, and the problems. A rotated board's parts are fitted again."""
    turned = {offset_ref(b, c.ref) for b in PLAN.get("rotate", {}) for c in board_checks.get(b, [])}
    refitted = {c.ref: c for c in jlc_parts.check_board(panel, combined)} if turned else {}
    placed, problems = [], []
    for board, (dx, dy) in moves.items():
        for c in board_checks.get(board, []):
            if c.assembly != "jlc":
                continue
            ref, x, y = offset_ref(board, c.ref), c.placement.x + dx, c.placement.y - dy
            if ref in turned:
                again = refitted[ref]
                again.stock, again.library, c = c.stock, c.library, again
                if c.placement is None:
                    problems.append(f"panel: {ref} ({c.lcsc}) does not fit: {'; '.join(c.problems)}")
                    continue
                x, y = c.placement.x, c.placement.y
            placed.append((ref, x, y, c))
    return placed, problems


def build_panel(variant: str, boards: tuple[str, ...], root: Path, board_checks: dict[str, list]) -> list[str]:
    """Build and release the panel; returns the problems, empty when it is released."""
    from boardkit.release import jlc_files

    boards = tuple(b for b in boards if b not in SEPARATE_BOARDS)
    out = root / "panel"
    shutil.rmtree(out, ignore_errors=True)
    if len(boards) < 2:
        return []
    out.mkdir(parents=True)

    loaded = {}  # every board first, so SWIG type descriptors stay clean
    for name in boards:
        brd = pcbnew.LoadBoard(str(project.layout_path(name, variant)))
        if name in PLAN.get("rotate", {}):
            rotate_board(brd, PLAN["rotate"][name])
        loaded[name] = (brd, *board_edge_bounds(brd))
    for suffix in (".kicad_pro", ".kicad_dru"):
        shutil.copy(project.layout_path(boards[0], variant).with_suffix(suffix), out / f"panel{suffix}")

    rects = arrange(loaded)
    merge_rules(loaded[boards[0]][0], loaded, out, variant)
    panel, moves = combine(loaded, rects)
    combined = [{**p, "ref": offset_ref(b, p["ref"])} for b in boards for p in project.parts(b, variant)]
    by_ref = {p["ref"]: p for p in combined}
    if len(by_ref) != len(combined):
        raise RuntimeError("two boards share a reference on the panel: set tooling.panel.ref_offsets")
    hand_refs = {p["ref"] for p in combined if p["assembly"] == "hand"}

    outer, inner = add_frame(panel, rects)
    tabs = Tabs(panel, rects, inner, hand_refs)
    if "tabs" in PLAN:
        tabs.declared(PLAN["tabs"])
    else:
        tabs.row()
    loose = {b: len(held) for b, held in tabs.held.items() if len(held) < 2}
    if loose:
        raise RuntimeError(f"boards with fewer than two tabs: {loose}")
    one_sided = sorted(b for b, held in tabs.held.items() if len({s for s, _x, _y in held}) < 2)
    if one_sided:
        print(f"WARNING: boards held on only one side: {one_sided}")

    strip_hand_fit_courtyards(panel, hand_refs)
    placed, problems = panel_placements(panel, combined, moves, board_checks)
    if problems:
        return problems
    support = tabs.support()
    add_mouse_bite_holes(panel, tabs.holes)
    if PLAN.get("clip_silkscreen"):
        silk.clip_silk_off_pads(panel)
    add_panel_features(panel, *outer, any(panel.FindFootprintByReference(ref).IsFlipped() for ref, *_ in placed))
    pcbnew.ZONE_FILLER(panel).Fill(panel.Zones())

    path, report = out / "panel.kicad_pcb", out / "drc.json"
    if PLAN.get("tidy_references"):
        tidy_references(panel, path, report)
    else:
        pcbnew.SaveBoard(str(path), panel)
    (out / "panel_support.json").write_text(json.dumps(support, indent=2))
    built = project.BUILD / variant / "panel"
    built.mkdir(parents=True, exist_ok=True)
    (built / "parts.json").write_text(json.dumps(combined, indent=2))

    found = drc(path, report)
    errors = [v["description"] for v in found["violations"] if v["severity"] == "error"]
    problems = [f"panel: {len(errors)} DRC errors: {errors[:5]}"] * bool(errors) + [
        f"panel: {len(found['unconnected_items'])} unrouted"
    ] * bool(found["unconnected_items"])
    if problems:
        return problems

    fab_outputs.export_fab(path, combined, out, "panel")
    renders = out / "renders"
    renders.mkdir()
    for view, side, extra in (("top", "F", ()), ("bottom", "B", ("--mirror",))):
        run(
            "kicad-cli",
            "pcb",
            "export",
            "svg",
            "--output",
            str(renders / f"{view}.svg"),
            "--layers",
            f"{side}.Cu,{side}.Mask,{side}.SilkS,Edge.Cuts",
            *extra,
            "--exclude-drawing-sheet",
            "--fit-page-to-board",
            str(path),
        )
    jlc_files("panel", out, panel, by_ref, placed)
    size = panel.GetBoardEdgesBoundingBox()
    print(
        f"panel ({'+'.join(boards)}): released {pcbnew.ToMM(size.GetWidth()):.1f}x{pcbnew.ToMM(size.GetHeight()):.1f}mm "
        f"breakaway mouse-bite panel (0 DRC errors, {len(placed)} SMT placements)"
    )
    return []
