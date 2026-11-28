"""A circular sheet rolled through a signed angle and developed at its neutral radius."""

from math import cos, degrees, radians, sin

import build123d as bd

from . import model
from .parameters import ANGLE, SCALAR
from .sheet_cutouts import _rectangle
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
    center, axis, radial, radius, sweep = circular_profile(section.source, shapes)
    offset = {"inner": 0, "middle": 0.5, "outer": 1}[section.position]
    return center, axis, radial, radius - offset * thickness, sweep


def circular_profile(source, shapes):
    if isinstance(source, str):
        circles = [
            e for e in shapes[source].edges() if e.geom_type == bd.GeomType.CIRCLE
        ]
        if len(circles) != 1:
            raise ValueError("轮廓需要唯一的圆或圆弧，请在三维模型中选择具体圆边。")
        edge = circles[0]
    else:
        edge = resolve_edge(shapes[source.source], source)
    if edge.geom_type != bd.GeomType.CIRCLE:
        raise ValueError("选边必须是精确的圆弧或圆。")
    curve = edge.geom_adaptor()
    circle = curve.Circle()
    center = bd.Vector(circle.Location())
    axis = bd.Vector(circle.Axis().Direction())
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    radial = (
        bd.Vector(curve.Value(lo if edge.is_forward else hi)) - center
    ).normalized()
    sweep = 360.0 if edge.is_closed else degrees(hi - lo)
    return (
        center,
        axis,
        radial,
        circle.Radius(),
        sweep if edge.is_forward else -sweep,
    )


def _rotated(radial, axis, angle):
    phase = radians(angle)
    return radial * cos(phase) + axis.cross(radial) * sin(phase)


def _vertices(wire):
    return [(edge.start_point().X, edge.start_point().Y) for edge in wire.order_edges()]


def _window_layout(feature, dim, sweep, seam, neutral_radius, width):
    """Keep material coordinates fixed. Only the developed blank wraps at the seam."""
    length = radians(abs(sweep)) * neutral_radius
    blank = _rectangle(0, 0, length, width)
    closed = abs(sweep) == 360
    angle_tol = degrees(TOLERANCE / neutral_radius)
    windows = []
    for window in feature.windows:
        start, span = dim(window.start_angle, ANGLE), dim(window.sweep_angle, ANGLE)
        near, far = dim(window.axial_start), dim(window.axial_end)
        if not angle_tol < span < 360 - angle_tol:
            raise ValueError(f"窗口 {window.id} 的角宽必须在 0° 与 360° 之间。")
        if not 0 <= near < far <= width or far - near <= TOLERANCE:
            raise ValueError(f"窗口 {window.id} 的轴向起止必须顺序落在板宽内。")
        if not closed and not 0 <= start < start + span <= abs(sweep):
            raise ValueError(f"窗口 {window.id} 超出了开放卷壁的圆弧范围。")
        if closed:
            start %= 360
        for other in windows:
            if (
                far < other["axial_start_mm"] - TOLERANCE
                or near > other["axial_end_mm"] + TOLERANCE
            ):
                continue
            for shift in (-360, 0, 360) if closed else (0,):
                prior = other["start_deg"] + shift
                if (
                    start <= prior + other["sweep_deg"] + angle_tol
                    and start + span >= prior - angle_tol
                ):
                    raise ValueError(f"窗口 {window.id} 与 {other['id']} 重叠或接触。")
        # Split a crossing cutter at the physical ends of the developed sheet.
        position = (start - seam) % 360 if closed else start
        ranges = [(position, position + span)]
        if closed and position + span > 360:
            ranges.append((position - 360, position + span - 360))
        for begin, end in ranges:
            x0, x1 = (
                radians(max(0, begin)) * neutral_radius,
                radians(min(abs(sweep), end)) * neutral_radius,
            )
            if x1 - x0 > TOLERANCE:
                blank = blank.cut(_rectangle(x0, near, x1, far))
        if not isinstance(blank, bd.Face) or not blank.is_valid:
            raise ValueError(f"窗口 {window.id} 使展开毛坯分离，请调整窗口或起缝位置。")
        windows.append(
            {
                "id": window.id,
                "start_deg": start,
                "sweep_deg": span,
                "axial_start_mm": near,
                "axial_end_mm": far,
            }
        )
    return blank, windows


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
    material_radial = radial
    radial = _rotated(material_radial, axis, sign * seam)
    tangent = axis.cross(radial) * sign
    axial = axis * (-width if feature.reverse_width else width)
    a, b = center + radial * inner, center + radial * (inner + thickness)
    neutral_radius = inner + factor * thickness
    length = radians(abs(sweep)) * neutral_radius
    layout = {}
    blank = None
    windows = []
    if feature.windows:
        blank, windows = _window_layout(
            feature, dim, sweep, seam, neutral_radius, width
        )
        layout = {
            "outline": _vertices(blank.outer_wire()),
            "inner_contours": [_vertices(wire) for wire in blank.inner_wires()],
        }
    if feature.unfolded:
        if windows:
            frame = bd.Plane(origin=a, x_dir=tangent, z_dir=tangent.cross(axial))
            body = bd.Solid.extrude(frame * blank, radial * thickness)
        else:
            section = bd.Face(
                bd.Wire.make_polygon([a, b, b + axial, a + axial], close=True)
            )
            body = bd.Solid.extrude(section, tangent * length)
    else:
        # Existing rolls use the selected seam as their B-rep generator. Once a
        # window is defined, anchor its boundary topology to the material datum.
        folded_radial = material_radial if windows else radial
        origin = center + folded_radial * inner
        outer = origin + folded_radial * thickness
        folded_section = bd.Face(
            bd.Wire.make_polygon(
                [origin, outer, outer + axial, origin + axial], close=True
            )
        )
        rotation = bd.Axis(center, axis * sign)
        body = bd.Solid.revolve(folded_section, abs(sweep), rotation)
        for win in windows:
            direction = _rotated(material_radial, axis, sign * win["start_deg"])
            low = center + axial * (win["axial_start_mm"] / width)
            high = center + axial * (win["axial_end_mm"] / width)
            reach = direction * (inner + 2 * thickness)
            face = bd.Face(
                bd.Wire.make_polygon([low, low + reach, high + reach, high], close=True)
            )
            body = body.cut(bd.Solid.revolve(face, win["sweep_deg"], rotation))
            if not body.is_valid or len(body.solids()) != 1:
                raise ValueError(f"窗口 {win['id']} 使成形卷壁分离。")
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
        **({"windows": windows, "blank_area_mm2": blank.area} if windows else {}),
    }
    return body, {
        "length": length,
        "width": width,
        "thickness": thickness,
        "k_factor": factor,
        "bends": [],
        "holes": [],
        "roll": roll,
        **layout,
    }
