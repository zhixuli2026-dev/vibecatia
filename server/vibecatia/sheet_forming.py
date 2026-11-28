"""Measure the loaded and elastically released states of a revision's flat blank."""

from hashlib import file_digest
from math import isclose
from pathlib import Path
from shutil import which

import build123d as bd
import numpy as np

from .geometry import GeometryError, rebuild
from .sheet_forming_solver import solve
from .sheet_metal import export_flat
from .static_analysis import _tool


def _blank(request, document, assets):
    result = rebuild(document, assets)
    geometry = result.features.get(request.blank)
    if geometry is None or request.blank not in document.outputs or len(geometry.solids()) != 1:
        raise ValueError("选择固定修订中已有的单实体平板毛坯。")
    box = geometry.bounding_box()
    length, width, thickness = tuple(box.size)
    volume = length * width * thickness
    if not isclose(geometry.volume, volume, rel_tol=1e-6, abs_tol=1e-8) or any(
            face.geom_type != bd.GeomType.PLANE for face in geometry.faces()):
        raise ValueError("拉伸成形模型需要在 XY 平面上等厚的矩形毛坯。")
    if thickness >= min(length, width) / 3 or thickness <= 1e-4:
        raise ValueError("毛坯厚度须小于长宽较短边的三分之一。")
    origin = (box.center().X, box.center().Y, box.min.Z)
    return length, width, thickness, origin


def _states(blank, data):
    count = blank.tags.size
    states = {}
    forces = {}
    lines = iter(data.splitlines())
    for line in lines:
        fields = line.split()
        if line.lstrip().startswith("displacements"):
            time = float(fields[-1])
            if not any(abs(time - target) <= 1e-7 for target in (1, 3)):
                continue
            points = np.empty((count, 3))
            next(lines)
            for index in range(count):
                node, *displacement = next(lines).split()
                if int(node) != index + 1:
                    raise ValueError("成形结果返回的毛坯节点顺序与网格不同。")
                points[index] = displacement
            states[round(time)] = blank.points + points.reshape(blank.points.shape)
        elif line.lstrip().startswith("total force") and "PUNCH_NODES" in line:
            time = float(fields[-1])
            next(lines)
            forces[time] = abs(float(next(lines).split()[-1]))
    if set(states) != {1, 3} or not forces or not all(np.isfinite(points).all() for points in states.values()):
        raise ValueError("成形结果未覆盖落模和卸载两个终态。")
    return states, forces


def _surface_derivatives(surface, dx, dy):
    return np.gradient(surface, dx, axis=0, edge_order=2), np.gradient(surface, dy, axis=1, edge_order=2)


def _measure(geometry, original, thickness, material, origin):
    dx = original[1, 0, 0, 0] - original[0, 0, 0, 0]
    dy = original[0, 1, 0, 1] - original[0, 0, 0, 1]
    top, bottom = geometry[:, :, -1, :], geometry[:, :, 0, :]
    coor = (top + bottom) / 2
    tangent_x, tangent_y = _surface_derivatives(coor, dx, dy)
    normals = np.cross(tangent_x, tangent_y)
    norm = np.linalg.norm(normals, axis=-1)
    if (norm < 1e-8).any():
        raise ValueError("毛坯表面在成形计算中退化。")
    actual = np.einsum("ijk,ijk->ij", top - bottom, normals / norm[:, :, None])
    if (actual <= 0).any():
        raise ValueError("毛坯在拉伸后出现翻转单元。")
    thin = 1 - actual / thickness
    minimum = np.unravel_index(np.argmin(actual), actual.shape)
    curve_minor, curve_major = map(np.array, zip(*material.forming_limit))
    failure = []
    outside = []
    for name, surface in (("top", top), ("bottom", bottom)):
        stretches = np.linalg.svd(np.stack(_surface_derivatives(surface, dx, dy), axis=-1), compute_uv=False)
        strain = np.log(stretches)
        minor, major = strain[:, :, 1], strain[:, :, 0]
        admissible = (minor >= curve_minor[0]) & (minor <= curve_minor[-1])
        limit = np.interp(minor, curve_minor, curve_major)
        ratio = major / limit
        for i, j in np.argwhere((ratio > 1) & admissible):
            failure.append({"side": name, "position_mm": (surface[i, j] + origin).tolist(),
                            "major_log_strain": float(major[i, j]), "minor_log_strain": float(minor[i, j]),
                            "limit": float(limit[i, j]), "ratio": float(ratio[i, j])})
        for i, j in np.argwhere(~admissible):
            outside.append({"side": name, "position_mm": (surface[i, j] + origin).tolist(),
                            "minor_log_strain": float(minor[i, j])})
    midline = geometry.shape[1] // 2
    middle = geometry.shape[0] // 2
    central = coor[middle, midline]
    return {"min_thickness_mm": float(actual[minimum]), "maximum_thinning_fraction": float(thin[minimum]),
            "minimum_thickness_position_mm": (coor[minimum] + origin).tolist(),
            "forming_limit_exceeded": sorted(failure, key=lambda item: -item["ratio"]),
            "outside_forming_limit_curve": outside,
            "centerline_mm": (coor[:, midline] + origin).tolist(),
            "centerline_relative_height_mm": (coor[:, midline, 2] - central[2]).tolist(),
            "centerline_thickness_mm": actual[:, midline].tolist()}


def evaluate(request, document, assets, flat_path):
    try:
        length, width, thickness, origin = _blank(request, document, assets)
        blank, output = solve(request, length, width, thickness, temporary_root=flat_path.parent)
        states, loads = _states(blank, output)
        pressed, released = (_measure(states[index], blank.points, thickness, request.material, origin) for index in (1, 3))
        delta = (np.asarray(released["centerline_relative_height_mm"]) - pressed["centerline_relative_height_mm"])
        station = int(np.argmax(abs(delta)))
        report = {"blank": request.blank, "blank_size_mm": [length, width, thickness], "origin_mm": origin,
                  "elements": len(blank.cells), "loaded": pressed, "released": released,
                  "springback_mm": float(delta[station]), "springback_position_mm": released["centerline_mm"][station],
                  "maximum_tool_force_n": max(load for time, load in loads.items() if time <= 1),
                  "released_tool_force_n": loads[max(loads)]}
        ccx = which("ccx")
        library = Path(ccx).resolve().with_name("libVIBESHEET.so")
        with library.open("rb") as body:
            report["toolchain"] = {"calculix": _tool(ccx, "-v"), "hill48_sha256": file_digest(body, "sha256").hexdigest()}
        export_flat({"length": length, "width": width, "base_size": [length, width], "base_origin": [0., 0.],
                     "bends": [], "holes": [], "forming_material": {"name": request.material.name,
                     "rolling_direction": request.material.rolling_direction, "modulus_mpa": request.material.young_mpa,
                     "yield_mpa": request.material.yield_mpa, "hill48_ratios": request.material.plastic_strain_ratios,
                     "forming_limit": request.material.forming_limit}},
                    flat_path)
        return report
    except (OSError, ValueError, RuntimeError, StopIteration) as error:
        raise GeometryError(request.blank, str(error) if isinstance(error, ValueError) else "毛坯网格或成形求解输出不完整。") from error
