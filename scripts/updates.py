#!/usr/bin/env python3
"""List pinned tools that have a newer release. Exit 0: all current, 1: updates, 2: could not check."""

from __future__ import annotations

import datetime as dt
import json
import lzma
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Held back on purpose: name -> reason. Shown in the report, but not counted as an update.
HOLD = {
    "cadquery-ocp": "CadQuery 2.8.0 needs a version below 8",
}
MIN_AGE_DAYS = 7  # same as scripts/lock.sh


def fetch(url: str) -> bytes:
    headers = {"User-Agent": "hardware-toolchains-updates"}
    if url.startswith("https://api.github.com/") and os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return r.read()


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def arg(name: str) -> str:
    return re.search(rf"^ARG {name}=(\S+)", (ROOT / "Dockerfile").read_text(), re.M).group(1)


def newest_on_pypi(name: str) -> str:
    limit = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=MIN_AGE_DAYS)
    good = []
    for version, files in json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))["releases"].items():
        files = [f for f in files if not f["yanked"]]
        if re.fullmatch(r"[\d.]+(\.post\d+)?", version) and files:
            uploaded = min(dt.datetime.fromisoformat(f["upload_time_iso_8601"].replace("Z", "+00:00")) for f in files)
            if uploaded < limit:
                good.append(version)
    return max(good, key=version_key)


def newest_kicad() -> tuple[str, str]:
    """Newest Debian snapshot and the KiCad version in its trixie-backports."""
    now = dt.datetime.now(dt.timezone.utc)
    months = [now, now.replace(day=1) - dt.timedelta(days=1)]
    stamps: list[str] = []
    for m in months:
        page = fetch(f"https://snapshot.debian.org/archive/debian/?year={m.year}&month={m.month}").decode()
        stamps = re.findall(r'href="(?:\./)?(\d{8}T\d{6}Z)/"', page)
        if stamps:
            break
    url = f"https://snapshot.debian.org/archive/debian/{stamps[-1]}/dists/trixie-backports/main/binary-amd64/Packages.xz"
    packages = lzma.decompress(fetch(url)).decode()
    return stamps[-1], re.search(r"^Package: kicad\n(?:.+\n)*?Version: (\S+)", packages, re.M).group(1)


def main() -> int:
    rows: list[tuple[str, str, str]] = []
    snapshot, kicad = newest_kicad()
    rows.append((f"kicad (Debian snapshot {snapshot})", arg("KICAD_VERSION"), kicad))
    release = json.loads(fetch("https://api.github.com/repos/parisxmas/fastroute/releases/latest"))
    rows.append(("fastroute", arg("FASTROUTE_VERSION"), release["tag_name"].lstrip("v")))
    release = json.loads(fetch("https://api.github.com/repos/drandyhaas/KiCadRoutingTools/releases/latest"))
    rows.append(("KiCadRoutingTools", arg("KRT_VERSION"), release["tag_name"].lstrip("v")))
    pins: dict[str, str] = {}
    for path in sorted((ROOT / "requirements").glob("*.in")):
        pins.update(re.findall(r"^([\w.-]+)==(\S+)", path.read_text(), re.M))
    rows += [(name, have, newest_on_pypi(name)) for name, have in sorted(pins.items(), key=lambda p: p[0].lower())]

    newer = [r for r in rows if version_key(r[2]) > version_key(r[1])]
    updates = [r for r in newer if r[0] not in HOLD]
    print("| Tool | Pinned | Newest | |\n| --- | --- | --- | --- |")
    for name, have, new in newer:
        print(f"| {name} | {have} | {new} | {'held: ' + HOLD[name] if name in HOLD else 'update'} |")
    print(f"\n{len(updates)} of {len(rows)} tools have an update. How to apply it: README, \"Updating\".")
    return 1 if updates else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # any failure means the comparison is incomplete
        print(f"could not check: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
