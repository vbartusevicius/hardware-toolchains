"""Helpers for the SKiDL circuit sources.

Every part carries sourcing fields (Manufacturer / Manufacturer_Part_Number / LCSC / Source / Assembly).
Resistors and capacitors take their LCSC part from PASSIVES in hardware/circuits/project.py; a passive without
an entry stops the build. Assembly is "jlc" (placed by JLCPCB), "hand" or "none" (copper only, nothing to buy).
"""

from skidl import KICAD9 as KICAD
from skidl import Net, Part

from boardkit import project

REPO_ROOT = project.REPO
SPEC_PATH = project.spec_path()
_HOOKS = project.hooks()
PASSIVES = getattr(_HOOKS, "PASSIVES", {})
LIBRARY = getattr(_HOOKS, "LIBRARY", "")
PROJECT_LIB = project.CIRCUITS / "lib" / f"{LIBRARY}.kicad_sym"
PLACE_BLOCK = "misc"


def block(name):
    """Set the functional block recorded on subsequently created parts."""
    global PLACE_BLOCK
    PLACE_BLOCK = name


def passive_source(symbol, value, footprint):
    package = footprint.split(":")[1].split("_")[1]
    key = (symbol, value.split(" 1%")[0], package)
    if key not in PASSIVES:
        raise KeyError(f"no verified LCSC part for {key}; add it to PASSIVES")
    lcsc, mfr, mpn = PASSIVES[key]
    return {"Manufacturer": mfr, "Manufacturer_Part_Number": mpn, "LCSC": lcsc}


def part(lib, symbol, value="", footprint="", fields=None, ref=None):
    """Instantiate a stock or project-library part with sourcing fields."""
    p = Part(
        str(PROJECT_LIB) if lib == LIBRARY else lib, symbol, tool=KICAD, tag=PLACE_BLOCK, **({"ref": ref} if ref else {})
    )
    if value:
        p.value = value
    if footprint:
        p.footprint = footprint
    p.fields["Place"] = PLACE_BLOCK
    p.fields["Assembly"] = "jlc"
    for key, val in (fields or {}).items():
        p.fields[key] = val
    if lib == "Device" and symbol in ("R", "C"):
        for key, val in passive_source(symbol, value, footprint).items():
            p.fields[key] = val
    return p


def src(mpn="", mfr="", lcsc="", source="", hand=False, footprint_ref="", board_only=False, stock_optional=False):
    """Sourcing fields. `footprint_ref`: a JLCPCB/EasyEDA number whose footprint verifies ours pin for pin when the
    part itself is bought elsewhere. `board_only`: copper only (test or programming pad). `stock_optional`: a
    release does not fail when JLCPCB has none."""
    fields = {
        "Manufacturer": mfr,
        "Manufacturer_Part_Number": mpn,
        "LCSC": lcsc,
        "Source": source,
        "Footprint_Reference": footprint_ref,
    }
    if board_only:
        fields["Assembly"] = "none"
    if hand:
        fields["Assembly"] = "hand"
    if stock_optional:
        fields["Stock_Optional"] = "yes"
    return fields


def power(name):
    """Attach a stock power symbol to (creating) a named net."""
    net = Net(name)
    sym = Part("power", name, tool=KICAD, tag="power")
    sym.footprint = ""  # power symbols have no footprint; silences the netlist check
    sym["1"] += net
    return net


def power_flag(net):
    flag = Part("power", "PWR_FLAG", tool=KICAD, tag="power")
    flag.footprint = ""
    flag["1"] += net


def drive_pin(part_obj, pin, net):
    part_obj[pin] += net
