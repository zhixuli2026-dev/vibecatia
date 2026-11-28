"""Follow the two intersections of a swept normal plane around closed boundary chains."""

from itertools import pairwise

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.Geom import Geom_Plane
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from scipy.optimize import brentq

from .closed_spine import AmbiguousTraversal, _trace, selected_plane
from .spine_blend import _limit_curve, _plane_hits, ruled_patch
from .spine_chain import _distinct, _frame, projection_stations
from .surface_editing import _check_periodic_span, _edge_fraction
from .surface_quality import sewn_shell


def start_station(rails, guide, feature):
    if not feature.closing_points:
        return 0.0
    tol = feature.position_tolerance
    points = [
        bd.Vector(feature.closing_points.first),
        bd.Vector(feature.closing_points.second),
    ]
    ratios = [rail.fraction_at(tuple(p), tol) for rail, p in zip(rails, points)]
    sides = feature.closing_points.anchored_sides()
    if guide in rails and rails.index(guide) in sides:
        candidates = [ratios[rails.index(guide)]]
    else:
        candidates = projection_stations(guide, points[sides[0]], tol)
    return selected_plane(
        candidates, [points[i] for i in sides], lambda s: _frame(guide, s), tol
    )


def _hits(rail, curves, plane, origin, normal, tol):
    choices = []
    for i, (segment, curve) in enumerate(zip(rail.segments, curves)):
        lo, hi = rail.stops[i - 1] if i else 0.0, rail.stops[i]
        for point in _plane_hits(curve, plane, origin, normal, tol):
            local = _edge_fraction(segment.edge, tuple(point), tol)
            if local is None:
                raise ValueError("法平面交点无法定位到原始支撑边。")
            s = (lo + (hi - lo) * (1 - local if segment.reversed else local)) % 1
            # A common support vertex occurs twice. Distinct passages of a crossing
            # have different chain coordinates even if their XYZ locations coincide.
            if all(abs((s - other + 0.5) % 1 - 0.5) > 1e-9 for other, _ in choices):
                choices.append((s, point))
    if not choices:
        raise ValueError("闭合脊线的法平面未与每条边链相交。")
    return choices


class Circuit:
    def __init__(self, rails, guide, feature):
        self.rails = rails
        self.guide = guide
        self.tol = feature.position_tolerance
        self.start = start_station(rails, guide, feature)
        self.curves = [
            [_limit_curve(seg.edge) for seg in rail.segments] for rail in rails
        ]
        self.cache = {}
        seam = feature.closing_points
        witnesses = (
            [bd.Vector(seam.first), bd.Vector(seam.second)]
            if seam
            else [guide.point(self.start)] * 2
        )
        for count in (33, 65, 129, 257, 513):
            self.nodes = np.linspace(0.0, 1.0, count)
            slices = [self.choices(t) for t in self.nodes]
            try:
                tracks = [
                    _trace(stations, w, self.tol)
                    for stations, w in zip(zip(*slices), witnesses)
                ]
                break
            except AmbiguousTraversal:
                if count == 513:
                    raise
        if seam and any(
            (bd.Vector(tracks[i][0][0]) - witnesses[i]).length > self.tol
            for i in seam.anchored_sides()
        ):
            raise ValueError("起缝点与初始截面实际交点不一致，请重新拾取。")
        if feature.reverse_second is not None and feature.reverse_second != (
            tracks[0][1] != tracks[1][1]
        ):
            raise ValueError("第二边方向与闭合脊线确定的交点顺序冲突。")
        self.progress = [track[2] for track in tracks]

    def choices(self, t):
        key = float(t) % 1
        if key not in self.cache:
            s = (self.start + key) % 1
            origin, normal = _frame(self.guide, s)
            plane = Geom_Plane(gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
            self.cache[key] = [
                [(s, origin)]
                if rail is self.guide
                else _hits(rail, curves, plane, origin, normal, self.tol)
                for rail, curves in zip(self.rails, self.curves)
            ]
        return self.cache[key]

    def hit(self, side, t):
        values = self.progress[side]
        i = min(
            max(int(np.searchsorted(self.nodes, t, side="right")) - 1, 0),
            len(values) - 2,
        )
        a, b = values[i : i + 2]
        expected = a + (b - a) * (t - self.nodes[i]) / (
            self.nodes[i + 1] - self.nodes[i]
        )
        hits = [(s + round(expected - s), p) for s, p in self.choices(t)[side]]
        hits = [(s, p) for s, p in hits if min(a, b) - 1e-8 <= s <= max(a, b) + 1e-8]
        if len(hits) != 1:
            raise ValueError("接头附近的法平面无法唯一追踪同一交点分支。")
        return hits[0]

    def junctions(self):
        breaks = [0.0, 1.0, *((s - self.start) % 1 for s in self.guide.stops)]
        for i, rail in enumerate(self.rails):
            a, b = self.progress[i][0], self.progress[i][-1]
            low, high = sorted((a, b))
            for stop in rail.stops:
                target = stop + np.ceil(low - stop)
                if low + 1e-10 < target < high - 1e-10:
                    t = brentq(
                        lambda t, side=i, stop=target: self.hit(side, t)[0] - stop,
                        0,
                        1,
                        xtol=2e-13,
                    )
                    breaks.append(t)
        return _distinct(breaks, 1e-9)

    def section(self, t):
        a, b = [self.hit(i, t)[1] for i in range(2)]
        if (b - a).length <= self.tol:
            raise ValueError("闭合脊线截面的跨度小于允许偏差。")
        return [tuple(a), tuple(b)]


def build_circuit(rails, guide, feature):
    circuit = Circuit(rails, guide, feature)
    tol = feature.position_tolerance
    knots = circuit.junctions()
    patches = []
    for start, end in pairwise(knots):
        boundaries, levels = [], []
        for side, rail in enumerate(rails):
            segment, lo, hi = rail.at(circuit.hit(side, (start + end) / 2)[0])
            fractions = [
                (circuit.hit(side, t)[0] - lo) / (hi - lo) for t in (start, end)
            ]
            if min(fractions) < -1e-7 or max(fractions) > 1 + 1e-7:
                raise ValueError("脊线分片越过了边链接头。")
            bounds = sorted(np.clip(fractions, 0.0, 1.0))
            boundaries.append((segment.portion(*bounds), segment.support))
            levels.append(segment.level)
        face = ruled_patch(circuit.section, start, end, boundaries, levels, feature)
        _check_periodic_span(face, tol)
        patches.append(face)
    shell = sewn_shell(patches, tol)
    faces = sorted(
        shell.faces(), key=lambda f: BRep_Tool.Surface_s(f.wrapped).Bounds()[2]
    )
    for (i, face), following in zip(enumerate(faces), faces[1:] + faces[:1]):
        a, b = circuit.section(knots[i + 1])
        mid = (bd.Vector(a) + bd.Vector(b)) * 0.5
        if not any(
            e.distance_to(mid) <= tol and any(e.is_same(f) for f in following.edges())
            for e in face.edges()
        ):
            raise ValueError("环带接头未形成共边，请检查脊线和起缝配对。")
    if not BRepAlgoAPI_Check(shell.wrapped, False, True).IsValid():
        raise ValueError("脊线配对产生自交或重叠，请检查交点分支和起缝位置。")
    return shell
