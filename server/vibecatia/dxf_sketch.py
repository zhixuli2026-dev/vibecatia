"""Convert closed, planar DXF geometry into an exact millimeter sketch."""

from math import isfinite

import build123d as bd
import ezdxf
from ezdxf import units

from .planar_profiles import faces_from_wires


TOLERANCE = 1e-6
MAX_EDGES = 4096
MAX_LOOPS = 128
ANNOTATIONS = {"TEXT", "MTEXT", "POINT", "DIMENSION", "LEADER", "MLEADER", "HATCH"}


def _edge(entity, scale):
    def xy(point):
        values = tuple(value * scale for value in point)
        if not all(isfinite(value) for value in values) or abs(values[2]) > TOLERANCE:
            raise ValueError("DXF 的几何必须位于 XY 平面（Z = 0）。")
        return (*values[:2], 0)

    if entity.dxftype() == "LINE":
        start, end = xy(entity.dxf.start), xy(entity.dxf.end)
        if (bd.Vector(start) - bd.Vector(end)).length <= TOLERANCE:
            raise ValueError("DXF 包含零长度线段。")
        return bd.Edge.make_line(start, end)
    if entity.dxftype() in {"CIRCLE", "ARC"}:
        normal = entity.dxf.extrusion
        if abs(normal.x) > TOLERANCE or abs(normal.y) > TOLERANCE:
            raise ValueError("DXF 的圆和圆弧必须平行于 XY 平面。")
        radius = entity.dxf.radius * scale
        if not isfinite(radius) or radius <= TOLERANCE:
            raise ValueError("DXF 包含无效圆半径。")
        if entity.dxftype() == "ARC":
            return bd.Edge.make_three_point_arc(*(xy(point) for point in entity.vertices(entity.angles(3))))
        center = xy(entity.ocs().to_wcs(entity.dxf.center))
        return bd.Edge.make_circle(radius, plane=bd.Plane(origin=center))
    raise ValueError(f"DXF 草图暂不支持 {entity.dxftype()} 图元。")


def _edges(drawing, scale):
    edges = []
    for entity in drawing.modelspace():
        kind = entity.dxftype()
        if kind in ANNOTATIONS:
            continue
        if kind == "POLYLINE" and not entity.is_2d_polyline:
            raise ValueError("DXF 草图需要二维多段线。")
        if kind == "LWPOLYLINE" and entity.has_width:
            raise ValueError("DXF 草图需要宽度为零的多段线。")
        parts = entity.virtual_entities() if kind in {"LWPOLYLINE", "POLYLINE"} else (entity,)
        for part in parts:
            edges.append(_edge(part, scale))
            if len(edges) > MAX_EDGES:
                raise ValueError(f"DXF 草图最多支持 {MAX_EDGES} 条边。")
    return edges


def read(path):
    try:
        drawing = ezdxf.readfile(path)
        scale = units.conversion_factor(drawing.units, units.MM) if drawing.units else 1
        edges = _edges(drawing, scale)
    except (ezdxf.DXFError, OSError) as error:
        raise ValueError("DXF 文件无法解析为平面草图。") from error
    wires = bd.Wire.combine(edges, tol=TOLERANCE)
    if not wires or any(not wire.is_closed for wire in wires):
        raise ValueError("DXF 草图需要闭合轮廓，请在源文件中连接开口边。")
    if len(wires) > MAX_LOOPS:
        raise ValueError(f"DXF 草图最多支持 {MAX_LOOPS} 个轮廓。")
    return bd.Sketch(bd.Compound(children=faces_from_wires(wires, TOLERANCE)).wrapped)
