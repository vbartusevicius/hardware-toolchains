"""The `board` command on a small project of two boards: circuits, release and panel, without the network."""

import csv
import json
import math
import os
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import run

SPEC = """
active_variant: v1
product: {name: demo, release: v1}
variants: {v1: {boards: [main, ui]}}
tooling: {panel: {ref_offsets: {ui: 100}}}
"""
HOOKS = 'PASSIVES = {("R", "1k", "0805"): ("C17513", "UNI-ROYAL", "0805W8F1001T5E")}\n'
CIRCUIT = """
from common import part, src
from skidl import Net

NET_CLASSES = {}


def build():
    for i in (1, 2):
        r = part("Device", "R", "1k", "Resistor_SMD:R_0805_2012Metric", ref=f"R{i}")
        Net(f"A{i}").connect(r[1])
        Net(f"B{i}").connect(r[2])
    q = part("Transistor_BJT", "MMBT3904", "MMBT3904", "Package_TO_SOT_SMD:SOT-23",
             src("MMBT3904", "onsemi", "C20526"), ref="Q1")
    j = part("Connector_Generic", "Conn_01x02", "OUT", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
             src("PZ254V-11-02P", "XFCN", "C492401", hand=True), ref="J1")
    for name, pin in (("BASE", q[1]), ("EMIT", q[2]), ("COLL", q[3]), ("O1", j[1]), ("O2", j[2])):
        Net(name).connect(pin)
"""
WIDTH, HEIGHT = 40, 30
PLACES = {"R1": (10, 10, 0, False), "R2": (10, 20, 90, False), "Q1": (20, 15, 90, True), "J1": (30, 15, 0, False)}
# JLCPCB draws its SOT-23 turned by 180 degrees against KiCad's; y up, pin 1 = base
SOT23 = [["1", 1.0, -0.95], ["2", 1.0, 0.95], ["3", -1.0, 0.0]]


def supplier(model, package, footprint, pads, names, **attributes):
    return {
        "record": {
            "componentModelEn": model,
            "componentBrandEn": "",
            "componentSpecificationEn": package,
            "dataManualUrl": "",
            "componentLibraryType": "base",
            "attributes": [{"attribute_name_en": k, "attribute_value_name": v} for k, v in attributes.items()],
        },
        "footprint": footprint,
        "pads": pads,
        "pin_names": names,
        "has_board_cutout": False,
    }


REFERENCE = {
    "C17513": supplier("0805W8F1001T5E", "0805", "R0805", [["1", -0.95, 0], ["2", 0.95, 0]], {}, Resistance="1kΩ"),
    "C20526": supplier("MMBT3904", "SOT-23", "SOT-23-3", SOT23, {"1": "B", "2": "E", "3": "C"}),
    "C492401": supplier("PZ254V-11-02P", "2.54mm", "HDR-2", [["1", 0, 1.27], ["2", 0, -1.27]], {}),
}


def lay_out(netlist, target):
    """What a project's layout step leaves behind: placed parts and an outline."""
    import pcbnew

    target.parent.mkdir(parents=True)
    run("kinet2pcb", "-i", str(netlist), "-o", str(target))
    board = pcbnew.LoadBoard(str(target))
    mm = pcbnew.FromMM
    for fp in board.GetFootprints():
        x, y, angle, back = PLACES[fp.GetReference()]
        fp.SetPosition(pcbnew.VECTOR2I(mm(x), mm(-y)))
        if back:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetOrientationDegrees(angle)
    corners = [(0, 0), (WIDTH, 0), (WIDTH, -HEIGHT), (0, -HEIGHT)]
    for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1], strict=True):
        edge = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetStart(pcbnew.VECTOR2I(mm(x0), mm(y0)))
        edge.SetEnd(pcbnew.VECTOR2I(mm(x1), mm(y1)))
        edge.SetWidth(mm(0.05))
        board.Add(edge)
    pcbnew.SaveBoard(str(target), board)
    target.with_suffix(".kicad_dru").write_text("(version 1)\n")


def rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir="/work")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.environment = {**os.environ}
        os.environ.update(HARDWARE_ROOT=str(cls.root), JLC_LIVE="0")
        cls.addClassCleanup(lambda: (os.environ.clear(), os.environ.update(cls.environment)))
        variant = cls.root / "hardware/circuits/variants/v1"
        variant.mkdir(parents=True)
        product = cls.root / "hardware/product"
        product.mkdir()
        (product / "spec.yaml").write_text(SPEC)
        (product / "jlc_reference.json").write_text(json.dumps({"parts": REFERENCE}))
        (cls.root / "hardware/circuits/project.py").write_text(HOOKS)
        (cls.root / "hardware/circuits/common.py").write_text("from boardkit.common import *\n")
        for board in ("main", "ui"):
            (variant / f"{board}.py").write_text(CIRCUIT)
            (variant / f"layout_{board}.yaml").write_text(
                f"frame: {{size: {{x: {WIDTH}, y: {HEIGHT}}}}}\nheights: {{default: 1.5}}\n"
            )
        run("board", "circuits", cwd=str(cls.root))
        for board in ("main", "ui"):
            build = cls.root / "hardware/build/v1" / board
            lay_out(build / f"{board}.net", cls.root / f"hardware/layout/v1/{board}/{board}.kicad_pcb")
        cls.log = run("board", "release", cwd=str(cls.root))
        cls.release = cls.root / "hardware/releases/v1"

    def test_placement_lands_on_the_pads(self):
        """CPL angle: turned counter-clockwise as seen from the part's own side; checked on JLCPCB's preview."""
        import pcbnew

        for folder in ("main", "ui", "panel"):
            pcb = pcbnew.LoadBoard(str(self.release / folder / f"{folder}.kicad_pcb"))
            placed = [r for r in rows(self.release / folder / f"{folder}_cpl_jlc.csv") if r["Designator"][0] == "Q"]
            self.assertEqual(len(placed), 2 if folder == "panel" else 1)
            for r in placed:
                self.assertEqual(r["Layer"], "Bottom")
                pads = {p.GetNumber(): p for p in pcb.FindFootprintByReference(r["Designator"]).Pads()}
                a = math.radians(float(r["Rotation"]))
                for number, x, y in SOT23:
                    turned = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
                    at = float(r["Mid X"][:-2]) - turned[0], float(r["Mid Y"][:-2]) + turned[1]
                    point = pcbnew.VECTOR2I(pcbnew.FromMM(at[0]), pcbnew.FromMM(-at[1]))
                    self.assertTrue(pads[number].HitTest(point), f"{folder} {r['Designator']} pad {number}")

    def test_files_are_complete(self):
        for folder in ("main", "ui", "panel"):
            out = self.release / folder
            with zipfile.ZipFile(out / f"{folder}_odb.zip") as z:
                names = z.namelist()
                components = b"".join(z.read(n) for n in names if n.endswith("/components")).decode()
            self.assertTrue(any(n.endswith("eda/data") for n in names))
            self.assertIn("0805W8F1001T5E", components)
            with zipfile.ZipFile(out / f"{folder}_gerbers.zip") as z:
                self.assertTrue(any(n.endswith("-Edge_Cuts.gbr") for n in z.namelist()))
            self.assertTrue((out / f"{folder}_bom_jlc.csv").exists())
        self.assertGreater((self.release / "main/main_assembly.pdf").stat().st_size, 1000)
        self.assertGreater((self.release / "main/main.step").stat().st_size, 1000)

    def test_hand_fitted_parts_are_ordered_but_not_placed(self):
        out = self.release / "main"
        self.assertEqual([r["Designator"] for r in rows(out / "main_hand_fit.csv")], ["J1"])
        for name in ("main_cpl.csv", "main_cpl_jlc.csv"):
            self.assertEqual({r["Designator"] for r in rows(out / name)}, {"R1", "R2", "Q1"}, name)
        order = {r["LCSC Part Number"]: int(r["Quantity"]) for r in rows(self.release / "order_lcsc.csv")}
        self.assertEqual(order, {"C17513": 4, "C20526": 2, "C492401": 2})

    def test_photos_share_one_scale_and_name_parts_without_a_model(self):
        import pcbnew
        from PIL import Image

        bare = self.root / "bare.kicad_pcb"
        board = pcbnew.LoadBoard(str(self.root / "hardware/layout/v1/main/main.kicad_pcb"))
        board.FindFootprintByReference("R1").Models().clear()
        pcbnew.SaveBoard(str(bare), board)
        log = run("board", "photo", "--out", str(self.root / "docs"), "main", str(bare), cwd=str(self.root))
        self.assertRegex(log, r"bare: NO 3D MODEL, not in the picture: R1\n")
        self.assertNotIn("main: NO 3D MODEL", log)
        widths = []
        for name in ("main-top", "main-bottom", "bare-top"):
            image = Image.open(self.root / f"docs/{name}.png")
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.getchannel("A").histogram()[1:200], [0] * 199, "the floor shadow is still there")
            self.assertAlmostEqual(image.width / image.height, WIDTH / HEIGHT, delta=0.08, msg=name)
            widths.append(image.width)
        self.assertLess(max(widths) - min(widths), 12)

    def test_a_wrong_part_stops_the_release(self):
        reference = self.root / "hardware/product/jlc_reference.json"
        good = reference.read_text()
        bad = json.loads(good)
        bad["parts"]["C20526"]["pads"] = [["1", 1.0, 0.95], ["2", 1.0, -0.95], ["3", -1.0, 0.0]]  # base and emitter swapped
        reference.write_text(json.dumps(bad))
        try:
            with self.assertRaisesRegex(AssertionError, re.compile("Q1.*does not land pin for pin", re.S)):
                run("board", "jlc", "check", cwd=str(self.root))
        finally:
            reference.write_text(good)

    def test_a_part_for_a_board_cutout_stops_on_a_flat_board(self):
        reference = self.root / "hardware/product/jlc_reference.json"
        good = reference.read_text()
        bad = json.loads(good)
        bad["parts"]["C20526"]["has_board_cutout"] = True
        reference.write_text(json.dumps(bad))
        try:
            with self.assertRaisesRegex(AssertionError, re.compile("Q1.*needs a board cut-out", re.S)):
                run("board", "jlc", "check", cwd=str(self.root))
        finally:
            reference.write_text(good)

    def test_a_reference_without_cutout_data_is_refused(self):
        reference = self.root / "hardware/product/jlc_reference.json"
        good = reference.read_text()
        old = json.loads(good)
        del old["parts"]["C20526"]["has_board_cutout"]
        reference.write_text(json.dumps(old))
        try:
            with self.assertRaisesRegex(AssertionError, "board jlc snapshot"):
                run("board", "jlc", "check", cwd=str(self.root))
        finally:
            reference.write_text(good)

    def test_another_maker_is_reported(self):
        from boardkit.jlc_parts import same_maker

        for ours, theirs, same in (
            ("TI", "Texas Instruments", True),
            ("AOS", "Alpha & Omega Semicon", True),
            ("CJ", "Jiangsu Changjing Electronics Technology Co., Ltd.", True),
            ("MDD", "MDD(Microdiode Semiconductor)", True),
            ("onsemi", "", True),
            ("Littelfuse", "YTL", False),
            ("MDD", "Diodes Incorporated", False),
        ):
            self.assertEqual(same_maker(ours, theirs), same, f"{ours} / {theirs}")

    def test_one_standard_only_part_rules_out_economic_assembly(self):
        from boardkit.jlc_parts import Check, assembly_tier

        economic = Check("R1", "C17414", "R_0805")
        led = Check("D6", "C52941386", "LED", standard_only=True)
        self.assertEqual(assembly_tier([economic]), "")
        self.assertIn("D6 C52941386", assembly_tier([economic, led]))

    def test_a_dropped_connection_is_retried(self):
        import urllib.error
        from unittest import mock

        from boardkit import jlc_parts

        answer = mock.MagicMock()
        answer.__enter__.return_value.read.return_value = b'{"data": 1}'
        path = self.root / "fetched.json"
        dropped = urllib.error.URLError("EOF")
        with mock.patch("urllib.request.urlopen", side_effect=[dropped, answer]), mock.patch("time.sleep"):
            self.assertEqual(jlc_parts.fetch("https://example.com", path), {"data": 1})

    def test_only_polarised_parts_are_marked(self):
        from boardkit.assembly_drawing import mark_kind

        for footprint, value, mark in (
            ("R_0805_2012Metric", "10k", None),
            ("Crystal_SMD_5032-2Pin_5.0x3.2mm", "", None),
            ("SW_SPST_B3U-1000P", "", None),
            ("D_SMA", "SMAJ33A", "cathode"),
            ("D_SMA", "SMAJ40CA", None),  # bidirectional
            ("D_SOD-123", "", "cathode"),
            ("CP_Elec_10x10", "", "plus"),
            ("SOT-23", "", "pin1"),
        ):
            self.assertEqual(mark_kind(footprint, value), mark, footprint)
