#!/usr/bin/env python3
"""Place a KiCad board with KiCadRoutingTools: many placements, the most promising ones listed first.

    place-board BOARD OUT --plan layout_main.yaml --parts parts.json [--seeds 12] [--keep 6]
    place-board apply CANDIDATE BOARD

BOARD must already hold every part, the outline, and the fixed parts locked. It is not changed.
OUT gets one board per seed, without copper, and `candidates.json`: {"candidates": [file, ...]}, best first.
A low placement cost does not prove that a board can be routed: route the candidates and keep the best.
`apply` moves the parts of BOARD to where CANDIDATE has them and removes all tracks and vias.

What the placer respects, beside courtyards, outline and locked parts, comes from the plan (mm, y up):
    keepouts or placement.keepouts   [{x0, y0, x1, y1, side: front|back|both}]   required, may be empty
    frame.copper_keepout, frame.slots, frame.domain_regions, frame.isolators, case.legs|pegs|standoffs
A part stays in the isolation domain it is in now, and isolators stay where they are.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pcbnew
import yaml
from shapely.geometry import box
from shapely.ops import unary_union

KRT = Path("/opt/krt")
SLOT_MARGIN, COPPER_MARGIN = 0.5, 0.25
# Half size of the area an enclosure contact needs, and the face it touches.
CONTACTS = {"legs": ("B", 2.5), "pegs": ("F", 1.5), "standoffs": ("F", 1.5)}


def rect(r: dict, margin: float = 0.0) -> tuple[float, float, float, float]:
    """A plan rectangle (y up) as a KiCad one (y down)."""
    return r["x0"] - margin, -r["y1"] - margin, r["x1"] + margin, -r["y0"] + margin


def position(fp: pcbnew.FOOTPRINT) -> tuple[float, float]:
    """Centre of the pads: the origin of a connector is often its first pin."""
    b = fp.GetBoundingBox(False)
    return pcbnew.ToMM(b.GetCenter().x), pcbnew.ToMM(b.GetCenter().y)


def tiles(area) -> list[tuple[float, float, float, float]]:
    """Cut a right-angled area into rectangles."""
    if area.is_empty:
        return []
    polygons = [g for g in getattr(area, "geoms", [area]) if g.geom_type == "Polygon"]
    ys = sorted({round(y, 4) for p in polygons for ring in (p.exterior, *p.interiors) for _, y in ring.coords})
    x0, _, x1, _ = area.bounds
    out = []
    for lo, hi in zip(ys, ys[1:]):
        strip = area.intersection(box(x0, lo, x1, hi))
        out += [g.bounds for g in getattr(strip, "geoms", [strip]) if g.area > 1e-6]
    return out


def keepouts(plan: dict, footprints: dict[str, pcbnew.FOOTPRINT]) -> tuple[list[dict], set[str]]:
    """The reserved areas in the placer's format, and the isolators, which must not move."""
    frame = plan["frame"]
    reserved = plan.get("keepouts", plan.get("placement", {}).get("keepouts"))
    if reserved is None:
        raise SystemExit("the plan does not say which areas are reserved. List posts, clips, antennas and labels "
                         "under placement.keepouts, or write `keepouts: []` there if there are none")
    locked = {r for r, f in footprints.items() if f.IsLocked()}
    out: list[dict] = []

    def add(name: str, r: tuple, sides: str = "FB", allow: set[str] = frozenset()) -> None:
        out.append({"name": f"{name}-{len(out)}", "rect": [round(v, 3) for v in r], "sides": list(sides),
                    "allow": sorted(locked | allow)})

    for k in reserved:
        add(k.get("name", "reserved"), rect(k), {"front": "F", "back": "B", "both": "FB"}[k.get("side", "both")])
    for k in frame.get("copper_keepout", []):
        add("copper", rect(k, COPPER_MARGIN))
    for k in frame.get("slots", []):
        add("slot", rect(k, SLOT_MARGIN))
    for kind, (side, half) in CONTACTS.items():
        for p in plan.get("case", {}).get(kind, []):
            add(kind, rect({"x0": p["x"], "x1": p["x"], "y0": p["y"], "y1": p["y"]}, half), side)

    regions = {d: unary_union([box(*rect(r)) for r in (v if isinstance(v, list) else [v])])
               for d, v in frame.get("domain_regions", {}).items()}
    if len(regions) < 2:
        return out, set()
    isolators = set(frame.get("isolators", [])) & set(footprints)
    member: dict[str, set[str]] = {d: set() for d in regions}
    for ref, fp in footprints.items():
        if ref in locked | isolators:
            continue
        nearest = min(regions, key=lambda d: regions[d].distance(box(*position(fp) * 2)))
        member[nearest].add(ref)
    board = box(*rect({"x0": 0, "y0": 0, "x1": frame["size"]["x"], "y1": frame["size"]["y"]}))
    for domain, area in regions.items():
        for t in tiles(area):
            add(f"domain-{domain}", t, allow=member[domain] | isolators)
    for t in tiles(board.difference(unary_union(list(regions.values())))):
        add("between-domains", t, allow=isolators)
    return out, isolators


def groups(parts: list[dict], footprints: dict[str, pcbnew.FOOTPRINT]) -> list[dict]:
    """Parts that belong together: the circuit block each part has in parts.json."""
    blocks: dict[str, list[str]] = {}
    for p in parts:
        if p["ref"] in footprints:
            blocks.setdefault(p.get("place") or "other", []).append(p["ref"])
    if rest := set(footprints) - {r for refs in blocks.values() for r in refs}:
        blocks.setdefault("other", []).extend(sorted(rest))
    return [{"name": name, "refs": refs, "anchor": max(refs, key=lambda r: footprints[r].GetPadCount()),
             "role": "core", "why": "circuit block"} for name, refs in blocks.items()]


def krt(script: str, *args: object, ok: tuple[int, ...] = (0,)) -> str:
    env = os.environ | {"PYTHONPATH": str(KRT / "rust_router")}
    p = subprocess.run([sys.executable, str(KRT / script), *map(str, args)], env=env, cwd=KRT, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    if p.returncode not in ok:
        raise SystemExit(f"{Path(script).name} failed (exit {p.returncode}):\n{p.stdout[-3000:]}")
    return p.stdout


def usable(judge: dict) -> list[str]:
    """The candidates KiCadRoutingTools named, without any that break a rule."""
    named = [n if isinstance(n, int) else n["seed"] for n in judge["judge"]]
    names = [f"s{n}.kicad_pcb" for n in named if n not in judge.get("illegal", [])]
    if not names:
        raise SystemExit(f"no placement keeps all rules: {json.dumps(judge.get('illegal_why', {}))[:2000]}")
    return names


def place(board_path: Path, out: Path, plan: dict, parts: list[dict], seeds: int, keep: int, moves: int) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    for old in [*out.glob("s*.kicad_pcb"), out / "judge.json", out / "candidates.json"]:
        old.unlink(missing_ok=True)
    board = pcbnew.LoadBoard(str(board_path))
    for item in [*board.GetTracks(), *(z for z in board.Zones() if not z.GetIsRuleArea())]:
        board.RemoveNative(item)
    footprints = {f.GetReference(): f for f in board.Footprints()}
    reserved, isolators = keepouts(plan, footprints)
    for ref in isolators:
        footprints[ref].SetLocked(True)
    if all(f.IsLocked() for f in footprints.values()):
        raise SystemExit("every part is locked; there is nothing to place")
    (out / "groups.json").write_text(json.dumps({"schema": 1, "board": board_path.name,
                                                 "groups": groups(parts, footprints)}, indent=1))
    board.Save(str(out / "base.kicad_pcb"))

    start, intent_path = out / "start.kicad_pcb", out / "intent.json"
    krt(".claude/skills/plan-pcb-placement/scripts/make_unplaced.py", out / "base.kicad_pcb", start, "--keep-locked")
    krt("py_tools/check_floorplan.py", start, "--emit-intent", intent_path, "--allow-unplaced")
    intent = json.loads(intent_path.read_text())
    intent["keepouts"] = intent.get("keepouts", []) + reserved
    intent_path.write_text(json.dumps(intent, indent=1))

    scattered = seeds // 2  # half start scattered, half with each circuit block gathered
    log = krt("py_placer/place_simple.py", start, out / "s{seed}.kicad_pcb", "--groups", out / "groups.json",
              "--intent", intent_path, "--json", out / "s{seed}.json", "--scattered", scattered,
              "--clustered", seeds - scattered, "--judge", keep, "--moves", moves,
              "--jobs", min(4, os.cpu_count() or 1), ok=(0, 4))  # 4: some placements break a rule, the others are fine
    (out / "place.log").write_text(log)
    return usable(json.loads((out / "judge.json").read_text()))


def apply(candidate: Path, board_path: Path) -> None:
    poses = {f.GetReference(): f for f in pcbnew.LoadBoard(str(candidate)).Footprints()}
    board = pcbnew.LoadBoard(str(board_path))
    footprints = {f.GetReference(): f for f in board.Footprints()}
    if set(poses) != set(footprints):
        raise SystemExit(f"not the same parts: {', '.join(sorted(set(poses) ^ set(footprints)))}")
    for item in list(board.GetTracks()):
        board.RemoveNative(item)
    for ref, fp in footprints.items():
        pose = poses[ref]
        if fp.IsFlipped() != pose.IsFlipped():
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        fp.SetOrientation(pose.GetOrientation())
        fp.SetPosition(pose.GetPosition())
    board.Save(str(board_path))


def main() -> None:
    if sys.argv[1:2] == ["apply"]:
        if len(sys.argv) != 4:
            raise SystemExit("usage: place-board apply CANDIDATE BOARD")
        apply(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--parts", type=Path, required=True)
    ap.add_argument("--seeds", type=int, default=12)
    ap.add_argument("--keep", type=int, default=6)
    ap.add_argument("--moves", type=int, default=0, help="annealing moves per seed; 0: by board size")
    a = ap.parse_args()
    names = place(a.board.resolve(), a.out.resolve(), yaml.safe_load(a.plan.read_text()),
                  json.loads(a.parts.read_text()), a.seeds, a.keep, a.moves)
    (a.out / "candidates.json").write_text(json.dumps({"candidates": names}, indent=1) + "\n")
    print(f"{len(names)} candidates of {a.seeds} placements, best first: {', '.join(names)}")
    if not names:
        raise SystemExit("no legal placement: give the parts more room")


if __name__ == "__main__":
    main()
