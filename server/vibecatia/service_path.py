"""Swept material and obstruction checks for ordered rigid removal motions."""

from math import ceil, pi

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface

from . import assembly_model as spec
from .surface_quality import close_shell, sewn_shell


def forward_portion(face, origin, normal):
    if normal.length < 1e-11:
        return []
    piece = face.split(bd.Plane(origin=origin, z_dir=normal), keep=bd.Keep.TOP)
    if piece is None:
        return []
    return [f for item in (piece if isinstance(piece, list) else [piece]) for f in item.faces() if f.area > 1e-10]


def leading_faces(face, linear, direction, pivot):
    surface = BRepAdaptor_Surface(face.wrapped)
    if face.geom_type == bd.GeomType.PLANE:
        normal = face.normal_at()
        if linear:
            return [face] if normal.dot(direction) > 1e-10 else []
        # Outward velocity is (p - pivot) · (normal × angular-axis).
        return forward_portion(face, pivot, normal.cross(direction))

    point = face.position_at(.37,.43)
    if face.geom_type == bd.GeomType.CONE:
        cone = surface.Cone()
        apex = bd.Vector(cone.Apex().Coord())
        shaft = bd.Vector(cone.Axis().Direction().Coord())
        arm = point - apex
        height = arm.dot(shaft)
        radial = arm - shaft * height
        if abs(height) < 1e-10 or radial.length < 1e-10:
            raise ValueError("不能在锥顶处确定拆装扫掠的外侧。")
        slope = radial.length / height
        outward = radial.normalized() - shaft * slope
        sign = 1 if face.normal_at(point).dot(outward) > 0 else -1
        # On the cone, radius times (unit radial - slope * axis) dot velocity
        # is linear in the position relative to the apex for these motions.
        if not linear and direction.cross(shaft).length > 1e-10:
            raise ValueError("锥面侧向转出需要与锥轴平行的转轴。")
        velocity = direction if linear else direction.cross(apex - pivot)
        axial = velocity.dot(shaft)
        separator = velocity - shaft * ((1 + slope**2) * axial)
        return forward_portion(face, apex, separator * sign)

    if face.geom_type == bd.GeomType.CYLINDER:
        cylinder = surface.Cylinder()
        center = bd.Vector(cylinder.Location().Coord())
        shaft = bd.Vector(cylinder.Axis().Direction().Coord())
        radial = point-center
        radial -= shaft*radial.dot(shaft)
        if not linear and direction.cross(shaft).length > 1e-9:
            raise ValueError("圆柱侧面的拆装转轴须平行于其轴线。可拆分动作或调整转轴。")
        velocity = direction if linear else direction.cross(center-pivot)
        velocity -= shaft*velocity.dot(shaft)
    elif face.geom_type == bd.GeomType.SPHERE:
        center = bd.Vector(surface.Sphere().Location().Coord())
        radial = point-center
        velocity = direction if linear else direction.cross(center-pivot)
    else:
        raise ValueError(f"不能为 {face.geom_type.name} 面构造此动作的解析扫掠体。")
    sign = 1 if face.normal_at(point).dot(radial) > 0 else -1
    return forward_portion(face, center, velocity*sign)


def unite(pieces):
    if len(pieces) == 1:
        return pieces[0]
    joined = pieces[0].fuse(*pieces[1:])
    shape = bd.Compound(children=list(joined)) if isinstance(joined, list) else joined
    if shape is None or not shape.is_valid or not shape.solids():
        raise ValueError("扫掠体布尔合并失败，请检查起始几何与运动轴线。")
    return shape.clean()


def spherical_arc(body, axis, degrees):
    faces = body.faces()
    if len(faces) != 1 or faces[0].geom_type != bd.GeomType.SPHERE:
        return None
    sphere = BRepAdaptor_Surface(faces[0].wrapped).Sphere()
    radius, center = sphere.Radius(), bd.Vector(sphere.Location().Coord())
    if abs(body.volume - 4*pi*radius**3/3) > max(1e-8, body.volume*1e-9):
        return None
    tangent = axis.direction.cross(center-axis.position)
    if tangent.length < 1e-9:
        return body
    if tangent.length <= radius:
        return None
    tangent = tangent.normalized()
    disk = bd.Face(bd.Wire.make_circle(radius, bd.Plane(origin=center, z_dir=tangent)))
    tube = bd.Solid.revolve(disk, degrees, axis)
    curved = [face for face in tube.faces() if face.geom_type != bd.GeomType.PLANE]
    for normal, swing in ((-tangent,0), (tangent,degrees)):
        cap = bd.Solid.make_sphere(radius, bd.Plane(origin=center, z_dir=normal), 0, 90)
        curved.extend(face.rotate(axis,swing) for face in cap.faces() if face.geom_type == bd.GeomType.SPHERE)
    return close_shell(sewn_shell(curved, 1e-6))


def interval(body, step, start=0., stop=1.):
    linear = isinstance(step, spec.RemovalTranslation)
    if linear:
        vector = bd.Vector(step.by)
        direction, pivot = vector.normalized(), None
        pose = body.translate(vector*start)
    else:
        pivot = bd.Vector(step.origin)
        axis = bd.Axis(pivot, step.axis)
        direction = axis.direction*(1 if step.degrees > 0 else -1)
        pose = body.rotate(axis, step.degrees*start)
        sphere = spherical_arc(pose, bd.Axis(pivot,direction), abs(step.degrees)*(stop-start))
        if sphere is not None:
            return sphere
    # A point of the newly occupied volume first enters through an outward-moving boundary.
    pieces = [pose]
    for face in pose.faces():
        for front in leading_faces(face, linear, direction, pivot):
            prism = (bd.Solid.extrude(front, vector*(stop-start)) if linear else
                     bd.Solid.revolve(front, abs(step.degrees)*(stop-start), bd.Axis(pivot,direction)))
            if not prism.is_valid or abs(prism.volume) < 1e-10:
                raise ValueError("运动方向上的边界面未生成有效扫掠体。")
            pieces.append(-prism if prism.volume < 0 else prism)
    return unite(pieces)


def travel(instances, path, proximity):
    if any(isinstance(step, spec.CoordinatedStep) for step in path.steps):
        from .service_timeline import coordinated_travel
        return coordinated_travel(instances, path, proximity)
    moving = instances[path.moving]
    if not moving.solids() or any(not instances[item].solids() for item in path.obstacles):
        raise ValueError("拆装检查需要实体运动件和实体障碍件。")
    segments, reports = [], []
    for index, step in enumerate(path.steps, 1):
        try:
            # Limit the angle of an individual revolution so leading patches do not wrap around themselves.
            count = 1 if isinstance(step,spec.RemovalTranslation) else ceil(abs(step.degrees)/60)
            swept = unite([interval(moving, step, i/count, (i+1)/count) for i in range(count)])
        except (RuntimeError, ValueError) as error:
            raise ValueError(f"拆装轨迹第 {index} 段：{error}") from error
        checks = []
        for obstacle in path.obstacles:
            evidence = proximity({path.moving:swept, obstacle:instances[obstacle]},
                                 spec.InterferencePair(first=path.moving, second=obstacle))
            checks.append({"obstacle": obstacle, **evidence})
        reports.append({"step": index, "kind": step.kind, "volume_mm3": swept.volume, "checks": checks})
        segments.append(swept)
        moving = (moving.translate(step.by) if isinstance(step,spec.RemovalTranslation) else
                  moving.rotate(bd.Axis(step.origin, step.axis), step.degrees))
    envelope = unite(segments)
    collisions = [r["step"] for r in reports if any(c["status"] == "interference" for c in r["checks"])]
    touches = [r["step"] for r in reports if any(c["status"] == "contact" for c in r["checks"])]
    return envelope, {"status": "interference" if collisions else "contact" if touches else "clearance",
                      "interfering_steps": collisions, "touching_steps": touches, "segments": reports,
                      "swept_volume_mm3": envelope.volume,
                      "minimum_gap_mm": min(c["gap_mm"] for r in reports for c in r["checks"])}
