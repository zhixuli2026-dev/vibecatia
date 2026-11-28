"""Resolve picked planar faces and edges against exact OpenCASCADE topology."""

from collections.abc import Iterable

import build123d as bd

from . import model


SIDES = {
    "+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0),
    "-Y": (0, -1, 0), "+Z": (0, 0, 1), "-Z": (0, 0, -1),
}
PLANE_TOLERANCE = 1e-6
PICK_TOLERANCE = 0.01
MESH_FACE_TOLERANCE = 0.2


def _outward_faces(body: bd.Shape, side: model.FaceSide) -> list[bd.Face]:
    direction = bd.Vector(SIDES[side])
    bounds = body.bounding_box()
    extremum = max(bounds.min.dot(direction), bounds.max.dot(direction))
    return [face for face in body.faces() if face.geom_type == bd.GeomType.PLANE
            and (face.normal_at() - direction).length <= PLANE_TOLERANCE
            and abs(face.center().dot(direction) - extremum) <= PLANE_TOLERANCE]


def outward_face(body: bd.Shape, reference: model.PlanarFaceReference) -> bd.Face:
    faces = _outward_faces(body, reference.side)
    if len(faces) != 1:
        issue = "有多个候选" if faces else "已不可用"
        raise ValueError(f"外侧基准面 {reference.source} {reference.side} {issue}，请重新选择。")
    return faces[0]


def _oriented_faces(body, normal, distance=None):
    return [face for face in body.faces() if face.geom_type == bd.GeomType.PLANE
            and (face.normal_at() - normal).length <= PLANE_TOLERANCE
            and (distance is None or abs(face.center().dot(normal) - distance) <= PLANE_TOLERANCE)]


def resolve_face(body, reference):
    if reference.side is not None:
        return outward_face(body, reference)
    normal = bd.Vector(reference.normal).normalized()
    faces = _oriented_faces(body, normal, reference.plane_distance)
    if reference.region_point is not None:
        point = bd.Vector(reference.region_point)
        on_plane = point + normal * (reference.plane_distance - point.dot(normal))
        faces = [face for face in faces if face.distance_to(on_plane) <= PLANE_TOLERANCE]
    if len(faces) != 1:
        issue = "有多个候选" if faces else "已不可用"
        raise ValueError(f"基准面 {reference.source} {issue}，请重新选择。")
    return faces[0]


def support_plane(body: bd.Shape, reference: model.PlanarFaceReference) -> bd.Plane:
    face = resolve_face(body, reference)
    direction = face.normal_at()
    origin = direction * face.center().dot(direction)
    x_direction = (0, 1, 0) if abs(direction.X) >= 0.9 else (1, 0, 0)
    return bd.Plane(origin=origin, x_dir=x_direction, z_dir=direction)


def _reference_for_face(identifier, body, face, picked_point=None):
    direction = face.normal_at()
    for side, axis in SIDES.items():
        if (direction - bd.Vector(axis)).length <= PLANE_TOLERANCE:
            outer = _outward_faces(body, side)
            if len(outer) == 1 and face.is_same(outer[0]):
                return model.PlanarFaceReference(source=identifier, side=side)
            break
    normal = tuple(direction)
    if len(_oriented_faces(body, direction)) == 1:
        return model.PlanarFaceReference(source=identifier, normal=normal)
    distance = face.center().dot(direction)
    if len(_oriented_faces(body, direction, distance)) == 1:
        return model.PlanarFaceReference(source=identifier, normal=normal, plane_distance=distance)
    if picked_point is not None:
        reference = model.PlanarFaceReference(source=identifier, normal=normal, plane_distance=distance,
                                              region_point=tuple(picked_point))
        if face.is_same(resolve_face(body, reference)):
            return reference
    raise ValueError("所选的共面区域无法唯一绑定，请选择其他基准。")


def select_face(shapes: Iterable[tuple[str, bd.Shape]], point, normal, contextual=False, *, highlight=False) -> dict:
    hit, direction = bd.Vector(point), bd.Vector(normal)
    if direction.length < 0.5:
        raise ValueError("拾取方向无效。")
    direction = direction.normalized()
    hits = []
    for identifier, body in shapes:
        for index, face in enumerate(body.faces()):
            if face.geom_type == bd.GeomType.PLANE:
                if face.normal_at().dot(direction) > 0.99999 and face.distance_to(hit) <= PICK_TOLERANCE:
                    hits.append((identifier, body, index, face, hit))
            elif contextual:
                distance, contact, _ = face.distance_to_with_closest_points(hit)
                if distance <= MESH_FACE_TOLERANCE and face.normal_at(contact).dot(direction) > 0.97:
                    hits.append((identifier, body, index, face, contact))
    if len(hits) != 1:
        message = ("当前位置有多个面，请改变视角后重选。" if hits else
                   "这里没有可引用的几何面。" if contextual else "这里没有可引用的平面。")
        raise ValueError(message)
    identifier, body, index, face, contact = hits[0]
    if face.geom_type != bd.GeomType.PLANE:
        result = {"source": identifier, "point_mm": tuple(contact), "surface": {
            "type": face.geom_type.name.lower(), "face_index": index, "normal": tuple(face.normal_at(contact)),
            "area_mm2": face.area,
        }}
        if highlight:
            vertices, triangles = face.tessellate(0.02)
            result.update(vertices=[tuple(vertex) for vertex in vertices], triangles=triangles)
        return result
    reference = _reference_for_face(identifier, body, face, hit)
    plane = support_plane(body, reference)
    center = face.center()
    local_center = plane.to_local_coords(center)
    vertices, triangles = face.tessellate(0.02)
    return {
        "reference": reference.model_dump(mode="json"),
        "center_mm": tuple(center),
        "center_uv_mm": (local_center.X, local_center.Y),
        "vertices": [tuple(vertex) for vertex in vertices],
        "triangles": triangles,
    }


def concentric_rims(support, center):
    normal = support.normal_at()
    circular = []
    for edge in support.edges():
        if edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed:
            delta = edge.arc_center - center
            if (delta - normal * delta.dot(normal)).length <= PLANE_TOLERANCE:
                circular.append(edge)
    return sorted(circular, key=lambda e: e.radius)


def resolve_edge(body, reference: model.EdgeReference):
    if reference.adjacent:
        first, second = (resolve_face(body, face) for face in reference.adjacent)
        candidates = [edge for edge in first.edges() if any(edge.is_same(other) for other in second.edges())]
    elif reference.rim:
        support = resolve_face(body, reference.rim.plane)
        candidates = concentric_rims(support, bd.Vector(reference.rim.center))
        if reference.rim.concentric:
            ordinal, count = reference.rim.concentric
            candidates = [candidates[ordinal-1]] if len(candidates) == count else []
    else:
        points = [bd.Vector(point) for point in reference.samples]
        candidates = [edge for edge in body.edges()
                      if all(edge.distance_to(point) <= PLANE_TOLERANCE for point in points)]
    if len(candidates) != 1:
        issue = "有多个候选" if candidates else "已不可用"
        raise ValueError(f"几何边 {reference.source} {issue}，请重新选边。")
    return candidates[0]


def _reference_for_edge(identifier, body, edge):
    neighbors = [face for face in body.faces() if face.geom_type == bd.GeomType.PLANE
                 and any(edge.is_same(candidate) for candidate in face.edges())]
    if len(neighbors) == 2:
        try:
            reference = model.EdgeReference(source=identifier,
                                            adjacent=tuple(_reference_for_face(identifier, body, face) for face in neighbors))
            if edge.is_same(resolve_edge(body, reference)):
                return reference
        except ValueError:
            pass
    if len(neighbors) == 1 and edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed:
        try:
            face = _reference_for_face(identifier, body, neighbors[0])
            rings = concentric_rims(neighbors[0], edge.arc_center)
            group = next(((i, len(rings)) for i, ring in enumerate(rings, 1) if ring.is_same(edge)), None) if len(rings) > 1 else None
            reference = model.EdgeReference(source=identifier, rim=model.CircularRim(plane=face, center=tuple(edge.arc_center), concentric=group))
            if edge.is_same(resolve_edge(body, reference)):
                return reference
        except ValueError:
            pass
    samples = [tuple(edge.position_at(index / 4)) for index in range(5)]
    reference = model.EdgeReference(source=identifier, samples=samples)
    resolve_edge(body, reference)
    return reference


def select_edge(shapes, point, tolerance, *, circular_rim=False):
    hit = bd.Vector(point)
    matches = []
    for identifier, body in shapes:
        for edge in body.edges():
            if circular_rim and (edge.geom_type != bd.GeomType.CIRCLE or not edge.is_closed):
                continue
            distance = edge.distance_to(hit)
            if distance <= tolerance and edge.length > PLANE_TOLERANCE:
                matches.append((distance, identifier, body, edge))
    if not matches:
        raise ValueError("请靠近实体的可见边点击。")
    matches.sort(key=lambda item: item[0])
    if len(matches) > 1 and matches[1][0] - matches[0][0] < min(tolerance / 5, 0.15):
        raise ValueError("拾取处靠近多条边，请在目标边中段重选。")
    _, identifier, body, edge = matches[0]
    reference = _reference_for_edge(identifier, body, edge)
    _, on_edge, _ = edge.distance_to_with_closest_points(hit)
    return {"reference": reference.model_dump(mode="json"),
            "point_on_edge": tuple(on_edge),
            "vertices": [tuple(position) for position in edge.positions(deflection=0.02)]}
