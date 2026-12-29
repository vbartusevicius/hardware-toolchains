"""Raytraced pictures of finished boards for READMEs and guides (`eda` container).

    board photo [--out <folder>] [<board> | <file.kicad_pcb> ...]

Without a name: every board of the active variant. Writes
hardware/build/<variant>/<board>/render/photo/{top,bottom}.png, or <folder>/<board>-{top,bottom}.png. The background is
transparent, without shadow or border, and all pictures have the same scale. A part without a 3D model is missing from
the picture, so it is listed; boardkit.part_models has models of parts that KiCad does not have.
"""

import argparse
from pathlib import Path

import pcbnew
from PIL import Image

from boardkit import project

PX_PER_MM = 20
MARGIN_MM = 8  # around the outline, for connectors that overhang it
ZOOM = 0.9
SHADOW_ALPHA = 200  # the shadow is more transparent than this, the board is not
SIDES = ("top", "bottom")


def photograph(pcb_path: Path, side: str, out: Path) -> None:
    box = pcbnew.LoadBoard(str(pcb_path)).GetBoardEdgesBoundingBox()
    width, height = (round((max(10.0, pcbnew.ToMM(mm)) + MARGIN_MM) * PX_PER_MM) for mm in (box.GetWidth(), box.GetHeight()))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    project.run("kicad-cli", "pcb", "render", "--side", side, "--quality", "high", "--background", "transparent",
                "--width", str(width), "--height", str(height), "--zoom", str(ZOOM), "-o", str(out), str(pcb_path))


def cut_out(path: Path) -> None:
    """Remove KiCad's floor shadow, a haze that looks dirty on a dark page, and the empty border. The scale stays."""
    image = Image.open(path).convert("RGBA")
    alpha = image.getchannel("A").point(lambda a: a if a >= SHADOW_ALPHA else 0)
    box = alpha.getbbox()
    if box is None:
        raise ValueError(f"{path} is empty: KiCad drew no board")
    image.putalpha(alpha)
    image.crop(box).save(path)


def without_model(pcb_path: Path) -> list[str]:
    """Fitted parts that the picture cannot show."""
    unfitted = pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_DNP | pcbnew.FP_BOARD_ONLY
    return sorted(fp.GetReference() for fp in pcbnew.LoadBoard(str(pcb_path)).GetFootprints()
                  if not fp.GetAttributes() & unfitted and not any(m.m_Show for m in fp.Models()))


def main(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="board photo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path)
    parser.add_argument("boards", nargs="*")
    options = parser.parse_args(args)
    for name in options.boards or project.all_boards(project.SPEC, project.VARIANT):
        source = Path(name) if name.endswith(".kicad_pcb") else project.layout_path(name)
        if not source.exists():
            parser.error(f"no board {source}")
        folder = project.BUILD / project.VARIANT / source.stem / "render/photo"
        for side in SIDES:
            out = options.out / f"{source.stem}-{side}.png" if options.out else folder / f"{side}.png"
            photograph(source, side, out)
            cut_out(out)
            print(f"wrote {out}")
        if missing := without_model(source):
            print(f"{source.stem}: NO 3D MODEL, not in the picture: {', '.join(missing)}")
    return 0
