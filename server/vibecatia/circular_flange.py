"""Axisymmetric flange at a real circular sheet edge with a constant-volume blank."""

from math import cos, pi, radians, sin, sqrt, tan

import build123d as bd

from . import model
from .parameters import ANGLE
from .sheet_metal import TOLERANCE, _positive
from .topology import resolve_edge, resolve_face


def _circle(edge):
    return edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed


def _neighbors(source, edge):
    return [
        face for face in source.faces() if any(e.is_same(edge) for e in face.edges())
    ]


def _stock(attachment, shapes, reverse, omit_stock_estimate):
    if isinstance(attachment, model.FlangePickedRim):
        source = shapes[attachment.edge.source]
        edge = resolve_edge(source, attachment.edge)
    else:
        source = shapes[attachment.face.source]
        skin = resolve_face(source, attachment.face)
        loops = (
            [skin.outer_wire()]
            if attachment.boundary == "outer"
            else skin.inner_wires()
        )
        choices = [e for loop in loops for e in loop.edges() if _circle(e)]
        if len(choices) != 1:
            raise ValueError("板面上的圆边不唯一或不完整，请在三维视口选择具体圆边。")
        edge = choices[0]
    if not _circle(edge):
        raise ValueError("圆周翻边需要选择完整圆边。")
    touching = _neighbors(source, edge)
    caps = [f for f in touching if f.geom_type == bd.GeomType.PLANE]
    sides = [f for f in touching if f.geom_type == bd.GeomType.CYLINDER]
    if len(caps) != 1 or len(sides) != 1 or len(source.solids()) != 1:
        raise ValueError("需要同一块等厚平板的板面和圆柱侧壁相交的圆边。")
    skin = caps[0]
    others = [e for e in sides[0].edges() if _circle(e) and not e.is_same(edge)]
    if len(others) != 1:
        raise ValueError("圆柱侧壁缺少另一张板面的对应圆边。")
    other = others[0]
    if reverse:
        opposite = [
            f for f in _neighbors(source, other) if f.geom_type == bd.GeomType.PLANE
        ]
        if len(opposite) != 1:
            raise ValueError("反向翻边缺少另一侧板面。")
        skin, edge, other = opposite[0], other, edge
    center = edge.arc_center
    normal = skin.normal_at()
    t = (center - other.arc_center).dot(normal)
    _positive(t, "源板厚度")
    if not omit_stock_estimate:
        prism = bd.Solid.extrude(skin, -normal * t)
        common = source.intersect(prism)
        shared = sum(s.volume for s in common.solids()) if common else 0
        if max(abs(source.volume - shared), abs(prism.volume - shared)) > max(
            1e-5, source.volume * 1e-8
        ):
            raise ValueError(
                "源件厚度不均或含台阶，请关闭等体积毛坯估算以仅生成成形件。"
            )
    outside = any(e.is_same(edge) for e in skin.outer_wire().edges())
    radial = (edge.position_at(0) - center).normalized()
    return (
        source,
        skin,
        bd.Plane(origin=center, x_dir=radial, z_dir=normal),
        edge.radius,
        t,
        1 if outside else -1,
    )


def _wire_data(wire, minimum):
    points, bulges = [], []

    def append(point, bulge):
        points.append((point.X - minimum.X, point.Y - minimum.Y))
        bulges.append(bulge)

    for edge in wire.order_edges():
        a = edge.position_at(0)
        if edge.geom_type == bd.GeomType.LINE:
            append(a, 0)
            continue
        if edge.geom_type != bd.GeomType.CIRCLE:
            raise ValueError("等体积毛坯的源板边界目前支持直线和圆弧。")
        # Split full circles into exact semicircles. The quarter point also
        # distinguishes orientation in the local sheet coordinate system.
        mid = edge.position_at(0.25 if edge.is_closed else 0.5)
        last = edge.position_at(0.5 if edge.is_closed else 1)
        sign = 1 if (mid - a).cross(last - mid).Z > 0 else -1
        if edge.is_closed:
            append(a, sign)
            append(last, sign)
        else:
            append(a, sign * tan(edge.length / (4 * edge.radius)))
    return points, bulges


def build(feature, shapes, dim):
    angle = dim(feature.angle, ANGLE)
    if not 0 < abs(angle) <= 180:
        raise ValueError("翻边角度绝对值须大于 0° 且至多为 180°。")
    bend = _positive(dim(feature.inside_radius), "翻边内弯半径")
    leg = dim(feature.straight_length)
    if leg < 0 or 0 < leg <= TOLERANCE:
        raise ValueError("直边长度可取零，正长度须大于建模容差。")
    if feature.omit_stock_estimate and feature.unfolded:
        raise ValueError("显示平板需要启用等体积毛坯估算。")
    theta = radians(abs(angle))
    source, skin, plane, r, t, side = _stock(
        feature.attachment, shapes, angle < 0, feature.omit_stock_estimate
    )
    if side < 0 and r - (bend + t) * sin(min(theta, pi / 2)) <= TOLERANCE:
        raise ValueError("孔口过小，翻边截面会越过中心轴。")
    normal, radial, center = plane.z_dir, plane.x_dir, plane.origin
    start = center + radial * r
    tangent = radial * (side * cos(theta)) + normal * sin(theta)

    def at(radius, phi):
        return (
            start
            + radial * (side * radius * sin(phi))
            + normal * (bend - radius * cos(phi))
        )

    arcs = [
        bd.Edge.make_three_point_arc(
            at(radius, 0), at(radius, theta / 2), at(radius, theta)
        )
        for radius in (bend, bend + t)
    ]
    inner, outer = at(bend, theta), at(bend + t, theta)
    end1, end2 = inner + tangent * leg, outer + tangent * leg
    if min((p - center).dot(radial) for p in (end1, end2)) <= TOLERANCE:
        raise ValueError("翻边直段越过中心轴，请缩短直边。")
    contour = bd.Wire(
        [
            arcs[0],
            *([bd.Edge.make_line(inner, end1)] if leg else []),
            bd.Edge.make_line(end1, end2),
            *([bd.Edge.make_line(end2, outer)] if leg else []),
            arcs[1].reversed(),
            bd.Edge.make_line(at(bend + t, 0), start),
        ]
    )
    add = bd.Solid.revolve(bd.Face(contour), 360, bd.Axis(center, normal))
    formed = source.fuse(add)
    tolerance = max(1e-5, add.volume * 1e-8)
    if (
        not formed.is_valid
        or len(formed.solids()) != 1
        or abs(formed.volume - source.volume - add.volume) > tolerance
    ):
        raise ValueError("翻边与源板的其他区域相交。")
    if feature.omit_stock_estimate:
        return formed, None
    square = r * r + side * add.volume / (pi * t)
    if square <= TOLERANCE * TOLERANCE:
        raise ValueError(
            "孔口材料不足以生成正半径的等体积毛坯，请缩短翻边，或关闭毛坯估算以仅生成成形件。"
        )
    raw = sqrt(square)
    outer_wire, inner_wire = [
        bd.Wire.make_circle(rad, plane) for rad in (max(raw, r), min(raw, r))
    ]
    strip = bd.Face(outer_wire, [inner_wire])
    blank = skin.fuse(strip)
    if (
        not isinstance(blank, bd.Face)
        or not blank.is_valid
        or abs(blank.area * t - formed.volume) > tolerance
    ):
        raise ValueError("毛坯圆环与其他板材区域重叠，请重新选边或缩短翻边。")
    local = plane.to_local_coords(blank)
    bounds = local.bounding_box()
    outline, bulges = _wire_data(local.outer_wire(), bounds.min)
    holes = [_wire_data(w, bounds.min) for w in local.inner_wires()]
    mean_tip = (end1 + end2) * 0.5
    final_radius = (mean_tip - center).dot(radial)
    return (bd.Solid.extrude(blank, -normal * t) if feature.unfolded else formed), {
        "length": bounds.size.X,
        "width": bounds.size.Y,
        "thickness": t,
        "outline": outline,
        "outline_bulges": bulges,
        "inner_contours": [h[0] for h in holes],
        "inner_contour_bulges": [h[1] for h in holes],
        "holes": [],
        "bends": [],
        "circular_flange": {
            "side": "outer" if side > 0 else "inner",
            "angle_deg": angle,
            "radius_mm": r,
            "inside_bend_radius_mm": bend,
            "straight_length_mm": leg,
            "source_thickness_mm": t,
            "stock_method": "constant_thickness_volume",
            "stock_radius_mm": raw,
            "blank_area_mm2": blank.area,
            "rim_mid_radius_mm": final_radius,
            "edge_circumference_change": final_radius / raw - 1,
            "tip_mm": tuple(mean_tip),
            "unfolded": feature.unfolded,
        },
    }
