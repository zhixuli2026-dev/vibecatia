"""Develop the oriented trim wires of an actual B-rep face for cutting."""

from itertools import pairwise
from math import sin, sqrt

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import Geom_BSplineSurface
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopoDS import TopoDS

from .developable_quality import gaussian_bound
from .developable_unfold import ruled_plane
from .planar_profiles import faces_from_wires


def _map(face):
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if face.geom_type == bd.GeomType.PLANE:
        return lambda uv: uv
    if face.geom_type == bd.GeomType.CYLINDER:
        radius = adaptor.Cylinder().Radius()
        return lambda uv: uv * [radius, 1.0]
    if face.geom_type == bd.GeomType.CONE:
        cone = adaptor.Cone()
        slope = sin(cone.SemiAngle())
        if abs(slope) < 1e-10:
            raise ValueError("锥面半角过小，无法稳定确定展开中心。")

        def sector(uv):
            radius = cone.RefRadius() / slope + uv[:, 1]
            angle = slope * uv[:, 0]
            return radius[:, None] * np.column_stack((np.cos(angle), np.sin(angle)))

        return sector
    surface = BRep_Tool.Surface_s(face.wrapped)
    if face.geom_type != bd.GeomType.BSPLINE or not isinstance(
        surface, Geom_BSplineSurface
    ):
        raise ValueError("所选面需要平面、圆柱面、圆锥面或可验证的直纹 B 样条面。")
    surface = surface.Copy()
    swap = surface.NbUPoles() != 2 and surface.NbVPoles() == 2
    if swap:
        surface.ExchangeUV()
    if surface.NbUPoles() != 2 or surface.IsURational() or surface.IsVRational():
        raise ValueError("无法验证所选 B 样条面的直纹可展性。")
    bounds = BRepTools.UVBounds_s(face.wrapped)
    u0, u1, v0, v1 = (*bounds[2:], *bounds[:2]) if swap else bounds
    surface.Segment(u0, u1, v0, v1)
    # Renormalize each whole knot sequence together to preserve its order.
    for knots, update, lo, hi in (
        (surface.UKnots(), surface.SetUKnots, u0, u1),
        (surface.VKnots(), surface.SetVKnots, v0, v1),
    ):
        for i in range(knots.Lower(), knots.Upper() + 1):
            knots.SetValue(i, (knots.Value(i) - lo) / (hi - lo))
        update(knots)
    gaussian_bound(bd.Face(BRepBuilderAPI_MakeFace(surface, 1e-7).Face()), 1e-9)
    rails, _ = ruled_plane(surface)

    def ruled(uv):
        normalized = np.clip(
            ((uv[:, ::-1] if swap else uv) - [u0, v0]) / [u1 - u0, v1 - v0], 0, 1
        )
        ends = rails(normalized[:, 1])
        return ends[:, 0] + normalized[:, :1] * (ends[:, 1] - ends[:, 0])

    return ruled


def _loop(wire, face, develop, tolerance):
    paths, maximum, perimeter = [], 0.0, 0.0
    explorer = BRepTools_WireExplorer(wire.wrapped, face.wrapped)
    edge_count = len(wire.edges())
    while explorer.More():
        edge = explorer.Current()
        if BRep_Tool.IsClosed_s(edge, face.wrapped):
            raise ValueError("所选面跨越闭合接缝，请先沿指定母线切开。")
        spatial = BRepAdaptor_Curve(edge, face.wrapped)
        uv = BRepAdaptor_Curve2d(edge, face.wrapped)
        first, last = uv.FirstParameter(), uv.LastParameter()
        length = GCPnts_AbscissaPoint.Length_s(spatial, first, last, 1e-9)
        if length <= 1e-8:
            raise ValueError("修剪边存在退化顶点，请检查锥尖或修复源面。")
        for n in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096):
            grid = np.linspace(first, last, n + 1)
            points = develop(np.array([uv.Value(float(t)).Coord() for t in grid]))
            chords = np.linalg.norm(np.diff(points, axis=0), axis=1)
            if abs(length - sum(chords)) > tolerance / edge_count:
                continue
            arcs = np.array(
                [
                    GCPnts_AbscissaPoint.Length_s(spatial, a, b, 1e-10)
                    for a, b in pairwise(grid)
                ]
            )
            # The developed curve lies inside the ellipse having its chord ends as foci.
            arcs += 1e-10 * np.maximum(1, arcs)
            if np.any(chords - arcs > 1e-7):
                continue
            bound = 0.5 * sqrt(
                max(0.0, float(np.max((arcs - chords) * (arcs + chords))))
            )
            if bound <= tolerance:
                break
        else:
            raise ValueError("修剪切边未达到轮廓公差，请检查面质量或调整公差。")
        maximum = max(maximum, bound)
        perimeter += length
        paths.append(points[::-1] if edge.Orientation() == TopAbs_REVERSED else points)
        explorer.Next()
    if not paths or len(paths) != edge_count:
        raise ValueError("无法按连接次序遍历所选面的整条修剪边界。")
    joins = [
        np.linalg.norm(path[-1] - following[0])
        for path, following in zip(paths, paths[1:] + paths[:1])
    ]
    if max(joins) > min(tolerance / (4 * edge_count), 1e-5):
        raise ValueError("展开后的切边不能闭合，请检查接缝和修剪边。")
    polygon = np.concatenate([path[:-1] for path in paths])
    cut_length = float(
        np.linalg.norm(polygon - np.roll(polygon, 1, axis=0), axis=1).sum()
    )
    if (
        len(polygon) < 3
        or abs(perimeter - cut_length) > tolerance
        or maximum + max(joins) > tolerance
    ):
        raise ValueError("展开后的修剪环未满足闭合或长度公差。")
    return polygon, perimeter, cut_length, maximum + max(joins)


def cut_pattern(face, tolerance):
    face = bd.Face(TopoDS.Face(face.wrapped.Oriented(TopAbs_FORWARD)))
    develop = _map(face)
    loops = [
        _loop(wire, face, develop, tolerance)
        for wire in (face.outer_wire(), *face.inner_wires())
    ]
    offset = loops[0][0].min(axis=0)
    contours = [points - offset for points, *_ in loops]
    for i, points in enumerate(contours):
        following = np.roll(points, -1, axis=0)
        signed_area = np.sum(
            points[:, 0] * following[:, 1] - points[:, 1] * following[:, 0]
        )
        if (signed_area > 0) != (i == 0):
            contours[i] = points[::-1]
    wires = [
        bd.Wire.make_polygon([(*p, 0) for p in points], close=True)
        for points in contours
    ]
    try:
        (blank,) = faces_from_wires(wires)
        if len(blank.inner_wires()) != len(wires) - 1 or not blank.is_valid:
            raise ValueError()
    except (ValueError, RuntimeError) as error:
        raise ValueError("展开后的外边与孔边相交、重叠或发生嵌套。") from error
    perimeters = [item[1] for item in loops]
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, properties, 1e-10)
    area = properties.Mass()
    if abs(blank.area - area) > tolerance * sum(perimeters):
        raise ValueError("修剪板的展开净面积与空间面面积不符。")
    return {
        "length": float(contours[0][:, 0].max()),
        "width": float(contours[0][:, 1].max()),
        "outline": contours[0].tolist(),
        "inner_contours": [p.tolist() for p in contours[1:]],
        "holes": [],
        "bends": [],
        "rulings": [],
        "surface_area_mm2": area,
        "cut_area_mm2": blank.area,
        "tolerance_mm": tolerance,
        "contour_lengths_mm": perimeters,
        "cut_contour_lengths_mm": [item[2] for item in loops],
        "max_contour_error_mm": max(abs(item[1] - item[2]) for item in loops),
        "max_chord_bound_mm": max(item[3] for item in loops),
    }
