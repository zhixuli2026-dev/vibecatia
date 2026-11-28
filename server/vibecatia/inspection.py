"""Compute section properties and solid revision differences with the CAD kernel."""

from math import acos, asin, degrees

import build123d as bd
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from . import inspection_model as spec
from .geometry import GeometryError, Result, rebuild
from .topology import resolve_edge, resolve_face


GEOMETRY_TOLERANCE = 1e-5


def _selection(features, probe):
    key = probe.source if isinstance(probe, spec.VertexProbe) else probe.reference.source
    body = features.get(key)
    if body is None:
        raise ValueError(f"找不到选中的几何来源 {key}。")
    if isinstance(probe, spec.FaceProbe):
        return body, resolve_face(body, probe.reference)
    if isinstance(probe, spec.EdgeProbe):
        return body, resolve_edge(body, probe.reference)
    hit = bd.Vector(probe.coordinates)
    candidates = [vertex for vertex in body.vertices() if (vertex.center() - hit).length <= GEOMETRY_TOLERANCE]
    if len(candidates) != 1:
        raise ValueError("顶点位置发生变化或存在重合顶点，请重新拾取。")
    return body, candidates[0]


def select_vertex(outputs, point, tolerance):
    hit = bd.Vector(point)
    candidates = sorted((distance, identifier, tuple(position)) for identifier, shape in outputs for vertex in shape.vertices()
                        for position in [vertex.center()] for distance in [(position - hit).length] if distance <= tolerance)
    distinct = list(dict.fromkeys(candidates))
    if not distinct or (len(distinct) > 1 and distinct[1][0] - distinct[0][0] < tolerance / 5):
        raise ValueError("请在可见顶点附近点击，避免同时选中多个顶点。")
    _, source, coordinates = distinct[0]
    return spec.VertexProbe(kind="vertex", source=source, coordinates=coordinates).model_dump(mode="json")


def pick_vertex(document, point, tolerance, assets=None, *, source=None):
    try:
        return select_vertex(rebuild(document, assets).pickable_outputs(source), point, tolerance)
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", "selection"), "message": str(error)}}


def _orientation(shape):
    if isinstance(shape, bd.Face):
        return shape.normal_at(), True
    if isinstance(shape, bd.Edge) and shape.geom_type == bd.GeomType.LINE:
        return (shape.position_at(1) - shape.position_at(0)).normalized(), False
    raise ValueError("角度当前需要可确定方向的平面或直线边。")


def _thickness(body, face, witness):
    solids = [solid for solid in body.solids() if any(item.is_same(face) for item in solid.faces())]
    if len(solids) != 1:
        raise ValueError("所选平面必须属于一个实体。")
    solid = solids[0]
    _, start, lift = face.distance_to_with_closest_points(bd.Vertex(*witness))
    if (start - lift).length > 0.1 or any(edge.distance_to(start) <= GEOMETRY_TOLERANCE for edge in face.edges()):
        raise ValueError("请在平面内部重新选择测厚起点。")
    inside = -face.normal_at()
    if not solid.is_inside(start + inside * (2 * GEOMETRY_TOLERANCE), tolerance=GEOMETRY_TOLERANCE / 10):
        raise ValueError("测厚射线未从所选平面进入材料。")
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(solid.wrapped, GEOMETRY_TOLERANCE / 10)
    ray.Perform(gp_Lin(gp_Pnt(*start), gp_Dir(*inside)), GEOMETRY_TOLERANCE, solid.bounding_box().diagonal * 2)
    if not ray.IsDone():
        raise ValueError("测厚射线未能求出实体交点。")
    crossings = sorted(ray.WParameter(index) for index in range(1, ray.NbPnt() + 1))
    for distance in crossings:
        if not solid.is_inside(start + inside * (distance + 2 * GEOMETRY_TOLERANCE), tolerance=GEOMETRY_TOLERANCE / 10):
            return distance, (tuple(start), tuple(start + inside * distance))
    raise ValueError("沿此位置的内法向未找到材料出口。")


def _hole_clearance(face):
    outline = face.outer_wire()
    measurements = []
    for opening in face.inner_wires():
        edges = opening.edges()
        if len(edges) != 1 or edges[0].geom_type != bd.GeomType.CIRCLE or not edges[0].is_closed:
            continue
        distance, nearest_hole, nearest_outline = opening.distance_to_with_closest_points(outline)
        measurements.append((distance, tuple(nearest_hole), tuple(nearest_outline)))
    if not measurements:
        raise ValueError("所选平面没有可测量的完整圆形内孔。")
    distance, start, end = min(measurements)
    return distance, (start, end)


def measure(features, query):
    body, first = _selection(features, query.first)
    second = _selection(features, query.second)[1] if query.second else None
    unit, lines = "mm", []
    if query.kind == "curvature_comb":
        return _curvature_comb(first)
    if query.kind == "thickness":
        value, segment = _thickness(body, first, query.witness)
        lines.append(segment)
    elif query.kind == "hole_clearance":
        value, segment = _hole_clearance(first)
        lines.append(segment)
    elif query.kind == "distance":
        value, start, end = first.distance_to_with_closest_points(second)
        lines.append((tuple(start), tuple(end)))
    elif query.kind == "angle":
        a, face_a = _orientation(first)
        b, face_b = _orientation(second)
        dot = min(1.0, abs(a.dot(b)))
        value = degrees(acos(dot) if face_a == face_b else asin(dot))
        unit = "deg"
    elif query.kind == "area":
        value, unit = first.area, "mm2"
    elif query.kind == "length":
        value = first.length
    else:
        if first.geom_type != bd.GeomType.CIRCLE:
            raise ValueError("半径测量需要圆或圆弧边。")
        radial_point = first.position_at(0.5)
        value = first.radius * (2 if query.kind == "diameter" else 1)
        inside = first.arc_center * 2 - radial_point if query.kind == "diameter" else first.arc_center
        lines.append((tuple(inside), tuple(radial_point)))
    return {"kind": query.kind, "value": value, "unit": unit, "segments": lines}


def _curvature_comb(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.gp import gp_Pnt, gp_Vec

    curve = BRepAdaptor_Curve(edge.wrapped)
    first, last = curve.FirstParameter(), curve.LastParameter()
    samples = []
    for index in range(33):
        point, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
        curve.D2(first + (last - first) * index / 32, point, d1, d2)
        velocity = bd.Vector(d1.XYZ())
        if velocity.length <= 1e-9:
            raise ValueError("曲线存在未定义切向的采样点，需分段检查。")
        tangent = velocity.normalized()
        acceleration = bd.Vector(d2.XYZ())
        vector = (acceleration - tangent * tangent.dot(acceleration)) / velocity.length ** 2
        samples.append((bd.Vector(point.XYZ()), vector))
    maximum = max(vector.length for _, vector in samples)
    scale = edge.length * 0.15 / maximum if maximum > 1e-9 else 0
    tips = [point + vector * scale for point, vector in samples]
    comb = [[tuple(point), tuple(tip)] for (point, _), tip in zip(samples, tips)] if scale else []
    paths = [*(comb + [[tuple(point) for point in tips]] if comb else []), [tuple(point) for point, _ in samples]]
    return {"kind": "curvature_comb", "value": maximum, "unit": "per_mm", "segments": paths,
            "plot_scale_mm2": scale, "samples": [{"point_mm": tuple(point), "curvature_per_mm": vector.length} for point, vector in samples]}


def evaluate_measurement(document, query, assets=None):
    try:
        return measure(rebuild(document, assets).features, query)
    except (GeometryError, ValueError, RuntimeError, TypeError, AttributeError) as error:
        return {"error": {"feature": getattr(error, "feature", "measurement"), "message": str(error)}}


def evaluate_inspections(document, queries, assets=None):
    try:
        model = rebuild(document, assets)
        measurements = model.measurements()
        if document.experiments:
            from .design_experiment import reports
            measurements.update(reports(document, assets))
        return {**measurements, "geometric_checks": [measure(model.features, query) for query in queries]}
    except (GeometryError, ValueError, RuntimeError, TypeError, AttributeError) as error:
        return {"error": {"feature": getattr(error, "feature", "measurement"), "message": str(error)}}


def section(shape, request):
    base = getattr(bd.Plane, request.plane)
    plane = base.offset(request.offset)
    bodies = shape.solids()
    if not bodies:
        raise ValueError("剖切需要有体积的实体。")
    faces = [face for body in bodies for face in bd.section(body, section_by=plane).faces()]
    curves = []
    for face in faces:
        for edge in face.edges():
            curves.append([
                tuple(plane.to_local_coords(point))[:2] for point in edge.positions(deflection=0.02)
            ])
    points = [point for path in curves for point in path]
    bounds = [min(point[0] for point in points), min(point[1] for point in points),
              max(point[0] for point in points), max(point[1] for point in points)] if points else None
    return {"plane": request.plane, "offset": request.offset, "area_mm2": sum(face.area for face in faces),
            "regions": len(faces), "curves": curves, "bounds": bounds}


def evaluate_section(document, request, assets=None):
    try:
        result = rebuild(document, assets)
        shape = result.features.get(request.component) if request.component else result.shape
        if shape is None:
            raise ValueError("该修订缺少所选剖切对象。")
        return section(shape, request)
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", "section"), "message": str(error)}}


def _solids(result):
    items = result if isinstance(result, list) else (result,) if result else ()
    return [solid for item in items for solid in item.solids() if solid.volume > 1e-8]


def _union(shape):
    solids = shape.solids()
    if not solids:
        raise ValueError("几何差异需要两个含实体的修订。")
    merged = _solids(solids[0].fuse(*solids[1:])) if len(solids) > 1 else solids
    if not merged:
        raise ValueError("无法合并该修订的比较实体。")
    return merged[0] if len(merged) == 1 else bd.Compound(children=list(merged))


def _metrics(solids):
    if not solids:
        return {"volume_mm3": 0, "count": 0, "bounds": None}
    bounds = bd.Compound(children=[bd.Shape.cast(solid.wrapped) for solid in solids]).bounding_box()
    return {"volume_mm3": sum(solid.volume for solid in solids), "count": len(solids),
            "bounds": [tuple(bounds.min), tuple(bounds.max)]}


def evaluate_difference(document, reference, output=None, assets=None):
    try:
        current = _union(rebuild(document, assets).shape)
        previous = _union(rebuild(reference, assets).shape)
        added = _solids(current.cut(previous))
        removed = _solids(previous.cut(current))
        report = {"added": _metrics(added), "removed": _metrics(removed)}
        if output is not None:
            if not added and not removed:
                raise ValueError("两修订的实体几何一致。")
            children = []
            for name, color, items in (("added", "#248065", added), ("removed", "#bc592f", removed)):
                if items:
                    body = bd.Compound(children=items, label=name, color=bd.Color(color))
                    children.append(body)
            Result(bd.Compound(children=children), {}, {}, {}).export(output, "glb")
        return report
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", "comparison"), "message": str(error)}}
