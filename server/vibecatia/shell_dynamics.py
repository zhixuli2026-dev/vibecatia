"""Uniform rectangular cantilever, S8R eigensolve and damped modal superposition."""

from hashlib import sha256
from math import ceil, pi, sqrt
from os import environ
from pathlib import Path
import re
from shutil import which
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

import build123d as bd
import numpy as np

from .geometry import GeometryError, rebuild
from .model import PlanarFaceReference
from .static_analysis import _run, _tool
from .topology import resolve_face


def plate_geometry(spec, document, assets):
    part = rebuild(document, assets)
    body = part.features.get(spec.body)
    if body is None or spec.body not in document.outputs or len(body.solids()) != 1:
        raise ValueError("请选择已保存的单一等厚矩形板实体。")
    solid = body.solids()[0]
    if (
        len(solid.faces()) != 6
        or len(solid.vertices()) != 8
        or any(f.geom_type != bd.GeomType.PLANE for f in solid.faces())
    ):
        raise ValueError("当前薄梁算例要求六个平面的完整矩形实体。")

    def resolve(ref):
        return resolve_face(
            solid, PlanarFaceReference(source=spec.body, side=ref) if isinstance(ref, str) else ref
        )

    root, skin = resolve(spec.root), resolve(spec.skin)
    span = -np.array(tuple(root.normal_at()), dtype=float)
    normal = np.array(tuple(skin.normal_at()), dtype=float)
    across = np.cross(normal, span)
    if abs(span @ normal) > 1e-7:
        raise ValueError("固定端面与板面须垂直。")
    axes = np.array([span, across, normal])
    corners = np.array([tuple(v.center()) for v in solid.vertices()])
    projection = corners @ axes.T
    lower, upper = projection.min(axis=0), projection.max(axis=0)
    length, width, thickness = upper - lower
    tolerance = max(1e-7, length * 1e-8)
    if (
        np.maximum(0, np.minimum(projection - lower, upper - projection)).max() > tolerance
        or not np.isclose(solid.volume, length * width * thickness, rtol=1e-6)
        or thickness > width / 3
        or width > length / 2
    ):
        raise ValueError("薄梁需为等厚矩形截面，宽度不大于跨度的一半，厚度不大于宽度的三分之一。")
    origin = np.array([lower[0], lower[1], (lower[2] + upper[2]) / 2]) @ axes
    return origin, axes, float(length), float(width), float(thickness)


def grid(spec, origin, axes, length, width):
    nx, ny = max(4, ceil(length / spec.mesh_size_mm)), max(2, ceil(width / spec.mesh_size_mm))
    if nx * ny > 2200:
        raise ValueError("壳网格超过 2200 个单元，请增大网格尺寸。")
    indices, positions = {}, []
    for i in range(2 * nx + 1):
        for j in range(2 * ny + 1):
            if i % 2 and j % 2:
                continue
            indices[i, j] = len(positions) + 1
            positions.append(origin + axes[0] * length * i / (2 * nx) + axes[1] * width * j / (2 * ny))
    offsets = [(0, 0), (2, 0), (2, 2), (0, 2), (1, 0), (2, 1), (1, 2), (0, 1)]
    elements = [[indices[2 * i + a, 2 * j + b] for a, b in offsets] for i in range(nx) for j in range(ny)]
    clamp = [indices[0, j] for j in range(2 * ny + 1)]
    tip = [indices[2 * nx, j] for j in range(2 * ny + 1)]
    # Quadratic edge shape functions integrate to (1,4,1)/6 per element.
    weights = np.zeros(len(tip))
    for j in range(ny):
        weights[2 * j : 2 * j + 3] += np.array([1, 4, 1]) / (6 * ny)
    return np.array(positions), elements, clamp, tip, weights


def input_deck(spec, positions, elements, clamp, thickness):
    lines = ["*HEADING", "VibeCATIA rectangular midsurface", "*NODE,NSET=PLATE"]
    for tag, pos in enumerate(positions, 1):
        lines.append(f"{tag}," + ",".join(f"{v:.12g}" for v in pos))
    lines.append("*ELEMENT,TYPE=S8R,ELSET=SHELL")
    for tag, elem in enumerate(elements, 1):
        lines.append(",".join(map(str, [tag, *elem])))
    lines.append("*NSET,NSET=CLAMP")
    for i in range(0, len(clamp), 12):
        lines.append(",".join(map(str, clamp[i : i + 12])))
    mat = spec.material
    lines.extend(
        [
            "*MATERIAL,NAME=PLATE",
            "*ELASTIC",
            f"{mat.young_modulus_mpa:.12g},{mat.poisson_ratio:.12g}",
            "*DENSITY",
            f"{mat.density_kg_m3 * 1e-12:.12g}",
            "*SHELL SECTION,ELSET=SHELL,MATERIAL=PLATE",
            f"{thickness:.12g}",
            "*BOUNDARY",
            "CLAMP,1,6",
            "*STEP",
            "*FREQUENCY",
            str(spec.modes),
            "*NODE PRINT,NSET=PLATE",
            "U",
            "*END STEP",
        ]
    )
    return "\n".join(lines) + "\n"


def read_modes(contents, nodes, count):
    table = contents.split("P A R T I C I P A T I O N", 1)[0]
    frequencies = [
        float(match[4])
        for match in re.finditer(
            r"^\s*(\d+)\s+([-+.\dE]+)\s+([-+.\dE]+)\s+([-+.\dE]+)\s+([-+.\dE]+)[ \t]*$", table, re.M
        )
    ]
    displacements = []
    for group in re.split(r"E I G E N V A L U E\s+N U M B E R\s+\d+", contents)[1:]:
        data = re.search(r"displacements[^\n]+for set PLATE[^\n]*\n\s*\n(.*?)(?:\n\s*\n|\Z)", group, re.S)
        if not data:
            raise ValueError("求解结果缺少壳中面的节点振型。")
        rows = {
            int(fields[0]): list(map(float, fields[1:4]))
            for line in data[1].splitlines()
            if (fields := line.split())
        }
        if len(rows) != nodes or any(i not in rows for i in range(1, nodes + 1)):
            raise ValueError("求解结果的振型节点与输入网格不一致。")
        displacements.append([rows[i] for i in range(1, nodes + 1)])
    if len(frequencies) != count or len(displacements) != count or min(frequencies) <= 0:
        raise ValueError("求解未得到全部请求的正频率模态。")
    return np.array(frequencies), np.array(displacements)


def response(spec, frequencies, modes, tip, weights, normal):
    if spec.end_hz > frequencies[-1]:
        raise ValueError("扫频终点超过保留模态的最高频率，请增加模态数或降低终点。")
    normal_modes = modes @ normal
    tip_motion = normal_modes[:, np.array(tip) - 1] @ weights
    generalized_force = spec.force_n * tip_motion
    modal_fraction = np.linalg.norm(normal_modes, axis=1) / np.linalg.norm(
        modes.reshape(len(modes), -1), axis=1
    )
    flexural = [
        i
        for i, f in enumerate(modal_fraction)
        if f > 0.8 and abs(tip_motion[i]) > 0.35 * np.abs(normal_modes[i]).max()
    ]
    if len(flexural) < 2:
        raise ValueError("请增加模态数，以包含两个沿板面法向弯曲的振型。")
    sample_hz = set(np.linspace(spec.start_hz, spec.end_hz, spec.samples).tolist())
    for hz in frequencies:
        for candidate in (hz, hz * sqrt(1 - 2 * spec.damping_ratio**2)):
            if spec.start_hz <= candidate <= spec.end_hz:
                sample_hz.add(float(candidate))
    freq = np.array(sorted(sample_hz))
    wn, w = 2 * pi * frequencies[:, None], 2 * pi * freq[None, :]
    amplitude = (
        (tip_motion * generalized_force)[:, None] / (wn**2 - w**2 + 2j * spec.damping_ratio * wn * w)
    ).sum(axis=0)
    sweep = [
        {
            "hz": float(hz),
            "real_mm": float(u.real),
            "imag_mm": float(u.imag),
            "amplitude_mm": float(abs(u)),
            "phase_deg": float(np.angle(u, deg=True)),
        }
        for hz, u in zip(freq, amplitude)
    ]
    peaks = [
        point
        for j, point in enumerate(sweep[1:-1], 1)
        if point["amplitude_mm"] > max(sweep[j - 1]["amplitude_mm"], sweep[j + 1]["amplitude_mm"])
    ]
    return flexural, tip_motion, sweep, peaks


def evaluate(spec, document, assets=None, temporary_root=None):
    try:
        origin, axes, length, width, thick = plate_geometry(spec, document, assets)
        positions, elements, clamp, tip, weights = grid(spec, origin, axes, length, width)
        deck = input_deck(spec, positions, elements, clamp, thick)
        ccx = which("ccx")
        if not ccx:
            raise ValueError("Linux 求解环境缺少 CalculiX。")
        with TemporaryDirectory(prefix="vibecatia-shell-", dir=temporary_root) as folder:
            directory = Path(folder)
            (directory / "model.inp").write_bytes(deck.encode("ascii"))
            _run(
                [ccx, "-i", "model"],
                directory,
                "CalculiX",
                75,
                {**environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "CCX_NPROC_STIFFNESS": "1"},
            )
            frequencies, modes = read_modes((directory / "model.dat").read_text(), len(positions), spec.modes)
        flexural, tip_motion, sweep, peaks = response(spec, frequencies, modes, tip, weights, axes[2])
        summaries = [
            {"number": i + 1, "frequency_hz": hz, "flexural": i in flexural, "tip_normal": tip_motion[i]}
            for i, hz in enumerate(frequencies)
        ]
        mass_density = spec.material.density_kg_m3 * 1e-12
        beam_hz = [
            beta**2
            / (2 * pi * length**2)
            * sqrt(spec.material.young_modulus_mpa * thick**2 / (12 * mass_density))
            for beta in (1.8751040687, 4.694091133)
        ]
        digest = sha256(deck.encode("ascii")).hexdigest()
        measurements = {
            "kind": spec.kind,
            "nodes": len(positions),
            "elements": len(elements),
            "fixed_nodes": len(clamp),
            "mesh_size_mm": spec.mesh_size_mm,
            "span_mm": length,
            "width_mm": width,
            "thickness_mm": thick,
            "mass_kg": length * width * thick * mass_density * 1000,
            "modes": summaries,
            "beam_reference_hz": beam_hz,
            "flexural_modes": [i + 1 for i in flexural[:2]],
            "resonances": peaks,
            "deck_sha256": digest,
            "toolchain": {"calculix": _tool(ccx, "-v")},
        }
        return {
            "measurements": measurements,
            "sweep": sweep,
            "deck": deck,
            "mesh": {
                "positions": positions.tolist(),
                "elements": elements,
                "tip": tip,
                "tip_weights": weights.tolist(),
                "normal": axes[2].tolist(),
            },
            "mode_displacements": modes.tolist(),
        }
    except GeometryError as error:
        return {"error": {"feature": error.feature, "message": str(error)}}
    except (ValueError, OSError, RuntimeError, TimeoutExpired) as error:
        return {
            "error": {
                "feature": "analysis",
                "message": str(error) if isinstance(error, ValueError) else "薄梁求解输出不完整。",
            }
        }
