"""Maintain exact references between a sketch and earlier native model edges."""

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Curve

from . import model, sketch_edit
from .topology import resolve_edge


def _project(reference, shapes, plane):
    if reference.source not in shapes:
        raise ValueError(f"找不到投影源 {reference.source}。请重新选边。")
    edge = resolve_edge(shapes[reference.source], reference)

    def local(world):
        relative = world - plane.origin
        return bd.Vector(relative.dot(plane.x_dir), relative.dot(plane.y_dir), 0)

    start = local(edge.position_at(0))
    end = local(edge.position_at(1))
    if edge.geom_type == bd.GeomType.LINE:
        if (start - end).length <= 2e-6:
            raise ValueError("源直线垂直于草图平面，投影退化为点。")
        return bd.Edge.make_line(start, end)
    if edge.geom_type != bd.GeomType.CIRCLE:
        raise ValueError("关联投影支持直边，以及平行于草图面的圆和圆弧。")
    axis = BRepAdaptor_Curve(edge.wrapped).Circle().Axis().Direction()
    if abs(plane.z_dir.dot(bd.Vector(axis.X(), axis.Y(), axis.Z()))) < 1 - 1e-9:
        raise ValueError("斜圆边的投影为椭圆。请选择平行于草图面的圆边。")
    if edge.is_closed:
        return bd.Edge.make_circle(edge.radius, bd.Plane(origin=local(edge.arc_center)))
    return bd.Edge.make_three_point_arc(start, local(edge.position_at(0.5)), end)


def _constraint_id(prefix, used):
    number = 1
    while f"{prefix}{number}" in used:
        number += 1
    result = f"{prefix}{number}"
    used.add(result)
    return result


def prepare(feature, shapes, plane):
    if not feature.projections:
        return feature, set()
    points = dict(feature.points)
    entities = {item.id: item for item in feature.entities}
    locks = []
    used = {item.id for item in feature.constraints}
    for projection in feature.projections:
        entity = entities[projection.entity]
        try:
            edge = _project(projection.reference, shapes, plane)
            identifiers = iter(model.entity_points(entity))

            def position(vector):
                identifier = next(identifiers)
                point = (vector.X, vector.Y)
                points[identifier] = point
                locks.append(model.SketchAnchor(kind="fixed", id=_constraint_id("projectedPoint", used),
                                               point=identifier, position=point))
                return identifier

            reverse = False
            if isinstance(entity, (model.SketchLine, model.SketchArc)) and not edge.is_closed:
                draft_start, draft_end = (bd.Vector(*points[name], 0) for name in entity.points)
                reverse = (draft_end - draft_start).dot(edge.position_at(1) - edge.position_at(0)) < 0
            matched = sketch_edit.from_edge(edge, entity.id, position, entity.construction, reverse)
            if matched.kind != entity.kind:
                raise ValueError("源边的类型已改变，请重新投影。")
            if isinstance(matched, model.SketchCircle):
                locks.append(model.SketchRadius(kind="radius", id=_constraint_id("projectedRadius", used),
                                               entity=matched.id, value=matched.radius))
            entities[entity.id] = matched
        except (RuntimeError, ValueError, StopIteration) as error:
            issue = str(error) or "源边的类型已改变，请重新投影。"
            raise ValueError(f"投影 {projection.entity} · {issue}") from error
    prepared = feature.model_copy(update={"points": points, "entities": list(entities.values()),
                                          "constraints": [*locks, *feature.constraints]})
    return prepared, {item.id for item in locks}


def insert(feature, report, operation, shapes, plane):
    if report["status"] == "inconsistent":
        raise ValueError("请先解决草图约束冲突再投影几何。")
    edge = _project(operation.reference, shapes, plane)
    edit = sketch_edit.Changes(feature, report)
    identifier = edit.add_edge(edge, operation.construction, shared=False)
    updated = edit.finish()
    return model.ConstrainedSketch.model_validate({
        **updated.model_dump(), "projections": [*feature.projections, model.SketchProjection(entity=identifier, reference=operation.reference)],
    })


def rebind(feature, operation, shapes, plane):
    if operation.entity not in {projection.entity for projection in feature.projections}:
        raise ValueError("请选择已有的关联投影图元。")
    binding = model.SketchProjection(entity=operation.entity, reference=operation.reference)
    rebound, _ = prepare(feature.model_copy(update={"projections": [binding]}), shapes, plane)
    return feature.model_copy(update={"projections": [
        binding if item.entity == operation.entity else item for item in feature.projections
    ], "points": rebound.points, "entities": rebound.entities})
