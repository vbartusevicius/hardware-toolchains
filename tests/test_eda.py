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

    def test_placer_solves(self):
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
