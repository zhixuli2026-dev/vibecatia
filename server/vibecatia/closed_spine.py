"""Follow the same pair of section intersections for one circuit of a closed guide."""

import numpy as np
import build123d as bd
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_Plane
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from .spine_blend import _limit_curve, _plane_hits, continuity_request
from .surface_editing import (
    _closing_fraction,
    _rail_sampler,
    _profile_report,
    _meets,
    _patch_from_rows,
    _check_periodic_span,
)


def guide_start(guide, feature, boundaries):
    points = feature.closing_points
    if not points:
        return 0.0
    tol = feature.position_tolerance
    witnesses = [bd.Vector(points.first), bd.Vector(points.second)]
    origin_on_guide = None
    sides = points.anchored_sides()
    for i, ((edge, _), point) in enumerate(zip(boundaries, witnesses)):
        ratio = _closing_fraction(edge, tuple(point), tol)
        if i in sides and edge.is_same(guide):
            origin_on_guide = ratio
    sample = _rail_sampler(guide, "g1", True)
    if origin_on_guide is None:
        curve = _limit_curve(guide)
        project = GeomAPI_ProjectPointOnCurve(gp_Pnt(*witnesses[sides[0]]), curve)
        candidates = [
            _closing_fraction(guide, project.Point(i).Coord(), tol)
            for i in range(1, project.NbPoints() + 1)
        ]
        candidates.append(0.0)
    else:
        candidates = [origin_on_guide]
    return selected_plane(candidates, [witnesses[i] for i in sides], sample, tol)


def selected_plane(candidates, witnesses, sample, tol):
    matches = []
    for ratio in candidates:
        point, tangent = sample(ratio)
        normal = tangent.normalized()
        if all(abs((w - point).dot(normal)) <= tol for w in witnesses) and all(
            abs((ratio - other[1] + .5) % 1 - .5) > 1e-9 for other in matches
        ):
            matches.append((sum((w - point).length for w in witnesses), ratio))
    matches.sort(key=lambda row: row[0])
    if not matches or len(matches) > 1 and matches[1][0] - matches[0][0] <= tol:
        raise ValueError("两个起缝点未能共同确定唯一的脊线法平面，请在同一截面上重新选点。")
    return matches[0][1]


class AmbiguousTraversal(ValueError):
    """A finer circuit may separate the branches."""


def _trace(stations, witness, tolerance):
    # Fractions refer to each rail's original physical arc length. Unwrapping these
    # retains topological ordering even where unrelated intersections are close in XYZ.
    start = sorted(stations[0], key=lambda item: (item[1] - witness).length)
    if len(start) > 1 and abs((start[1][1] - witness).length - (start[0][1] - witness).length) <= tolerance:
        raise ValueError("起始法平面的多个交点等距，请指定两侧起缝点。")
    ratio, point = start[0]
    result = [tuple(point)]
    progress = [ratio]
    previous_step = 0.0
    accumulated = 0.0
    direction = 0.0
    for candidates in stations[1:]:
        steps = [((item[0] - ratio + 0.5) % 1 - 0.5, item) for item in candidates]
        steps.sort(key=lambda s: abs(s[0] - previous_step))
        step, (ratio, point) = steps[0]
        ambiguous = (
            len(steps) > 1 and abs(abs(steps[1][0] - previous_step) - abs(step - previous_step)) < 1e-8
        )
        if ambiguous or abs(step) > 0.25 or step * direction < -1e-8:
            raise AmbiguousTraversal("无法沿闭合边连续追踪同一交点，请调整脊线或起缝点。")
        if not direction and abs(step) > 1e-8:
            direction = np.sign(step)
        accumulated += step
        progress.append(progress[0] + accumulated)
        previous_step = step
        result.append(tuple(point))
    if abs(abs(accumulated) - 1) > 1e-7 or (point - start[0][1]).length > tolerance:
        raise AmbiguousTraversal("脊线截面未沿所选边绕行完整一周。")
    return result, direction, progress


def build_closed(guide, boundaries, feature):
    tol = feature.position_tolerance
    mode = feature.closing_points
    edges = [b[0] for b in boundaries]
    curves = [_limit_curve(edge) for edge in edges]
    sample = _rail_sampler(guide, "g1", True)
    start = guide_start(guide, feature, boundaries)
    seam_point, _ = sample(start)
    witnesses = [bd.Vector(mode.first), bd.Vector(mode.second)] if mode else [seam_point, seam_point]
    cache = {}

    def station(t):
        t = t % 1
        if t not in cache:
            ratio = (start + t) % 1
            origin, tangent = sample(ratio)
            normal = tangent.normalized()
            plane = Geom_Plane(gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)))
            choices = []
            for edge, curve in zip(edges, curves):
                if guide.is_same(edge):
                    choices.append([(ratio, origin)])
                else:
                    hits = _plane_hits(curve, plane, origin, normal, tol)
                    if not hits:
                        raise ValueError("闭合脊线的法平面未与每条边相交，请调整脊线。")
                    choices.append([(_closing_fraction(edge, tuple(hit), tol), hit) for hit in hits])
            cache[t] = choices
        return cache[t]

    request = continuity_request(feature)
    fractions = np.linspace(0.0, 1.0, 17)
    for attempt in range(12):
        middles = (fractions[:-1] + fractions[1:]) / 2
        grid = np.sort(np.concatenate((fractions, middles)))
        choices = [station(t) for t in grid]
        try:
            tracks = [_trace(rail, w, tol) for rail, w in zip(zip(*choices), witnesses)]
        except AmbiguousTraversal:
            if len(grid) > 513 or attempt == 11:
                raise
            fractions = grid
            continue
        if feature.reverse_second is not None and feature.reverse_second != (tracks[0][1] != tracks[1][1]):
            raise ValueError("第二边方向与闭合脊线确定的交点顺序冲突。")
        exact = np.asarray([track[0] for track in tracks]).transpose(1, 0, 2)
        if mode and max(np.linalg.norm(exact[0, i] - tuple(witnesses[i])) for i in mode.anchored_sides()) > tol:
            raise ValueError("起缝点与初始法平面的实际交点不一致，请重新拾取。")
        if min(np.linalg.norm(exact[:, 1] - exact[:, 0], axis=1)) <= tol:
            raise ValueError("闭合脊线截面的跨度小于允许偏差。")
        face = _patch_from_rows(list(exact[::2]), grid[::2], True)
        surface = BRep_Tool.Surface_s(face.wrapped)
        errors = np.array(
            [
                max(np.linalg.norm(np.asarray(surface.Value(float(i), t).Coord()) - row[i]) for i in (0, 1))
                for row, t in zip(exact[1::2], grid[1::2])
            ]
        )
        if np.any(errors > tol):
            # A closed interpolating guide may be C1 at its modelling seam. Its tangent
            # planes stay continuous there, but their rate of rotation can change sharply.
            refine = errors > tol
            refine |= np.roll(refine, 1) | np.roll(refine, -1)
            fractions = np.sort(np.concatenate((fractions, middles[refine])))
            if len(fractions) > 513:
                break
            continue
        if face.is_valid and all(
            _meets(_profile_report(e, s or face, face, request), b.continuity, request)
            for (e, s), b in zip(boundaries, (feature.first, feature.second))
        ):
            _check_periodic_span(face, tol)
            return face
        if len(grid) > 513:
            break
        fractions = grid
    raise ValueError("闭合直纹桥接未达到脊线法平面精度或边界连续性。")
