"""Control-point, guide-driven, and law-driven surface construction."""

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BezierSurface, Geom_BSplineCurve, Geom_BSplineSurface
from OCP.Geom2d import Geom2d_BezierCurve, Geom2d_BSplineCurve, Geom2d_Line, Geom2d_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from OCP.Law import Law_BSpFunc, Law_BSpline, Law_Linear
from OCP.TopAbs import TopAbs_FORWARD
from OCP.TopLoc import TopLoc_Location
from OCP.collections import Array1_double, Array1_gp_Pnt, Array1_gp_Pnt2d, Array1_int, Array2_double, Array2_gp_Pnt
from OCP.gp import gp_Dir, gp_Pnt, gp_Pnt2d, gp_Vec, gp_Vec2d
from scipy.interpolate import make_interp_spline

from .parameters import SCALAR
from .surface_spline import _array


def _uniform_knots(count, degree, periodic=False):
    if periodic:
        return tuple(index / count for index in range(count + 1)), (1,) * (count + 1)
    spans = count - degree
    return tuple(index / spans for index in range(spans + 1)), (degree + 1, *(1 for _ in range(spans - 1)), degree + 1)


def control_curve(feature, points):
    if feature.closed and bd.Vector(points[0]) != bd.Vector(points[-1]):
        raise ValueError("闭合控制点曲线需要首尾控制点重合。")
    if feature.curve_type == "bezier":
        if len(points) > 26:
            raise ValueError("Bézier 曲线最多支持 26 个控制点。可用多段 NURBS 表示更长的曲线。")
        return bd.Wire(bd.Edge.make_bezier(*points, weights=feature.weights))
    degree = feature.degree or min(3, len(points) - 1)
    knots, multiplicities = _uniform_knots(len(points), degree)
    curve = Geom_BSplineCurve(_array(Array1_gp_Pnt, [gp_Pnt(*point) for point in points]),
                              _array(Array1_double, feature.weights or (1.0,) * len(points)),
                              _array(Array1_double, knots), _array(Array1_int, multiplicities), degree, False)
    return bd.Wire(bd.Edge(BRepBuilderAPI_MakeEdge(curve).Edge()))


def tensor_face(rows, u, v, weights=None, periodic=(False, False)):
    row_count, column_count = len(rows), len(rows[0])
    poles = Array2_gp_Pnt(1, row_count, 1, column_count)
    rational = Array2_double(1, row_count, 1, column_count)
    for i, row in enumerate(rows, 1):
        for j, point in enumerate(row, 1):
            poles.SetValue(i, j, gp_Pnt(*map(float, point)))
            rational.SetValue(i, j, weights[i - 1][j - 1] if weights is not None else 1)
    uk, um, ud = u
    vk, vm, vd = v
    surface = Geom_BSplineSurface(poles, rational, _array(Array1_double, uk), _array(Array1_double, vk),
                                  _array(Array1_int, um), _array(Array1_int, vm), ud, vd, *periodic)
    return bd.Face(BRepBuilderAPI_MakeFace(surface, 1e-7).Face())


def control_surface(feature, dim):
    poles = [[tuple(map(dim, item)) for item in row] for row in feature.poles]
    u = (*_uniform_knots(len(poles), feature.degrees[0], feature.periodic[0]), feature.degrees[0])
    v = (*_uniform_knots(len(poles[0]), feature.degrees[1], feature.periodic[1]), feature.degrees[1])
    return tensor_face(poles, u, v, feature.weights, feature.periodic)


def move_control_point(surface, feature, dim):
    faces = surface.faces()
    if len(faces) != 1:
        raise ValueError("移动控制点需要单张曲面。")
    face = faces[0]
    geometry = BRep_Tool.Surface_s(face.wrapped)
    if face.geom_type not in {bd.GeomType.BSPLINE, bd.GeomType.BEZIER}:
        raise ValueError("该面为解析曲面，缺少可直接移动的样条控制点。")
    if any(abs(a - b) > 1e-7 for a, b in zip(geometry.Bounds(), BRepTools.UVBounds_s(face.wrapped))) or face.inner_wires():
        raise ValueError("移动控制点需要完整的参数边界。请先撤去修剪。")
    whole = BRepBuilderAPI_MakeFace(geometry, 1e-7).Face()
    if abs(bd.Face(whole).area - face.area) > max(1e-7, face.area * 1e-8):
        raise ValueError("移动控制点前需要恢复不规则修剪边界。")
    edited = geometry.Copy() if isinstance(geometry, Geom_BSplineSurface) else GeomConvert.SurfaceToBSplineSurface_s(geometry)
    if feature.u > edited.NbUPoles() or feature.v > edited.NbVPoles():
        raise ValueError(f"控制网尺寸为 {edited.NbUPoles()} × {edited.NbVPoles()}，请修改控制点编号。")
    point = edited.Pole(feature.u, feature.v).Translated(gp_Vec(*map(dim, feature.displacement)))
    edited.SetPole(feature.u, feature.v, point)
    result = BRepBuilderAPI_MakeFace(edited, 1e-7).Face()
    result.Orientation(face.wrapped.Orientation())
    return bd.Face(result)


def _remap_pcurve(curve, interval, scale, shift):
    if scale == (1.0, 1.0):
        return curve.Translated(gp_Vec2d(*shift))
    if isinstance(curve, Geom2d_TrimmedCurve):
        curve = curve.BasisCurve()

    def point(source):
        return gp_Pnt2d(source.X() * scale[0] + shift[0], source.Y() * scale[1] + shift[1])

    if isinstance(curve, Geom2d_Line):
        poles = _array(Array1_gp_Pnt2d, [point(curve.Value(value)) for value in interval])
        return Geom2d_BSplineCurve(poles, _array(Array1_double, interval), _array(Array1_int, (2, 2)), 1)
    if isinstance(curve, (Geom2d_BSplineCurve, Geom2d_BezierCurve)):
        result = curve.Copy()
        for index in range(1, result.NbPoles() + 1):
            result.SetPole(index, point(curve.Pole(index)))
        return result
    raise ValueError("该修剪曲线无法在当前 UV 缩放下精确保留。请保留原参数比例或只细化控制网。")


def reparameterize(face, feature):
    copy = bd.Face.cast(BRepBuilderAPI_Copy(face.wrapped, False, False).Shape())
    working = bd.Face.cast(copy.wrapped.Oriented(TopAbs_FORWARD))
    location = TopLoc_Location()
    geometry = BRep_Tool.Surface_s(working.wrapped, location)
    if isinstance(geometry, Geom_BezierSurface):
        surface = GeomConvert.SurfaceToBSplineSurface_s(geometry)
    elif isinstance(geometry, Geom_BSplineSurface):
        surface = geometry.Copy()
    else:
        raise ValueError("曲面重参数化需要 Bézier 或 B 样条支撑面。")

    degrees = (feature.u_degree or surface.UDegree(), feature.v_degree or surface.VDegree())
    if degrees[0] < surface.UDegree() or degrees[1] < surface.VDegree():
        raise ValueError("精确细化可提升次数。降低次数需要指定几何逼近公差。")
    surface.IncreaseDegree(*degrees)
    u0, u1, v0, v1 = surface.Bounds()
    for knots, start, end, insert in ((feature.u_knots, u0, u1, surface.InsertUKnot),
                                      (feature.v_knots, v0, v1, surface.InsertVKnot)):
        for fraction in knots:
            insert(start + fraction * (end - start), 1, 1e-12, False)
    scale, shift = (1.0, 1.0), (0.0, 0.0)
    if feature.bounds:
        a, b, c, d = feature.bounds
        scale = ((b - a) / (u1 - u0), (d - c) / (v1 - v0))
        shift = (a - scale[0] * u0, c - scale[1] * v0)
        surface.SetUKnots(_array(Array1_double, [surface.UKnot(i) * scale[0] + shift[0] for i in range(1, surface.NbUKnots() + 1)]))
        surface.SetVKnots(_array(Array1_double, [surface.VKnot(i) * scale[1] + shift[1] for i in range(1, surface.NbVKnots() + 1)]))

    trims = []
    for item in working.edges():
        edge = bd.Edge.cast(item.wrapped.Oriented(TopAbs_FORWARD)).wrapped
        interval = BRep_Tool.Range_s(edge, working.wrapped)
        sides = (edge, bd.Edge.cast(edge.Reversed()).wrapped) if BRep_Tool.IsClosed_s(edge, working.wrapped) else (edge,)
        curves = [BRep_Tool.CurveOnSurface_s(side, working.wrapped, *interval) for side in sides]
        if any(curve is None for curve in curves):
            raise ValueError("保留修剪边界需要完整的参数域曲线。")
        if scale != (1.0, 1.0) or shift != (0.0, 0.0):
            curves = [_remap_pcurve(curve, interval, scale, shift) for curve in curves]
        trims.append((edge, curves, interval))

    builder = BRep_Builder()
    builder.UpdateFace(working.wrapped, surface, location, BRep_Tool.Tolerance_s(working.wrapped))
    for edge, curves, interval in trims:
        builder.UpdateEdge(edge, *curves, working.wrapped, BRep_Tool.Tolerance_s(edge))
        builder.Range(edge, working.wrapped, *interval)
    if not copy.is_valid:
        raise ValueError("重参数化后修剪边界校验失败。请检查参数范围和源曲面的质量。")
    return copy


def _located(guides, section, tolerance):
    ends = (section.position_at(0), section.position_at(1))
    matches = []
    for reverse in (False, True):
        ends_in_order = ends[::-1] if reverse else ends
        projected = [guide.distance_to_with_closest_points(bd.Vertex(*point)) for guide, point in zip(guides, ends_in_order)]
        if all(gap <= tolerance for gap, _, _ in projected):
            matches.append((reverse, [guide.param_at_point(on_guide) for guide, (_, on_guide, _) in zip(guides, projected)]))
    if len(matches) != 1:
        raise ValueError("每个开口截面的两端必须唯一对应两条导轨。请检查缺失交点或重复配对。")
    return matches[0]


def _spline_description(spline):
    knots, multiplicities = np.unique(spline.t, return_counts=True)
    return knots, multiplicities, spline.k


def guided_loft(sections, guides, tolerance):
    if any(wire.is_closed for wire in (*sections, *guides)):
        raise ValueError("双导轨放样需要开口截面和导轨。")
    directions, parameters = zip(*(_located(guides, section, tolerance) for section in sections))
    rail_a, rail_b = np.asarray(parameters).T
    for values in (rail_a, rail_b):
        differences = np.diff(values)
        if not (all(differences > 1e-7) or all(differences < -1e-7)):
            raise ValueError("截面在导轨上的交点必须按顺序排列。")
    stations = np.linspace(0, 1, len(sections))
    for count in (17, 33, 65):
        across = np.linspace(0, 1, count)
        along = np.unique(np.concatenate([stations, across]))
        profiles = [[tuple(wire.position_at(1 - u if reverse else u)) for wire, reverse in zip(sections, directions)]
                    for u in across]
        loft = make_interp_spline(stations, profiles, k=min(3, len(sections) - 1), axis=1)(along)
        for index, (guide, values) in enumerate(zip(guides, (rail_a, rail_b))):
            rail = np.asarray([tuple(guide.position_at(value)) for value in np.interp(along, stations, values)])
            boundary = 0 if index == 0 else -1
            weights = 1 - across if index == 0 else across
            loft += weights[:, None, None] * (rail - loft[boundary])[None, :, :]
        first = make_interp_spline(across, loft, axis=0)
        second = make_interp_spline(along, first.c, axis=1)
        face = tensor_face(np.moveaxis(second.c, 0, 1), _spline_description(first), _spline_description(second))
        if not face.is_valid:
            continue
        sources = [(section, 0, 1) for section in sections] + [(guide, values[0], values[-1]) for guide, values in zip(guides, (rail_a, rail_b))]
        if all(face.distance_to(wire.position_at(fraction)) <= tolerance for wire, start, stop in sources
               for fraction in np.linspace(start, stop, 33)):
            return face
    raise ValueError("放样未在设置的偏差内通过截面和导轨。请检查交点附近的曲率或增加容差。")


def _guided_sweep(section, spine, guide, tolerance=0.01):
    if any(item.is_closed for item in (section, spine, guide)):
        raise ValueError("导轨扫掠需要开口的截面和导轨。")
    reverse, parameters = _located((spine, guide), section, tolerance)
    if any(min(value, 1 - value) * item.length > tolerance for value, item in zip(parameters, (spine, guide))):
        raise ValueError("截面端点须在两条扫掠导轨的起始端。")
    spine_reverse, guide_reverse = [value > 0.5 for value in parameters]

    def frame(station):
        t = 1 - station if spine_reverse else station
        origin = spine.position_at(t)
        tangent = spine.tangent_at(t).normalized() * (-1 if spine_reverse else 1)
        span = guide.position_at(1 - station if guide_reverse else station) - origin
        length = span.length
        if length <= tolerance or abs(span.dot(tangent)) > min(tolerance, length * 0.01):
            raise ValueError("对应的两点须在路径的同一法平面内，且两条导轨不能相交。")
        along = (span - tangent * span.dot(tangent)).normalized()
        return origin, along, tangent.cross(along), tangent, length

    origin, along, cross, tangent, width = frame(0)
    for count in (17, 33, 65):
        stations = np.linspace(0, 1, count)
        profile = [section.position_at(1 - k if reverse else k) - origin for k in stations]
        coordinates = [(delta.dot(along), delta.dot(cross), delta.dot(tangent)) for delta in profile]
        if any(abs(c) > tolerance for _, _, c in coordinates):
            raise ValueError("扫掠截面必须位于路径起点的法平面内。")
        rows = []
        for station in stations:
            base, direction, perpendicular, _, span = frame(station)
            rows.append([tuple(base + (direction * a + perpendicular * b) * (span / width)) for a, b, _ in coordinates])
        first = make_interp_spline(stations, np.asarray(rows), axis=0)
        second = make_interp_spline(stations, first.c, axis=1)
        face = tensor_face(np.moveaxis(second.c, 0, 1), _spline_description(first), _spline_description(second))
        if face.is_valid and all(face.distance_to(item.position_at(fraction)) <= tolerance
                                 for item in (spine, guide) for fraction in np.linspace(0, 1, 33)):
            return face
    raise ValueError("扫掠结果未在允许偏差内通过两条导轨。")


def sweep(section, spine, feature, wire, dim):
    if feature.frame == "corrected" and feature.guide is None and feature.scale is None and not feature.scale_stations:
        return bd.Shell.sweep(section, spine, transition=bd.Transition.ROUND)
    if feature.guide:
        return _guided_sweep(section, spine, wire(feature.guide))
    tool = BRepOffsetAPI_MakePipeShell(spine.wrapped)
    if feature.frame == "binormal":
        direction = bd.Vector(*(dim(value, SCALAR) for value in feature.binormal))
        if direction.length <= 1e-9:
            raise ValueError("固定副法向需要非零方向。")
        tool.SetMode(gp_Dir(*tuple(direction)))
    else:
        tool.SetMode(feature.frame == "frenet")
    if feature.scale_stations:
        stations = feature.scale_stations
        # A cubic smoothstep spans each pair of stations, bounded by its two positive scale values.
        poles = [stations[0].scale]
        for start, finish in zip(stations, stations[1:]):
            poles.extend([start.scale, finish.scale, finish.scale])
        knots = [entry.fraction * spine.length for entry in stations]
        multiplicities = [4, *([3] * (len(knots) - 2)), 4]
        spline = Law_BSpline(_array(Array1_double, poles), _array(Array1_double, knots), _array(Array1_int, multiplicities), 3)
        tool.SetLaw(section.wrapped, Law_BSpFunc(spline, 0, spine.length))
    elif feature.scale is not None:
        law = Law_Linear()
        law.Set(0, feature.scale[0], spine.length, feature.scale[1])
        tool.SetLaw(section.wrapped, law)
    else:
        tool.Add(section.wrapped)
    tool.Build()
    if not tool.IsDone():
        raise ValueError("扫掠无法保持指定截面、方向或比例规律。")
    return bd.Shape.cast(tool.Shape())
