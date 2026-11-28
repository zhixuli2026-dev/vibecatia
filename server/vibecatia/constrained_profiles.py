"""Convert solved native sketch entities to exact OpenCASCADE profiles."""

from math import atan2, cos, dist, sin, tau

import build123d as bd

from . import model
from .planar_profiles import faces_from_wires


class OpenProfile(ValueError):
    pass


def edge(entity, points, radii):
    if isinstance(entity, (model.SketchEllipse, model.SketchSlot)):
        start, end = (bd.Vector(*points[name], 0) for name in entity.points)
        axis = end - start
        if axis.length <= 1e-7:
            raise ValueError(f"草图实体 {entity.id} 的轴线两端重合。")
        radius = radii[entity.id]
        if isinstance(entity, model.SketchEllipse):
            if radius > axis.length + 1e-7:
                raise ValueError(f"椭圆 {entity.id} 的短半轴超出长半轴。")
            plane = bd.Plane(origin=start, x_dir=axis, z_dir=(0, 0, 1))
            return bd.Edge.make_ellipse(axis.length, min(radius, axis.length), plane=plane)
        forward = axis.normalized() * radius
        left = bd.Vector(-forward.Y, forward.X, 0)
        return bd.Wire([bd.Edge.make_line(start + left, end + left),
                        bd.Edge.make_three_point_arc(end + left, end + forward, end - left),
                        bd.Edge.make_line(end - left, start - left),
                        bd.Edge.make_three_point_arc(start - left, start - forward, start + left)])
    if isinstance(entity, (model.SketchArc, model.SketchCircle)):
        center_x, center_y = points[entity.center]
        radius = radii[entity.id]
        if radius <= 1e-7:
            raise ValueError(f"草图实体 {entity.id} 的半径过小。")
        if isinstance(entity, model.SketchCircle):
            return bd.Edge.make_circle(radius, plane=bd.Plane(origin=(center_x, center_y, 0)))
        start, finish = (points[identifier] for identifier in entity.points)
        first = atan2(start[1] - center_y, start[0] - center_x)
        last = atan2(finish[1] - center_y, finish[0] - center_x)
        turn = -((first - last) % tau) if entity.clockwise else (last - first) % tau
        if min(abs(turn), tau - abs(turn)) < 1e-8:
            raise ValueError(f"圆弧 {entity.id} 的两个端点重合。")
        middle = first + turn / 2
        through = (center_x + radius * cos(middle), center_y + radius * sin(middle), 0)
        return bd.Edge.make_three_point_arc((*start, 0), through, (*finish, 0))
    vertices = [(*points[identifier], 0) for identifier in entity.points]
    if isinstance(entity, model.SketchLine):
        return bd.Edge.make_line(*vertices)
    return bd.Edge.make_spline(vertices, periodic=entity.closed)


def build(feature, solution, plane):
    points = solution["points"]
    edges = [edge(entity, points, solution.get("radii", {})) for entity in feature.entities if not entity.construction]
    if feature.outline:
        if len(feature.outline) < 3:
            raise OpenProfile("草图至少需要三个轮廓点。")
        edges.extend(bd.Wire.make_polygon([(*points[name], 0) for name in feature.outline], close=True).edges())
    wires = bd.Wire.combine(edges, tol=2e-6)
    if not wires or any(not wire.is_closed for wire in wires):
        raise OpenProfile("草图存在开口，请连接轮廓或将参考线标记为构造几何。")
    faces = [plane.location * face for face in faces_from_wires(wires, 2e-6)]
    sketch = bd.Sketch(bd.Compound(children=faces).wrapped)
    if not sketch.is_valid or sketch.area <= 0:
        raise ValueError("草图轮廓无法生成有效面，请检查交叉或重合的边。")
    return sketch


def samples(feature, solution):
    previews = {}
    for entity in feature.entities:
        try:
            curve = edge(entity, solution["points"], solution.get("radii", {}))
            count = 2 if entity.kind == "line" else 65
            previews[entity.id] = [
                tuple(curve.position_at(index / (count - 1)))[:2] for index in range(count)
            ]
        except (RuntimeError, ValueError):
            continue
    return previews


def open_points(feature, solution):
    endpoints = []
    for item in feature.entities:
        if item.construction or isinstance(item, (model.SketchCircle, model.SketchSlot, model.SketchEllipse)) or (
            isinstance(item, model.SketchSpline) and item.closed
        ):
            continue
        endpoints.extend((item.points[0], item.points[-1]))
    if not endpoints and not feature.outline:
        return list(feature.points)[:1] + list(feature.points)[-1:] if len(feature.points) > 1 else list(feature.points)
    coordinates = solution["points"]
    return [item for item in endpoints if sum(dist(coordinates[item], coordinates[other]) <= 2e-6 for other in endpoints) == 1]
