"""Measure principal curvature on the retained UV domains and refine local peaks."""

from itertools import groupby
from math import isfinite

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepTools import BRepTools
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED
from OCP.gp import gp_Pnt2d
from scipy.optimize import minimize, minimize_scalar


def _magnitude(point):
    return point["abs_principal_per_mm"]


def _measure(face, index, count):
    surface = BRep_Tool.Surface_s(face.wrapped)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
    if not all(isfinite(number) and abs(number) < 1e16 for number in (u0, u1, v0, v1)) or u1 <= u0 or v1 <= v0:
        raise ValueError("曲面缺少有界的 UV 区域。")
    normal_sign = -1 if face.wrapped.Orientation() == TopAbs_REVERSED else 1
    classifier = BRepClass_FaceClassifier()

    def sample(u, v, *, on_edge=False):
        if not on_edge:
            classifier.Perform(face.wrapped, gp_Pnt2d(u, v), 1e-9)
            state = classifier.State()
            if state not in (TopAbs_IN, TopAbs_ON):
                return None
            on_edge = state == TopAbs_ON
        try:
            props = GeomLProp_SLProps(surface, u, v, 2, 1e-10)
            if not props.IsCurvatureDefined():
                return None
            low, high = sorted(normal_sign * value for value in (props.MinCurvature(), props.MaxCurvature()))
            point = props.Value()
            if not all(isfinite(value) for value in (low, high, low * high, point.X(), point.Y(), point.Z())):
                return None
        except (ValueError, RuntimeError):
            return None
        return {"uv": [float(u), float(v)], "point_mm": [point.X(), point.Y(), point.Z()], "face": index,
                "boundary": on_edge, "principal_per_mm": [low, high], "mean_per_mm": (low + high) / 2,
                "gaussian_per_mm2": low * high, "abs_principal_per_mm": max(abs(low), abs(high))}

    u_values = np.linspace(u0, u1, count).tolist()
    v_values = np.linspace(v0, v1, count).tolist()
    grid = [[sample(u, v) for v in v_values] for u in u_values]
    points = [point for row in grid for point in row if point is not None]
    spacing = [u_values[1] - u_values[0], v_values[1] - v_values[0]]
    def loss(uv):
        point = sample(*uv)
        return -_magnitude(point) if point else 1.0

    # Refine a handful of distinct high-curvature regions and keep their measured witnesses.
    seeds = []
    for point in sorted((row for row in points if not row["boundary"]), key=_magnitude, reverse=True):
        uv = point["uv"]
        if any(max(abs(a - b) / step for a, b, step in zip(uv, seed, spacing)) <= 2 for seed in seeds):
            continue
        seeds.append(uv)
        if len(seeds) == 8:
            break
    for uv in seeds:
        bounds = [(max(low, value - 2 * step), min(high, value + 2 * step))
                  for low, high, value, step in zip((u0, v0), (u1, v1), uv, spacing)]
        refined = minimize(loss, uv, method="Powell", bounds=bounds, options={"maxfev": 240, "xtol": 1e-9, "ftol": 1e-11})
        if point := sample(*refined.x):
            points.append(point)

    for edge in face.edges():
        try:
            curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
            low, high = curve.FirstParameter(), curve.LastParameter()
            if high <= low:
                continue

            def edge_sample(t):
                uv = curve.Value(t)
                return sample(uv.X(), uv.Y(), on_edge=True)

            values = np.linspace(low, high, count).tolist()
            edge_points = [(t, measured) for t in values if (measured := edge_sample(t)) is not None]
            points.extend(point for _, point in edge_points)
            if edge_points:
                pivot, _ = max(edge_points, key=lambda item: _magnitude(item[1]))
                step = values[1] - values[0]

                def edge_loss(t):
                    point = edge_sample(t)
                    return -_magnitude(point) if point else 1.0

                refined = minimize_scalar(edge_loss, bounds=(max(low, pivot - step), min(high, pivot + step)),
                                          method="bounded", options={"xatol": 1e-10})
                if point := edge_sample(refined.x):
                    points.append(point)
        except (TypeError, ValueError, RuntimeError):
            continue

    if not points:
        raise ValueError("所选面没有可求导的曲率样点。")
    guides = []
    for row in [*grid[::4], *list(zip(*grid))[::4]]:
        for valid, group in groupby(row, key=lambda point: point is not None):
            if valid and len(segment := [point["point_mm"] for point in group]) > 1:
                guides.append(segment)
    return max(points, key=_magnitude), points, guides


def report(shape, request):
    faces = shape.faces()
    if not faces or len(faces) > 16 or sum(len(face.edges()) for face in faces) > 128:
        raise ValueError("曲率检查最多支持 16 个面和 128 条边。请选择更小的曲面特征。")
    measured = [_measure(face, index, request.samples) for index, face in enumerate(faces, 1)]
    witnesses = [entry[0] for entry in measured]
    return {"feature": request.feature, "method": "sampled_and_locally_refined",
            "peak": max(witnesses, key=_magnitude), "faces": witnesses,
            "samples": [point for _, values, _ in measured for point in values],
            "guides": [line for _, _, lines in measured for line in lines]}
