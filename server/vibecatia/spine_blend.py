"""Build a ruled blend from the actual intersections of two limits with spine-normal planes."""

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_Plane, Geom_TrimmedCurve
from OCP.GeomAPI import GeomAPI_IntCS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from scipy.interpolate import make_interp_spline

from . import inspection_model
from .surface_parameters import _spline_description, tensor_face


def spine_edge(shapes, feature, boundaries):
    if feature.spine.use == "curve":
        source = shapes[feature.spine.source]
        edges = source.edges()
        if len(edges) != 1 or source.faces():
            raise ValueError("请选择单条连续的脊线曲线。")
        return edges[0]
    return boundaries[0 if feature.spine.use == "first" else 1][0]


def _limit_curve(edge):
    adaptor = edge.geom_adaptor()
    return Geom_TrimmedCurve(
        BRep_Tool.Curve_s(edge.wrapped, 0.0, 0.0), adaptor.FirstParameter(), adaptor.LastParameter()
    )


def _plane_hits(rail, plane, origin, normal, tol):
    intersections = GeomAPI_IntCS(rail, plane)
    if not intersections.IsDone() or intersections.NbSegments():
        raise ValueError("脊线法平面与边界相切或重合，请更换脊线。")
    points = [bd.Vector(intersections.Point(i)) for i in range(1, intersections.NbPoints() + 1)]
    # Curve/surface intersection may omit a trimmed endpoint that is already on the plane.
    for end in (rail.FirstParameter(), rail.LastParameter()):
        point = bd.Vector(rail.Value(end))
        if abs((point - origin).dot(normal)) <= 1e-8:
            points.append(point)
    distinct = []
    for point in points:
        if all((point - existing).length > min(tol, 1e-6) for existing in distinct):
            distinct.append(point)
    return distinct


def _intersect(rail, plane, origin, normal, tol):
    distinct = _plane_hits(rail, plane, origin, normal, tol)
    if len(distinct) != 1:
        raise ValueError(f"脊线法平面与边界有 {len(distinct)} 个交点，请选择能唯一配对两条边的脊线。")
    return distinct[0]


def seam_measurements(feature, stations):
    picks = feature.closing_points
    if not picks or not picks.plane_anchor:
        return {}
    section = stations[0]["section_mm"]
    return {"seam_offsets_mm": [(bd.Vector(p)-bd.Vector(q)).length for p, q in
                                ((picks.first, section[0]), (picks.second, section[-1]))]}


def continuity_request(feature, levels=None):
    if levels is None:
        levels = (feature.first.continuity, feature.second.continuity)
    return inspection_model.SurfaceContinuity(
        first=feature.id,
        position_tolerance=feature.position_tolerance,
        angle_tolerance=feature.angle_tolerance,
        curvature_tolerance=feature.curvature_tolerance,
        curvature_gradient_tolerance=feature.curvature_gradient_tolerance
        if "g3" in levels
        else None,
    )


def build(shapes, feature, boundaries):
    from .surface_editing import _rail_sampler

    guide = spine_edge(shapes, feature, boundaries)
    edges = [edge for edge, _ in boundaries]
    if guide.is_closed and all(edge.is_closed for edge in edges):
        from .closed_spine import build_closed

        return build_closed(guide, boundaries, feature)
    if guide.is_closed or any(edge.is_closed for edge in edges):
        raise ValueError("脊线与两条边界的开闭状态须一致。")
    if feature.closing_points:
        raise ValueError("开放脊线配对没有闭合起缝点。")
    rail_curves = [_limit_curve(edge) for edge in edges]
    sample = _rail_sampler(guide, "g1", True)
    tol = feature.position_tolerance
    cache = {}

    def station(t):
        if t not in cache:
            origin, tangent = sample(t)
            normal = tangent.normalized()
            plane = Geom_Plane(gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
            ends = [
                origin if edge.is_same(guide) else _intersect(rail, plane, origin, normal, tol)
                for edge, rail in zip(edges, rail_curves)
            ]
            if (ends[1] - ends[0]).length <= tol:
                raise ValueError("脊线配对的截面跨度过小。")
            cache[t] = [tuple(p) for p in ends]
        return cache[t]

    ends = np.asarray([station(0.0), station(1.0)])
    orientations = []
    for i, edge in enumerate(edges):
        expected = np.array([tuple(edge.position_at(t)) for t in (0, 1)])
        errors = [
            np.max(np.linalg.norm(ends[:, i] - order, axis=1)) for order in (expected, expected[::-1])
        ]
        if min(errors) > tol:
            raise ValueError("脊线首末法平面未覆盖整条边界，请将脊线对齐到两侧端部。")
        orientations.append(int(np.argmin(errors)))
    if feature.reverse_second is not None and feature.reverse_second != (
        orientations[0] != orientations[1]
    ):
        raise ValueError("第二边方向与脊线法平面确定的配对方向冲突。")
    return ruled_patch(station, 0.0, 1.0, boundaries, (feature.first.continuity, feature.second.continuity), feature)


def ruled_patch(station, start, stop, boundaries, levels, feature):
    from .surface_editing import _meets, _profile_report

    tol = feature.position_tolerance
    request = continuity_request(feature, levels)
    for count in (17, 33, 65, 129):
        fractions = np.linspace(start, stop, count)
        sections = np.asarray([station(t) for t in fractions])
        spline = make_interp_spline(fractions, sections, k=5)
        between = (fractions[:-1] + fractions[1:]) / 2
        if np.max(np.linalg.norm(spline(between) - np.array([station(t) for t in between]), axis=2)) > tol:
            continue
        patch = tensor_face(
            np.moveaxis(spline.c, 0, 1), ((0.0, 1.0), (2, 2), 1), _spline_description(spline)
        )
        if patch.is_valid and all(
            _meets(_profile_report(edge, support or patch, patch, request), level, request)
            for (edge, support), level in zip(boundaries, levels)
        ):
            return patch
    raise ValueError("脊线直纹桥接未达到指定的边界连续性或法平面精度，请调整支撑条件或脊线。")


def report(shapes, feature, face):
    from .surface_editing import _rail_sampler, one_edge

    boundaries = [one_edge(shapes, b) for b in (feature.first, feature.second)]
    guide = spine_edge(shapes, feature, boundaries)
    sample = _rail_sampler(guide, "g1", True)
    surface = BRep_Tool.Surface_s(face.wrapped)
    start = 0.0
    if guide.is_closed:
        from .closed_spine import guide_start

        start = guide_start(guide, feature, boundaries)
    stations = []
    for t in (0.0, 0.25, 0.5, 0.75) if guide.is_closed else (0.0, 0.25, 0.5, 0.75, 1.0):
        point, tangent = sample((start + t) % 1 if guide.is_closed else t)
        normal = tangent.normalized()
        section = [surface.Value(u, t).Coord() for u in np.linspace(0, 1, 17)]
        residual = max(abs((bd.Vector(p) - point).dot(normal)) for p in section)
        stations.append(
            {
                "spine_ratio": t,
                "spine_point_mm": tuple(point),
                "normal": tuple(normal),
                "section_mm": section,
                "plane_error_mm": residual,
            }
        )
    return {"mode": "spine", "stations": stations, **seam_measurements(feature, stations), **({"periodic": True} if guide.is_closed else {})}
