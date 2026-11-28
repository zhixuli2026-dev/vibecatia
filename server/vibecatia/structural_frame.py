"""Build hollow rectangular members with matching mitres and inside-corner fillet welds."""

from math import acos, degrees

import build123d as bd
import numpy as np

from . import model


def unit(vector):
    length = np.linalg.norm(vector)
    if length < 1e-8:
        raise ValueError("骨架边、折返点或截面方向退化。")
    return vector / length


def wire(points):
    return bd.Wire.make_polygon([tuple(point) for point in points], close=True)


def cut_angle(normal, axis):
    return degrees(acos(np.clip(np.dot(normal, axis), -1, 1)))


def section(center, width, height, side, up, axis, plane):
    offsets = [x * width / 2 * side + y * height / 2 * up for x, y in ((-1,-1), (1,-1), (1,1), (-1,1))]
    return [center + offset - axis * np.dot(plane, offset) / np.dot(plane, axis) for offset in offsets]


def build(feature, skeleton, dim):
    if not isinstance(skeleton, model.Curve) or skeleton.curve_type != "polyline":
        raise ValueError("矩形型材需要以直线段组成的骨架折线。")
    points = [np.array([dim(coord) for coord in position]) for position in skeleton.points]
    if skeleton.closed and np.linalg.norm(points[-1] - points[0]) < 1e-8:
        points.pop()
    if skeleton.closed and len(points) < 3:
        raise ValueError("闭合型材骨架至少需要三个顶点。")
    segments = list(zip(points, points[1:] + ([points[0]] if skeleton.closed else [])))
    tangents = [unit(b - a) for a, b in segments]
    up = unit(np.asarray(feature.normal))
    if any(abs(np.dot(axis, up)) > 1e-7 for axis in tangents):
        raise ValueError("所选截面高度方向必须垂直于骨架平面。")
    width, height, wall = map(dim, (feature.width, feature.height, feature.wall))
    if not 0 < 2 * wall < min(width, height):
        raise ValueError("矩形管壁厚须大于零且小于最短截面边长的一半。")
    cuts = [unit(tangents[i-1] + tangents[i % len(tangents)]) if skeleton.closed or 0 < i < len(points)-1
            else tangents[0] if i == 0 else tangents[-1] for i in range(len(points))]
    members, welds, shapes = [], [], []
    for index, ((a, b), axis) in enumerate(zip(segments, tangents)):
        first, last = cuts[index], cuts[(index + 1) % len(cuts)]
        side = np.cross(up, axis)
        def ends(w, h):
            return [section(origin, w, h, side, up, axis, plane) for origin, plane in ((a, first), (b, last))]

        start, end = ends(width, height)
        lengths = [float(np.dot(q - p, axis)) for p, q in zip(start, end)]
        if min(lengths) < 1e-6:
            raise ValueError(f"第 {index + 1} 根型材的两个斜切面相交，请加长骨架边或减小截面。")
        outer = bd.Solid.make_loft([wire(start), wire(end)], ruled=True)
        inner = bd.Solid.make_loft([wire(loop) for loop in ends(width - 2 * wall, height - 2 * wall)], ruled=True)
        sections = (outer - inner).solids()
        if len(sections) != 1:
            raise ValueError(f"第 {index + 1} 根型材未形成连续的空心截面。")
        member = sections[0]
        mark = f"{feature.id}-{index+1:02}"
        member.label = mark
        shapes.append(member)
        # A saw blank spans the two extreme axial coordinates, including ends slanted in the same direction.
        projections = [float(np.dot(vertex, axis)) for vertex in start + end]
        members.append({"mark": mark, "edge": index, "quantity": 1, "center_length_mm": float(np.linalg.norm(b-a)),
                        "cut_length_mm": max(projections) - min(projections), "short_edge_mm": min(lengths),
                        "end_angles_deg": [cut_angle(first, axis), cut_angle(last, axis)], "volume_mm3": member.volume})
    for weld in feature.welds:
        index = weld.vertex
        if index >= len(points) or (not skeleton.closed and index in (0, len(points)-1)):
            raise ValueError(f"{weld.id} 需要两根型材相交的骨架顶点。")
        before, after = -tangents[index-1], tangents[index % len(segments)]
        bisector = unit(before + after)
        sine = np.linalg.norm(np.cross(bisector, after))
        if sine < 1e-7 or np.linalg.norm(np.cross(before, after)) < 1e-7:
            raise ValueError(f"{weld.id} 需要一个可用的内角。")
        leg, length = dim(weld.leg), dim(weld.length)
        near = (members[(index-1) % len(members)], members[index % len(members)])
        if not 0 < length <= height or not 0 < leg <= min(row["short_edge_mm"] for row in near):
            raise ValueError(f"{weld.id} 的焊长或焊脚超出相邻型材的可焊面。")
        origin = points[index] + width / (2 * sine) * bisector - length / 2 * up
        base = bd.Face(wire([origin, origin + leg * before, origin + leg * after]))
        bead = bd.Solid.extrude(base, tuple(length * up))
        bead.label = weld.id
        shapes.append(bead)
        welds.append({"id": weld.id, "symbol": "fillet", "members": [row["mark"] for row in near],
                      "leg_mm": leg, "length_mm": length, "start_mm": origin.tolist(),
                      "end_mm": (origin + length * up).tolist(), "volume_mm3": bead.volume})
    return bd.Compound(children=shapes), {"material": feature.material, "width_mm": width, "height_mm": height,
        "wall_mm": wall, "members": members, "welds": welds, "total_cut_length_mm": sum(row["cut_length_mm"] for row in members)}
