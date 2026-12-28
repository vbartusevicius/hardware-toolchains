"""Silkscreen clean-up shared by the layout and the panel."""

import pcbnew
from shapely.geometry import LineString, Polygon
from shapely.geometry import box as sbox
from shapely.ops import unary_union


def mm_box(box, grow=0.0):
    return (
        pcbnew.ToMM(box.GetLeft()) - grow,
        pcbnew.ToMM(box.GetTop()) - grow,
        pcbnew.ToMM(box.GetRight()) + grow,
        pcbnew.ToMM(box.GetBottom()) + grow,
    )


def silk_edges(item, grow=0.1):
    """Outline artwork as thin boxes along its edges, so a reference can sit
    inside a large part's outline without counting as an overlap."""
    x0, y0, x1, y1 = mm_box(item.GetBoundingBox(), grow)
    if not isinstance(item, pcbnew.PCB_SHAPE) or item.GetShape() not in (pcbnew.SHAPE_T_RECT, pcbnew.SHAPE_T_POLY):
        return [(x0, y0, x1, y1)]
    w = 2 * grow + pcbnew.ToMM(item.GetWidth())
    return [(x0, y0, x1, y0 + w), (x0, y1 - w, x1, y1), (x0, y0, x0 + w, y1), (x1 - w, y0, x1, y1)]


def clip_silk_off_pads(board):
    """Clip board-level silkscreen segments (e.g. OLED module outlines) around
    all exposed pads, drills and footprint silkscreen, and hide any footprint
    user/reference silkscreen text that overlaps a pad or neighbour silkscreen."""
    for back in (False, True):
        silk_layer = pcbnew.B_SilkS if back else pcbnew.F_SilkS
        cu_layer = pcbnew.B_Cu if back else pcbnew.F_Cu
        pad_polys = []
        fp_silk_by_ref = {}
        for fp in board.Footprints():
            ref = fp.GetReference()
            fp_polys = []
            for pad in fp.Pads():
                if pad.IsOnLayer(cu_layer) or pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH or pad.GetDrillSizeX() > 0:
                    x0, y0, x1, y1 = mm_box(pad.GetBoundingBox(), 0.24)
                    pad_polys.append(sbox(x0, y0, x1, y1))
            for item in fp.GraphicalItems():
                if item.GetLayer() == silk_layer and isinstance(item, pcbnew.PCB_SHAPE):
                    for sx0, sy0, sx1, sy1 in silk_edges(item, grow=0.16):
                        fp_polys.append(sbox(sx0, sy0, sx1, sy1))
            fp_silk_by_ref[ref] = unary_union(fp_polys) if fp_polys else Polygon()

        pad_union = unary_union(pad_polys) if pad_polys else Polygon()
        all_fp_silk = unary_union(list(fp_silk_by_ref.values())) if fp_silk_by_ref else Polygon()
        clip_obs = unary_union([pad_union, all_fp_silk])

        for item in list(board.GetDrawings()):
            if item.GetLayer() != silk_layer or not isinstance(item, pcbnew.PCB_SHAPE):
                continue
            if item.GetShape() != pcbnew.SHAPE_T_SEGMENT:
                continue
            a, b = item.GetStart(), item.GetEnd()
            line = LineString([(pcbnew.ToMM(a.x), pcbnew.ToMM(a.y)), (pcbnew.ToMM(b.x), pcbnew.ToMM(b.y))])
            if not line.intersects(clip_obs):
                continue
            width = item.GetWidth()
            board.Remove(item)
            rem = line.difference(clip_obs)
            if rem.is_empty:
                continue
            segs = [rem] if rem.geom_type == "LineString" else [g for g in rem.geoms if g.geom_type == "LineString"]
            for seg_geom in segs:
                if seg_geom.length < 0.35:
                    continue
                (x0, y0), (x1, y1) = seg_geom.coords[0], seg_geom.coords[-1]
                new_seg = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
                new_seg.SetLayer(silk_layer)
                new_seg.SetWidth(width)
                new_seg.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(x0), pcbnew.FromMM(y0)))
                new_seg.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(x1), pcbnew.FromMM(y1)))
                board.Add(new_seg)

        fab_layer = pcbnew.B_Fab if back else pcbnew.F_Fab
        placed_text_boxes = []
        for fp in board.Footprints():
            ref = fp.GetReference()
            other_silk = (
                unary_union([g for r, g in fp_silk_by_ref.items() if r != ref and not g.is_empty])
                if len(fp_silk_by_ref) > 1
                else Polygon()
            )
            ref_field = fp.Reference()
            user_texts = [
                it
                for it in list(fp.GraphicalItems())
                if hasattr(it, "TransformTextToPolySet") and it.GetLayer() == silk_layer
            ]
            for is_field, txt in [(True, ref_field)] + [(False, it) for it in user_texts]:
                if txt.GetLayer() != silk_layer or (is_field and not txt.IsVisible()):
                    continue
                pset = pcbnew.SHAPE_POLY_SET()
                txt.TransformTextToPolySet(pset, 0, pcbnew.FromMM(0.01), pcbnew.ERROR_INSIDE)
                bb = pset.BBox() if pset.OutlineCount() else txt.GetBoundingBox()
                tx0, ty0, tx1, ty1 = mm_box(bb, 0.14)
                tpoly = sbox(tx0, ty0, tx1, ty1)
                if (
                    tpoly.intersects(pad_union)
                    or tpoly.intersects(other_silk)
                    or any(tpoly.intersects(prev) for prev in placed_text_boxes)
                ):
                    if is_field:
                        txt.SetVisible(False)
                    else:
                        txt.SetLayer(fab_layer)
                else:
                    placed_text_boxes.append(tpoly)
