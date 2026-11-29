"""Transfer conversation picks between two saved part revisions using exact B-rep references."""

from io import BytesIO

import build123d as bd
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.gp import gp_Pnt
from OCP.TopTools import TopTools_FormatVersion

from . import model, topology
from .geometry import GeometryError, rebuild
from .inspection import select_vertex


def _one(items, reason):
    if len(items) != 1:
        raise ValueError(reason)
    return items[0]


def _radial(old, new, point):
    axis = old.normal()
    if abs(axis.dot(new.normal())) < 1 - 1e-7:
        raise ValueError("圆边轴向已改变，请重选周向位置。")
    radial = point - old.arc_center
    radial -= axis * radial.dot(axis)
    return radial.normalized()


def _on_edge(old, new, point):
    if old.geom_type != new.geom_type:
        raise ValueError("边的曲线类型已改变。")
    if old.geom_type == bd.GeomType.LINE:
        a, b = old.position_at(0), old.position_at(1)
        u, v = new.position_at(0), new.position_at(1)
        direction = (b - a).normalized()
        alignment = direction.dot((v - u).normalized())
        if abs(alignment) < 1 - 1e-7:
            raise ValueError("边的方向已改变，请确认对应端点。")
        if alignment < 0:
            u, v = v, u
        return u + (v - u) * ((point - a).dot(direction) / old.length)
    if old.geom_type == bd.GeomType.CIRCLE and old.is_closed and new.is_closed:
        return new.arc_center + _radial(old, new, point) * new.radius
    if new.distance_to(point) <= topology.PLANE_TOLERANCE:
        return point
    raise ValueError("曲线上原拾取位置已改变，请重选。")


def _round_face(source, old_body, body, face, point):
    rims = [edge for edge in face.edges() if edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed]
    if len(rims) != 2 or face.geom_type not in (bd.GeomType.CYLINDER, bd.GeomType.CONE):
        raise ValueError("曲面的边界不足以确定对应位置，请在当前修订重选。")
    ends = [
        topology.resolve_edge(body, topology.edge_reference(source, old_body, edge)) for edge in rims
    ]
    surface = _one(
        [
            f
            for f in body.faces()
            if f.geom_type == face.geom_type and all(any(edge.is_same(e) for e in f.edges()) for edge in ends)
        ],
        "两个料口未唯一确定同一张曲面。",
    )
    start, end = (e.arc_center for e in rims)
    span = end - start
    fraction = (point - start).dot(span) / span.dot(span)
    radius = ends[0].radius + fraction * (ends[1].radius - ends[0].radius)
    mapped = (
        ends[0].arc_center
        + (ends[1].arc_center - ends[0].arc_center) * fraction
        + _radial(rims[0], ends[0], point) * radius
    )
    if surface.distance_to(mapped) > topology.PLANE_TOLERANCE:
        raise ValueError("原位置落在当前曲面的裁切区外。")
    return mapped, surface.normal_at(mapped)


def _control_layout(source, features):
    feature = features[source]
    while isinstance(feature, (model.SurfacePoleEdit, model.SurfaceTrim, model.SurfaceReparameterize)):
        feature = features[feature.surface]
    if isinstance(feature, model.SurfaceControlNet):
        return feature.id, len(feature.poles), len(feature.poles[0]), feature.degrees, feature.periodic
    return None


def _spline_face(old, body, point):
    surface = BRep_Tool.Surface_s(old.wrapped)
    u0, u1, v0, v1 = surface.Bounds()
    projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*tuple(point)), surface, u0, u1, v0, v1, 1e-8)
    locations = []
    for i in range(1, projection.NbPoints() + 1):
        if projection.Distance(i) <= topology.PLANE_TOLERANCE:
            u, v = projection.Parameters(i)
            uv = [(u - u0) / (u1 - u0), (v - v0) / (v1 - v0)]
            for axis, periodic in enumerate((surface.IsUPeriodic(), surface.IsVPeriodic())):
                if periodic and abs(uv[axis] - 1) < 1e-8:
                    uv[axis] = 0.0
            if not any(max(abs(a - b) for a, b in zip(uv, other)) < 1e-7 for other in locations):
                locations.append(uv)
    u, v = _one(locations, "旧曲面上的材料位置不唯一，请重选。")
    matches = []
    for face in body.faces():
        if face.geom_type != old.geom_type:
            continue
        current = BRep_Tool.Surface_s(face.wrapped)
        a, b, c, d = current.Bounds()
        mapped = bd.Vector(current.Value(a + u * (b - a), c + v * (d - c)))
        if face.distance_to(mapped) <= topology.PLANE_TOLERANCE:
            matches.append((mapped, face.normal_at(mapped)))
    return _one(matches, "原材料位置已被裁去，或同时落在多张曲面上。")


def _face_record(face):
    stream = BytesIO()
    BRepTools.Write_s(
        face.wrapped, stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3
    )
    return stream.getvalue()


def _unchanged_face(old, body, contact):
    record = _face_record(old)
    candidates = [
        face
        for face in body.faces()
        if face.geom_type == old.geom_type
        and face.distance_to(contact) <= topology.PLANE_TOLERANCE
        and _face_record(face) == record
    ]
    face = _one(candidates, "无法唯一核对原曲面的几何和裁切边界，请在新版重选。")
    return contact, face.normal_at(contact)


def _vertex(source, old_body, body, point):
    old = _one(
        [v for v in old_body.vertices() if (v.center() - point).length <= topology.PLANE_TOLERANCE],
        "旧版顶点不唯一。",
    )
    witnesses = []
    for edge in old_body.edges():
        if any(v.is_same(old) for v in edge.vertices()):
            reference = topology.edge_reference(source, old_body, edge)
            witnesses.append(topology.resolve_edge(body, reference))
    if len(witnesses) < 2:
        raise ValueError("顶点缺少可追踪的相邻边。")
    vertex = _one(
        [v for v in body.vertices() if all(any(v.is_same(w) for w in edge.vertices()) for edge in witnesses)],
        "相邻边不能唯一确定同一顶点。",
    )
    return vertex.center()


def _same_sources(source, before, after):
    pending, visited = [source], set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        old, new = before.get(name), after.get(name)
        if not old or not new or old.kind != new.kind:
            return False
        links = model.references(old)
        if links != model.references(new):
            return False
        if isinstance(old, model.AssetImport) and old.asset_id != new.asset_id:
            return False
        pending.extend(links)
    return True


def _transfer(pick, old_result, result, old_features, features):
    kind, source = pick["kind"], pick.get("source")
    before, after = old_features.get(source), features.get(source)
    if source and not _same_sources(source, old_features, features):
        raise ValueError("原特征已移除，或其几何来源已改变。")
    if kind == "feature":
        return pick
    if kind == "cage_edge":
        if (
            not isinstance(before, model.BranchedCage)
            or before.quads != after.quads
            or tuple(sorted(pick["vertices"])) not in after.edges()
        ):
            raise ValueError("控制笼拓扑已改变，请重选控制棱。")
        return pick
    if kind == "edge" and pick.get("opening_edge"):
        from .surface_openings import resolve_opening_pick

        reference = model.EdgeReference.model_validate(pick["opening_edge"])
        hit = resolve_opening_pick(old_result, reference, pick["point"], pick["tolerance"])
        old = topology.resolve_edge(old_result.features[source], reference)
        if any(old_result.pickable_outputs(source)) and not any(result.pickable_outputs(source)):
            raise ValueError("原先所选的壳已经不再是可见输出，请检查当前壳的开口。")
        if source not in result.features:
            raise ValueError("新版中找不到开口所在曲面。")
        new = topology.resolve_edge(result.features[source], reference)
        point = _on_edge(old, new, bd.Vector(hit["point_on_edge"]))
        reference = topology.edge_reference(source, result.features[source], new)
        checked = resolve_opening_pick(result, reference, point, pick["tolerance"])
        return {**pick, "point": checked["point_on_edge"], "opening_edge": checked["reference"]}
    candidates = list(old_result.pickable_outputs(source))
    point = bd.Vector(pick["point"])
    if kind == "face":
        hit = topology.select_face(candidates, point, pick["normal"], True)
    elif kind == "edge":
        hit = topology.select_edge(candidates, point, pick["tolerance"])
    else:
        hit = select_vertex(candidates, point, pick["tolerance"])
    source = hit.get("source") or hit["reference"]["source"]
    if not _same_sources(source, old_features, features):
        raise ValueError("选中的输出已被移除或更换。")
    old_body = dict(candidates)[source]
    current = list(result.pickable_outputs(source))
    body = _one([shape for _, shape in current], "原特征在当前修订中已不是可拾取的输出。")
    if kind == "face":
        if "reference" in hit:
            face = topology.resolve_face(body, model.PlanarFaceReference.model_validate(hit["reference"]))
            normal = face.normal_at()
            point += normal * (face.center() - point).dot(normal)
            if face.distance_to(point) > topology.PLANE_TOLERANCE:
                raise ValueError("原拾取位置已被切除或位于板面以外。")
        else:
            old_face = old_body.faces()[hit["surface"]["face_index"]]
            contact = bd.Vector(hit["point_mm"])
            layout = _control_layout(source, old_features)
            if (
                old_face.geom_type in (bd.GeomType.BSPLINE, bd.GeomType.BEZIER)
                and layout
                and layout == _control_layout(source, features)
            ):
                point, normal = _spline_face(old_face, body, contact)
            elif old_face.geom_type in (bd.GeomType.CYLINDER, bd.GeomType.CONE):
                try:
                    point, normal = _round_face(source, old_body, body, old_face, contact)
                except ValueError:
                    point, normal = _unchanged_face(old_face, body, contact)
            else:
                point, normal = _unchanged_face(old_face, body, contact)
        topology.select_face(current, point, normal, True)
        return {"kind": kind, "source": source, "point": tuple(point), "normal": tuple(normal)}
    if kind == "edge":
        reference = model.EdgeReference.model_validate(hit["reference"])
        old, new = topology.resolve_edge(old_body, reference), topology.resolve_edge(body, reference)
        point = _on_edge(old, new, bd.Vector(hit["point_on_edge"]))
        checked = topology.select_edge(current, point, pick["tolerance"])
        if not topology.resolve_edge(body, model.EdgeReference.model_validate(checked["reference"])).is_same(
            new
        ):
            raise ValueError("当前位置匹配了另一条边。")
    else:
        point = _vertex(source, old_body, body, bd.Vector(hit["coordinates"]))
        select_vertex(current, point, pick["tolerance"])
    return {**pick, "source": source, "point": tuple(point)}


def transfer_part(document, previous, picks, assets=None):
    try:
        old, new = rebuild(previous, assets), rebuild(document, assets)
    except GeometryError as error:
        return {"error": error.as_detail()}
    before, after = [
        {f.id: f for f in doc.features if f.id not in doc.suppressed} for doc in (previous, document)
    ]
    rows = []
    for pick in picks:
        try:
            rows.append({"kind": pick["kind"], "pick": _transfer(pick, old, new, before, after)})
        except (ValueError, RuntimeError) as error:
            rows.append({"kind": pick["kind"], "reason": str(error)})
    return {"items": rows}
