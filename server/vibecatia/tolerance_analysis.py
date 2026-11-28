"""Worst-case projected dimensions with correlated effects of an angular deviation."""

from math import atan2, ceil, cos, floor, fsum, pi, radians, sin

import numpy as np

from .assembly_solver import resolve_datum
from .geometry import GeometryError


def _unit(vector):
    values = np.asarray(vector, dtype=float)
    scale = np.abs(values).max()
    direction = values / scale
    return direction / np.linalg.norm(direction)


def _angular_interval(a, b, bounds):
    low, high = map(radians, bounds)
    phase = atan2(b, a)
    angles = [low, high, *(phase + k * pi for k in range(ceil((low - phase) / pi), floor((high - phase) / pi) + 1))]
    values = [a * (cos(angle) - 1) + b * sin(angle) for angle in angles]
    return min(values), max(values)


def evaluate(stack, geometries, publications, poses):
    direction = _unit(stack.axis_direction) if stack.axis_direction is not None else np.eye(3)["XYZ".index(stack.axis)]
    contributions = []
    sources = {item.instance: item for item in stack.angular_sources}
    coefficients = {item.id: [0.0, 0.0] for item in stack.angular_sources}
    for index, term in enumerate(stack.terms, 1):
        try:
            first, second = [resolve_datum(ref, geometries, publications) for ref in (term.first, term.second)]
            start, end = poses[first.instance], poses[second.instance]
            normals = (start.rotation.apply(first.normal), end.rotation.apply(second.normal))
            if any(abs(normal @ direction) < 1 - 1e-10 for normal in normals):
                raise ValueError("两张基准面都需要垂直于公差链的计算方向。")
        except ValueError as error:
            raise GeometryError(stack.id, f"公差链 {stack.name} · 尺寸 {index} · {error}") from error
        actual = float((end.point(second.point) - start.point(first.point)) @ direction)
        low, high = sorted((term.sign * (actual + term.lower_mm), term.sign * (actual + term.upper_mm)))
        contributions.append({"value_mm": actual, "signed_nominal_mm": term.sign * actual,
                              "lower_mm": low, "upper_mm": high})
        for datum, pose, sign in ((first, start, -term.sign), (second, end, term.sign)):
            source = sources.get(datum.instance)
            if source:
                axis = _unit(source.axis_direction)
                lever = np.asarray(datum.point) - source.pivot_mm
                radial = lever - (lever @ axis) * axis
                projected = pose.rotation.inv().apply(direction)
                coefficients[source.id][0] += float(sign * (projected @ radial))
                coefficients[source.id][1] += float(sign * (projected @ np.cross(axis, radial)))
    nominal, lower, upper = [fsum(term[key] for term in contributions) for key in ("signed_nominal_mm", "lower_mm", "upper_mm")]
    angular = []
    for source in stack.angular_sources:
        start, end = _angular_interval(*coefficients[source.id], source.limits_deg)
        angular.append({"id": source.id, "instance": source.instance, "lower_mm": start, "upper_mm": end,
                        "coefficients_mm": coefficients[source.id]})
    lower += fsum(item["lower_mm"] for item in angular)
    upper += fsum(item["upper_mm"] for item in angular)
    return {"nominal_mm": nominal, "lower_mm": lower, "upper_mm": upper, "terms": contributions,
            **({"angular_sources": angular} if angular else {}),
            "within_limits": lower >= stack.limits_mm[0] - 1e-9 and upper <= stack.limits_mm[1] + 1e-9}
