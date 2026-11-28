"""Apply exact two-dimensional edits to solved native sketch entities."""

from math import hypot

import build123d as bd

from . import constrained_profiles, model


TOLERANCE = 2e-6


class Changes:
    def __init__(self, feature, report):
        self.feature = feature
        self.seed = {identifier: tuple(point) for identifier, point in report["points"].items()}
        self.entities = {entity.id: entity for entity in feature.entities}
        self.radii = report.get("radii", {})
        self.constraints = list(feature.constraints)
        self.copied = {}
        self.points = dict(self.seed)

    def point(self, vector, shared=False):
        x, y = tuple(vector)[:2]
        xy = (float(x), float(y))
        if shared:
            for key, location in self.copied.items():
                if hypot(xy[0] - location[0], xy[1] - location[1]) <= TOLERANCE:
                    return key
        identifier = _identifier("p", self.points)
        self.points[identifier] = xy
        if shared:
            self.copied[identifier] = xy
        return identifier

    def source(self, identifier):
        if identifier not in self.entities:
            raise ValueError(f"找不到草图几何 {identifier}。")
        return self.entities[identifier]

    def edge(self, identifier):
        return constrained_profiles.edge(self.source(identifier), self.seed, self.radii)

    def add_edge(self, edge, construction=False, shared=True):
        identifier = _identifier("e", self.entities)
        self.entities[identifier] = from_edge(edge, identifier, lambda point: self.point(point, shared), construction)
        return identifier

    def finish(self):
        return model.ConstrainedSketch.model_validate({
            **self.feature.model_dump(), "points": self.points, "entities": list(self.entities.values()),
            "constraints": self.constraints,
        })


def _identifier(prefix, existing):
    number = 1
    while f"{prefix}{number}" in existing:
        number += 1
    return f"{prefix}{number}"


def from_edge(edge, identifier, point, construction=False, reverse=False):
    first, last = (1, 0) if reverse else (0, 1)
    if edge.geom_type == bd.GeomType.LINE:
        return model.SketchLine(kind="line", id=identifier, points=(point(edge.position_at(first)), point(edge.position_at(last))),
                                construction=construction)
    if edge.geom_type != bd.GeomType.CIRCLE:
        raise ValueError("草图操作当前需要直线、圆或圆弧。")
    center = point(edge.arc_center)
    if edge.is_closed:
        return model.SketchCircle(kind="circle", id=identifier, center=center, radius=edge.radius, construction=construction)
    start, middle, end = (edge.position_at(fraction) for fraction in (first, 0.5, last))
    clockwise = (middle - start).cross(end - middle).Z < 0
    return model.SketchArc(kind="arc", id=identifier, center=center, points=(point(start), point(end)),
                          clockwise=clockwise, construction=construction)


def _trim(edit, operation, dim):
    item = edit.source(operation.entity)
    if item.id == operation.tool or not isinstance(item, (model.SketchLine, model.SketchArc)):
        raise ValueError("请选择要剪切的直线或圆弧，以及另一条相交的几何。")
    if any(projection.entity == item.id for projection in edit.feature.projections):
        raise ValueError("关联投影的端点由源边驱动。请复制或断开关联后重试。")
    references = [row.id for row in edit.constraints if item.id in model.constraint_entities(row) and not getattr(row, "reference", False)]
    if references:
        raise ValueError(f"剪切前请处理直接引用 {item.id} 的驱动约束 · {', '.join(references)}")
    edge = edit.edge(item.id)
    tool = edit.edge(operation.tool)
    endpoints = [edge.position_at(0), edge.position_at(1)]
    spots = [result.center() for result in (edge.intersect(tool) or ()) if isinstance(result, bd.Vertex)]
    interior = [point for point in spots if min((point - end).length for end in endpoints) > TOLERANCE]
    if operation.near is not None:
        target = bd.Vector(dim(operation.near[0]), dim(operation.near[1]), 0)
        ranked = sorted(interior, key=lambda point: (point - target).length)
        if len(ranked) > 1 and (ranked[1] - target).length - (ranked[0] - target).length > TOLERANCE:
            interior = ranked[:1]
    if len(interior) != 1:
        raise ValueError("未找到唯一的内部交点。圆弧有多个交点时，请填写靠近目标交点的位置。")
    cut = edit.point(interior[0])
    points = (item.points[0], cut) if operation.keep == "start" else (cut, item.points[1])
    edit.entities[item.id] = item.model_copy(update={"points": points})
    if isinstance(edit.source(operation.tool), (model.SketchLine, model.SketchArc, model.SketchCircle)):
        identifier = _identifier("c", {row.id for row in edit.constraints})
        edit.constraints.append(model.SketchPointOn(kind="point_on", id=identifier, point=cut, entity=operation.tool))


def _target_ids(edit, identifiers):
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("请选择互不相同的草图几何。")
    return [edit.source(identifier) for identifier in identifiers]


def _offset(edit, operation, dim):
    distance = dim(operation.distance)
    if abs(distance) <= TOLERANCE:
        raise ValueError("偏移量绝对值必须大于零。")
    selected = _target_ids(edit, operation.entities)
    if len(selected) == 1:
        item = selected[0]
        edge = edit.edge(item.id)
        if item.kind == "line":
            direction = edge.position_at(1) - edge.position_at(0)
            delta = bd.Vector(-direction.Y, direction.X, 0).normalized() * distance
            shifted = edge.translate(delta)
        elif item.kind in ("arc", "circle"):
            center = edge.arc_center
            radius = edge.radius + distance
            if radius <= TOLERANCE:
                raise ValueError("圆或圆弧偏移后的半径必须大于零。")
            if item.kind == "circle":
                shifted = bd.Edge.make_circle(radius, bd.Plane(origin=center))
            else:
                points = [center + (edge.position_at(fraction) - center).normalized() * radius for fraction in (0, 0.5, 1)]
                shifted = bd.Edge.make_three_point_arc(*points)
        else:
            raise ValueError("单条偏移支持直线、圆和圆弧。")
        edit.add_edge(shifted, item.construction)
        return
    if selected:
        edges = [edit.edge(item.id) for item in selected]
    elif len(edit.feature.outline) >= 3:
        edges = bd.Wire.make_polygon([(*edit.seed[name], 0) for name in edit.feature.outline], close=True).edges()
    else:
        raise ValueError("请选择单条曲线、闭合边链或已有轮廓。")
    wires = bd.Wire.combine(edges, tol=TOLERANCE)
    if len(wires) != 1 or not wires[0].is_closed:
        raise ValueError("多条曲线偏移需要构成一个闭合轮廓。")
    wire = wires[0].offset_2d(distance)
    if not isinstance(wire, bd.Wire) or not wire.is_closed or not wire.is_valid:
        raise ValueError("偏移结果无法形成唯一的闭合轮廓。")
    for edge in wire.edges():
        edit.add_edge(edge, bool(selected) and all(item.construction for item in selected))


def _mirror(edit, operation, dim):
    axis = edit.source(operation.axis)
    if not isinstance(axis, model.SketchLine) or axis.id in operation.entities:
        raise ValueError("镜像轴需要选用另一条草图直线。")
    selected = _target_ids(edit, operation.entities)
    x, y = edit.seed[axis.points[0]]
    end_x, end_y = edit.seed[axis.points[1]]
    dx, dy = end_x - x, end_y - y
    if hypot(dx, dy) <= TOLERANCE:
        raise ValueError("镜像轴两端不可重合。")
    plane = bd.Plane(origin=(x, y, 0), z_dir=(-dy, dx, 0))
    shared_points = {}

    def reflect(identifier):
        if identifier not in shared_points:
            u, v = edit.seed[identifier]
            delta = (-(u - x) * dy + (v - y) * dx) / (dx * dx + dy * dy)
            shared_points[identifier] = edit.point((u + 2 * delta * dy, v - 2 * delta * dx))
        return shared_points[identifier]

    for item in selected:
        if isinstance(item, (model.SketchSpline, model.SketchSlot, model.SketchEllipse)):
            identifier = _identifier("e", edit.entities)
            mirrored = {"id": identifier, "points": list(map(reflect, item.points))}
            if isinstance(item, model.SketchEllipse):
                mirrored["minor_radius"] = edit.radii[item.id]
            elif isinstance(item, model.SketchSlot):
                mirrored["radius"] = edit.radii[item.id]
            edit.entities[identifier] = type(item).model_validate({**item.model_dump(), **mirrored})
        else:
            edit.add_edge(edit.edge(item.id).mirror(plane), item.construction)


def apply(feature, report, operation, dim):
    if report["status"] == "inconsistent":
        raise ValueError("请先解决草图约束冲突再编辑几何。")
    edit = Changes(feature, report)
    if isinstance(operation, model.SketchDragPoint):
        if operation.point not in edit.points:
            raise ValueError("拖动的点已不在草图中。")
        if any(operation.point in model.entity_points(edit.entities[row.entity]) for row in feature.projections):
            raise ValueError("关联投影的点由源几何驱动。请先断开关联。")
        edit.points[operation.point] = operation.position
        for identifier, radius in edit.radii.items():
            item = edit.entities[identifier]
            if isinstance(item, (model.SketchCircle, model.SketchSlot)):
                edit.entities[identifier] = item.model_copy(update={"radius": radius})
            elif isinstance(item, model.SketchEllipse):
                edit.entities[identifier] = item.model_copy(update={"minor_radius": radius})
        return edit.finish()
    handlers = {"trim": _trim, "offset": _offset, "mirror": _mirror}
    handlers[operation.kind](edit, operation, dim)
    return edit.finish()
