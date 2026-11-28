"""Generate fixed-axis clearing and wall passes from a finished pocket floor."""

from dataclasses import dataclass
from math import ceil, degrees, pi

import build123d as bd
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.GeomAbs import GeomAbs_Arc

EPS = 1e-7
MAX_EDGES = 192


def _floor_wire(wire):
    # Give the offset builder XY curves in world coordinates with identity
    # topological locations. Linked or nested sketch wires may carry locations.
    def flat(point):
        return (point.X, point.Y, 0)

    edges = []
    for edge in wire.order_edges():
        start, middle, end = (edge.position_at(value) for value in (0, 0.5, 1))
        if edge.geom_type == bd.GeomType.LINE:
            edges.append(bd.Edge.make_line(flat(start), flat(end)))
        elif edge.geom_type == bd.GeomType.CIRCLE:
            if edge.is_closed:
                center = edge.arc_center
                edges.append(bd.Edge.make_circle(edge.radius, bd.Plane(origin=flat(center), x_dir=start - center)))
            else:
                edges.append(bd.Edge.make_three_point_arc(flat(start), flat(middle), flat(end)))
        else:
            raise ValueError("型腔后处理需要直线或圆弧轮廓。")
    return bd.Wire(edges)


def _offset(wire, distance):
    tool = BRepOffsetAPI_MakeOffset(bd.Face(wire).wrapped, GeomAbs_Arc, False)
    tool.Perform(distance)
    if not tool.IsDone() or tool.Shape().IsNull():
        return []
    contours = bd.Shape.cast(tool.Shape()).wires()
    return [bd.Face(contour) for contour in contours if contour.is_closed and contour.length > EPS]


def _region(outer, inner, inset):
    outside = _offset(outer, -inset)
    if not outside:
        return []
    islands = []
    for contour in inner:
        grown = _offset(contour, inset)
        if not grown:
            raise ValueError("无法保留内岛的刀具偏置。")
        islands.extend(grown)
    trimmed = [region.cut(*islands) if islands else region for region in outside]
    return [face for result in trimmed if result for face in (result if isinstance(result, list) else result.faces())
            if face.is_valid and face.area > EPS]


@dataclass(frozen=True)
class Track:
    phase: str
    wire: bd.Wire

    def report(self, machine):
        def xy(point):
            return [machine(point.X, 0), machine(point.Y, 1)]

        points = []
        moves = []
        for edge in self.wire.order_edges():
            start = xy(edge.position_at(0))
            if points and points[-1] != start:
                raise ValueError("型腔轮廓的相邻段在后处理坐标中不连通。")
            if not points:
                points.append(start)
            if edge.geom_type == bd.GeomType.LINE:
                end = xy(edge.position_at(1))
                if end == start:
                    raise ValueError("型腔直线段小于后处理坐标精度。")
                moves.append({"end_mm": end})
                points.append(end)
                continue
            if edge.geom_type != bd.GeomType.CIRCLE:
                raise ValueError("型腔后处理需要直线或圆弧轮廓。")
            center = edge.arc_center
            intervals = max(1, ceil(edge.length / (edge.radius * pi / 2) - EPS))
            for index in range(intervals):
                left = index / intervals
                right = (index + 1) / intervals
                first = edge.position_at(left)
                middle = edge.position_at((left + right) / 2)
                end = xy(edge.position_at(right))
                start = xy(first)
                if end == start:
                    raise ValueError("型腔圆弧小于后处理坐标精度。")
                moves.append({"end_mm": end, "ij_mm": [round(value - reference, 9) for value, reference in zip(xy(center), start)],
                              "clockwise": (first - center).cross(middle - center).Z < 0})
                points.extend(xy(edge.position_at(left + (right - left) * step / 8)) for step in range(1, 9))
        if points[0] != points[-1]:
            raise ValueError("型腔刀路缺少闭合终点。")
        return {"path_mm": points, "moves": moves, "phase": self.phase}


def channels(floor, *, radius, allowance, step_over):
    if step_over > radius + EPS:
        raise ValueError("型腔粗加工步距需要小于或等于刀具半径。")
    if allowance >= radius:
        raise ValueError("侧壁精加工余量需要小于刀具半径。")
    outer = _floor_wire(floor.outer_wire())
    inner = [_floor_wire(item) for item in floor.inner_wires()]
    tracks = []

    def collect(faces, phase):
        for face in faces:
            for wire in face.wires():
                if any(edge.geom_type not in (bd.GeomType.LINE, bd.GeomType.CIRCLE) for edge in wire.edges()):
                    raise ValueError("型腔后处理需要直线或圆弧轮廓。")
                if wire.is_closed and wire.length > EPS:
                    tracks.append(Track(phase, wire))

    rough_inset = radius + allowance
    for level in range(48):
        section = _region(outer, inner, rough_inset + level * step_over)
        if not section:
            break
        collect(section, "rough")
    else:
        raise ValueError("型腔粗加工超过 48 道偏置层，请调整步距或拆分工序。")
    if not tracks:
        raise ValueError("刀具和侧壁余量无法进入所选型腔。")
    finish = _region(outer, inner, radius)
    if not finish:
        raise ValueError("所选型腔没有可验证的精加工轮廓。")
    collect(finish, "finish")
    if sum(len(track.wire.edges()) for track in tracks) > MAX_EDGES:
        raise ValueError("自动型腔刀路过多，请拆分加工方案。")
    return tracks


def arc_sweep(edge, radius, bottom, top):
    """Sweep a vertical cylinder along a planar circular edge."""
    center = edge.arc_center
    arc_radius = edge.radius
    span = degrees(edge.length / arc_radius)
    start, middle, end = (edge.position_at(fraction) for fraction in (0, 0.25, 1))
    normal = (start - center).cross(middle - center).Z
    radial = (start if normal > 0 else end) - center
    plane = bd.Plane(origin=(center.X, center.Y, bottom), x_dir=radial)
    height = top - bottom
    sector = bd.Solid.make_cylinder(arc_radius + radius, height, plane, min(span, 360))
    if arc_radius > radius + EPS:
        sector = sector.cut(bd.Solid.make_cylinder(arc_radius - radius, height, plane, min(span, 360)))
    if span >= 360 - EPS:
        return [sector]
    return [sector, *(bd.Solid.make_cylinder(radius, height, bd.Plane(origin=(point.X, point.Y, bottom))) for point in (start, end))]
