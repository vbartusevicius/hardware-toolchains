"""Check every JLC-assembled part against what JLCPCB will actually place.

CI reads the versioned supplier reference in hardware/product/jlc_reference.json,
without contacting JLCPCB or EasyEDA. Release checks use live=True to fetch fresh
part records, footprints and stock (raw responses cached in hardware/build/jlc/).
Refresh the reference with `board jlc snapshot`;
`--cached` captures existing downloads without networking. Then, per footprint:

  - the manufacturer part matches the circuit's MPN, and resistance,
    capacitance and voltage rating match the circuit's value
  - JLCPCB's footprint, turned in quarter turns, puts every one of its pad
    centres inside one of our pads carrying the same pin (by number, or by
    hardware/product/jlc_pad_maps.yaml where the numbering differs) and
    covers every pin of ours: this proves the package and the pin mapping,
    and yields the placement rotation and centre JLCPCB needs
  - a part JLCPCB draws with a board cut-out sits in one on our board too
  - in live mode only, current stock covers the order quantity

A maker that differs from JLCPCB's is only a note: brands have several names, but a look-alike part may have other
ratings. Compare its datasheet, then name JLCPCB's maker in the circuit.

Placement model, read from JLCPCB's own preview (tests/jlc_preview.json): a top part is turned
counter-clockwise as seen from the top. A bottom part is turned counter-clockwise as seen from below,
which is the top view mirrored left to right (x -> -x).
"""

import json
import math
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from boardkit import project

REPO = project.REPO
CACHE = REPO / "hardware/build/jlc"
STANDARD_ONLY = 2  # JLCPCB's componentProductType; 0 is "Economic and Standard"
EASYEDA_UNIT_MM = 0.254
ORDER_BOARDS = 5
JLC_URL = "https://cart.jlcpcb.com/shoppingCart/smtGood/getComponentDetail?componentCode={}"
EASYEDA_URL = "https://lceda.cn/api/products/{}/components?version=6.5.40"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json",
}


_refreshed = set()  # files downloaded by this run: boards share parts, and both services block bursts


def fetch(url, path, attempts=6, *, refresh=False):
    """Cached GET; both services answer 403 or drop the connection when asked too fast, so wait and
    retry. A refresh downloads each URL once per run."""
    if not path.exists() or (refresh and path not in _refreshed):
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as response:
                    path.write_bytes(response.read())
                break
            except OSError as error:  # HTTPError, URLError, a dropped connection or a timeout
                refused = isinstance(error, urllib.error.HTTPError) and error.code != 403
                if refused or attempt == attempts - 1:
                    raise
                time.sleep(15 * (attempt + 1))
        _refreshed.add(path)
        time.sleep(1)
    return json.loads(path.read_text())


def jlc_record(lcsc, *, refresh=False):
    return fetch(JLC_URL.format(lcsc), CACHE / f"{lcsc}.jlc.json", refresh=refresh)["data"]


def easyeda_pin_names(lcsc, *, refresh=False):
    """Pin number -> pin name of JLCPCB's (EasyEDA) symbol for the part."""
    result = fetch(EASYEDA_URL.format(lcsc), CACHE / f"{lcsc}.easyeda.json", refresh=refresh)["result"]
    shapes = list(result["dataStr"].get("shape", []))
    for sub in result.get("subparts") or []:
        shapes += sub.get("dataStr", {}).get("shape", [])
    names = {}
    for shape in shapes:
        if shape.startswith("P~"):
            segments = shape.split("^^")
            # Field 3 is the SPICE pin order. The pin-number label (segment 4) is the pad number when present; they
            # differ e.g. for the XC6206 SOT-23 symbol, where SPICE pin 2 is Vin on pad 3.
            label = (segments[4].split("~") + [""] * 5)[4] if len(segments) > 4 else ""
            number = label if re.fullmatch(r"[A-Z]?\d+", label) else segments[0].split("~")[3]
            names[number] = segments[3].split("~")[4] if len(segments) > 3 else ""
    return names


def easyeda_pads(lcsc, *, refresh=False):
    """(number, x, y) in mm relative to the footprint origin, y up."""
    result = fetch(EASYEDA_URL.format(lcsc), CACHE / f"{lcsc}.easyeda.json", refresh=refresh)["result"]
    data = result["packageDetail"]["dataStr"]
    ox, oy = float(data["head"]["x"]), float(data["head"]["y"])
    pads = []
    for shape in data["shape"]:
        if shape.startswith("PAD~"):
            f = shape.split("~")
            if f[8]:
                pads.append((f[8], (float(f[2]) - ox) * EASYEDA_UNIT_MM, -(float(f[3]) - oy) * EASYEDA_UNIT_MM))
    return result["packageDetail"]["title"], pads


def rotate(x, y, degrees):
    a = math.radians(degrees)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


@dataclass
class Placement:
    rotation: int
    x: float
    y: float


@dataclass(frozen=True)
class Pad:
    """One of our pads: number and copper bounding box in board mm, y up."""

    number: str
    x0: float
    y0: float
    x1: float
    y1: float

    def contains(self, x, y):
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    @property
    def centre(self):
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2


def fit(ours, theirs, bottom, pad_map=None, kicad_rot=None):
    """Quarter-turn rotation and centre at which every pad of JLCPCB's
    footprint lands inside one of our pads it may connect to, and every pin
    of ours gets a pad; None when no rotation does. `pad_map` maps JLCPCB pad
    numbers to the numbers of ours they may land on (default: the same).
    `kicad_rot`: our footprint's angle, for parts not placed at a quarter turn."""
    pad_map = pad_map or {}
    allowed = {n: set(pad_map.get(n, [n])) for n, _, _ in theirs}
    numbers = {p.number for p in ours}
    theirs = [(n, x, y) for n, x, y in theirs if allowed[n] & numbers]
    if not theirs:
        return None
    reference = [p for p in ours if any(p.number in allowed[n] for n, _, _ in theirs)]
    ox = sum(p.centre[0] for p in reference) / len(reference)
    oy = sum(p.centre[1] for p in reference) / len(reference)
    angle = round(kicad_rot or 0) % 360
    base = ((180 - angle) if bottom else angle) % 90
    landing = []
    for rotation in (base, base + 90, base + 180, base + 270):
        placed = [(n, *rotate(x, y, rotation)) for n, x, y in theirs]
        if bottom:
            placed = [(n, -x, y) for n, x, y in placed]
        cx = ox - sum(x for _, x, _ in placed) / len(placed)
        cy = oy - sum(y for _, _, y in placed) / len(placed)
        hit = set()
        lands = True
        for n, x, y in placed:
            pads = [p for p in ours if p.number in allowed[n] and p.contains(x + cx, y + cy)]
            lands &= bool(pads)
            hit.update(p.number for p in pads)
        if lands and hit == numbers:
            landing.append(Placement(rotation, cx, cy))
    return landing[0] if landing else None


def jlc_bom_rows(parts):
    """JLCPCB BOM lines (comment, designators, footprint, LCSC number), one per LCSC number: JLCPCB rejects a part
    listed twice. Different values of one number are shown as its shortest MPN."""
    by_lcsc = {}
    for p in parts:
        if p["assembly"] == "jlc":
            by_lcsc.setdefault(p["lcsc"], []).append(p)
    rows = []
    for lcsc, items in by_lcsc.items():
        values = {p["value"] for p in items}
        comment = (
            values.pop() if len(values) == 1 else min((p["mpn"] or p["value"] for p in items), key=lambda s: (len(s), s))
        )
        rows.append(
            [comment, ",".join(sorted(p["ref"] for p in items)), min(p["footprint"].split(":")[1] for p in items), lcsc]
        )
    return sorted(rows, key=lambda r: (r[0], r[3]))


SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "": 1.0}


def si(text):
    """'4k7', '100n', '330R', '10kΩ', '100nF', '2.2uF' -> float."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµmkMR]?)(\d*)\s*[ΩFH]?", text.strip())
    if not m:
        return None
    whole, prefix, fraction = m.groups()
    prefix = "" if prefix == "R" else prefix
    return float(f"{whole}.{fraction}" if fraction else whole) * SI[prefix]


def attribute(record, name):
    return next((a["attribute_value_name"] for a in record.get("attributes") or [] if a["attribute_name_en"] == name), None)


def easyeda_cutout(lcsc):
    """Whether the downloaded footprint has a board cut-out: a SOLIDREGION shape whose layer tag is npth."""
    result = json.loads((CACHE / f"{lcsc}.easyeda.json").read_text()).get("result") or {}
    shapes = result.get("packageDetail", {}).get("dataStr", {}).get("shape", [])
    return any("SOLIDREGION" in str(s) and "npth" in str(s).lower() for s in shapes)


def normalised(mpn):
    return re.sub(r"[^A-Z0-9]", "", (mpn or "").upper())


MAKER_ALIASES = {"CJ": "CHANGJING", "CHANGJIANG": "CHANGJING", "AOS": "ALPHAOMEGA"}


def same_maker(ours, theirs):
    """'TI' and 'Texas Instruments', or 'MDD' and 'MDD(Microdiode Semiconductor)'. True when either is unknown."""
    if not ours or not theirs:
        return True
    words = [w for w in re.split(r"[^A-Z0-9]+", ours.upper()) if w]
    initials = "".join(w[0] for w in re.split(r"[^A-Z0-9]+", theirs.upper()) if w)
    known = normalised(theirs)
    return initials.startswith("".join(words)) or any(MAKER_ALIASES.get(w, w) in known for w in words if len(w) > 1)


def value_problems(part, record):
    problems = []
    ours, theirs = normalised(part["mpn"]), normalised(record["componentModelEn"])
    if ours and not (ours.startswith(theirs) or theirs.startswith(ours)):
        problems.append(f"manufacturer part {record['componentModelEn']!r}, circuit wants {part['mpn']!r}")
    words = part["value"].split()
    kind = part["footprint"].split(":")[1][:2]
    if kind in ("R_", "C_") and words and "NTC" not in words:
        name = "Resistance" if kind == "R_" else "Capacitance"
        wanted, actual = si(words[0]), si(attribute(record, name) or "")
        if wanted is None or actual is None or not math.isclose(wanted, actual, rel_tol=1e-6):
            problems.append(f"{name} {attribute(record, name)!r}, circuit wants {words[0]!r}")
    rated = next((w for w in words[1:] if w.endswith("V")), None)
    if rated:
        actual = attribute(record, "Voltage Rating") or attribute(record, "Voltage Rated")
        if actual is None or si(actual.rstrip("V")) < si(rated.rstrip("V")):
            problems.append(f"voltage rating {actual!r}, circuit wants at least {rated}")
    return problems


PIN_ALIASES = {
    "CAT": "K",
    "CATHODE": "K",
    "AN": "A",
    "ANODE": "A",
    "COL": "C",
    "EM": "E",
    "EP": "EPAD",
    "G": "GND",
    "VSS": "GND",
    "GNDPAD": "EPAD",
    "VO": "VOUT",
    "VI": "VIN",
    # series diode pair (BAT54S): the junction is "AK" in EasyEDA
    "AK": "COM",
    "KA": "COM",
    # comparators and op-amps: IN+ / + , channel A / B = 1 / 2
    "+": "IN+",
    "-": "IN-",
    "OUTA": "OUT1",
    "INA-": "IN1-",
    "INA+": "IN1+",
    "OUTB": "OUT2",
    "INB-": "IN2-",
    "INB+": "IN2+",
}
# One supply pin has many names. Two names of the same rail are never a pinout difference.
SAME_PIN = ({"V+", "VCC", "VCC+", "VDD"}, {"V-", "GND", "VEE", "VEEGND"})


def canonical_pin(ref, name):
    """Comparable form of a pin name, or None when it says nothing (a number,
    'Pin_3', empty). Diode cathodes are 'C' in JLCPCB's symbols."""
    text = re.sub(r"[^A-Z0-9+\-]", "", (name or "").upper()).replace("0", "O")
    if not text or re.fullmatch(r"(PIN)?[O0-9]+", text.replace("O", "0")):
        return None
    if ref.startswith("D") and text in ("C", "-"):
        return "K"
    if ref.startswith("D") and text == "+":
        return "A"
    return PIN_ALIASES.get(text, text)


def name_problems(ref, ours, theirs):
    """Pin numbers whose function in our symbol differs from the reference."""
    problems = []
    for number, name in sorted(ours.items(), key=lambda item: (len(item[0]), item[0])):
        a, b = canonical_pin(ref, name), canonical_pin(ref, theirs.get(number, ""))
        # 'PG10' and 'PG10-NRST' name the same MCU pin with and without its alternate function
        same = (
            a == b
            or any({a, b} <= rail for rail in SAME_PIN)
            or (
                a
                and b
                and re.fullmatch(r"P[A-K]\d+", a.split("-")[0].replace("O", "0") or "")
                and a.split("-")[0] == b.split("-")[0]
            )
        )
        if a and b and not same:
            problems.append(f"pin {number} is {name!r} in our symbol but {theirs[number]!r} in the reference")
    return problems


@dataclass
class Check:
    ref: str
    lcsc: str
    footprint: str
    assembly: str = "jlc"
    jlc_footprint: str = ""
    placement: Placement | None = None
    stock: int | None = None
    library: str = ""
    standard_only: bool = False  # JLCPCB places it only in Standard, not Economic assembly
    problems: list = field(default_factory=list)
    notes: list = field(default_factory=list)  # accepted by the project, but not verified


PAD_MAPS = REPO / "hardware/product/jlc_pad_maps.yaml"
PINOUTS = REPO / "hardware/product/pinouts.yaml"
REFERENCE = REPO / "hardware/product/jlc_reference.json"
UNVERIFIED_HAND_PARTS = tuple(map(str, project.SPEC.get("tooling", {}).get("unverified_hand_parts", ())))


def load_reference():
    parts = json.loads(REFERENCE.read_text())["parts"]
    old = sorted(lcsc for lcsc, data in parts.items() if "has_board_cutout" not in data)
    if old:
        raise SystemExit(f"{REFERENCE.name} does not say whether {', '.join(old[:5])} need a cut-out: run `board jlc snapshot`")
    return parts


def supplier_data(lcsc, *, refresh=False):
    """JLCPCB record plus EasyEDA footprint and pin names. Footprint and pads are None for a part EasyEDA has no
    footprint for; pinouts.yaml must then hold the manufacturer's land pattern."""
    record = jlc_record(lcsc, refresh=refresh)
    try:
        footprint, pads = easyeda_pads(lcsc, refresh=refresh)
        pin_names = easyeda_pin_names(lcsc, refresh=False)
    except (KeyError, TypeError):
        footprint, pads, pin_names = None, None, {}
    return {
        "record": record,
        "footprint": footprint,
        "pads": pads,
        "pin_names": pin_names,
        "has_board_cutout": easyeda_cutout(lcsc),
    }


def reference_key(part):
    """The JLCPCB number whose footprint and symbol verify the part: the part
    itself, or a footprint reference for a part bought elsewhere."""
    return part["lcsc"] or part.get("footprint_ref", "")


def snapshot(*, cached=False):
    """Reference every part of every generated variant that has a JLCPCB
    number, hand-fitted ones included (run gen_circuits.py for each variant
    first), so CI can check all of them offline."""
    sources = sorted((REPO / "hardware/build").glob("*/*/parts.json"))
    lcscs = sorted({reference_key(p) for path in sources for p in json.loads(path.read_text())} - {""})
    parts, notices = {}, set()
    for lcsc in lcscs:
        if cached:
            for suffix in ("jlc", "easyeda"):
                path = CACHE / f"{lcsc}.{suffix}.json"
                if not path.exists():
                    raise FileNotFoundError(f"Missing cached supplier data: {path}")
        data = supplier_data(lcsc, refresh=not cached)
        record = data["record"]
        data["record"] = {
            key: record[key]
            for key in (
                "componentModelEn",
                "componentBrandEn",
                "componentSpecificationEn",
                "dataManualUrl",
                "componentLibraryType",
                "componentProductType",
            )
            if key in record
        }
        data["record"]["attributes"] = [
            a
            for a in record.get("attributes") or []
            if a["attribute_name_en"]
            in ("Resistance", "Capacitance", "Voltage Rating", "Voltage Rated", "Operating Temperature")
        ]
        parts[lcsc] = data
        raw = json.loads((CACHE / f"{lcsc}.easyeda.json").read_text())
        drawing = raw["result"]["packageDetail"]["dataStr"] if raw.get("result") else {}
        notice = drawing.get("head", {}).get("license")
        if notice:
            notices.add(notice)
    document = {
        "source": "嘉立创EDA/EasyEDA官方库 (JLCEDA/EasyEDA Official Library) and JLCPCB catalogue",
        "source_links": ["https://lceda.cn/", "https://easyeda.com", JLC_URL, EASYEDA_URL],
        "source_notices": sorted(notices),
        "parts": parts,
    }
    REFERENCE.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {len(parts)} supplier references to {REFERENCE.relative_to(REPO)} (no stock data)")


def our_pads(fp):
    import pcbnew

    pads = []
    for pad in fp.Pads():
        if pad.GetNumber() and pad.GetNetname():
            box = pad.GetBoundingBox()
            pads.append(
                Pad(
                    pad.GetNumber(),
                    pcbnew.ToMM(box.GetLeft()),
                    -pcbnew.ToMM(box.GetBottom()),
                    pcbnew.ToMM(box.GetRight()),
                    -pcbnew.ToMM(box.GetTop()),
                )
            )
    return pads


def check_pinout(check, fp, part, pinout):
    """Hand-fitted part without a JLCPCB record: the cited manufacturer pinout."""
    theirs = [(n, x, y) for n, pts in pinout["pads"].items() for x, y in (pts if isinstance(pts[0], list) else [pts])]
    check.jlc_footprint = "pinouts.yaml"
    check.placement = fit(our_pads(fp), theirs, fp.IsFlipped(), kicad_rot=fp.GetOrientationDegrees())
    if check.placement is None:
        check.problems.append(
            f"the manufacturer pinout (pads {sorted(pinout['pads'])}) does not land pin for "
            f"pin on our footprint: wrong package or pin mapping"
        )
    check.problems += name_problems(check.ref, part.get("pins", {}), pinout.get("names", {}))
    check.problems += net_problems(fp, pinout.get("nets", {}))


def has_opening(fp):
    """Whether our footprint opens the board: an outline of its own or an unplated hole."""
    import pcbnew

    return any(item.GetLayer() == pcbnew.Edge_Cuts for item in fp.GraphicalItems()) or any(
        pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH for pad in fp.Pads()
    )


def net_problems(fp, wanted_nets):
    nets = {pad.GetNumber(): pad.GetNetname() for pad in fp.Pads() if pad.GetNumber()}
    problems = []
    for number, wanted in wanted_nets.items():
        allowed = wanted if isinstance(wanted, list) else [wanted]
        if nets.get(number) not in allowed:
            problems.append(f"pin {number} carries {nets.get(number)!r}, the pinout wants {wanted!r}")
    return problems


def check_board(pcb, parts, *, live=False):
    """One Check per footprint of a pcbnew board: JLC-assembled parts against
    their JLCPCB record (part, value, rating, stock in live mode) and every
    part, hand-fitted ones included, against a JLCPCB/EasyEDA footprint and
    symbol (pin for pin and pin names) or a cited manufacturer pinout."""
    import yaml

    pad_maps, pinouts = ((yaml.safe_load(f.read_text()) or {}) if f.exists() else {} for f in (PAD_MAPS, PINOUTS))
    supplier = {} if live else load_reference()
    by_ref = {p["ref"]: p for p in parts}
    quantity = {}
    for p in parts:
        if p["assembly"] == "jlc":
            quantity[p["lcsc"]] = quantity.get(p["lcsc"], 0) + 1
    checks = []
    for fp in sorted(pcb.Footprints(), key=lambda fp: fp.GetReference()):
        part = by_ref[fp.GetReference()]
        if part["assembly"] == "none":  # copper only: nothing to source
            continue
        key = reference_key(part)
        check = Check(fp.GetReference(), key, str(fp.GetFPID().GetLibItemName()), part["assembly"])
        checks.append(check)
        if not key:
            if part["mpn"] in pinouts:
                check_pinout(check, fp, part, pinouts[part["mpn"]])
            else:
                problem = (
                    f"{part['mpn'] or part['value']!r} has neither a JLCPCB number nor a cited pinout in {PINOUTS.name}"
                )
                # tooling.unverified_hand_parts names parts the project accepts without a pinout; they stay visible
                accepted = part["assembly"] == "hand" and part["mpn"] in UNVERIFIED_HAND_PARTS
                (check.notes if accepted else check.problems).append(problem)
            continue
        try:
            if live and key not in supplier:
                supplier[key] = supplier_data(key, refresh=True)
            data = supplier[key]
            record = data["record"]
            check.jlc_footprint, theirs = data["footprint"], data["pads"]
        except (OSError, KeyError, TypeError, ValueError) as error:
            check.problems.append(f"no JLCPCB data: {error}")
            continue
        check.library = record.get("componentLibraryType", "")
        if part["lcsc"]:
            check.problems += value_problems(part, record)
            if not same_maker(part.get("mfr", ""), record.get("componentBrandEn", "")):
                check.notes.append(f"{key} is made by {record['componentBrandEn']}, the circuit names {part['mfr']}")
        check.standard_only = part["assembly"] == "jlc" and record.get("componentProductType") == STANDARD_ONLY
        if data.get("has_board_cutout") and not has_opening(fp):
            check.problems.append(f"{key} needs a board cut-out, which our footprint lacks: its leads end above a flat board")
        if live and part["assembly"] == "jlc":
            check.stock = int(record.get("stockCount") or 0)
            if check.stock < quantity[key] * ORDER_BOARDS and not part.get("stock_optional"):
                check.problems.append(f"stock {check.stock} < {quantity[key] * ORDER_BOARDS} needed")
        if theirs is None:  # JLCPCB places it, but EasyEDA has no footprint
            if part["mpn"] in pinouts:
                check_pinout(check, fp, part, pinouts[part["mpn"]])
            else:
                check.problems.append(
                    f"{key} has no EasyEDA footprint and {part['mpn']!r} no cited pinout in {PINOUTS.name}"
                )
            continue
        pad_map = pad_maps.get(key, {}).get("map")
        ours = our_pads(fp)
        check.placement = fit(ours, theirs, fp.IsFlipped(), pad_map, fp.GetOrientationDegrees())
        if check.placement is None:
            check.problems.append(
                f"JLCPCB footprint {check.jlc_footprint} (pads "
                f"{sorted({n for n, _, _ in theirs})}) does not land pin for pin on ours "
                f"({sorted({p.number for p in ours})}): wrong package or pin mapping"
            )
        if not pad_map:
            check.problems += name_problems(check.ref, part.get("pins", {}), data.get("pin_names", {}))
    return checks


def stock(boards=ORDER_BOARDS):
    """Live JLCPCB stock, unit price and library type of every LCSC part on
    every generated board of the active variant; returns the parts short of
    `boards` sets. Extended parts each add JLCPCB's per-order feeder fee."""
    variant = project.VARIANT
    need = {}
    for path in sorted((REPO / "hardware/build" / variant).glob("*/parts.json")):
        if path.parent.name == "panel":
            continue
        for p in json.loads(path.read_text()):
            if p["lcsc"]:
                need[p["lcsc"]] = need.get(p["lcsc"], 0) + 1
    short = []
    print(f"{variant}: {'LCSC':11} {'MPN':28} {'qty':>3} {'stock':>9} {'USD':>7} library")
    for lcsc, qty in sorted(need.items()):
        record = jlc_record(lcsc, refresh=True)
        prices = record.get("prices") or record.get("jlcPrices") or [{}]
        count = int(record.get("stockCount") or 0)
        print(
            f"{variant}: {lcsc:11} {record.get('componentModelEn', '?')[:28]:28} {qty:3} {count:9} "
            f"{prices[0].get('productPrice', '?')!s:>7} {record.get('componentLibraryType', '?')}"
        )
        if count < qty * boards:
            short.append((lcsc, count, qty * boards))
    for lcsc, count, wanted in short:
        print(f"SHORT {lcsc}: stock {count} < {wanted} for {boards} boards")
    return short


def assembly_tier(checks):
    """The JLCPCB assembly service a board needs: one "Standard Only" part rules out Economic."""
    forcing = [f"{c.ref} {c.lcsc}" for c in checks if c.standard_only]
    return f"needs JLCPCB Standard assembly, Economic refuses {', '.join(forcing)}" if forcing else ""


def check_stored(boards):
    """Print every part of the stored boards against the committed reference; True when all are right."""
    import pcbnew

    good = True
    for board in boards:
        checks = check_board(pcbnew.LoadBoard(str(project.layout_path(board))), project.parts(board))
        if tier := assembly_tier(checks):
            print(f"{board}: {tier}")
        for c in checks:
            where = (
                f"rot {c.placement.rotation:3d} at ({c.placement.x:.2f}, {c.placement.y:.2f})" if c.placement else "no fit"
            )
            result = "; ".join(c.problems) or ("NOT CHECKED: " + "; ".join(c.notes) if c.notes else "OK")
            print(f"{board:10} {c.ref:5} {c.lcsc:10} {c.footprint:38} {where}  {result}")
            good &= not c.problems
    return good


def main(argv):
    import argparse

    parser = argparse.ArgumentParser(prog="board jlc")
    parser.add_argument("command", choices=["check", "snapshot", "stock"])
    parser.add_argument("names", nargs="*", help="boards to check (default: all)")
    parser.add_argument("--cached", action="store_true")
    parser.add_argument("--boards", type=int, default=ORDER_BOARDS)
    args = parser.parse_args(argv)
    if args.command == "check":
        return 0 if check_stored(args.names or project.all_boards(project.SPEC, project.VARIANT)) else 1
    if args.command == "stock":
        return 1 if stock(args.boards) else 0
    snapshot(cached=args.cached)
    return 0
