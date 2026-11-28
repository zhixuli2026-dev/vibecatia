"""Constant-normal-thickness conical sheet and its neutral annular-sector blank."""

from math import cos, degrees, hypot, pi, radians, sin, tan

import build123d as bd

from . import model
from .parameters import ANGLE, SCALAR
from .rolled_wall import circular_profile
from .sheet_metal import TOLERANCE, _positive


def _ends(profile, shapes, dim):
    if isinstance(profile, model.HopperDimensions):
        plane = getattr(bd.Plane, profile.plane)
        center = bd.Vector(*(dim(v) for v in profile.center))
        return (
            center,
            plane.z_dir,
            plane.x_dir,
            dim(profile.start_radius),
            dim(profile.end_radius),
            dim(profile.height),
        )
    base, norm, radial, start, first = circular_profile(profile.start, shapes)
    top, other, _, end, second = circular_profile(profile.end, shapes)
    if abs(first) != 360 or abs(second) != 360:
        raise ValueError("锥形料斗的两端均须选择完整圆边。")
    distance = top - base
    height = _positive(distance.length, "两端圆心间距")
    axis = distance.normalized()
    if (
        max(norm.cross(axis).length, other.cross(axis).length) * max(start, end, height)
        > TOLERANCE
    ):
        raise ValueError("料斗两端的圆须共轴，请检查所选圆边和圆心位置。")
    return base, axis, radial, start, end, height


def sector_wire(points, bulges):
    """Build the DXF bulge wire exactly for the STEP blank and drawing views."""
    edges = []
    for p, q, bulge in zip(points, [*points[1:], points[0]], bulges, strict=True):
        a, b = bd.Vector(*p, 0), bd.Vector(*q, 0)
        if bulge:
            chord = b - a
            mid = (a + b) * 0.5 + bd.Vector(chord.Y, -chord.X, 0) * (bulge / 2)
            edges.append(bd.Edge.make_three_point_arc(a, mid, b))
        else:
            edges.append(bd.Edge.make_line(a, b))
    return bd.Wire(edges)


def _sector(small, large, theta):
    # Keep the start of the inner arc at zero even for shallow tapers.
    dx = -2 * sin(theta / 2) ** 2
    dy = sin(theta)
    points = [
        (0, 0),
        (large - small, 0),
        (large - small + large * dx, large * dy),
        (small * dx, small * dy),
    ]
    bulge = tan(theta / 4)
    bulges = [0, bulge, 0, -bulge]
    face = bd.Face(sector_wire(points, bulges))
    bounds = face.bounding_box()
    shift = bounds.min
    outline = [(x - shift.X, y - shift.Y) for x, y in points]
    return face, outline, bulges, bounds


def build(feature, shapes, dim):
    center, axis, datum, start, end, height = _ends(feature.profile, shapes, dim)
    _positive(min(start, end), "料斗内侧端口半径")
    _positive(height, "料斗轴向高度")
    t = _positive(dim(feature.thickness), "料斗板厚")
    k = dim(feature.k_factor, SCALAR)
    if not 0 <= k <= 1:
        raise ValueError("料斗 K 因子须在 0 到 1 之间。")
    delta = end - start
    if abs(delta) <= TOLERANCE:
        raise ValueError("料斗两端半径相同，请使用圆柱卷壁。")
    sweep = dim(feature.sweep_angle, ANGLE)
    if not 0 < abs(sweep) <= 360:
        raise ValueError("料斗圆心角绝对值须在 0° 至 360° 之间。")
    closed = abs(sweep) == 360
    if closed and feature.seam_angle is None:
        raise ValueError("整圈料斗需要指定展开起缝角。")
    if not closed and feature.seam_angle is not None:
        raise ValueError("开放料斗由轮廓起点展开，请清除整圈起缝角。")
    sweep_rad = radians(abs(sweep))
    if not closed and min(sweep_rad, 2 * pi - sweep_rad) * min(start, end) <= TOLERANCE:
        raise ValueError("料斗圆弧或开口间隙小于建模容差。")
    sign = 1 if sweep > 0 else -1
    seam = dim(feature.seam_angle, ANGLE) % 360 if closed else 0
    angle = radians(sign * seam)
    radial = datum * cos(angle) + axis.cross(datum) * sin(angle)
    slant = hypot(height, delta)
    slope = abs(delta) / slant
    cosine = height / slant
    normal = radial * cosine - axis * (delta / slant)
    tangent = axis.cross(radial) * sign
    generator = (radial * delta + axis * height) / slant
    first, last = center + radial * start, center + axis * height + radial * end
    neutral_start, neutral_end = start + k * t * cosine, end + k * t * cosine
    small, large = (
        min(neutral_start, neutral_end) / slope,
        max(neutral_start, neutral_end) / slope,
    )
    theta = sweep_rad * slope
    if (2 * pi - theta) * small <= TOLERANCE:
        raise ValueError("展开扇形切缝两侧距离小于建模容差。")
    face, outline, bulges, bounds = _sector(small, large, theta)
    if feature.unfolded:
        outward = generator if delta > 0 else -generator
        origin = first if delta > 0 else last
        frame = bd.Plane(origin=origin, x_dir=outward, z_dir=outward.cross(tangent))
        body = bd.Solid.extrude(frame * face, normal * t)
    else:
        # Keep the analytic cone topology stable when the manufacturing seam moves.
        normal0 = datum * cosine - axis * (delta / slant)
        p, q = center + datum * start, center + axis * height + datum * end
        section = bd.Face(
            bd.Wire.make_polygon([p, q, q + normal0 * t, p + normal0 * t], close=True)
        )
        body = bd.Solid.revolve(section, abs(sweep), bd.Axis(center, axis * sign))
    return body, {
        "length": bounds.size.X,
        "width": bounds.size.Y,
        "thickness": t,
        "k_factor": k,
        "outline": outline,
        "outline_bulges": bulges,
        "bends": [],
        "holes": [],
        "hopper": {
            "start_radius_mm": start,
            "end_radius_mm": end,
            "height_mm": height,
            "slant_mm": slant,
            "neutral_start_radius_mm": neutral_start,
            "neutral_end_radius_mm": neutral_end,
            "sector_inner_radius_mm": small,
            "sector_outer_radius_mm": large,
            "sector_angle_deg": degrees(theta),
            "blank_area_mm2": face.area,
            "sweep_deg": sweep,
            "seam_deg": seam,
            "unfolded": feature.unfolded,
            "seam_line_mm": [tuple(first + normal * t), tuple(last + normal * t)],
        },
    }
