"""Fab-house neutral PCB / PCBA outputs (`eda` container), next to the JLCPCB-specific files.

    <name>_odb.zip          ODB++ (layers, drills, netlist, components with MPN): AISLER needs it for assembly (Gerbers
                            alone cannot be assembled there); PCBWay and Eurocircuits accept it too
    <name>_gerbers.zip      Gerber X2 + Excellon (plated / non-plated) + IPC-D-356 netlist: any fab (JLCPCB, PCBWay,
                            Eurocircuits, AISLER bare boards, ...)
    <name>_bom.csv          one line per part: qty, designators, value, package, SMD / THT, manufacturer, MPN, LCSC,
                            how it is assembled (PCBWay / Eurocircuits turn-key format)
    <name>_ipc2581.zip      only with tooling.release.ipc2581 in the spec
    <name>_cpl.csv          placement of the machine-fitted parts: Gerber coordinates in mm, KiCad rotation, bottom side
                            not mirrored

A temporary copy of the board carries the parts list as footprint fields (MPN, Manufacturer, LCSC: the fields AISLER's
ODB++ import and BOM matcher read); parts the assembler must not place (hand-fitted or not fitted) are marked DNP.
The released `.kicad_pcb` is untouched.
"""

from __future__ import annotations

import csv
import shutil
import tempfile
import zipfile
from pathlib import Path

import pcbnew

from boardkit import project
from boardkit.project import run


def gerber_layers(pcb: pcbnew.BOARD) -> list[str]:
    copper = [pcbnew.LayerName(layer) for layer in pcb.GetEnabledLayers().CuStack()]
    return [*copper, "F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts"]


def annotated_board(pcb_path: Path, parts: list[dict], workdir: Path) -> Path:
    """Copy of the board (+ project files) whose footprints carry MPN / Manufacturer / LCSC from the parts list."""
    by_ref = {p["ref"]: p for p in parts}
    pcb = pcbnew.LoadBoard(str(pcb_path))
    for fp in pcb.GetFootprints():
        p = by_ref.get(fp.GetReference())
        if p is None:
            continue
        for name, value in (("MPN", p.get("mpn", "")), ("Manufacturer", p.get("mfr", "")), ("LCSC", p.get("lcsc", ""))):
            if value:
                fp.SetField(name, value)
                fp.GetField(name).SetVisible(False)
        if p["assembly"] != "jlc":
            fp.SetDNP(True)
        if p["assembly"] == "none":
            fp.SetExcludedFromBOM(True)
            fp.SetExcludedFromPosFiles(True)
    out = workdir / pcb_path.name
    for suffix in (".kicad_pro", ".kicad_dru"):
        if pcb_path.with_suffix(suffix).exists():
            shutil.copy(pcb_path.with_suffix(suffix), workdir)
    pcbnew.SaveBoard(str(out), pcb)
    return out


def mount_type(fp: pcbnew.FOOTPRINT | None) -> str:
    return "THT" if fp is not None and fp.GetAttributes() & pcbnew.FP_THROUGH_HOLE else "SMD"


def bom(pcb: pcbnew.BOARD, parts: list[dict], path: Path) -> None:
    lines: dict[tuple, list[str]] = {}
    for p in parts:
        if p["assembly"] == "none":
            continue
        kind = mount_type(pcb.FindFootprintByReference(p["ref"]))
        how = "machine" if p["assembly"] == "jlc" else "hand-fit"
        key = (p["value"], p["footprint"].split(":")[-1], kind, p.get("mfr", ""), p.get("mpn", ""), p.get("lcsc", ""), how)
        lines.setdefault(key, []).append(p["ref"])
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Line", "Qty", "Designators", "Value", "Package", "Type", "Manufacturer", "MPN", "LCSC", "Assembly"])
        for i, (key, refs) in enumerate(sorted(lines.items(), key=lambda kv: min(kv[1])), 1):
            value, package, kind, mfr, mpn, lcsc, how = key
            w.writerow([i, len(refs), ",".join(sorted(refs)), value, package, kind, mfr, mpn, lcsc, how])


def placement(board: Path, path: Path) -> None:
    raw = board.with_name("positions.csv")
    run(
        "kicad-cli",
        "pcb",
        "export",
        "pos",
        "--output",
        str(raw),
        "--format",
        "csv",
        "--units",
        "mm",
        "--side",
        "both",
        "--exclude-dnp",
        str(board),
    )
    pcb = pcbnew.LoadBoard(str(board))
    with open(raw, newline="") as f, open(path, "w", newline="") as out:
        w = csv.writer(out)
        w.writerow(["Designator", "Mid X", "Mid Y", "Rotation", "Layer", "Value", "Package", "Type"])
        for r in sorted(csv.DictReader(f), key=lambda r: r["Ref"]):
            w.writerow(
                [
                    r["Ref"],
                    f"{float(r['PosX']):.3f}",
                    f"{float(r['PosY']):.3f}",
                    f"{float(r['Rot']):.1f}",
                    "Top" if r["Side"] == "top" else "Bottom",
                    r["Val"],
                    r["Package"],
                    mount_type(pcb.FindFootprintByReference(r["Ref"])),
                ]
            )


def generic_assembly(pcb_path: Path, parts: list[dict], out: Path, name: str) -> None:
    """Only the fab-neutral BOM and placement file (export_fab writes them too)."""
    with tempfile.TemporaryDirectory() as tmp:
        board = annotated_board(pcb_path, parts, Path(tmp))
        placement(board, out / f"{name}_cpl.csv")
        bom(pcbnew.LoadBoard(str(board)), parts, out / f"{name}_bom.csv")


def export_fab(pcb_path: Path, parts: list[dict], out: Path, name: str) -> None:
    """Write the fab-house neutral files for one board (or the panel) into `out`."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        board = annotated_board(pcb_path, parts, work)
        odb = out / f"{name}_odb.zip"
        run(
            "kicad-cli",
            "pcb",
            "export",
            "odb",
            "--output",
            str(odb),
            "--units",
            "mm",
            "--compression",
            "zip",
            str(board),
        )
        with zipfile.ZipFile(odb) as z:  # KiCad reports success even when it wrote only part of it
            missing = [
                x
                for x in ("eda/data", "/netlist", "/components", "/profile")
                if not any(n.endswith(x) for n in z.namelist())
            ]
        if missing:
            raise RuntimeError(f"{odb.name} is incomplete: no {', '.join(missing)}")
        if project.SPEC.get("tooling", {}).get("release", {}).get("ipc2581"):
            run(
                "kicad-cli",
                "pcb",
                "export",
                "ipc2581",
                "--output",
                str(out / f"{name}_ipc2581.zip"),
                "--compress",
                "--bom-col-mfg-pn",
                "MPN",
                "--bom-col-mfg",
                "Manufacturer",
                "--bom-col-dist-pn",
                "LCSC",
                "--bom-col-dist",
                "LCSC",
                str(board),
            )
        gerbers = work / "gerbers"
        gerbers.mkdir()
        layers = ",".join(gerber_layers(pcbnew.LoadBoard(str(board))))
        run(
            "kicad-cli",
            "pcb",
            "export",
            "gerbers",
            "--output",
            f"{gerbers}/",
            "--layers",
            layers,
            "--no-protel-ext",
            str(board),
        )
        run(
            "kicad-cli",
            "pcb",
            "export",
            "drill",
            "--output",
            f"{gerbers}/",
            "--format",
            "excellon",
            "--excellon-separate-th",
            str(board),
        )
        run("kicad-cli", "pcb", "export", "ipcd356", "--output", str(gerbers / f"{name}-netlist.ipc"), str(board))
        with zipfile.ZipFile(out / f"{name}_gerbers.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(gerbers.iterdir()):
                z.write(f, f.name)
        placement(board, out / f"{name}_cpl.csv")
        bom(pcbnew.LoadBoard(str(board)), parts, out / f"{name}_bom.csv")
