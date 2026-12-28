"""Where every part of a stored board sits, how big and how high it is: the interface to the CAD side.

    board components [<board> ...]     hardware/build/<variant>/<board>/components_<board>.json

mm, y up, origin at the board's bottom left. `bbox` is the courtyard, or the drawn body when that is what limits the
part (`tooling.body_outlines`: footprints raised on sockets, or `all`); `body` is always the drawn body.

A height comes from the layout plan: `heights: {<ref>: mm}`, then `footprint_heights: {<footprint>: mm}`, then
`heights.default` raised to the footprint's `body_max` in hardware/product/package_heights.yaml. A part without any of
them stops the export: a guessed height would hide a collision with the enclosure.
"""

import json

import pcbnew
import yaml

from boardkit import project

BODY_OUTLINES = project.SPEC.get("tooling", {}).get("body_outlines", ["XIAO_ESP32C6_Header"])
HEIGHTS = project.REPO / "hardware/product/package_heights.yaml"


def mm(value):
    return round(pcbnew.ToMM(value), 3)


def name(fp):
    return str(fp.GetFPID().GetLibItemName())


def fab_box(fp):
    """The drawn body, or None when the footprint has none."""
    layer = pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab
    box = None
    for item in fp.GraphicalItems():
        if item.GetLayer() == layer and item.Type() == pcbnew.PCB_SHAPE_T:
            if box is None:
                box = item.GetBoundingBox()
            else:
                box.Merge(item.GetBoundingBox())
    return box


def body_box(fp):
    fp.BuildCourtyardCaches()
    box = fp.GetCourtyard(pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd).BBox()
    body = fab_box(fp)
    if body and (BODY_OUTLINES == "all" or name(fp) in BODY_OUTLINES):
        box.Merge(body)
    return box


def corners(box):
    return {"x0": mm(box.GetLeft()), "x1": mm(box.GetRight()), "y0": -mm(box.GetBottom()), "y1": -mm(box.GetTop())}


def package_heights():
    return (yaml.safe_load(HEIGHTS.read_text()) or {}) if HEIGHTS.exists() else {}


def part_height(plan, ref, footprint, packages):
    heights = plan.get("heights", {})
    if ref in heights:
        return heights[ref]
    if footprint in plan.get("footprint_heights", {}):
        return plan["footprint_heights"][footprint]
    known = [h for h in (heights.get("default"), packages.get(footprint, {}).get("body_max")) if h is not None]
    if not known:
        raise KeyError(f"{ref} ({footprint}) has no height: add it to `heights` or `footprint_heights` of the layout plan")
    return max(known)


def record(fp, plan, packages):
    pads = [(mm(p.GetPosition().x), -mm(p.GetPosition().y), p) for p in fp.Pads()]
    drilled = [[x, y] for x, y, p in pads if p.GetDrillSizeX() > 0]
    box = body_box(fp)
    return {
        "ref": fp.GetReference(),
        "value": fp.GetValue(),
        "footprint": name(fp),
        "x": mm(fp.GetPosition().x),
        "y": -mm(fp.GetPosition().y),
        "rot": fp.GetOrientation().AsDegrees(),
        "side": "back" if fp.IsFlipped() else "front",
        "tht": bool(drilled),
        "height": part_height(plan, fp.GetReference(), name(fp), packages),
        "pads": [[x, y, p.GetNumber()] for x, y, p in pads],
        "tht_pads": drilled,
        "bbox": corners(box),
        "body": corners(fab_box(fp) or box),
    }


def components(board):
    packages, plan = package_heights(), project.load_plan(board)
    pcb = pcbnew.LoadBoard(str(project.layout_path(board)))
    return [record(fp, plan, packages) for fp in pcb.Footprints()]


def path(board):
    return project.BUILD / project.VARIANT / board / f"components_{board}.json"


def write(board):
    out = path(board)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(components(board), indent=1))
    return out


def main(boards=()):
    for board in boards or project.all_boards(project.SPEC, project.VARIANT):
        print(f"{board}: wrote {write(board).relative_to(project.REPO)}")
    return 0
