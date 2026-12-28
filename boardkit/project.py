"""Where the project is, its merged spec and its active variant.

The root is $HARDWARE_ROOT, else the nearest folder at or above the working directory that holds
hardware/product/spec.yaml, else /work. $HARDWARE_VARIANT picks a variant; the default is the spec's
`default_variant`, else its `active_variant`. hardware/circuits/variants/<variant>/spec.yaml, when present, is
merged over the shared spec.

hardware/circuits/project.py (optional) holds what only the project knows:
    PASSIVES                                 {(symbol, value, package): (LCSC, manufacturer, MPN)}
    LIBRARY                                  name used in part() for hardware/circuits/lib/<LIBRARY>.kicad_sym
    derived(variant)                         extra entries for the generated section of the spec
    assembly_parts(variant, spec, parts)     hand-fitted and off-board parts; parts = {board: [part, ...]}
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


def find_root() -> Path:
    if os.environ.get("HARDWARE_ROOT"):
        return Path(os.environ["HARDWARE_ROOT"]).resolve()
    here = Path.cwd()
    return next((p for p in (here, *here.parents) if (p / "hardware/product/spec.yaml").exists()), Path("/work"))


REPO = find_root()
BASE_PATH = REPO / "hardware/product/spec.yaml"
CIRCUITS = REPO / "hardware/circuits"
BUILD = REPO / "hardware/build"


def merge(base, overrides):
    result = copy.deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _base():
    return yaml.safe_load(BASE_PATH.read_text()) if BASE_PATH.exists() else {}


def variant_name(base=None):
    base = _base() if base is None else base
    name = os.environ.get("HARDWARE_VARIANT") or base.get("default_variant") or base.get("active_variant") or "v1"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise ValueError(f"Invalid hardware variant: {name}")
    return name


def spec_path():
    """The file that defines the active variant; the generated section is written there."""
    base = _base()
    name = variant_name(base)
    path = CIRCUITS / "variants" / name / "spec.yaml"
    if path.exists():
        return path
    if name != base.get("active_variant", name):
        raise ValueError(f"Invalid hardware variant: {name} (no {path.relative_to(REPO)})")
    return BASE_PATH


def load_spec():
    base, selected = _base(), spec_path()
    return base if selected == BASE_PATH else merge(base, yaml.safe_load(selected.read_text()))


def run(*cmd):
    """Run a command, with a temporary folder of its own: KiCad's exports use fixed names in it, so two exports at the
    same time would mix their files."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(cmd, check=True, capture_output=True, text=True, env={**os.environ, "TMPDIR": tmp})


def all_boards(spec, variant):
    """Every board that is generated, checked and released: the panel's, then those ordered on their own."""
    v = spec["variants"][variant]
    return [*v["boards"], *v.get("accessory_boards", []), *v.get("legacy_boards", [])]


SPEC = load_spec()
VARIANT = SPEC.get("active_variant") or variant_name(SPEC)


def layout_path(board, variant=VARIANT):
    return REPO / "hardware/layout" / variant / board / f"{board}.kicad_pcb"


def plan_path(board, variant=VARIANT):
    return CIRCUITS / "variants" / variant / f"layout_{board}.yaml"


def load_plan(board, variant=VARIANT):
    return yaml.safe_load(plan_path(board, variant).read_text())


def parts(board, variant=VARIANT):
    return json.loads((BUILD / variant / board / "parts.json").read_text())


def release_name():
    """Folder under hardware/releases/."""
    return SPEC.get("product", {}).get("release", VARIANT)


def assembly_parts_path():
    """The variant's own list when it has one, else the product's."""
    own = CIRCUITS / "variants" / VARIANT / "assembly_parts.yaml"
    return (
        own
        if own.exists() or not (REPO / "hardware/product/assembly_parts.yaml").exists()
        else REPO / "hardware/product/assembly_parts.yaml"
    )


def hooks():
    """hardware/circuits/project.py as a module, or None."""
    path = CIRCUITS / "project.py"
    if not path.exists():
        return None
    name = "boardkit_project_hooks"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def add_circuits_to_path():
    if str(CIRCUITS) not in sys.path:
        sys.path.insert(0, str(CIRCUITS))
