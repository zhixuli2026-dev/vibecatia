"""Mesh exact assembly solids and run large-deformation frictional contact."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from os import environ
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

import build123d as bd
import numpy as np

from .contact_temperature import ThermalMesh
from .geometry import GeometryError
from .static_analysis import Mesh, _face_mesh, _mesh, _run, _tool


SIDES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))
MAX_CONTACT_ELEMENTS = 16000


@dataclass
class ContactMesh:
    solid: Mesh
    contact: dict[tuple[int, int], tuple[int, int, int]]
    platen: tuple[int, ...]


def _frame(moving, stop):
    normal = np.asarray(tuple(stop[0].normal_at()))
    if np.dot(normal, tuple(moving[0].normal_at())) > -1 + 1e-7:
        raise ValueError("接触面须相向平行。")
    for label, faces in (("滑块", moving), ("支座", stop)):
        if np.dot(tuple(faces[0].normal_at()), tuple(faces[1].normal_at())) > -1 + 1e-7:
            raise ValueError(f"{label}加载面须与接触面相背平行。")
    origin = np.asarray(tuple(stop[0].center()))
    gap = float(np.dot(normal, np.asarray(tuple(moving[0].center())) - origin))
    if gap < -1e-6:
        raise ValueError("初始装配存在法向穿透，请先修正接触间隙。")
    # Project a global axis for a reproducible, right-handed contact frame.
    tangent = np.array((1., 0., 0.) if abs(normal[0]) < 0.9 else (0., 1., 0.))
    tangent -= np.dot(tangent, normal) * normal
    tangent /= np.linalg.norm(tangent)
    return origin, np.array([tangent, np.cross(normal, tangent), normal]), max(0., gap)


def _mesh_solid(solid, faces, gmsh, directory, name, size, origin, frame, node_offset, element_offset):
    if max(solid.bounding_box().size) / size > 45:
        raise ValueError("有限形变接触的网格尺寸过小，请增大两级网格尺寸。")
    bd.export_step(solid, directory / f"{name}.step")
    _run([gmsh, f"{name}.step", "-3", "-order", "2", "-format", "msh2", "-clmin", str(size * 0.8), "-clmax", str(size),
          "-o", f"{name}.msh", "-nt", "1", "-v", "2"], directory, "Gmsh", 45)
    raw = _mesh(directory / f"{name}.msh")
    contact, platen = (_face_mesh(raw, face) for face in faces)
    tetra = {tag + element_offset: tuple(node + node_offset for node in points)
             for tag, points in raw.tetrahedra.items()}
    contact_keys = {tuple(sorted(node + node_offset for node in triangle[:3])) for triangle in contact}
    contact_faces = {}
    for element, nodes in tetra.items():
        for side, indexes in enumerate(SIDES, 1):
            corners = tuple(nodes[index] for index in indexes)
            if tuple(sorted(corners)) in contact_keys:
                contact_faces[element, side] = corners
    if len(contact_faces) != len(contact_keys):
        raise ValueError("部分接触边界无法关联至唯一的二次四面体。")
    associated = {node + node_offset for triangle in platen for node in triangle}
    points = {tag + node_offset: tuple(frame @ (np.asarray(point) - origin)) for tag, point in raw.nodes.items()}
    return ContactMesh(Mesh(points, tetra, []), contact_faces, tuple(sorted(associated)))


def _write_deck(path, request, moving, stop, seat, mesh_checksum):
    with path.open("w", encoding="ascii") as deck:
        def row(*values):
            deck.write(",".join(f"{value:.12g}" if isinstance(value, (float, np.floating)) else str(value)
                                for value in values) + "\n")

        row("*HEADING")
        row("VibeCATIA finite-deformation contact in mm N MPa")
        row("** mesh sha256 " + mesh_checksum)
        row("*NODE,NSET=MODEL")
        for mesh in (stop, moving):
            for node, xyz in mesh.solid.nodes.items():
                row(node, *xyz)
        for label, mesh in (("STOP", stop), ("MOVING", moving)):
            row(f"*ELEMENT,TYPE=C3D10,ELSET={label}")
            for tag, nodes in mesh.solid.tetrahedra.items():
                row(tag, *nodes)
            row(f"*NSET,NSET={label}_PLATEN")
            for start in range(0, len(mesh.platen), 12):
                row(*mesh.platen[start:start + 12])
            row(f"*SURFACE,TYPE=ELEMENT,NAME={label}_CONTACT")
            for tag, side in mesh.contact:
                row(tag, f"S{side}")
        row("*ELSET,ELSET=BODIES")
        row("STOP", "MOVING")
        row("*MATERIAL,NAME=STOP")
        row("*ELASTIC")
        row(request.stop.young_modulus_mpa, request.stop.poisson_ratio)
        row("*SOLID SECTION,ELSET=STOP,MATERIAL=STOP")
        row("*MATERIAL,NAME=MOVING")
        row("*HYPERELASTIC,NEO HOOKE")
        row(request.moving.mooney_rivlin_c10_mpa, request.moving.compressibility_mpa_inv)
        row("*SOLID SECTION,ELSET=MOVING,MATERIAL=MOVING")
        row("*CONTACT PAIR,INTERACTION=SLIDING,TYPE=SURFACE TO SURFACE")
        row("MOVING_CONTACT", "STOP_CONTACT")
        row("*SURFACE INTERACTION,NAME=SLIDING")
        row("*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR")
        row(request.normal_penalty_mpa_mm)
        if request.friction_coefficient:
            row("*FRICTION")
            row(request.friction_coefficient, request.tangential_penalty_mpa_mm)
        leader = moving.platen[0]
        for node in moving.platen[1:]:
            row("*EQUATION")
            row(2)
            row(node, 3, 1, leader, 3, -1)
        for stage, duration in enumerate((request.seat_s, request.clamp_s, request.slide_s)):
            row("*STEP,NLGEOM,INC=120")
            row("*STATIC")
            row(duration / 10, duration, duration / 1e5, duration / 10)
            row("*BOUNDARY,OP=NEW")
            row("STOP_PLATEN", 1, 3, 0)
            displacement = request.slide_mm if stage == 2 else (0, 0)
            row("MOVING_PLATEN", 1, 1, displacement[0])
            row("MOVING_PLATEN", 2, 2, displacement[1])
            if stage == 0:
                row(leader, 3, 3, -seat)
            elif stage == 1:
                row("*CLOAD")
                row(leader, 3, -request.clamp_force_n)
            row("*NODE PRINT,NSET=MODEL")
            row("U")
            row("*NODE PRINT,NSET=STOP_PLATEN,TOTALS=ONLY")
            row("RF")
            row("*CONTACT PRINT,SLAVE=MOVING_CONTACT,MASTER=STOP_CONTACT")
            row("CSTR,CDIS,CELS")
            row("*EL PRINT,ELSET=BODIES,TOTALS=ONLY")
            row("ELSE")
            row("*END STEP")


@dataclass
class Increment:
    time: float
    displacement: dict
    pressure: dict
    contact_energy: float = 0.
    strain_energy: float | None = None
    reaction: tuple | None = None


def _parse_deck(path, nodes, expected_time, contact):
    history = []
    mode = None
    current = None
    with path.open(encoding="ascii", errors="replace") as output:
        for line in output:
            tokens = line.split()
            if not tokens:
                continue
            if "displacements (vx,vy,vz)" in line:
                current = Increment(float(tokens[-1]), {}, defaultdict(list))
                history.append(current)
                mode = "displacement"
            elif "total force" in line:
                mode = "reaction"
            elif "contact stress" in line:
                mode = "pressure"
            elif "relative contact displacement" in line:
                mode = None
            elif "contact spring energy" in line:
                mode = "contact_energy"
            elif "total internal energy" in line:
                mode = "strain_energy"
            elif not current or mode is None or tokens[0] == "INCREMENT":
                continue
            elif mode == "displacement" and len(tokens) == 4:
                current.displacement[int(tokens[0])] = tuple(map(float, tokens[1:]))
            elif mode == "reaction" and len(tokens) == 3:
                current.reaction = tuple(map(float, tokens))
                mode = None
            elif mode == "pressure" and len(tokens) == 5:
                key = tuple(map(int, tokens[:2]))
                if key in contact:
                    current.pressure[key].append(tuple(map(float, tokens[2:])))
            elif mode == "contact_energy" and len(tokens) == 3:
                current.contact_energy += float(tokens[2])
            elif mode == "strain_energy" and len(tokens) == 1:
                current.strain_energy = float(tokens[0])
                mode = None
    if not history or abs(history[-1].time - expected_time) > 2e-6 * expected_time:
        raise ValueError("求解输出未覆盖完整的就位、夹紧与滑动阶段。")
    for sample in history:
        if sample.displacement.keys() != nodes or sample.reaction is None or sample.strain_energy is None:
            raise ValueError("接触求解输出缺少节点位移、反力或应变能。")
        values = [sample.time, *sample.reaction, sample.contact_energy, sample.strain_energy]
        if not all(isfinite(value) for value in values):
            raise ValueError("接触求解输出包含无效的力或能量。")
    return history


def _model_checksum(moving, stop):
    record = sha256()
    for mesh in (moving, stop):
        for data in (mesh.solid.nodes, mesh.solid.tetrahedra, mesh.contact, mesh.platen):
            record.update(repr(data).encode("ascii"))
    return record.hexdigest()


def _summarize(request, slider, fixed, increments, origin, frame):
    thermal = ThermalMesh(slider, fixed, request)
    leader = slider.platen[0]
    last_time, last_u, last_reaction, previous_storage = 0., np.zeros(3), np.zeros(3), 0.
    work, friction, heat = 0., 0., 0.
    samples = []
    for sample in increments:
        dt = sample.time - last_time
        if dt <= 0:
            raise ValueError("接触求解的时间没有严格递增。")
        flux, area, storage, released, thermal_residual, (log_strain, position) = thermal.step(
            sample.displacement, sample.pressure, dt, previous_storage)
        displacement, reaction = np.asarray(sample.displacement[leader]), np.asarray(sample.reaction)
        work -= float(np.dot((reaction + last_reaction) / 2, displacement - last_u))
        heat += flux * dt
        friction += released
        last_time, last_u, last_reaction, previous_storage = sample.time, displacement, reaction, storage
        peak = max((entry[0] for points in sample.pressure.values() for entry in points), default=0.)
        stage = ("seating" if sample.time <= request.seat_s + 1e-7 else
                 "clamping" if sample.time <= request.seat_s + request.clamp_s + 1e-7 else "sliding")
        samples.append({
            "time_s": sample.time, "stage": stage, "platen_displacement_mm": displacement.tolist(),
            "stop_reaction_n": reaction.tolist(), "normal_reaction_n": float(reaction[2]),
            "tangential_reaction_n": float(np.linalg.norm(reaction[:2])), "contact_area_mm2": area,
            "mean_contact_pressure_mpa": float(max(0., reaction[2]) / area) if area else 0.,
            "peak_contact_pressure_mpa": float(peak), "interface_heat_flow_w": flux, "conducted_energy_j": heat,
            "friction_heat_j": friction / 1000, "thermal_balance_residual_j": thermal_residual / 1000,
            "actuator_work_j": work / 1000, "stored_mechanical_energy_j": (sample.strain_energy + sample.contact_energy) / 1000,
            "mechanical_balance_residual_j": (work - sample.strain_energy - sample.contact_energy - friction) / 1000,
            "maximum_absolute_log_strain": log_strain, "strain_position_mm": (origin + position @ frame).tolist(),
        })
    worst = max(samples, key=lambda record: record["maximum_absolute_log_strain"])
    status = "strain_limit" if worst["maximum_absolute_log_strain"] > request.max_principal_log_strain else "completed"
    return {"status": status, "samples": samples,
            "critical": {key: worst[key] for key in ("time_s", "stage", "maximum_absolute_log_strain", "strain_position_mm")}}


def _refinement(coarse, fine):
    # Align the nonlinear histories on the finer time grid before comparing the differences.
    first, second = coarse["samples"], fine["samples"]
    time = [item["time_s"] for item in second]
    metrics = [("normal_approach_mm", lambda item: -item["platen_displacement_mm"][2])]
    metrics += [(key, lambda item, key=key: item[key]) for key in (
        "normal_reaction_n", "mean_contact_pressure_mpa", "tangential_reaction_n", "interface_heat_flow_w")]
    return {key: float(np.linalg.norm(np.array([value(item) for item in second]) - np.interp(
        time, [item["time_s"] for item in first], [value(item) for item in first])) / max(
            np.linalg.norm([value(item) for item in second]), 1e-12)) for key, value in metrics}


def run(request, moving, stop, moving_faces, stop_faces, temporary_root=None):
    gmsh, ccx = which("gmsh"), which("ccx")
    if not gmsh or not ccx:
        raise GeometryError("contact-fe", "Linux 求解环境缺少 Gmsh 或 CalculiX。")
    try:
        origin, frame, gap = _frame(moving_faces, stop_faces)
        thickness = abs(np.dot(frame[2], np.array(tuple(moving_faces[1].center() - moving_faces[0].center()))))
        if request.seating_overtravel_mm >= thickness / 3:
            raise ValueError("就位超程须小于滑块厚度的三分之一。")
        with TemporaryDirectory(prefix="vibecatia-contact-fe-", dir=temporary_root) as path:
            directory = Path(path)
            runs = []
            for size in request.mesh_sizes_mm:
                fixed = _mesh_solid(stop, stop_faces, gmsh, directory, "stop", size, origin, frame, 0, 0)
                slider = _mesh_solid(moving, moving_faces, gmsh, directory, "moving", size, origin, frame,
                                     max(fixed.solid.nodes), max(fixed.solid.tetrahedra))
                elements = len(fixed.solid.tetrahedra) + len(slider.solid.tetrahedra)
                if elements > MAX_CONTACT_ELEMENTS:
                    raise ValueError(f"接触网格超过 {MAX_CONTACT_ELEMENTS:,} 个单元，请增大网格尺寸。")
                checksum = _model_checksum(slider, fixed)
                _write_deck(directory / "contact.inp", request, slider, fixed, gap + request.seating_overtravel_mm, checksum)
                _run([ccx, "-i", "contact"], directory, "CalculiX", 110,
                     {**environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "CCX_NPROC_STIFFNESS": "1"})
                nodes = slider.solid.nodes.keys() | fixed.solid.nodes.keys()
                history = _parse_deck(directory / "contact.dat", nodes, request.seat_s + request.clamp_s + request.slide_s,
                                      slider.contact)
                runs.append({"size_mm": size, "nodes": len(nodes), "elements": elements, "mesh_sha256": checksum,
                             **_summarize(request, slider, fixed, history, origin, frame)})
        if runs[1]["elements"] <= runs[0]["elements"]:
            raise ValueError("两级网格没有产生有效细化，请减少第二级的目标尺寸。")
        return {"gap_mm": gap, "frame": frame.tolist(), "origin_mm": origin.tolist(), "runs": runs,
                "refinement_relative_rms": _refinement(*runs),
                "toolchain": {"gmsh": _tool(gmsh, "--version"), "calculix": _tool(ccx, "-v")}}
    except (OSError, RuntimeError, ValueError, KeyError, StopIteration) as error:
        raise GeometryError("contact-fe", str(error) if isinstance(error, ValueError) else "接触网格或求解输出不完整。") from error
