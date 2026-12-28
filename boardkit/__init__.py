"""Shared board tooling: SKiDL netlists, layout, JLCPCB part checks, renders, panels and release files.

Everything a board needs that is the same in every project lives here. A project keeps only its own facts:
hardware/product/spec.yaml, hardware/circuits/ (circuits, layout plans, project.py) and hardware/layout/.
The image is pinned by each project, so a change here reaches a project only when it moves to a newer image.
"""
