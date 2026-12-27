"""Write KiCad's global library tables, so scripts find footprints without starting KiCad once."""

import os
import re
import shutil
from pathlib import Path

TEMPLATES = Path("/usr/share/kicad/template")
CONFIG = Path.home() / ".config" / "kicad"
# Projects keep their own footprints here; the repository is mounted at /work.
PROJECT_LIB = (
    '  (lib (name "gateway_fp")(type "KiCad")(uri "/work/hardware/circuits/lib/gateway_fp.pretty")'
    '(options "")(descr "project footprints"))\n'
)

table = (TEMPLATES / "fp-lib-table").read_text(encoding="utf-8").rstrip()
assert table.endswith(")"), "unexpected fp-lib-table format"
table = table[:-1].rstrip() + "\n" + PROJECT_LIB + ")\n"
# kinet2pcb 1.1.4 compares the type with its quotes still on, so it would skip every library.
table = re.sub(r'\(type\s+"([^"]+)"\)', r"(type \1)", table)

# KiCad reads the versioned folder, kinet2pcb the one above it.
for folder in (CONFIG, CONFIG / "10.0"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fp-lib-table").write_text(table, encoding="utf-8")
shutil.copy(TEMPLATES / "sym-lib-table", CONFIG / "10.0" / "sym-lib-table")

# KiCad writes settings next to the tables, whatever user the container runs as.
for path in (CONFIG.parent, *CONFIG.parent.rglob("*")):
    os.chmod(path, 0o777 if path.is_dir() else 0o666)
