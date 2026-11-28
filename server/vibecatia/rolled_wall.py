"""A circular sheet rolled through a signed angle and developed at its neutral radius."""

from math import cos, degrees, radians, sin

import build123d as bd

from . import model
from .parameters import ANGLE, SCALAR
from .sheet_metal import TOLERANCE, _positive
from .topology import resolve_edge


def _profile(section, shapes, thickness, dim):
    if isinstance(section, model.RollDimensions):
        plane = getattr(bd.Plane, section.plane)
        center = bd.Vector(*(dim(value) for value in section.center))
        phase = radians(dim(section.start_angle, ANGLE))
        radial = plane.x_dir * cos(phase) + plane.y_dir * sin(phase)
        return (
            center,
            plane.z_dir,
            radial,
            dim(section.inner_radius),
            dim(section.sweep_angle, ANGLE),
        )
    source = section.source
    if isinstance(source, str):
        circles = [
            e for e in shapes[source].edges() if e.geom_type == bd.GeomType.CIRCLE
        ]
        if len(circles) != 1:
            raise ValueError("卷壁轮廓需要唯一的圆或圆弧，请在三维模型中选择具体圆边。")
        edge = circles[0]
    else:
        edge = resolve_edge(shapes[source.source], source)
    if edge.geom_type != bd.GeomType.CIRCLE:
        raise ValueError("卷壁选边必须是精确的圆弧或圆。")
    curve = edge.geom_adaptor()
    circle = curve.Circle()
    center = bd.Vector(circle.Location())
    axis = bd.Vector(circle.Axis().Direction())
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    radial = (
        bd.Vector(curve.Value(lo if edge.is_forward else hi)) - center
    ).normalized()
    offset = {"inner": 0, "middle": 0.5, "outer": 1}[section.position]
    sweep = 360.0 if edge.is_closed else degrees(hi - lo)
    return (
        center,
        axis,
        radial,
        circle.Radius() - offset * thickness,
        sweep if edge.is_forward else -sweep,
    )


def build_rolled_wall(feature, shapes, dim):
    width = _positive(dim(feature.width), "卷壁轴向宽度")
    thickness = _positive(dim(feature.thickness), "卷壁厚度")
    factor = dim(feature.k_factor, SCALAR)
    if not 0 <= factor <= 1:
        raise ValueError("K 因子必须在 0 与 1 之间。")
    center, axis, radial, inner, sweep = _profile(
        feature.profile, shapes, thickness, dim
    )
    _positive(inner, "卷壁内半径")
    if not 0 < abs(sweep) <= 360:
        raise ValueError("卷壁圆心角绝对值须大于零且至多 360°。")
    closed = abs(sweep) == 360
    if closed and feature.seam_angle is None:
        raise ValueError("整圈卷壁需要指定展开起缝角。")
    if not closed and feature.seam_angle is not None:
        raise ValueError("开放卷壁从圆弧起点展开，请清除整圈起缝角。")
    smallest_arc = (
        radians(abs(sweep) if closed else min(abs(sweep), 360 - abs(sweep))) * inner
    )
    if smallest_arc <= TOLERANCE:
        raise ValueError("卷壁圆弧或开口间隙小于建模容差。")
    sign = 1 if sweep > 0 else -1
    seam = dim(feature.seam_angle, ANGLE) % 360 if closed else 0.0
    phase = radians(sign * seam)
    radial = radial * cos(phase) + axis.cross(radial) * sin(phase)
    tangent = axis.cross(radial) * sign
    axial = axis * (-width if feature.reverse_width else width)
    a, b = center + radial * inner, center + radial * (inner + thickness)
    section = bd.Face(bd.Wire.make_polygon([a, b, b + axial, a + axial], close=True))
    neutral_radius = inner + factor * thickness
    length = radians(abs(sweep)) * neutral_radius
    if feature.unfolded:
        body = bd.Solid.extrude(section, tangent * length)
    else:
        body = bd.Solid.revolve(section, abs(sweep), bd.Axis(center, axis * sign))
    roll = {
        "inner_radius_mm": inner,
        "outer_radius_mm": inner + thickness,
        "neutral_radius_mm": neutral_radius,
        "sweep_deg": sweep,
        "seam_deg": seam,
        "closed": closed,
        "unfolded": feature.unfolded,
        "center_mm": tuple(center),
        "axis": tuple(axis),
        "seam_line_mm": [tuple(b), tuple(b + axial)],
        "flat_direction": tuple(tangent),
    }
    return body, {
        "length": length,
        "width": width,
        "thickness": thickness,
        "k_factor": factor,
        "bends": [],
        "holes": [],
        "roll": roll,
    }
