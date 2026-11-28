"""Mesh a revision's exact solid and run an isolated CalculiX static solve."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import file_digest
from math import dist, isfinite, sqrt
from os import environ
from pathlib import Path
from shutil import which
from subprocess import DEVNULL, STDOUT, TimeoutExpired, run
from tempfile import TemporaryDirectory

import build123d as bd
import numpy as np

from .analysis_model import Force
from .geometry import GeometryError, rebuild
from .model import PlanarFaceReference
from .topology import resolve_face


MAX_NODES = 40000
MAX_TETRA = 60000
MAX_TRIANGLES = 40000


@dataclass
class Mesh:
    nodes: dict[int, tuple[float, float, float]]
    tetrahedra: dict[int, tuple[int, ...]]
    triangles: list[tuple[int, ...]]


def _mesh(path):
    nodes, tetrahedra, triangles = {}, {}, []
    with path.open(encoding="ascii") as stream:
        for line in stream:
            if line.strip() == "$Nodes":
                count = int(next(stream))
                if not 0 < count <= MAX_NODES:
                    raise ValueError(f"网格节点超出 {MAX_NODES:,} 个的上限，请增大网格尺寸。")
                for _ in range(count):
                    tag, *xyz = next(stream).split()
                    nodes[int(tag)] = tuple(map(float, xyz))
            elif line.strip() == "$Elements":
                count = int(next(stream))
                if count > MAX_TETRA + MAX_TRIANGLES + MAX_NODES:
                    raise ValueError("生成的网格过大，请增大网格尺寸。")
                for _ in range(count):
                    tag, kind, metadata, *fields = map(int, next(stream).split())
                    corners = tuple(fields[metadata:])
                    if kind == 11:
                        # Gmsh and CalculiX order the last two midside nodes differently.
                        tetrahedra[tag] = (*corners[:8], corners[9], corners[8])
                    elif kind == 9:
                        triangles.append(corners)
    if not nodes or not tetrahedra or not triangles:
        raise ValueError("未生成完整的二次四面体网格。")
    if len(tetrahedra) > MAX_TETRA or len(triangles) > MAX_TRIANGLES:
        raise ValueError("网格超出单元数量上限，请增大网格尺寸。")
    return Mesh(nodes, tetrahedra, triangles)


def _face_mesh(mesh, face):
    plane = bd.Plane(face)
    coordinates = {}

    def belongs(tag):
        if tag not in coordinates:
            position = bd.Vector(mesh.nodes[tag])
            coplanar = abs((position - plane.origin).dot(plane.z_dir)) <= 1e-5
            coordinates[tag] = coplanar and face.is_inside(position, tolerance=1e-5)
        return coordinates[tag]

    triangles = [item for item in mesh.triangles if all(map(belongs, item))]
    if not triangles:
        raise ValueError("指定面没有可用的边界网格。请调整网格尺寸并重试。")
    return triangles


def _weights(mesh, face):
    weights = defaultdict(float)
    area = 0.0
    for triangle in _face_mesh(mesh, face):
        a, b, c = map(bd.Vector, (mesh.nodes[tag] for tag in triangle[:3]))
        triangle_area = (b - a).cross(c - a).length / 2
        area += triangle_area
        # Linear geometry integrated against the quadratic triangle shape functions.
        for tag in triangle[3:]:
            weights[tag] += triangle_area / 3
    if area <= 0:
        raise ValueError("载荷面的网格面积为零。")
    return {tag: weight / area for tag, weight in weights.items()}


def _boundary_conditions(mesh, spec, faces):
    values = {}
    limits = [(side, (0, 0, 0)) for side in spec.fixed]
    limits += [(item.face, item.displacement_mm) for item in spec.restraints]
    for face, vector in limits:
        nodes = {tag for triangle in _face_mesh(mesh, faces[face]) for tag in triangle}
        for axis, value in enumerate(vector, 1):
            if value is None:
                continue
            for tag in nodes:
                previous = values.setdefault((tag, axis), value)
                if abs(previous - value) > 1e-10:
                    raise ValueError("相邻边界的共用节点有相互冲突的位移约束。")
    positions = np.array(list(mesh.nodes.values()), dtype=float)
    center = positions.mean(axis=0)
    width = np.ptp(positions, axis=0).max()
    rows = []
    for tag, axis in values:
        x, y, z = (np.asarray(mesh.nodes[tag]) - center) / width
        rows.append(((1, 0, 0, 0, z, -y), (0, 1, 0, -z, 0, x), (0, 0, 1, y, -x, 0))[axis - 1])
    if np.linalg.matrix_rank(rows, tol=1e-8) != 6:
        raise ValueError("当前支撑无法消除六个刚体自由度。请增加位移约束。")
    return values


def _write_deck(path, mesh, spec, faces):
    constraints = _boundary_conditions(mesh, spec, faces)
    combined = defaultdict(float)
    for load in spec.loads:
        face = faces[load.side]
        vector = load.newtons if isinstance(load, Force) else tuple(-load.mpa * face.area * face.normal_at())
        for tag, weight in _weights(mesh, face).items():
            for axis, value in enumerate(vector, 1):
                combined[tag, axis] += weight * value
    loads = {key: value for key, value in combined.items() if value}
    if not any(key not in constraints for key in loads) and not any(constraints.values()):
        raise ValueError("施加载荷后没有自由节点受力，请检查载荷和约束方向。")
    with path.open("w", encoding="ascii") as output:
        def row(*values):
            # Bound the width of CalculiX floating point fields, including signed exponents.
            output.write(",".join(f"{value:.12g}" if isinstance(value, float) else str(value) for value in values) + "\n")

        row("*HEADING")
        row("VibeCATIA linear static model in mm N MPa")
        row("*NODE,NSET=NALL")
        for node, xyz in mesh.nodes.items():
            row(node, *xyz)
        row("*ELEMENT,TYPE=C3D10,ELSET=EALL")
        for identifier, vertices in mesh.tetrahedra.items():
            row(identifier, *vertices)
        row("*MATERIAL,NAME=MODEL")
        row("*ELASTIC")
        row(spec.material.young_modulus_mpa, spec.material.poisson_ratio)
        row("*SOLID SECTION,ELSET=EALL,MATERIAL=MODEL")
        row("*STEP")
        row("*STATIC")
        row("*BOUNDARY")
        for (tag, axis), value in sorted(constraints.items()):
            row(tag, axis, axis, value)
        if loads:
            row("*CLOAD")
            for (tag, axis), value in sorted(loads.items()):
                row(tag, axis, value)
        row("*NODE PRINT,NSET=NALL")
        row("U")
        row("*EL PRINT,ELSET=EALL")
        row("S")
        row("*END STEP")
    fixed = {tag for tag, axis in constraints if all(constraints.get((tag, component)) == 0 for component in (1, 2, 3))}
    return len(fixed), len(constraints), [sum(value for (_, component), value in loads.items() if component == axis)
                                         for axis in range(1, 4)]


def _von_mises(xx, yy, zz, xy, xz, yz):
    return sqrt(((xx - yy)**2 + (yy - zz)**2 + (zz - xx)**2) / 2 + 3 * (xy**2 + xz**2 + yz**2))


def _read_results(path, mesh):
    displacement, max_stress = {}, {}
    mode = None
    with path.open(encoding="ascii", errors="replace") as result:
        for line in result:
            fields = line.split()
            if not fields:
                continue
            if fields[0] in {"displacements", "stresses"}:
                mode = fields[0]
                continue
            if mode == "displacements" and len(fields) == 4 and fields[0].isdigit():
                displacement[int(fields[0])] = tuple(map(float, fields[1:]))
            elif mode == "stresses" and len(fields) == 8 and fields[0].isdigit():
                element = int(fields[0])
                value = _von_mises(*map(float, fields[2:]))
                if not isfinite(value):
                    raise ValueError("求解输出包含无效应力。")
                max_stress[element] = max(value, max_stress.get(element, 0))
    if set(displacement) != mesh.nodes.keys() or set(max_stress) != mesh.tetrahedra.keys():
        raise ValueError("CalculiX 未返回完整的节点位移及单元应力。")
    if any(not isfinite(value) for xyz in displacement.values() for value in xyz):
        raise ValueError("求解输出包含无效位移。")
    return displacement, max_stress


def _surface_field(mesh, displacement, stress):
    sums, contributions = defaultdict(float), defaultdict(int)
    surface_nodes = sorted({tag for triangle in mesh.triangles for tag in triangle})
    index = {tag: i for i, tag in enumerate(surface_nodes)}
    for element, magnitude in stress.items():
        for tag in mesh.tetrahedra[element]:
            if tag in index:
                sums[tag] += magnitude
                contributions[tag] += 1
    triangles = []
    for a, b, c, ab, bc, ca in mesh.triangles:
        triangles.extend(tuple(index[tag] for tag in sub) for sub in
                         [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)])
    return {"positions": [mesh.nodes[tag] for tag in surface_nodes],
            "displacements": [displacement[tag] for tag in surface_nodes],
            "stress_mpa": [sums[tag] / contributions[tag] for tag in surface_nodes], "triangles": triangles}


def _run(command, directory, name, timeout, executable_env=None):
    try:
        with (directory / f"{name}.log").open("wb") as log:
            process = run(command, cwd=directory, stdin=DEVNULL, stdout=log, stderr=STDOUT,
                          timeout=timeout, env=executable_env, check=False)
    except TimeoutExpired as error:
        raise ValueError(f"{name} 超时，请检查几何或增大网格尺寸。") from error
    if process.returncode:
        raise ValueError(f"{name} 失败，请检查几何、材料和边界条件。")


def _tool(path, flag):
    program = run([path, flag], stdin=DEVNULL, capture_output=True, text=True, timeout=5, check=False)
    if program.returncode not in {0, 201}:
        raise ValueError("无法确认求解工具的版本。")
    with Path(path).open("rb") as source:
        checksum = file_digest(source, "sha256").hexdigest()
    return {"version": (program.stdout or program.stderr).strip(), "sha256": checksum}


def evaluate(spec, document, assets=None, temporary_root=None):
    try:
        part = rebuild(document, assets)
        source = part.features.get(spec.body)
        if source is None or len(source.solids()) != 1 or spec.body not in document.outputs:
            raise ValueError("结构分析需要将已保存零件的一个单实体输出作为分析对象。")
        solid = source.solids()[0]
        width = max(solid.bounding_box().size)
        if width / spec.mesh_size_mm > 300:
            raise ValueError("网格尺寸相对于实体过小，请增大网格尺寸。")
        sides = set(spec.fixed).union((load.side for load in spec.loads), (item.face for item in spec.restraints))
        faces = {side: resolve_face(solid, PlanarFaceReference(source=spec.body, side=side) if isinstance(side, str) else side)
                 for side in sides}
        for load in spec.loads:
            if any(faces[load.side].is_same(faces[side]) for side in spec.fixed):
                raise ValueError("载荷面与固定面指向同一个几何面。")
        gmsh, ccx = which("gmsh"), which("ccx")
        if not gmsh or not ccx:
            raise ValueError("Linux 求解环境缺少 Gmsh 或 CalculiX。")
        with TemporaryDirectory(prefix="vibecatia-static-", dir=temporary_root) as folder:
            directory = Path(folder)
            bd.export_step(solid, directory / "part.step")
            _run([gmsh, "part.step", "-3", "-order", "2", "-format", "msh2", "-clmax", str(spec.mesh_size_mm),
                  "-o", "part.msh", "-nt", "1", "-v", "2"], directory, "Gmsh", 60)
            mesh = _mesh(directory / "part.msh")
            fixed_count, constrained_count, total_force = _write_deck(directory / "model.inp", mesh, spec, faces)
            _run([ccx, "-i", "model"], directory, "CalculiX", 75,
                 {**environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "CCX_NPROC_STIFFNESS": "1"})
            displacement, stress = _read_results(directory / "model.dat", mesh)
        peak = max(displacement, key=lambda tag: dist(displacement[tag], (0, 0, 0)))
        measurements = {
            "nodes": len(mesh.nodes), "elements": len(mesh.tetrahedra), "fixed_nodes": fixed_count,
            "constrained_dofs": constrained_count,
            "mesh_size_mm": spec.mesh_size_mm, "applied_force_n": total_force,
            "volume_mm3": solid.volume, "center_mm": tuple(solid.center()),
            "mass_kg": solid.volume * spec.material.density_kg_m3 / 1e9 if spec.material.density_kg_m3 else None,
            "max_displacement_mm": dist(displacement[peak], (0, 0, 0)),
            "peak_displacement_vector_mm": displacement[peak],
            "peak_displacement_position_mm": mesh.nodes[peak],
            "max_von_mises_mpa": max(stress.values()),
            "toolchain": {"gmsh": _tool(gmsh, "--version"), "calculix": _tool(ccx, "-v")},
            "field": _surface_field(mesh, displacement, stress),
        }
        return {"measurements": measurements}
    except GeometryError as error:
        return {"error": {"feature": error.feature, "message": str(error)}}
    except (OSError, RuntimeError, ValueError, StopIteration, KeyError, TimeoutExpired) as error:
        message = str(error) if isinstance(error, ValueError) else "网格或求解输出不完整。"
        return {"error": {"feature": "analysis", "message": message}}
