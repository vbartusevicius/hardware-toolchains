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

if __name__ == "__main__":
    unittest.main()
