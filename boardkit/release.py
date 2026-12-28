"""Fabrication release from the stored layouts.

    board release [<board> ...]       naming boards releases only those

Writes hardware/releases/<product.release>/<board>/: KiCad sources, DRC report, Gerbers + drills + IPC-D-356, ODB++,
a generic BOM and placement file, JLCPCB BOM / CPL / assembly check, the hand-fit list, an assembly drawing, a STEP
model and renders; panel/ (panelize.py); assembly_parts.csv and the parts orders. A board is not written when it has a
DRC error, an unrouted connection, a part without a source, or a JLCPCB part that is wrong, does not land pin for pin
or is short of stock. $JLC_LIVE=0 checks parts against the committed reference, without the network and without stock:
CI does this, because the suppliers block its runners.

Spec, `tooling.release` (all optional): `ipc2581: true`, `glb: true`, `copy: {<folder in the release>: <source>}`
({variant} is replaced; the default is enclosure: mechanical/build/{variant}).
The project's after_release(root), if it has one, runs last.
"""

from __future__ import annotations

import csv
import json
import multiprocessing
import os
import shutil
from concurrent.futures import ProcessPoolExecutor

import pcbnew
import yaml

from boardkit import assembly_drawing, components, fab_outputs, jlc_parts, order_parts, panelize, project, render_board
from boardkit.project import REPO, SPEC, VARIANT, layout_path, parts, run

LEGACY = tuple(SPEC["variants"][VARIANT].get("legacy_boards", ()))  # released, never ordered
BOARDS = tuple(b for b in project.all_boards(SPEC, VARIANT) if b not in LEGACY)
RELEASE = project.release_name()
PANEL_BOARDS = tuple(SPEC["variants"][VARIANT]["boards"])
OPTIONS = SPEC.get("tooling", {}).get("release", {})
LIVE = os.environ.get("JLC_LIVE", "1") != "0"
CHECK_HEADER = [
    "Designator",
    "LCSC",
    "Manufacturer part",
    "JLCPCB footprint",
    "Layer",
    "KiCad rotation",
    "JLCPCB rotation",
    "Stock",
    "Library",
    "Result",
]


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def assembly_checks(board, *, live=LIVE):
    return jlc_parts.check_board(pcbnew.LoadBoard(str(layout_path(board))), parts(board), live=live)


def has_source(p):
    return (
        p["assembly"] == "none"
        or p["assembly"] == "jlc"
        and p["lcsc"].startswith("C")
        or p["assembly"] == "hand"
        and bool(p["mpn"])
    )


def gate(board, out, checks):
    report = out / "drc.json"
    run("kicad-cli", "pcb", "drc", "--format", "json", "--output", str(report), str(layout_path(board)))
    drc = json.loads(report.read_text())
    errors = [v for v in drc["violations"] if v["severity"] == "error"]
    unsourced = [p["ref"] for p in parts(board) if not has_source(p)]
    return (
        [f"{len(errors)} DRC errors"] * bool(errors)
        + [f"{len(drc['unconnected_items'])} unrouted"] * bool(drc["unconnected_items"])
        + [f"unsourced parts {unsourced}"] * bool(unsourced)
        + [f"{c.ref} ({c.lcsc}): {problem}" for c in checks for problem in c.problems]
    )


def jlc_files(name, out, pcb, by_ref, placed):
    """JLCPCB BOM, CPL and check report plus the hand-fit list, for a board or the panel.
    `placed`: [(reference, x, y, check)], y up. Returns the references JLCPCB turns or places on the back."""
    write_csv(
        out / f"{name}_bom_jlc.csv",
        ["Comment", "Designator", "Footprint", "LCSC Part #"],
        jlc_parts.jlc_bom_rows(by_ref.values()),
    )
    cpl, report, turned, bottom = [], [], [], []
    for ref, x, y, c in placed:
        fp = pcb.FindFootprintByReference(ref)
        layer = "Bottom" if fp.IsFlipped() else "Top"
        kicad = round(fp.GetOrientationDegrees()) % 360
        cpl.append([ref, f"{x:.3f}mm", f"{y:.3f}mm", layer, c.placement.rotation])
        report.append(
            [
                ref,
                c.lcsc,
                by_ref[ref]["mpn"],
                c.jlc_footprint,
                layer,
                kicad,
                c.placement.rotation,
                c.stock,
                c.library,
                "lands pin for pin",
            ]
        )
        turned += [ref] * (c.placement.rotation != kicad)
        bottom += [ref] * fp.IsFlipped()
    write_csv(out / f"{name}_cpl_jlc.csv", ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"], cpl)
    write_csv(out / f"{name}_assembly_check.csv", CHECK_HEADER, report)
    write_csv(
        out / f"{name}_hand_fit.csv",
        ["Designator", "Value", "Manufacturer part", "LCSC", "Notes"],
        [
            [p["ref"], p["value"], p["mpn"], p.get("lcsc", ""), p["source"]]
            for p in sorted(by_ref.values(), key=lambda p: p["ref"])
            if p["assembly"] == "hand"
        ],
    )
    return turned, bottom


def assembly_files(board, out, checks):
    placed = [(c.ref, c.placement.x, c.placement.y, c) for c in checks if c.assembly == "jlc"]
    return jlc_files(board, out, pcbnew.LoadBoard(str(layout_path(board))), {p["ref"]: p for p in parts(board)}, placed)


def generic_assembly_files(board, out):
    fab_outputs.generic_assembly(layout_path(board), parts(board), out, board)


def export_model(kind, board, out, *flags):
    model = project.BUILD / VARIANT / board / f"{board}.{kind}"
    run(
        "kicad-cli",
        "pcb",
        "export",
        kind,
        "--grid-origin",
        "--subst-models",
        "--force",
        *flags,
        "--output",
        str(model),
        str(layout_path(board)),
    )
    shutil.copy(model, out)


def release_board(board, root, checks):
    """Problems (then nothing is written) and the references JLCPCB turns or places on the back."""
    out = root / board
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    problems = gate(board, out, checks)
    if problems:
        shutil.rmtree(out)
        return problems, ([], [])
    for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copy(layout_path(board).with_suffix(suffix), out)
    shutil.copy(components.write(board), out)
    fab_outputs.export_fab(layout_path(board), parts(board), out, board)
    assembly_drawing.write(board, out / f"{board}_assembly.pdf")
    placement = assembly_files(board, out, checks)
    export_model("step", board, out)
    if OPTIONS.get("glb"):
        export_model(
            "glb",
            board,
            out,
            "--include-tracks",
            "--include-pads",
            "--include-zones",
            "--include-silkscreen",
            "--include-soldermask",
        )
    renders = project.BUILD / VARIANT / board / "render/release"
    shutil.rmtree(renders, ignore_errors=True)  # views an older version drew must not be released again
    render_board.render(board, "release", drc_report=out / "drc.json")
    shutil.copytree(
        renders,
        out / "renders",
        ignore=shutil.ignore_patterns("drc.json", "zoom_*"),
    )
    return [], placement


def category(item):
    """'electronics' is ordered; 'utility' (tape, screws) and 'printed' are only listed."""
    return (
        item.get("category") or item.get("kind") or ("printed" if item["source"] in ("printed", "tool") else "electronics")
    )


def write_assembly_parts(root):
    path = project.assembly_parts_path()
    items = yaml.safe_load(path.read_text()) if path.exists() else []
    shops = {"LCSC": "lcsc", "Mouser": "mouser", "Digi-Key": "digikey", "TME": "tme"}
    used = {title: key for title, key in shops.items() if any(p.get(key) for p in items)}
    clean = lambda v: "" if str(v or "-").strip() == "-" else v
    write_csv(
        root / "assembly_parts.csv",
        ["Item", "Qty", "Category", "Part", "Description", "Source", *used],
        [
            [
                p["item"],
                p["qty"],
                category(p),
                p["part"],
                p["description"],
                p["source"],
                *(clean(p.get(key)) for key in used.values()),
            ]
            for p in items
        ],
    )


def copy_mechanics(root):
    for name, source in OPTIONS.get("copy", {"enclosure": "mechanical/build/{variant}"}).items():
        source = REPO / source.format(variant=VARIANT)
        if source.exists():  # replaced as a whole: a part the CAD build no longer makes must not linger
            shutil.rmtree(root / name, ignore_errors=True)
            shutil.copytree(source, root / name, ignore=shutil.ignore_patterns("fit_*.png", "front_legend.*"))


def main(boards=()):
    boards = tuple(boards) or BOARDS + LEGACY
    root = REPO / "hardware/releases" / RELEASE
    root.mkdir(parents=True, exist_ok=True)
    failed = False
    board_checks = {board: assembly_checks(board) for board in boards}  # one after another: the suppliers block bursts
    with ProcessPoolExecutor(min(4, len(boards)), multiprocessing.get_context("spawn")) as pool:
        results = {board: pool.submit(release_board, board, root, board_checks[board]) for board in boards}
    for board in boards:
        problems, (turned, bottom) = results[board].result()
        failed |= bool(problems)
        if problems:
            print(f"{board}: NOT released:")
            print("\n".join(f"  {p}" for p in problems), flush=True)
        else:
            print(
                f"{board}: released; every JLC part lands pin for pin. Rotation differs from KiCad's for "
                f"{', '.join(turned) or 'none'}; bottom side: {', '.join(bottom) or 'none'} "
                "(confirm these in JLCPCB's placement preview)",
                flush=True,
            )
        if tier := jlc_parts.assembly_tier(board_checks[board]):
            print(f"{board}: {tier}", flush=True)
        for c in board_checks[board]:
            print("\n".join(f"  {c.ref}: NOT CHECKED: {note}" for note in c.notes), end="\n" if c.notes else "")
    if not failed and set(PANEL_BOARDS) <= set(boards):
        problems = panelize.build_panel(VARIANT, PANEL_BOARDS, root, board_checks)
        failed |= bool(problems)
        print("\n".join(f"  {p}" for p in problems))
    write_assembly_parts(root)
    copy_mechanics(root)
    if not failed and set(BOARDS) <= set(boards):
        order_parts.write(root)
    after = getattr(project.hooks(), "after_release", None)
    if after:
        after(root)
    return 1 if failed else 0
