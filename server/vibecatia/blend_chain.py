"""Bridge ordered edge chains while retaining the support face of each segment."""

from bisect import bisect_left
from dataclasses import dataclass

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.gp import gp_Vec, gp_Pnt
from scipy.optimize import brentq

from .inspection_model import SurfaceContinuity
from .surface_editing import (
    _check_periodic_span,
    _coupling_map,
    _edge_fraction,
    _loop_direction,
    _validate_seam,
    _section_poles,
    _endpoint,
    _meets,
    _patch_from_rows,
    _profile_report,
    _rail_sampler,
    one_edge,
)
from .surface_quality import boundary_length, sewn_shell


@dataclass
class Segment:
    edge: bd.Edge
    support: bd.Face | None
    source: str
    level: str
    length: float
    reversed: bool = False

    def __post_init__(self):
        self.sample = _rail_sampler(self.edge, self.level, True)
        self.geometry = BRep_Tool.Surface_s(self.support.wrapped) if self.support else None

    def point(self, t):
        return self.sample(1 - t if self.reversed else t)[0]

    def jet(self, t, delta, tension):
        p, tangent = self.sample(1 - t if self.reversed else t)
        return _endpoint(
            self.support,
            self.geometry,
            p,
            -tangent if self.reversed else tangent,
            delta,
            self.level,
            tension,
        )

    def portion(self, t0, t1):
        if abs(t0) < 1e-12 and abs(t1 - 1) < 1e-12:
            return self.edge
        adaptor = self.edge.geom_adaptor()
        start, end = adaptor.FirstParameter(), adaptor.LastParameter()

        def parameter(r):
            if self.edge.is_forward == self.reversed:
                r = 1 - r
            if r < 1e-12:
                return start
            if r > 1 - 1e-12:
                return end
            location = GCPnts_AbscissaPoint(1e-10, adaptor, self.length * r, start)
            if not location.IsDone():
                raise ValueError("无法定位边链的分段弧长。")
            return location.Parameter()

        u, v = sorted((parameter(t0), parameter(t1)))
        return bd.Edge(BRepBuilderAPI_MakeEdge(BRep_Tool.Curve_s(self.edge.wrapped, 0.0, 0.0), u, v).Edge())


class Chain:
    def __init__(self, shapes, boundaries, tol):
        self.segments = []
        self.origin = 0.0
        for b in boundaries:
            e, s = one_edge(shapes, b)
            if (e.is_closed and len(boundaries) > 1) or any(e.is_same(part.edge) for part in self.segments):
                raise ValueError(f"边链 {b.source} 含闭边或重复边，请按顺序选择不同的开放段。")
            self.segments.append(Segment(e, s, b.source, b.continuity, boundary_length(e)))
        for n, (previous, following) in enumerate(zip(self.segments, self.segments[1:])):
            available = (0, 1) if n == 0 else (1,)
            matches = [
                (i, j)
                for i in available
                for j in (0, 1)
                if (previous.point(i) - following.point(j)).length <= tol
            ]
            if len(self.segments) == 2 and len(matches) == 2 and len(set(j for _, j in matches)) == 2:
                # Two complementary arcs share both endpoints. Retain the first edge's own direction.
                if all(following.edge.distance_to(previous.point(t)) <= tol for t in (.25, .5, .75)):
                    raise ValueError("两个边链段几何重合，请重新选取轮廓的另一侧。")
                matches = [(i, j) for i, j in matches if i == 1]
            if len(matches) != 1:
                raise ValueError(
                    f"边链 {previous.source} 与 {following.source} 之间需要唯一的相接端点，请调整段顺序或拾取。"
                )
            i, j = matches[0]
            if n == 0:
                previous.reversed = i == 0
            following.reversed = j == 1
        self.closed = (self.segments[0].point(0) - self.segments[-1].point(1)).length <= tol
        joints = [self.segments[0].point(0)]
        for index, segment in enumerate(self.segments):
            end = segment.point(1)
            earlier = joints[1:-1] if self.closed and index == len(self.segments) - 1 else joints[:-1]
            if any((end - prior).length <= tol for prior in earlier):
                raise ValueError(f"边链 {segment.source} 返回先前的接头，无法确定单一的行进路径。")
            joints.append(end)
        self._stations()

    def _stations(self):
        self.stops = np.cumsum([s.length for s in self.segments], dtype=float)
        self.stops /= self.stops[-1]

    def reverse(self):
        self.segments.reverse()
        for seg in self.segments:
            seg.reversed = not seg.reversed
        self.origin = (-self.origin) % 1.0
        self._stations()

    def at(self, ratio):
        raw = (ratio + self.origin) % 1.0 if self.closed else ratio
        i = min(bisect_left(self.stops, raw), len(self.segments) - 1)
        shift = ratio - raw
        return self.segments[i], (self.stops[i - 1] if i else 0.0) + shift, self.stops[i] + shift

    def point(self, t):
        segment, low, high = self.at(t)
        return segment.point((t - low) / (high - low))

    def fraction_at(self, witness, tolerance):
        candidates = []
        for i, segment in enumerate(self.segments):
            local = _edge_fraction(segment.edge, witness, tolerance)
            if local is None:
                continue
            start = self.stops[i - 1] if i else 0.0
            if segment.reversed:
                local = 1.0 - local
            candidates.append((start + (self.stops[i] - start) * local) % 1.0)
        if not candidates:
            raise ValueError("起缝点不在对应的闭合边链上，请在该圈重新拾取。")
        length = sum(seg.length for seg in self.segments)
        if any(abs((r - candidates[0] + .5) % 1.0 - .5) * length > 2*tolerance for r in candidates):
            raise ValueError("起缝点同时命中不同的边链位置，请避开交叉处重新拾取。")
        return candidates[0]

    def seam_at(self, witness, tolerance):
        self.origin = self.fraction_at(witness, tolerance)

    def interior_joints(self):
        if not self.closed:
            return self.stops[:-1]
        return [t for stop in self.stops if 1e-10 < (t := (stop - self.origin) % 1.0) < 1.0 - 1e-10]


def _piece(feature, first, second, start, stop, mapping, request):
    mid = (start + stop) / 2
    left, l0, l1 = first.at(mid)
    right, r0, r1 = second.at(mapping(mid))

    def ratios(t):
        b = float(mapping(t))
        return float(np.clip((t - l0) / (l1 - l0), 0, 1)), float(np.clip((b - r0) / (r1 - r0), 0, 1))

    def section(t):
        a, b = ratios(t)
        coupled = float(mapping(t))
        delta = right.point(b) - left.point(a)
        if delta.length <= feature.position_tolerance:
            raise ValueError("复合桥接截面的跨度小于位置容差。")
        ta = feature.first_law.at(t, feature.tension_first) if feature.first_law else feature.tension_first
        tb = (
            feature.second_law.at(coupled, feature.tension_second)
            if feature.second_law
            else feature.tension_second
        )
        degree = 7 if "g3" in (left.level, right.level) else 5
        return _section_poles(left.jet(a, delta, ta), right.jet(b, delta, tb), degree, delta)

    left_range, right_range = zip(ratios(start), ratios(stop))
    trims = [left.portion(*left_range), right.portion(*right_range)]
    fixed = [
        start,
        *(p.first for p in feature.coupling_points if start + 1e-10 < p.first < stop - 1e-10),
        stop,
    ]
    for count in (17, 33, 65, 129):
        grid = (1 - np.cos(np.linspace(0, np.pi, count))) / 2 * (stop - start) + start
        fractions = sorted([*fixed, *(t for t in grid if min(abs(p - t) for p in fixed) > 1e-10)])
        patch = _patch_from_rows([section(t) for t in fractions], fractions)
        if patch.is_valid and all(
            _meets(_profile_report(edge, seg.support or patch, patch, request), seg.level, request)
            for edge, seg in zip(trims, (left, right))
        ):
            return patch
    raise ValueError(f"边链 {left.source} 与 {right.source} 在该段未达到指定的连续性或位置容差。")


def build(shapes, feature):
    tol = feature.position_tolerance
    first = Chain(shapes, [feature.first, *feature.first_chain], tol)
    second = Chain(shapes, [feature.second, *feature.second_chain], tol)
    if first.closed != second.closed:
        raise ValueError("桥接两侧须同时为闭合轮廓或同时为开放轮廓。")
    _validate_seam(feature, first.closed)
    reverse = feature.reverse_second
    if first.closed:
        if feature.closing_points:
            first.seam_at(feature.closing_points.first, tol)
            second.seam_at(feature.closing_points.second, tol)
        reverse = _loop_direction((0., 0.), (first.point, second.point), reverse)
    elif reverse is None:
        a, b, c, d = first.point(0), first.point(1), second.point(0), second.point(1)
        reverse = (a - d).length + (b - c).length < (a - c).length + (b - d).length
    if reverse:
        second.reverse()
    mapping = _coupling_map(feature, first.closed)
    breaks = sorted(
        [0.0, 1.0, *first.interior_joints(),
         *(brentq(lambda t: float(mapping(t)) - s, 0.0, 1.0) for s in second.interior_joints())]
    )
    knots = [breaks[0], *(t for p, t in zip(breaks, breaks[1:]) if t - p > 1e-10)]
    levels = [s.level for c in (first, second) for s in c.segments]
    request = SurfaceContinuity(
        first=feature.id,
        position_tolerance=tol,
        angle_tolerance=feature.angle_tolerance,
        curvature_tolerance=feature.curvature_tolerance,
        curvature_gradient_tolerance=feature.curvature_gradient_tolerance if "g3" in levels else None,
    )
    patches = [_piece(feature, first, second, a, b, mapping, request) for a, b in zip(knots, knots[1:])]
    shell = sewn_shell(patches, tol)
    if first.closed:
        faces = sorted(shell.faces(), key=lambda f: BRep_Tool.Surface_s(f.wrapped).Bounds()[2])
        for face, following in zip(faces, faces[1:] + faces[:1]):
            _check_periodic_span(face, tol)
            surface = BRep_Tool.Surface_s(face.wrapped)
            end = bd.Vector(surface.Value(.5, surface.Bounds()[3]).Coord())
            if not any(e.distance_to(end) <= tol and any(e.is_same(b) for b in following.edges())
                       for e in face.edges()):
                raise ValueError("环带接头未形成共边，请检查相邻段的支撑方向或连续性。")
    return shell


def report(shell, feature):
    surfaces = sorted((BRep_Tool.Surface_s(f.wrapped) for f in shell.faces()), key=lambda s: s.Bounds()[2])
    ranges = [list(s.Bounds()[2:]) for s in surfaces]
    closed = all(surfaces[0].Value(u, 0).Distance(surfaces[-1].Value(u, 1)) <= feature.position_tolerance
                 for u in (0., .5, 1.))
    requested = [0.0, *(p.first for p in feature.coupling_points)]
    if not closed:
        requested.append(1.0)
    fractions = sorted(
        [*requested, *(b for _, b in ranges[:-1] if min(abs(t - b) for t in requested) > 1e-10)]
    )
    mapping = _coupling_map(feature, closed)
    stations = []
    for t in fractions:
        surface = next(s for s in surfaces if s.Bounds()[2] - 1e-10 <= t <= s.Bounds()[3] + 1e-10)
        section = [surface.Value(u, t).Coord() for u in np.linspace(0, 1, 17)]
        lengths = []
        for u in (0.0, 1.0):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            surface.D1(u, t, p, du, dv)
            lengths.append(du.Magnitude())
        stations.append(
            {
                "first_ratio": t,
                "second_ratio": float(mapping(t)),
                "section_mm": section,
                "end_derivatives_mm": lengths,
            }
        )
    return {"mode": "chain", "patch_ranges": ranges, "stations": stations, **({"periodic": True} if closed else {})}
