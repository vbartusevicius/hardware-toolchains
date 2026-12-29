"""Boards with their real parts as coloured VTK actors, for pictures of the enclosure (`cad` container).

    from boardkit.board_model import BoardModel, placement

    main = BoardModel("main", placement(lambda x, y, z: enclosure_point("main", x, y, z), thickness=1.6))
    for actor in main.actors(lift=(0, 0, 40)):
        renderer.AddActor(actor)

The colours come from the board's STEP file, which `board release` writes from the parts' 3D models.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

import vtk
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Face
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.XCAFPrs import XCAFPrs, XCAFPrs_IndexedDataMapOfShapeStyle

from boardkit import project

Colour = tuple[float, float, float]
Vector = Sequence[float]


def board_step(board: str) -> Path:
    """The board with its 3D parts: this build's, else the released one (CI builds the enclosure without KiCad)."""
    folders = (project.BUILD / project.VARIANT, project.REPO / "hardware/releases" / project.release_name())
    path = next((p for p in (folder / board / f"{board}.step" for folder in folders) if p.exists()), None)
    if path is None:
        raise FileNotFoundError(f"No {board}.step: release the board before rendering the enclosure")
    return path


def faces_by_colour(path: Path) -> dict[Colour, list[TopoDS_Face]]:
    """Every face of a STEP file under its own colour, else that of the body it belongs to."""
    app = XCAFApp_Application.GetApplication_s()
    document = TDocStd_Document(TCollection_ExtendedString("board"))
    app.InitDocument(document)
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise ValueError(f"Cannot read {path}")
    roots = TDF_LabelSequence()
    XCAFDoc_DocumentTool.ShapeTool_s(document.Main()).GetFreeShapes(roots)
    styled = []
    for k in range(1, roots.Length() + 1):
        styles = XCAFPrs_IndexedDataMapOfShapeStyle()
        XCAFPrs.CollectStyleSettings_s(roots.Value(k), TopLoc_Location(), styles)
        styled += [(styles.FindKey(n), styles.FindFromIndex(n)) for n in range(1, styles.Extent() + 1)]
    seen, colours = TopTools_IndexedMapOfShape(), {}
    # A face's own style comes before that of its solid or compound
    for shape, style in sorted(styled, key=lambda item: -int(item[0].ShapeType())):
        if not style.IsSetColorSurf():
            continue
        c = style.GetColorSurf()
        BRepMesh_IncrementalMesh(shape, 0.08, False, 0.4, True)
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        while faces.More():
            known = seen.Extent()
            if seen.Add(faces.Current()) > known:
                # OpenCASCADE keeps colours linear; VTK shades in sRGB
                rgb = tuple(round(v ** (1 / 2.2), 2) for v in (c.Red(), c.Green(), c.Blue()))
                colours.setdefault(rgb, []).append(TopoDS.Face_s(faces.Current()))
            faces.Next()
    return colours


def _mesh(faces: list[TopoDS_Face]) -> vtk.vtkPolyData:
    points, polys = vtk.vtkPoints(), vtk.vtkCellArray()
    for face in faces:
        at = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, at)
        if mesh is None:
            continue
        first, move = points.GetNumberOfPoints() - 1, at.Transformation()
        for n in range(1, mesh.NbNodes() + 1):
            v = mesh.Node(n).Transformed(move)
            points.InsertNextPoint(v.X(), v.Y(), v.Z())
        for n in range(1, mesh.NbTriangles() + 1):
            corners = [first + index for index in mesh.Triangle(n).Get()]
            polys.InsertNextCell(3, corners[::-1] if face.Orientation() == TopAbs_REVERSED else corners)
    data = vtk.vtkPolyData()
    data.SetPoints(points)
    data.SetPolys(polys)
    return data


def placement(point: Callable[[float, float, float], Vector], thickness: float) -> vtk.vtkMatrix4x4:
    """Where the enclosure holds a board. `point` turns a point of the board (x and y as in the layout, z above its
    front) into enclosure coordinates. A STEP file has its origin on the back of the board."""
    zero, origin = point(0, 0, 0), point(0, 0, -thickness)
    axes = [point(1, 0, 0), point(0, 1, 0), point(0, 0, 1)]
    matrix = vtk.vtkMatrix4x4()
    for row in range(3):
        for column, tip in enumerate(axes):
            matrix.SetElement(row, column, tip[row] - zero[row])
        matrix.SetElement(row, 3, origin[row])
    if matrix.Determinant() < 0:
        raise ValueError("this placement mirrors the board")
    return matrix


class BoardModel:
    """One board's meshes, read once and shown in any number of views. `board`: a board's name or a STEP file."""

    def __init__(self, board: str | Path, placed: vtk.vtkMatrix4x4) -> None:
        self._matrix = placed
        path = board if isinstance(board, Path) else board_step(board)
        self._meshes = [(rgb, _mesh(faces)) for rgb, faces in faces_by_colour(path).items()]
        if not self._meshes:
            raise ValueError(f"{path} has no coloured parts")

    def actors(self, lift: Vector = (0, 0, 0)) -> list[vtk.vtkActor]:
        """One actor per colour, moved by `lift` in enclosure coordinates."""
        matrix = vtk.vtkMatrix4x4()
        matrix.DeepCopy(self._matrix)
        for row, distance in enumerate(lift):
            matrix.SetElement(row, 3, matrix.GetElement(row, 3) + distance)
        return [self._actor(rgb, data, matrix) for rgb, data in self._meshes]

    @staticmethod
    def _actor(rgb: Colour, data: vtk.vtkPolyData, matrix: vtk.vtkMatrix4x4) -> vtk.vtkActor:
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(data)
        normals.SetFeatureAngle(35)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetUserMatrix(matrix)
        actor.GetProperty().SetColor(*rgb)
        actor.GetProperty().SetAmbient(0.2)
        actor.GetProperty().SetDiffuse(0.8)
        return actor
