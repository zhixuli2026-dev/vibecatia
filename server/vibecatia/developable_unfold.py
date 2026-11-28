"""Develop the intrinsic metric of an open ruled sheet in a cutting plane."""

from functools import lru_cache

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import solve_ivp

from .planar_profiles import faces_from_wires


def ruled_plane(surface):
    knot_step = min(
        np.diff([surface.VKnot(i) for i in range(1, surface.NbVKnots() + 1)])
    )

    @lru_cache(maxsize=8192)
    def frame(t):
        points, tangents = [], []
        for u in (0.0, 1.0):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            surface.D1(u, t, p, du, dv)
            points.append(np.array(p.Coord()))
            tangents.append(np.array(dv.Coord()))
        span = points[1] - points[0]
        width = np.linalg.norm(span)
        if width < 1e-9:
            raise ValueError("展开遇到零长度母线。")
        direction = span / width
        left, right = tangents
        along = left.dot(direction)
        tangent = left - along * direction
        across = np.linalg.norm(tangent)
        if across < 1e-10 * np.linalg.norm(left) or across == 0:
            raise ValueError("展开起边切线与母线重合。")
        transverse = tangent / across
        if right.dot(transverse) <= 0:
            raise ValueError("展开母线在板内折返。")
        turn = (right - left).dot(transverse) / width
        return width, along, across, turn, np.linalg.norm(left), np.linalg.norm(right)

    def derivative(t, state):
        _, along, across, turn, a, b = frame(t)
        c, s = np.cos(state[2]), np.sin(state[2])
        return [along * c - across * s, along * s + across * c, turn, a, b]

    solution = solve_ivp(
        derivative,
        (0.0, 1.0),
        np.zeros(5),
        method="DOP853",
        rtol=1e-11,
        atol=1e-12,
        dense_output=True,
        max_step=min(1 / 16, knot_step),
    )
    if not solution.success:
        raise ValueError("曲面展开积分未收敛。")
    rail_lengths = solution.y[3:5, -1]

    def planar(t):
        x, y, angle, *_ = solution.sol(t)
        left = np.stack((x, y), axis=-1)
        widths = np.array([frame(float(v))[0] for v in t])
        right = (
            left + np.stack((np.cos(angle), np.sin(angle)), axis=-1) * widths[:, None]
        )
        return np.stack((left, right), axis=1)

    return planar, rail_lengths


def unfold(face, tolerance):
    surface = BRep_Tool.Surface_s(face.wrapped)

    planar, rail_lengths = ruled_plane(surface)
    rails = [surface.UIso(u) for u in (0.0, 1.0)]

    def chord_bound(grid, chords):
        # Both developed rails are no longer than their respective spatial rails.
        # A B-spline's control polygon bounds its arc length after interval trimming.
        maximum = 0.0
        for index, (start, end) in enumerate(zip(grid, grid[1:])):
            for side, rail in enumerate(rails):
                piece = rail.Copy()
                piece.Segment(start, end)
                poles = [piece.Pole(i) for i in range(1, piece.NbPoles() + 1)]
                length = sum(a.Distance(b) for a, b in zip(poles, poles[1:]))
                length += 1e-10 * max(1.0, length)
                chord = chords[index, side]
                # Any point of the rail lies in the ellipse with the endpoints as foci.
                deviation = 0.5 * np.sqrt(max(0.0, (length - chord) * (length + chord)))
                maximum = max(maximum, deviation)
        return float(maximum)

    for segments in (8, 16, 32, 64, 128, 256, 512, 1024, 2048):
        grid = np.linspace(0.0, 1.0, segments + 1)
        flat = planar(grid)
        chords = np.linalg.norm(np.diff(flat, axis=0), axis=2)
        cut_lengths = np.sum(chords, axis=0)
        edge_error = max(abs(rail_lengths - cut_lengths))
        if edge_error > tolerance:
            continue
        bound = chord_bound(grid, chords)
        if bound > tolerance:
            continue
        # Measure deviations as well as retaining the conservative bound.
        start = flat[:-1]
        delta = flat[1:] - start
        denom = np.sum(delta * delta, axis=2)
        if np.any(denom < 1e-18):
            raise ValueError("展开轮廓含零长度边段。")
        deviation = 0.0
        for ratio in (0.25, 0.5, 0.75):
            actual = planar(grid[:-1] + ratio / segments) - start
            projection = np.clip(np.sum(actual * delta, axis=2) / denom, 0.0, 1.0)
            deviation = max(
                deviation,
                float(
                    np.max(
                        np.linalg.norm(actual - delta * projection[:, :, None], axis=2)
                    )
                ),
            )
        if deviation > tolerance:
            continue
        offset = np.min(flat, axis=(0, 1))
        flat -= offset
        contour = np.concatenate((flat[:, 0], flat[::-1, 1]))
        wire = bd.Wire.make_polygon([(*p, 0.0) for p in contour], close=True)
        try:
            (blank,) = faces_from_wires([wire])
        except (ValueError, RuntimeError) as error:
            raise ValueError(
                "展开轮廓发生重叠或自交，请拆分板面后重新展开。"
            ) from error
        if abs(blank.area - face.area) > wire.length * tolerance:
            continue
        return {
            "length": float(np.max(contour[:, 0])),
            "width": float(np.max(contour[:, 1])),
            "outline": contour.tolist(),
            "holes": [],
            "bends": [],
            "rulings": flat[[segments // 4, segments // 2, 3 * segments // 4]].tolist(),
            "surface_area_mm2": face.area,
            "cut_area_mm2": blank.area,
            "rail_lengths_mm": rail_lengths.tolist(),
            "cut_rail_lengths_mm": cut_lengths.tolist(),
            "max_rail_error_mm": float(edge_error),
            "max_chord_sample_error_mm": deviation,
            "max_chord_bound_mm": max(bound, deviation),
            "tolerance_mm": tolerance,
        }
    raise ValueError("可展板的展开轮廓未达到给定弦偏差和边长公差。")
