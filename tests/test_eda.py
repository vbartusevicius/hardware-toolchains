"""Schematic to fabrication files, with the same tools the projects call."""

import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path

from helpers import run

CIRCUIT = """
import skidl
from skidl import Net, Part, generate_netlist
skidl.set_default_tool(skidl.KICAD9)
r = [Part("Device", "R", value="1k", footprint="Resistor_SMD:R_0805_2012Metric", ref=f"R{i}") for i in (1, 2)]
a, b = Net("A"), Net("B")
for part in r:
    a += part[1]
    b += part[2]
generate_netlist(file_="board.net")
"""


class Eda(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir="/work")
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = Path(tmp.name)

    def test_1_schematic_becomes_a_board(self):
        (self.dir / "circuit.py").write_text(CIRCUIT)
        run("python3", "circuit.py", cwd=self.dir)
        run("kinet2pcb", "-i", "board.net", "-o", "board.kicad_pcb", cwd=self.dir)
        import pcbnew
        board = pcbnew.LoadBoard(str(self.dir / "board.kicad_pcb"))
        self.assertEqual({f.GetReference() for f in board.GetFootprints()}, {"R1", "R2"})
        self.assertTrue(all(len(f.Models()) for f in board.GetFootprints()))

    def test_2_fastroute_connects_it(self):
        import pcbnew
        path = str(self.dir / "board.kicad_pcb")
        board = pcbnew.LoadBoard(path)
        mm = pcbnew.FromMM
        for i, f in enumerate(sorted(board.GetFootprints(), key=lambda f: f.GetReference())):
            f.SetPosition(pcbnew.VECTOR2I(mm(10), mm(10 + 6 * i)))
        edge = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_RECT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetStart(pcbnew.VECTOR2I(0, 0))
        edge.SetEnd(pcbnew.VECTOR2I(mm(20), mm(26)))
        edge.SetWidth(mm(0.1))
        board.Add(edge)
        dsn, ses = str(self.dir / "board.dsn"), str(self.dir / "board.ses")
        self.assertTrue(pcbnew.ExportSpecctraDSN(board, dsn))
        run("fastroute", "-de", dsn, "-do", ses)
        self.assertTrue(pcbnew.ImportSpecctraSES(board, ses))
        board.BuildConnectivity()
        self.assertEqual(board.GetConnectivity().GetUnconnectedCount(False), 0)
        pcbnew.SaveBoard(path, board)

    def test_3_kicad_cli_checks_and_exports(self):
        cli = lambda *a: run("kicad-cli", "pcb", *a, cwd=self.dir)  # noqa: E731
        cli("drc", "--format", "json", "--severity-all", "-o", "drc.json", "board.kicad_pcb")
        self.assertEqual(json.loads((self.dir / "drc.json").read_text())["unconnected_items"], [])
        cli("export", "gerbers", "-o", "gerbers/", "board.kicad_pcb")
        self.assertTrue(list((self.dir / "gerbers").glob("*F_Cu*")))
        cli("export", "step", "--subst-models", "--force", "-o", "board.step", "board.kicad_pcb")
        bare = self.dir / "bare.step"
        cli("export", "step", "--board-only", "--force", "-o", str(bare), "board.kicad_pcb")
        # The resistor models come from the 3D library; without it both files are alike.
        self.assertGreater((self.dir / "board.step").stat().st_size, 2 * bare.stat().st_size)
        cli("render", "--quality", "basic", "--width", "200", "--height", "200", "-o", "board.png", "board.kicad_pcb")
        self.assertGreater((self.dir / "board.png").stat().st_size, 1000)

    def test_libraries_are_where_scripts_look(self):
        for var in ("KICAD10_SYMBOL_DIR", "KICAD10_FOOTPRINT_DIR", "KICAD10_3DMODEL_DIR"):
            self.assertTrue(any(Path(os.environ[var]).iterdir()), var)
        table = (Path.home() / ".config/kicad/10.0/fp-lib-table").read_text()
        self.assertIn("gateway_fp", table)

    def test_ngspice_library_and_program(self):
        ctypes.CDLL("libngspice.so.0").ngSpice_Init
        deck = self.dir / "divider.cir"
        deck.write_text("divider\nV1 in 0 10\nR1 in out 1k\nR2 out 0 1k\n.op\n.print op v(out)\n.end\n")
        self.assertRegex(run("ngspice", "-b", str(deck)), r"5\.0+e\+00")

    @staticmethod
    def place_board():
        from importlib.machinery import SourceFileLoader
        return SourceFileLoader("place_board", "/usr/local/bin/place-board").load_module()

    def test_place_board_keeps_reserved_areas_and_domains(self):
        import pcbnew
        mm = pcbnew.FromMM
        work = self.dir / "placer"
        work.mkdir()
        board = pcbnew.BOARD()
        edge = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_RECT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetStart(pcbnew.VECTOR2I(0, mm(-20)))
        edge.SetEnd(pcbnew.VECTOR2I(mm(40), 0))
        edge.SetWidth(mm(0.1))
        board.Add(edge)
        nets = {}
        for name in ("A", "B", "C", "D"):
            nets[name] = pcbnew.NETINFO_ITEM(board, name)
            board.Add(nets[name])
        library = "/usr/share/kicad/footprints/Resistor_SMD.pretty"
        # R1 is fixed. R1 to R3 are in the left domain, R4 and R5 in the right one.
        for i, (x, a, b) in enumerate(((3, "A", "B"), (8, "A", "B"), (13, "A", "B"), (28, "C", "D"), (34, "C", "D")), 1):
            f = pcbnew.FootprintLoad(library, "R_0805_2012Metric")
            f.SetReference(f"R{i}")
            board.Add(f)
            f.SetPosition(pcbnew.VECTOR2I(mm(x), mm(-10)))
            for pad, net in zip(f.Pads(), (a, b)):
                pad.SetNet(nets[net])
            f.SetLocked(i == 1)
        path = work / "board.kicad_pcb"
        board.Save(str(path))
        original = path.read_bytes()
        (work / "parts.json").write_text(json.dumps([{"ref": f"R{i}", "place": "left" if i < 4 else "right"} for i in range(1, 6)]))
        frame = {"size": {"x": 40, "y": 20}, "domain_regions": {
            "LEFT": [{"x0": 0, "y0": 0, "x1": 18, "y1": 20}], "RIGHT": {"x0": 22, "y0": 0, "x1": 40, "y1": 20}}}
        plan = work / "plan.yaml"
        command = ("place-board", str(path), str(work / "out"), "--plan", str(plan), "--parts", str(work / "parts.json"),
                   "--seeds", "2", "--keep", "2", "--moves", "3000")
        plan.write_text(json.dumps({"frame": frame}))
        with self.assertRaisesRegex(AssertionError, "reserved"):  # a plan must list its reserved areas
            run(*command)
        plan.write_text(json.dumps({"frame": frame, "keepouts": [{"x0": 0, "y0": 12, "x1": 40, "y1": 20, "side": "both"}]}))
        run(*command)
        self.assertEqual(path.read_bytes(), original)
        names = json.loads((work / "out/candidates.json").read_text())["candidates"]
        self.assertTrue(names)
        for name in names:
            run("place-board", "apply", str(work / "out" / name), str(path))
            for f in pcbnew.LoadBoard(str(path)).Footprints():
                x, y = pcbnew.ToMM(f.GetPosition().x), -pcbnew.ToMM(f.GetPosition().y)
                ref = f.GetReference()
                if ref == "R1":
                    self.assertEqual((x, y), (3, 10))
                    continue
                self.assertTrue(0 < y < 12, f"{name}: {ref} in the reserved area")
                self.assertTrue(0 < x < 18 if ref in ("R2", "R3") else 22 < x < 40, f"{name}: {ref} left its domain")

    def test_place_board_reads_plans_with_y_down(self):
        tool = self.place_board()
        area = {"name": "antenna", "x0": 1, "y0": -9, "x1": 4, "y1": -2, "side": "both"}
        for plan in ({"frame": {"y_axis": "down"}, "keepouts": [area]}, {"frame": {"y_axis": "down"}, "placement": {"keepouts": [area]}}):
            self.assertEqual(tool.y_up(plan)["keepouts"], [area | {"y0": 2, "y1": 9}])
        up = {"frame": {}, "keepouts": [area]}
        self.assertIs(tool.y_up(up), up)
        with self.assertRaisesRegex(SystemExit, "slots"):
            tool.y_up({"frame": {"y_axis": "down", "slots": []}, "keepouts": [area]})

    def test_place_board_reads_datasheet_distances(self):
        import pcbnew
        tool = self.place_board()
        board = pcbnew.BOARD()
        nets = {}
        for name in ("VIN", "SW", "GND"):
            nets[name] = pcbnew.NETINFO_ITEM(board, name)
            board.Add(nets[name])
        parts = {}
        for ref, pads in (("C1", ("VIN", "GND")), ("U1", ("VIN", "GND")), ("R1", ("SW", "GND"))):
            parts[ref] = pcbnew.FootprintLoad("/usr/share/kicad/footprints/Resistor_SMD.pretty", "R_0805_2012Metric")
            board.Add(parts[ref])
            for pad, net in zip(parts[ref].Pads(), pads):
                pad.SetNet(nets[net])
        plan = {"placement": {"close": [{"part": "C1", "to": "U1", "max": 1.5}]}}
        self.assertEqual(tool.close_claims(plan, parts),
                         [{"ref": "C1", "near": "U1", "max_mm": 1.5, "pads": {"C1": ["1"], "U1": ["1"]}}])
        for row, reason in (({"part": "R1", "to": "U1", "max": 2}, "share no net"), ({"part": "C9", "to": "U1", "max": 2}, "C9")):
            with self.assertRaisesRegex(SystemExit, reason):
                tool.close_claims({"placement": {"close": [row]}}, parts)

        ground = {"part": "R1", "to": "U1", "max": 2, "net": "GND"}
        self.assertEqual(tool.close_claims({"placement": {"close": [ground]}}, parts)[0]["pads"], {"R1": ["2"], "U1": ["2"]})
        claims = tool.close_claims(plan, parts)
        self.assertEqual(tool.missed_claims(claims, parts), [])
        parts["C1"].SetPosition(pcbnew.VECTOR2I_MM(70, 0))
        self.assertRegex(tool.missed_claims(claims, parts)[0], r"C1 to U1 on VIN 6\d\.\d mm \(max 1\.5\)")

    def test_place_board_survives_some_illegal_placements(self):
        tool = self.place_board()
        self.assertEqual(tool.usable({"judge": [10, 1, 6], "illegal": [1, 3]}), ["s10.kicad_pcb", "s6.kicad_pcb"])
        with self.assertRaisesRegex(SystemExit, "C4"):
            tool.usable({"judge": [], "illegal": [1], "illegal_why": {"1": {"C4": "body_contained vs U3"}}})
        script = self.dir / "exit4.py"
        script.write_text("print('partly'); raise SystemExit(4)")
        self.assertIn("partly", tool.krt(str(script), ok=(0, 4)))
        with self.assertRaises(SystemExit):
            tool.krt(str(script))

    def test_ortools_solves(self):  # still used by the projects' own placers
        from ortools.sat.python import cp_model
        m = cp_model.CpModel()
        x, y = (m.new_int_var(0, 9, n) for n in "xy")
        m.add_no_overlap([m.new_fixed_size_interval_var(v, 5, "") for v in (x, y)])
        self.assertEqual(cp_model.CpSolver().solve(m), cp_model.OPTIMAL)

    def test_other_python_tools(self):
        import JLC2KiCadLib  # noqa: F401
        import matplotlib.pyplot  # noqa: F401
        import PIL  # noqa: F401
        import shapely
        import yaml  # noqa: F401
        self.assertEqual(shapely.box(0, 0, 2, 2).area, 4)
        run("JLC2KiCadLib", "--help")


if __name__ == "__main__":
    unittest.main()
