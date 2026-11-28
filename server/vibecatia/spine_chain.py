"""Ruled bridge over open, segmented boundaries cut by a guide's normal planes."""

import itertools

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_Plane
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from .blend_chain import Chain
from .model import BlendBoundary
from .spine_blend import _limit_curve, _plane_hits, ruled_patch, seam_measurements
from .surface_editing import _edge_fraction
from .surface_quality import sewn_shell


def _distinct(values, tolerance):
    result = []
    for v in sorted(values):
        if not result or v - result[-1] > tolerance:
            result.append(v)
    return result


def _frame(guide, ratio):
    segment, lo, hi = guide.at(ratio)
    local = float(np.clip((ratio - lo) / (hi - lo), 0, 1))
    point, tangent = segment.sample(1 - local if segment.reversed else local)
    tangent = -tangent if segment.reversed else tangent
    if tangent.length < 1e-12:
        raise ValueError("脊线在截面处没有唯一的切向。")
    return point, tangent.normalized()


def _rails_and_guide(shapes, feature):
    tol = feature.position_tolerance
    rails = [
        Chain(shapes, [head, *tail], tol)
        for head, tail in (
            (feature.first, feature.first_chain),
            (feature.second, feature.second_chain),
        )
    ]
    if feature.spine.use == "curve":
        source = feature.spine.source
        if shapes[source].faces() or len(shapes[source].edges()) != 1:
            raise ValueError("独立脊线须为单条连续曲线。")
        guide = Chain(shapes, [BlendBoundary(source=source)], tol)
    else:
        guide = rails[0 if feature.spine.use == "first" else 1]
    if any(rail.closed != guide.closed for rail in rails):
        raise ValueError("脊线与两条边链的开闭状态须一致。")
    if feature.closing_points and not guide.closed:
        raise ValueError("开放脊线配对没有闭合起缝点。")
    following = guide.segments[1:] + (guide.segments[:1] if guide.closed else [])
    for left, right in zip(guide.segments, following):
        end = left.sample(0 if left.reversed else 1)[1].normalized() * (
            -1 if left.reversed else 1
        )
        start = right.sample(1 if right.reversed else 0)[1].normalized() * (
            -1 if right.reversed else 1
        )
        if (end - start).length > 1e-7:
            raise ValueError(
                "作为脊线的边链须在接头具有同一切向，请指定一条光顺的独立脊线。"
            )
    return rails, guide


def projection_stations(guide, point, tol):
    """Collect every orthogonal foot that can put this joint on a section plane."""
    candidates = []
    for i, segment in enumerate(guide.segments):
        curve = _limit_curve(segment.edge)
        projection = GeomAPI_ProjectPointOnCurve(gp_Pnt(*point), curve)
        feet = [
            bd.Vector(projection.Point(j)) for j in range(1, projection.NbPoints() + 1)
        ]
        feet.extend([segment.point(0), segment.point(1)])
        lo, hi = (guide.stops[i - 1] if i else 0), guide.stops[i]
        for foot in feet:
            raw = _edge_fraction(segment.edge, foot, tol)
            if raw is None:
                continue
            s = lo + (hi - lo) * (1 - raw if segment.reversed else raw)
            origin, normal = _frame(guide, s)
            if abs((point - origin).dot(normal)) <= min(tol, 1e-6):
                candidates.append(s)
    return _distinct([s % 1 if guide.closed else s for s in candidates], 1e-8)


def _project_joint(guide, point, tol):
    distinct = projection_stations(guide, point, tol)
    if len(distinct) != 1:
        raise ValueError("边链接头须落在唯一的脊线法平面上，请检查脊线覆盖范围与回折。")
    return distinct[0]


def _section(guide, profiles, tol, ratio):
    origin, normal = _frame(guide, ratio)
    plane = Geom_Plane(gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
    ends = []
    for curves in profiles:
        hits = []
        for curve in curves:
            for p in _plane_hits(curve, plane, origin, normal, tol):
                if all((p - q).length > min(tol, 1e-6) for q in hits):
                    hits.append(p)
        if len(hits) != 1:
            raise ValueError(
                f"脊线法平面与复合边链有 {len(hits)} 个交点，无法唯一配对。"
            )
        ends.append(hits[0])
    if (ends[0] - ends[1]).length <= tol:
        raise ValueError("脊线截面的两条边界相交。")
    return ends


def build(shapes, feature):
    rails, guide = _rails_and_guide(shapes, feature)
    if guide.closed:
        from .periodic_spine_chain import build_circuit
        return build_circuit(rails, guide, feature)
    tol = feature.position_tolerance
    breaks = [0.0, 1.0, *guide.interior_joints()]
    spans = []
    orientations = []
    for rail in rails:
        joints = [_project_joint(guide, s.point(0), tol) for s in rail.segments]
        joints.append(_project_joint(guide, rail.segments[-1].point(1), tol))
        delta = np.diff(joints)
        if min(joints[0], joints[-1]) > 1e-8 or max(joints[0], joints[-1]) < 1 - 1e-8:
            raise ValueError("首末法平面需要同时覆盖两侧边链的端部。")
        if not (min(delta) > 1e-9 or max(delta) < -1e-9):
            raise ValueError("边链在脊线上回折或相邻接头重合。")
        orientations.append(joints[0] > joints[-1])
        breaks.extend(joints[1:-1])
        spans.append(
            [
                (min(a, b), max(a, b), seg)
                for seg, a, b in zip(rail.segments, joints, joints[1:])
            ]
        )
    if feature.reverse_second is not None and feature.reverse_second != (
        orientations[0] != orientations[1]
    ):
        raise ValueError("第二边方向与脊线法平面确定的配对方向冲突。")
    profiles = [
        [_limit_curve(segment.edge) for segment in rail.segments] for rail in rails
    ]
    cache = {}

    def station(ratio):
        if ratio not in cache:
            cache[ratio] = [tuple(p) for p in _section(guide, profiles, tol, ratio)]
        return cache[ratio]

    patches = []
    knots = _distinct(breaks, 1e-9)
    for start, stop in itertools.pairwise(knots):
        mid = (start + stop) / 2
        segs = [next(seg for lo, hi, seg in side if lo < mid < hi) for side in spans]
        local_edges = []
        for i, seg in enumerate(segs):
            bounds = [
                _edge_fraction(seg.edge, station(t)[i], tol) for t in (start, stop)
            ]
            if None in bounds:
                raise ValueError("截面交点偏离当前支撑段。")
            bounds = [1 - x if seg.reversed else x for x in bounds]
            local_edges.append((seg.portion(*sorted(bounds)), seg.support))
        levels = [segment.level for segment in segs]
        patches.append(ruled_patch(station, start, stop, local_edges, levels, feature))
    return sewn_shell(patches, tol)


def report(shapes, feature, shell):
    rails, guide = _rails_and_guide(shapes, feature)
    start = 0.0
    if guide.closed:
        from .periodic_spine_chain import start_station
        start = start_station(rails, guide, feature)
    surfaces = sorted(
        (BRep_Tool.Surface_s(f.wrapped) for f in shell.faces()),
        key=lambda s: s.Bounds()[2],
    )
    ranges = [s.Bounds()[2:] for s in surfaces]
    stations = []
    for t in _distinct(
        [0.0, 0.25, 0.5, 0.75, 1.0, *(v for pair in ranges for v in pair)], 1e-10
    ):
        if guide.closed and abs(t - 1.0) < 1e-10:
            continue
        surface = next(
            s for s in surfaces if s.Bounds()[2] - 1e-10 <= t <= s.Bounds()[3] + 1e-10
        )
        point, normal = _frame(guide, start + t)
        section = [surface.Value(u, t).Coord() for u in np.linspace(0, 1, 17)]
        error = max(abs((bd.Vector(p) - point).dot(normal)) for p in section)
        stations.append(
            {
                "spine_ratio": t,
                "spine_point_mm": tuple(point),
                "normal": tuple(normal),
                "section_mm": section,
                "plane_error_mm": error,
            }
        )
    return {"mode": "spine", "patch_ranges": ranges, "stations": stations, **seam_measurements(feature, stations), **({"periodic": True} if guide.closed else {})}
