"""A solid-element stretch-forming model with independently removable tools."""

from dataclasses import dataclass
from itertools import product
from math import ceil, pi
from os import environ, pathsep
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

import numpy as np

from .static_analysis import _run


BRICK = ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))


@dataclass
class Bricks:
    points: np.ndarray
    tags: np.ndarray
    cells: list[tuple[int, tuple[int, ...], int]]


def bricks(points, node_offset=0, element_offset=0):
    shape = points.shape[:3]
    tags = np.arange(1 + node_offset, 1 + node_offset + np.prod(shape)).reshape(shape)
    cells = []
    for i, j, k in product(*(range(count - 1) for count in shape)):
        cells.append((1 + element_offset + len(cells), tuple(tags[i+a, j+b, k+c] for a, b, c in BRICK), k))
    return Bricks(points, tags, cells)


def _polyline(points, spacing):
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    segments = [np.linspace(start, end, max(1, ceil(length / spacing)), endpoint=False)
                for start, end, length in zip(points[:-1], points[1:], lengths)]
    return np.concatenate([*segments, points[-1:]])


def _master(section, width, thickness, node_offset, element_offset, face, cross_grid):
    direction = np.diff(section, axis=0)
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    at_nodes = np.vstack((direction[0], direction[:-1] + direction[1:], direction[-1]))
    at_nodes /= np.linalg.norm(at_nodes, axis=1)[:, None]
    outward = np.column_stack((-at_nodes[:, 1], at_nodes[:, 0]))
    first, second = ((section, section + outward * thickness) if face == 1 else
                     (section - outward * thickness, section))
    points = np.zeros((len(section), len(cross_grid), 2, 3))
    points[:, :, 0, 0], points[:, :, 0, 2] = first[:, 0, None], first[:, 1, None]
    points[:, :, 1, 0], points[:, :, 1, 2] = second[:, 0, None], second[:, 1, None]
    points[:, :, :, 1] = np.asarray(cross_grid)[None, :, None] * width
    return bricks(points, node_offset, element_offset)


def _meshes(request, length, width, thickness):
    tool = request.tool
    half, clamp = length / 2, tool.clamp_length_mm
    space = tool.die_opening_mm / 2 + tool.die_radius_mm
    if space >= half - clamp or tool.die_opening_mm - tool.punch_width_mm < 2 * thickness * 1.05:
        raise ValueError("毛坯夹持区须位于凹模圆角外，冲头与凹模两侧还须各留出至少一个板厚。")
    spacing = request.in_plane_size_mm
    nx = 2 * max(8, ceil(half / spacing))
    ny = 2 * max(2, ceil(width / (2 * spacing)))
    nz = request.through_thickness_elements
    if nx * ny * nz > 9000:
        raise ValueError("毛坯网格超过 9,000 个体单元，请增大网格尺寸。")
    x = np.linspace(-half, half, nx + 1)
    y = np.linspace(-width / 2, width / 2, ny + 1)
    z = np.linspace(0., thickness, nz + 1)
    blank = bricks(np.stack(np.meshgrid(x, y, z, indexing="ij"), axis=-1))

    height = tool.stroke_mm + tool.die_radius_mm + 2 * thickness
    angle = np.linspace(0, pi / 2, max(9, ceil(pi * max(tool.die_radius_mm, tool.punch_radius_mm) / spacing) + 1))
    die_arc = np.column_stack((space - tool.die_radius_mm * np.cos(angle),
                              tool.die_radius_mm * (np.sin(angle) - 1)))
    die = _polyline(np.vstack(([tool.die_opening_mm / 2, -height], die_arc, [half + thickness, 0])), spacing)
    left_die = die[::-1] * (-1, 1)

    initial = thickness * 1.05
    punch_arc = np.column_stack((tool.punch_width_mm / 2 - tool.punch_radius_mm * (1 - np.sin(angle)),
                                initial + tool.punch_radius_mm * (1 - np.cos(angle))))
    left_punch = punch_arc[::-1] * (-1, 1)
    punch = _polyline(np.vstack(([-tool.punch_width_mm / 2, initial + height], left_punch,
                                punch_arc, [tool.punch_width_mm / 2, initial + height])), spacing)
    bodies = [("SHEET", blank, 0)]
    backing = min(thickness * 0.2, tool.die_radius_mm * 0.10, tool.punch_radius_mm * 0.10)
    across = np.linspace(-0.55, 0.55, max(3, ny // 2 + 1))
    for label, section, side in (("LEFT_DIE", left_die, 2), ("RIGHT_DIE", die, 2), ("PUNCH", punch, 1)):
        last = bodies[-1][1]
        mesh = _master(section, width, backing, int(last.tags.max()), last.cells[-1][0], side, across)
        bodies.append((label, mesh, side))
    return bodies


def _write(path, request, bodies, thickness):
    blank = bodies[0][1]
    xs = blank.points[:, 0, 0, 0]
    mid_x, mid_y = (len(blank.tags) - 1) // 2, (blank.tags.shape[1] - 1) // 2
    center = blank.tags[mid_x, mid_y, 0]
    forming = request.tool.stroke_mm + thickness * 0.05
    with path.open("w", encoding="ascii") as deck:
        def line(*items):
            deck.write(",".join(f"{item:.12g}" if isinstance(item, (float, np.floating)) else str(item)
                                for item in items) + "\n")

        def tags(header, values):
            line(header)
            flat = np.asarray(values).ravel()
            for start in range(0, len(flat), 12):
                line(*flat[start:start + 12])

        def surface(name, mesh, side, layer):
            line(f"*SURFACE,TYPE=ELEMENT,NAME={name}")
            for index, _, k in mesh.cells:
                if k == layer:
                    line(index, f"S{side}")

        line("*HEADING")
        line("VibeCATIA clamped sheet stretch forming")
        for name, mesh, side in bodies:
            line(f"*NODE,NSET={name}_NODES")
            for node, point in zip(mesh.tags.ravel(), mesh.points.reshape(-1, 3)):
                line(node, *point)
            formulation = "C3D8I" if name == "SHEET" else "C3D8"
            line(f"*ELEMENT,TYPE={formulation},ELSET={name}")
            for element, nodes, _ in mesh.cells:
                line(element, *nodes)
            if side:
                surface(f"{name}_FACE", mesh, side, 0)
        surface("SHEET_TOP", blank, 2, blank.tags.shape[2] - 2)
        surface("SHEET_BOTTOM", blank, 1, 0)
        tags("*NSET,NSET=GRIPS", blank.tags[abs(xs) >= xs[-1] - request.tool.clamp_length_mm - 1e-9])
        tags("*NSET,NSET=X_SYMMETRY", blank.tags[mid_x, :, :])
        tags("*NSET,NSET=Y_SYMMETRY", blank.tags[:, mid_y, :])
        line("*MATERIAL,NAME=TOOL")
        line("*ELASTIC")
        line(210000., 0.3)
        for name, _, _ in bodies[1:]:
            line(f"*SOLID SECTION,ELSET={name},MATERIAL=TOOL")
        material = request.material
        line("*MATERIAL,NAME=@ABAQUSNL_VIBESHEET_HILL48")
        line("*USER MATERIAL,CONSTANTS=8")
        line(material.young_mpa, material.poisson, material.yield_mpa, material.hardening_mpa,
             *material.plastic_strain_ratios, int(material.rolling_direction == "Y"))
        line(20.)
        line("*DEPVAR")
        line(7)
        line("*SOLID SECTION,ELSET=SHEET,MATERIAL=@ABAQUSNL_VIBESHEET_HILL48")
        line("*SURFACE INTERACTION,NAME=FORMING")
        line("*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR")
        line(material.young_mpa / thickness * 4)
        if request.tool.friction:
            line("*FRICTION")
            line(request.tool.friction, material.young_mpa / thickness * 0.1)
        for slave, master in (("SHEET_TOP", "PUNCH_FACE"), ("SHEET_BOTTOM", "LEFT_DIE_FACE"), ("SHEET_BOTTOM", "RIGHT_DIE_FACE")):
            line("*CONTACT PAIR,INTERACTION=FORMING,TYPE=SURFACE TO SURFACE")
            line(slave, master)
        for stage in ("forming", "withdraw", "release"):
            line("*STEP,NLGEOM,INC=180")
            line("*STATIC")
            line(0.05, 1., 1e-6, 0.05)
            line("*BOUNDARY,OP=NEW")
            if stage == "release":
                line(center, 3, 3, -request.tool.stroke_mm)
            else:
                line("GRIPS", 1, 3, 0)
            line("X_SYMMETRY", 1, 1, 0)
            line("Y_SYMMETRY", 2, 2, 0)
            for name, _, _ in bodies[1:]:
                line(f"{name}_NODES", 1, 2, 0)
                lift = forming + thickness if name == "PUNCH" else -(forming + thickness)
                movement = lift if stage != "forming" else -forming if name == "PUNCH" else 0
                line(f"{name}_NODES", 3, 3, movement)
            line("*NODE PRINT,NSET=SHEET_NODES")
            line("U")
            line("*NODE PRINT,NSET=PUNCH_NODES,TOTALS=ONLY")
            line("RF")
            line("*END STEP")


def solve(request, length, width, thickness, temporary_root=None):
    ccx = which("ccx")
    if ccx is None:
        raise ValueError("Linux 求解环境缺少 CalculiX。")
    library = Path(ccx).resolve().with_name("libVIBESHEET.so")
    if not library.is_file():
        raise ValueError("Linux 求解环境缺少板材 Hill48 材料库。")
    bodies = _meshes(request, length, width, thickness)
    with TemporaryDirectory(prefix="vibecatia-sheet-forming-", dir=temporary_root) as path:
        folder = Path(path)
        _write(folder / "forming.inp", request, bodies, thickness)
        paths = [str(library.parent), environ.get("LD_LIBRARY_PATH", "")]
        _run([ccx, "-i", "forming"], folder, "CalculiX", 180,
             {**environ, "LD_LIBRARY_PATH": pathsep.join(path for path in paths if path), "OMP_NUM_THREADS": "1",
              "OPENBLAS_NUM_THREADS": "1", "CCX_NPROC_STIFFNESS": "1"})
        return bodies[0][1], (folder / "forming.dat").read_text(encoding="ascii")
