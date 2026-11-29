"""Fit a sheet seam with a single bounded affine deformation fixing a straight boundary."""
from itertools import product

import build123d as bd
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform
from OCP.gp import gp_GTrsf, gp_Mat, gp_XYZ

from .surface_openings import free_boundaries


def straight_ends(edge):
    points = np.array([tuple(edge.position_at(f)) for f in (0, 1)])
    chord = points[1] - points[0]
    length = np.linalg.norm(chord)
    if length > 1e-7 and edge.geom_type == bd.GeomType.LINE:
        return points
    if length > 1e-7 and edge.geom_type in (bd.GeomType.BSPLINE, bd.GeomType.BEZIER):
        adaptor = edge.geom_adaptor()
        spline = adaptor.BSpline() if edge.geom_type == bd.GeomType.BSPLINE else adaptor.Bezier()
        poles = np.array([spline.Pole(i).Coord() for i in range(1, spline.NbPoles() + 1)])
        direction = chord / length
        distances = np.linalg.norm(np.cross(poles - points[0], direction), axis=1)
        # Positive rational weights keep a monotone collinear control polygon on the same straight segment.
        increments = np.diff(poles @ direction)
        if distances.max() <= 1e-8 and (np.all(increments >= -1e-10) or np.all(increments <= 1e-10)):
            return points
    raise ValueError("冻结边修复需要三条直线边界。请重新选择固定边、移动边及冻结边。")


def repair(sheet, target, moving, frozen, limit):
    faces = sheet.faces()
    shells = sheet.shells()
    if (
        not faces
        or sheet.solids()
        or (len(faces) > 1 and (len(shells) != 1 or len(shells[0].faces()) != len(faces)))
    ):
        raise ValueError("请选择单张面或一个连通的多面片体进行冻结边修复。")
    if moving.is_same(frozen):
        raise ValueError("移动边与冻结边必须不同。")
    open_edges = free_boundaries((face, edge) for face in faces for edge in face.edges())
    if not any(edge.is_same(moving) for _, edge in open_edges):
        raise ValueError("移动边需要位于待修片体的外侧。内部共边可用作冻结定位边。")
    source, goal, rail = (straight_ends(edge) for edge in (moving, target, frozen))
    origin = rail[0]
    direction = (rail[1] - origin) / np.linalg.norm(rail[1] - origin)
    normal_plane = np.eye(3) - np.outer(direction, direction)
    offsets = (source - origin) @ normal_plane
    if np.linalg.norm(offsets, axis=1).max() < 1e-7:
        raise ValueError("移动边与冻结边共线，无法在保持冻结边的位置时调整接缝。")
    box = sheet.bounding_box()
    corners = np.array(list(product(*zip(box.min, box.max))))
    solutions = []
    for desired in (goal, goal[::-1]):
        # Restrict displacement to transverse coordinates so every point on the fixed line has zero shift.
        delta = normal_plane @ np.linalg.lstsq(offsets, desired - source, rcond=1e-10)[0]
        forward = np.eye(3) + delta
        if np.linalg.norm(source + (source - origin) @ delta - desired, axis=1).max() > 1e-7:
            continue
        if np.linalg.det(forward) <= 1e-8 or np.linalg.cond(forward) > 1e7:
            continue
        # The norm of an affine displacement is convex. Its maximum on the enclosing box is attained at a corner.
        bound = np.linalg.norm((corners - origin) @ delta, axis=1).max()
        solutions.append((float(bound), forward, -origin @ delta))
    if not solutions:
        raise ValueError("请求的接缝位置与冻结边约束不相容。请检查边的对应关系。")
    bound, forward, offset = min(solutions, key=lambda item: item[0])
    if bound > limit + 1e-8:
        raise ValueError(f"整个片体的修复位移上界为 {bound:.6g} mm，超过允许值 {limit:.6g} mm。")
    transform = gp_GTrsf(gp_Mat(*forward.T.ravel()), gp_XYZ(*offset))
    operation = BRepBuilderAPI_GTransform(sheet.wrapped, transform, True)
    result = bd.Shape.cast(operation.Shape())
    if not result.is_valid or len(result.faces()) != len(faces) or len(result.edges()) != len(sheet.edges()):
        raise ValueError("修复后片体的拓扑或有效性已改变。")

    def deviation(original, reference):
        modified = bd.Edge(operation.ModifiedShape(original.wrapped))
        observed = [modified.position_at(f) for f in (0, 0.25, 0.5, 0.75, 1)]
        expected = [reference.position_at(f) for f in (0, 0.25, 0.5, 0.75, 1)]
        return min(
            max((a - b).length for a, b in zip(observed, order)) for order in (expected, expected[::-1])
        )

    alignment = deviation(moving, target)
    frozen_error = deviation(frozen, frozen)
    if max(alignment, frozen_error) > 1e-6:
        raise ValueError("内核复测未满足目标接缝或冻结边的位置要求。")
    return result, {
        "face_count": len(faces),
        "displacement_bound_mm": bound,
        "seam_gap_mm": alignment,
        "frozen_deviation_mm": frozen_error,
    }
