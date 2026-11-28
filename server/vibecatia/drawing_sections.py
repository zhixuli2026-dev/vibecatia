"""Construct associative auxiliary, offset-section, broken and broken-out views."""

from dataclasses import dataclass, field
from math import ceil

import build123d as bd

from . import drawing_model as spec


@dataclass
class Projection:
    visible: list
    hidden: list
    details: dict = field(default_factory=dict)
    hatching: list = field(default_factory=list)
    original_edges: list | None = None
    break_interval: tuple | None = None

    def x(self, value):
        if not self.break_interval:
            return value
        start, end, gap = self.break_interval
        if value <= start:
            return value
        if value >= end:
            return value - (end - start - gap)
        return start + (value - start) * gap / (end - start)


def _project(shape):
    bounds = shape.bounding_box()
    distance = max(bounds.diagonal, abs(bounds.max.Z), 1) * 3
    visible, hidden = shape.project_to_viewport((0, 0, distance), (0, 1, 0), (0, 0, 0))
    return list(visible), list(hidden)


def _rect(start, end, low, high):
    return bd.Face.make_rect(end - start, high - low, bd.Plane(origin=((end + start) / 2, (low + high) / 2, 0)))


def _clip(edges, region):
    return [piece for edge in edges for piece in (edge.intersect(region) or ()) if isinstance(piece, bd.Edge)]


def _hatch(faces, extent):
    spacing = max(1.5, extent / 80)
    result = []
    for face in faces:
        box = face.bounding_box()
        lo, hi = box.min, box.max
        start, end = lo.Y - hi.X, hi.Y - lo.X
        for i in range(ceil(start / spacing), ceil(end / spacing)):
            d = i * spacing
            ray = bd.Edge.make_line((lo.X - 1, lo.X - 1 + d, 0), (hi.X + 1, hi.X + 1 + d, 0))
            result.extend(piece for piece in (ray.intersect(face) or ()) if isinstance(piece, bd.Edge))
    return result


def _frame(ref, frames, allowed):
    value = frames.get((ref.path, ref.publication))
    if value is None or value["kind"] not in allowed:
        raise ValueError(f"当前图纸源无法解析 {'/'.join((*ref.path, ref.publication))}，请重新绑定发布几何。")
    return value


def _station(station, frames, drilled):
    if isinstance(station, spec.AssemblyHoleCenter):
        points = drilled.get(station.drilling, {}).get("centers_mm", [])
        if len(points) < station.center:
            raise ValueError(f"装配孔 {station.drilling} 缺少第 {station.center} 个孔心。")
        return tuple(points[station.center - 1][:2])
    if isinstance(station, spec.PublishedFrame):
        return tuple(_frame(station, frames, {"point", "axis"})["origin"][:2])
    return station


def _stepped(shape, settings, frames, drilled):
    points = [_station(item, frames, drilled) for item in settings.stations]
    plane = bd.Plane.XZ if settings.along == "X" else bd.Plane.YZ
    local = plane.to_local_coords(shape)
    centers = [plane.to_local_coords(bd.Vector(x, y, 0)) for x, y in points]
    box = local.bounding_box()
    if (any(b.X - a.X <= 1e-6 for a, b in zip(centers, centers[1:]))
            or any(c.X <= box.min.X or c.X >= box.max.X for c in centers)):
        raise ValueError("阶梯剖切的各站点须沿指定方向递增，并位于模型投影范围内。")
    ends = [box.min.X - 1, *((a.X + b.X) / 2 for a, b in zip(centers, centers[1:])), box.max.X + 1]
    result = Projection([], [], {"station_centers_mm": points, "transitions_mm": ends[1:-1]})
    for index, point in enumerate(centers):
        cut_plane = bd.Plane(origin=(0, 0, point.Z))
        material = [face for solid in local.solids() for face in bd.section(solid, section_by=cut_plane).faces()]
        strip = _rect(ends[index], ends[index + 1], box.min.Y - 1, box.max.Y + 1)
        region = [section for face in material for section in
                  (face.translate((0, 0, -point.Z)).intersect(strip) or ()) if isinstance(section, bd.Face)]
        if not region:
            raise ValueError(f"第 {index + 1} 个阶梯剖切面未切入该段实体。")
        fragments = []
        for solid in local.solids():
            split = solid.split(cut_plane, keep=bd.Keep.BOTTOM)
            if split is not None:
                fragments.extend(split if isinstance(split, list) else [split])
        if not fragments:
            raise ValueError(f"第 {index + 1} 个阶梯剖切面没有保留实体。")
        visible, hidden = _project(bd.Compound(children=fragments))
        result.visible.extend(_clip(visible, strip))
        result.hidden.extend(_clip(hidden, strip))
        result.hatching.extend(_hatch(region, box.diagonal))
    return result


def _broken(local, settings):
    visible, hidden = _project(local)
    extent = bd.Compound(children=visible).bounding_box()
    a, b = settings.interval
    if not extent.min.X < a < b < extent.max.X:
        raise ValueError("断裂区间须位于投影内部，两端都须保留几何。")
    regions = [_rect(lo, hi, extent.min.Y - 1, extent.max.Y + 1) for lo, hi in ((extent.min.X - 1, a), (b, extent.max.X + 1))]
    outlines = [_clip(visible, region) for region in regions]
    if not all(outlines):
        raise ValueError("断裂区间两侧都须保留可见边。")
    return Projection(outlines[0] + outlines[1], [e for region in regions for e in _clip(hidden, region)],
                      {"original_width_mm": extent.size.X, "drawn_width_mm": extent.size.X - (b - a) + settings.gap_mm},
                      original_edges=visible, break_interval=(a, b, settings.gap_mm))


def _breakout(local, settings):
    polygon = bd.Face(bd.Wire.make_polygon([(x, y, 0) for x, y in settings.outline]))
    if not polygon.is_valid or polygon.area < 1e-7:
        raise ValueError("局部剖视需要有效的封闭轮廓。")
    bounds = local.bounding_box()
    bottom = bounds.min.Z - 1
    height = bounds.size.Z + 2
    window = bd.Solid.extrude(polygon.translate((0, 0, bottom)), (0, 0, height))
    stock = [piece for solid in local.solids() for piece in solid.intersect(window) or ()]
    if not stock:
        raise ValueError("局部剖切范围未覆盖实体。")
    near = max(piece.bounding_box().max.Z for piece in stock)
    floor = near - settings.depth_mm
    cutter = bd.Solid.extrude(polygon.translate((0, 0, floor)), (0, 0, settings.depth_mm + height))
    exposed = [piece for solid in local.solids() for face in bd.section(solid, section_by=bd.Plane.XY, height=floor).faces()
               for piece in (face.translate((0, 0, -floor)).intersect(polygon) or ()) if isinstance(piece, bd.Face)]
    if not exposed:
        raise ValueError("所设局部剖深没有留下可显示的截面。")
    result = bd.Compound(children=[piece for solid in local.solids() for piece in solid.cut(cutter).solids()])
    if not result.solids() or not result.is_valid:
        raise ValueError("局部剖切后缺少有效实体。")
    return Projection(*_project(result), {"cut_depth_mm": near - floor, "cut_plane_mm": floor,
                      "cut_area_mm2": sum(face.area for face in exposed)}, _hatch(exposed, bounds.diagonal))


def project(shape, settings, frames, drilled):
    if isinstance(settings, spec.Auxiliary):
        frame = _frame(settings.plane, frames, {"plane"})
        plane = bd.Plane(origin=frame["origin"], x_dir=frame["x_direction"], z_dir=frame["direction"])
        return Projection(*_project(plane.to_local_coords(shape)), {"plane": frame})
    if isinstance(settings, spec.SteppedSection):
        return _stepped(shape, settings, frames, drilled)
    plane = {"top": bd.Plane.XY, "front": bd.Plane.XZ, "right": bd.Plane.YZ}[settings.projection]
    local = plane.to_local_coords(shape)
    return _broken(local, settings) if isinstance(settings, spec.Broken) else _breakout(local, settings)
