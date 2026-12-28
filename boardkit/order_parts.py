"""Upload-ready parts orders for assembling one complete device by hand, from a release folder.

    order_lcsc.csv       LCSC BOM Tool: every assembled part of every ordered board, one line per LCSC number
                         (quantities summed, designators `board:ref`), and off-board electronics with an LCSC number
    order_elsewhere.csv  electronics the LCSC store does not sell: Mouser / Digi-Key / TME numbers + other sources

Inputs: `<board>/<board>_bom.csv` and `assembly_parts.csv` of the release. Only its Category `electronics` is ordered;
utility items and printed parts stay in assembly_parts.csv. An off-board part's shop numbers come from its own columns,
else from "LCSC C123", "Mouser 1-A", "Digi-Key 1-A-ND", "TME X" in its Part and Source texts.
hardware/product/lcsc_store.yaml (optional) corrects JLCPCB numbers the LCSC store does not stock:
`substitutes` {number: {lcsc, mpn, value}} and `elsewhere` {number: {part, mouser, digikey, tme, source}}.

    board orders [<release dir>] [--check]     --check looks every LCSC number up live
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.request
from pathlib import Path

import yaml

from boardkit import project

LEGACY = set(project.SPEC.get("variants", {}).get(project.VARIANT, {}).get("legacy_boards", ()))  # never ordered
STORE = project.REPO / "hardware/product/lcsc_store.yaml"
LCSC_API = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={}"
LCSC_IN_TEXT = re.compile(r"\bLCSC (C\d+)\b")
MOUSER_IN_TEXT = re.compile(r"\bMouser (\d{2,3}-[A-Za-z0-9.\-/]+)")
DIGIKEY_IN_TEXT = re.compile(r"\bDigi-Key (\d{2,4}-[A-Za-z0-9.\-/]+)")
TME_IN_TEXT = re.compile(r"\bTME ([A-Za-z0-9][A-Za-z0-9.\-/]+)")
ELSEWHERE_HEADER = ["Item", "Quantity", "Part", "Mouser", "Digi-Key", "TME", "Other sources"]


def board_boms(release: Path) -> list[tuple[str, dict]]:
    rows = []
    for bom in sorted(release.glob("*/*_bom.csv")):
        board = bom.parent.name
        if board == "panel" or bom.name != f"{board}_bom.csv":
            continue
        rows += [(board, r) for r in csv.DictReader(bom.open())]
    return rows


def first(pattern: re.Pattern, *texts: str) -> str:
    for text in texts:
        m = pattern.search(text.split("(or")[0]) or pattern.search(text)
        if m:
            return m.group(1)
    return ""


def every(pattern: re.Pattern, *texts: str) -> str:
    """All numbers of one shop in the texts, in order, ' / '-separated (the first is the preferred one)."""
    found = []
    for text in texts:
        found += [n.rstrip(".,;") for n in pattern.findall(text) if n.rstrip(".,;") not in found]
    return " / ".join(found)


def orders(release: Path) -> dict[str, list[list]]:
    store = (yaml.safe_load(STORE.read_text()) or {}) if STORE.exists() else {}
    subs, away = store.get("substitutes", {}), store.get("elsewhere", {})
    lines: dict[str, dict] = {}
    elsewhere, moved = [], {}

    def add(lcsc, qty, mpn, value, footprint, designators):
        if lcsc in away:  # not sold by the LCSC store: one order_elsewhere line per number
            moved.setdefault(lcsc, [0, []])
            moved[lcsc][0] += qty
            moved[lcsc][1] += designators
            return
        if lcsc in subs:
            sub = subs[lcsc]
            lcsc, mpn, value = sub["lcsc"], sub["mpn"], sub.get("value", value)
        line = lines.setdefault(lcsc, {"qty": 0, "mpn": mpn, "value": value, "footprint": footprint, "refs": []})
        line["qty"] += qty
        line["refs"] += designators

    def lcsc_number(p):
        return p.get("LCSC") or first(LCSC_IN_TEXT, p["Part"], p.get("TME") or "", p["Source"])

    off_board = list(csv.DictReader((release / "assembly_parts.csv").open()))
    listed = {lcsc_number(p) for p in off_board if p["Category"] == "electronics"}
    for board, r in board_boms(release):
        # a hand-fitted board part that the assembly parts list names as well is ordered once, from that list
        if board in LEGACY or (r["Assembly"] != "machine" and r["LCSC"] in listed):
            continue
        if r["LCSC"]:
            refs = [f"{board}:{x}" for x in r["Designators"].split(",")]
            add(r["LCSC"], int(r["Qty"]), r["MPN"], r["Value"], r["Package"], refs)
    for p in off_board:
        qty = int(p["Qty"])
        if qty == 0 or p["Category"] != "electronics":
            continue
        texts = (p["Part"], p["Source"])
        lcsc = lcsc_number(p)
        if lcsc:
            add(lcsc, qty, p["Part"].split(" (")[0], "", "", [f"off-board:{p['Item']}"])
        else:
            elsewhere.append(
                [
                    p["Item"],
                    qty,
                    p["Part"],
                    p.get("Mouser") or every(MOUSER_IN_TEXT, *texts),
                    p.get("Digi-Key") or every(DIGIKEY_IN_TEXT, *texts),
                    p.get("TME") or every(TME_IN_TEXT, *texts),
                    p["Source"],
                ]
            )
    for lcsc, (qty, refs) in sorted(moved.items()):
        a = away[lcsc]
        elsewhere.append(
            [
                " ".join(sorted(refs)),
                qty,
                a["part"],
                a.get("mouser", ""),
                a.get("digikey", ""),
                a.get("tme", ""),
                a.get("source", ""),
            ]
        )
    lcsc_rows = [
        [c, v["qty"], v["mpn"], v["value"], v["footprint"], " ".join(sorted(v["refs"]))] for c, v in sorted(lines.items())
    ]
    return {
        "order_lcsc.csv": [
            ["LCSC Part Number", "Quantity", "Manufacturer Part Number", "Value", "Footprint", "Designators"],
            *lcsc_rows,
        ],
        "order_elsewhere.csv": [ELSEWHERE_HEADER, *elsewhere],
    }


def render(rows: list[list]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def write(release: Path) -> None:
    for name, rows in orders(release).items():
        (release / name).write_text(render(rows))


def check(release: Path) -> list[str]:
    """Live LCSC store check: number exists, not discontinued, stock covers the order quantity. Lines used only by
    legacy boards (populated even if out of stock; skipped at assembly) are reported as notes, not problems."""
    problems = []
    for code, qty, mpn, _value, _fp, refs in orders(release)["order_lcsc.csv"][1:]:
        if all(r.split(":")[0] in LEGACY for r in refs.split()):
            continue
        req = urllib.request.Request(LCSC_API.format(code), headers={"User-Agent": "Mozilla/5.0"})
        r = json.loads(urllib.request.urlopen(req, timeout=30).read()).get("result")
        time.sleep(0.3)
        if not r:
            problems.append(f"{code} ({mpn}): not sold in the LCSC store")
        elif r.get("productCycle") not in (None, "normal"):
            problems.append(f"{code} ({mpn}): {r.get('productCycle')}, stock {r.get('stockNumber')}")
        elif (r.get("stockNumber") or 0) < qty:
            problems.append(f"{code} ({mpn}): stock {r.get('stockNumber') or 0} < {qty}")
    return problems


def main(argv):
    names = [a for a in argv if not a.startswith("--")]
    release = Path(names[0]) if names else project.REPO / "hardware/releases" / project.release_name()
    write(release)
    if "--check" not in argv:
        return 0
    found = check(release)
    print("\n".join(found) or "every LCSC number exists, is active and in stock")
    return 1 if found else 0
