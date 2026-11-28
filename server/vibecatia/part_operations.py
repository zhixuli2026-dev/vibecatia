"""OpenCASCADE operations for solid profiles, shells and repeated bodies."""

from collections.abc import Iterable
from itertools import product
from math import hypot, radians

import build123d as bd
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
from OCP.gp import gp_Dir

from .topology import resolve_face


def draft_faces(body, references, neutral, degrees):
    if not 1e-9 < abs(degrees) < 45:
        raise ValueError("拔模角须大于零且小于 45 度。")
    solids = body.solids()
    if len(solids) != 1:
        raise ValueError("拔模需要单个有效实体。")
    solid = solids[0]
    tool = BRepOffsetAPI_DraftAngle(solid.wrapped)
    direction = gp_Dir(*tuple(neutral.z_dir))
    for reference in references:
        face = resolve_face(solid, reference)
        tool.Add(face.wrapped, direction, radians(degrees), neutral.wrapped)
        if not tool.AddDone():
            raise ValueError("所选面无法绕中性平面形成拔模。")
    tool.Build()
    if not tool.IsDone():
        raise ValueError("拔模重建失败，请检查角度与相邻面。")
    return bd.Shape.cast(tool.Shape())


def extrusion_distance(sketch: bd.Sketch, target: bd.Plane) -> float:
    face = sketch.faces()[0]
    direction = face.normal_at()
    if direction.cross(target.z_dir).length > 1e-6:
        raise ValueError("终止面必须平行于草图平面。")
    distance = (target.origin - face.center()).dot(direction)
    if abs(distance) <= 1e-6:
        raise ValueError("终止面与草图平面重合。")
    return distance


def loft(profiles: Iterable[bd.Sketch], ruled: bool) -> bd.Part:
    sections = []
    for profile in profiles:
        faces = profile.faces()
        if len(faces) != 1:
            raise ValueError("每个放样截面需要一个闭合区域。")
        sections.append(faces[0])
    return bd.loft(sections, ruled=ruled)


def sweep(profile: bd.Sketch, path: list[tuple[float, float, float]]) -> bd.Part:
    sections = profile.faces()
    if len(sections) != 1:
        raise ValueError("扫掠截面需要一个闭合区域。")
    face = sections[0]
    delta = bd.Vector(path[0]) - face.center()
    if abs(delta.dot(face.normal_at())) > 1e-6:
        raise ValueError("扫掠路径的起点必须在截面平面上。")
    if any((bd.Vector(right) - bd.Vector(left)).length <= 1e-6 for left, right in zip(path, path[1:])):
        raise ValueError("扫掠路径包含重合的连续点。")
    return bd.sweep(face, bd.Wire.make_polygon(path, close=False), transition=bd.Transition.ROUND)


def machined(body, tool):
    cut = body.cut(tool)
    if isinstance(cut, list):
        cut = bd.Compound(children=list(cut))
    if not cut or not cut.solids() or body.volume - cut.volume <= 1e-9:
        raise ValueError("切削轮廓未移除材料或完全切除了目标实体。")
    return cut


def pocket(body, sketch, depth):
    if depth is not None:
        if depth <= 0:
            raise ValueError("盲槽深度必须大于零。")
        return machined(body, bd.extrude(sketch, amount=-depth))
    face = sketch.faces()[0]
    direction, center = face.normal_at(), face.center()
    bounds = body.bounding_box()
    projected = [(bd.Vector(corner) - center).dot(direction)
                 for corner in product(*zip(tuple(bounds.min), tuple(bounds.max)))]
    span = max(projected) - min(projected)
    margin = max(span * 0.01, 0.1)
    tool = bd.extrude(sketch.translate(direction * (min(projected) - margin)), amount=span + 2 * margin)
    return machined(body, tool)


def rib(body, plane, points, thickness, height):
    (x1, y1), (x2, y2) = points
    length = hypot(x2 - x1, y2 - y1)
    if length <= 1e-6 or min(thickness, height) <= 0:
        raise ValueError("加强筋需要两个不同端点以及正数厚度和高度。")
    dx = (y1 - y2) / length * thickness / 2
    dy = (x2 - x1) / length * thickness / 2
    outline = bd.Wire.make_polygon([(x1 - dx, y1 - dy), (x2 - dx, y2 - dy),
                                    (x2 + dx, y2 + dy), (x1 + dx, y1 + dy)], close=True)
    face = plane.location * bd.Face(outline)
    wall = bd.extrude(face, amount=height)
    connected = body.fuse(wall)
    if isinstance(connected, list):
        connected = bd.Compound(children=list(connected))
    if not connected or len(connected.solids()) != len(body.solids()) or connected.volume <= body.volume + 1e-9:
        raise ValueError("加强筋必须与原实体相连并增加材料。")
    return connected


def repeated_body(body: bd.Shape, repetitions: Iterable[bd.Shape], merge: bool) -> bd.Shape:
    copies = list(repetitions)
    return body.fuse(*copies) if merge else bd.Compound(children=[body, *copies])


def rectangular_pattern(body: bd.Shape, directions, merge: bool) -> bd.Shape:
    first, second = directions if len(directions) == 2 else (*directions, (bd.Vector(0, 0, 0), 1))
    direction, count = first
    cross_direction, cross_count = second
    copies = (body.translate(direction * step + cross_direction * cross_step)
              for step in range(count) for cross_step in range(cross_count) if step or cross_step)
    return repeated_body(body, copies, merge)


def circular_pattern(body: bd.Shape, axis: bd.Axis, count: int, angle: float, merge: bool) -> bd.Shape:
    if not 0 < abs(angle) <= 360:
        raise ValueError("圆周阵列角度必须大于 0 度且不超过 360 度。")
    steps = count if abs(angle) == 360 else count - 1
    copies = (body.rotate(axis, index * angle / steps) for index in range(1, count))
    return repeated_body(body, copies, merge)
