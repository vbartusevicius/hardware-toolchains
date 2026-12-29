"""Model, export, re-import, mesh, drawing and off-screen render."""

import tempfile
import unittest
from pathlib import Path

from helpers import run


class Cad(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/work")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_part_survives_step_and_stl(self):
        import cadquery as cq
        import trimesh
        part = cq.Workplane("XY").box(20, 10, 4).faces(">Z").workplane().hole(3)
        step, stl = str(self.dir / "part.step"), str(self.dir / "part.stl")
        cq.exporters.export(part, step)
        cq.exporters.export(part, stl)
        again = cq.importers.importStep(step)
        self.assertEqual(again.solids().size(), 1)
        self.assertAlmostEqual(again.val().Volume(), part.val().Volume(), places=3)
        mesh = trimesh.load(stl)
        self.assertTrue(mesh.is_watertight)
        self.assertAlmostEqual(mesh.volume, part.val().Volume(), delta=1)

    def test_engraved_text_has_a_font(self):
        import cadquery as cq
        text = cq.Workplane("XY").text("OUT 1", 5, 1)
        self.assertGreater(text.val().Volume(), 1)

    def test_svg_drawing_becomes_png(self):
        svg, png = self.dir / "d.svg", self.dir / "d.png"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="90" height="30"><text x="5" y="20">12.5</text></svg>')
        run("rsvg-convert", "-o", str(png), str(svg))
        from PIL import Image
        self.assertGreater(len(set(Image.open(png).convert("RGBA").tobytes())), 2)

    def test_vtk_renders_without_a_display(self):
        import vtk
        actor = vtk.vtkActor()
        mapper = vtk.vtkPolyDataMapper()
        cube = vtk.vtkCubeSource()  # keep a reference; VTK does not
        mapper.SetInputConnection(cube.GetOutputPort())
        actor.SetMapper(mapper)
        renderer = vtk.vtkRenderer()
        renderer.AddActor(actor)
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        window.SetSize(64, 64)
        window.AddRenderer(renderer)
        window.Render()
        grab = vtk.vtkWindowToImageFilter()
        grab.SetInput(window)
        grab.Update()
        low, high = grab.GetOutput().GetScalarRange()
        self.assertGreater(high, low)

    def test_other_python_tools(self):
        import matplotlib.pyplot  # noqa: F401
        import yaml  # noqa: F401
        from scipy import ndimage
        self.assertEqual(ndimage.label([1, 0, 1])[1], 2)


    def test_enclosure_code_reads_the_project_spec(self):
        product = self.dir / "hardware/product"
        product.mkdir(parents=True)
        (product / "spec.yaml").write_text("active_variant: v1\nvariants: {v1: {boards: [main]}}\n")
        code = "from boardkit.project import SPEC, all_boards; print(all_boards(SPEC, 'v1'))"
        self.assertIn("['main']", run("python3", "-c", code, cwd=str(self.dir)))

    def test_part_models_keep_their_size_and_colours(self):
        from boardkit import part_models as pm
        from boardkit.board_model import faces_by_colour
        import cadquery as cq

        for name, model, size in (
            ("xiao", pm.xiao_esp32c6(socket_height=5.0), (17.88, 21 + 1.37, 5.0 + 2.5 + 4.5)),
            ("led", pm.ws2812b_mini_v6(), (3.5, 3.5, 1.92)),
            ("fuse", pm.fuse_1812(), (4.5, 3.24, 1.24)),
            ("fpc", pm.fpc_connector(7.68, 4.7, 1.2), (7.68, 4.7, 1.2)),
            ("terminal", pm.screw_terminal(3, 3.5, (10.5, 6.9, 8.8), 2.4), (10.5, 6.9, 8.8)),
        ):
            with self.subTest(name):
                path = self.dir / f"{name}.step"
                pm.save(path, model)
                box = cq.importers.importStep(str(path)).combine().val().BoundingBox()
                for got, wanted in zip((box.xlen, box.ylen, box.zlen), size, strict=True):
                    self.assertAlmostEqual(got, wanted, places=1)
                self.assertEqual(len(faces_by_colour(path)), len({c.toTuple() for _, c in model}))

    def test_board_model_stands_where_the_enclosure_holds_it(self):
        from boardkit import part_models as pm
        from boardkit.board_model import BoardModel, placement

        path = self.dir / "board.step"
        pm.save(path, [(pm.block(20, 10, 1.6), pm.GREEN_FUSE), (pm.block(2, 2, 3, (5, 0, 1.6)), pm.CHARCOAL)])
        # A board on edge: its front looks along x, its x runs along y
        model = BoardModel(path, placement(lambda x, y, z: (30 + z, x, y), thickness=1.6))
        for lift in ((0, 0, 0), (0, 0, 40)):
            boxes = [a.GetBounds() for a in model.actors(lift)]
            self.assertEqual(len(boxes), 2)
            whole = [f(b[i] for b in boxes) for i, f in enumerate((min, max) * 3)]
            for got, wanted in zip(whole, (28.4, 33, -10, 10, lift[2] - 5, lift[2] + 5), strict=True):
                self.assertAlmostEqual(got, wanted, places=3)
        with self.assertRaisesRegex(ValueError, "mirrors"):
            placement(lambda x, y, z: (30 - z, x, y), thickness=1.6)


if __name__ == "__main__":
    unittest.main()
