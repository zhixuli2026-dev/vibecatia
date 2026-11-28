"""Match two open rails by coplanar boundary tangents and construct a ruled face."""

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.gp import gp_Pnt, gp_Vec
from scipy.interpolate import make_interp_spline
from scipy.optimize import brentq, minimize_scalar

from .developable_quality import gaussian_bound
from .spine_blend import continuity_request
from .surface_parameters import _spline_description, tensor_face


class Rail:
    def __init__(self, edge, reverse=False):
        self.edge = edge
        self.curve = edge.geom_adaptor()
        self.start, self.end = self.curve.FirstParameter(), self.curve.LastParameter()
        if edge.is_forward == reverse:
            self.start, self.end = self.end, self.start
        self.samples = {}

    def parameter(self, t):
        return self.start + (self.end - self.start) * t

    def sample(self, t):
        if t not in self.samples:
            p, d = gp_Pnt(), gp_Vec()
            self.curve.D1(self.parameter(t), p, d)
            if d.Magnitude() <= 1e-12:
                raise ValueError("可展边界的切线在截面处退化。")
            unit = np.array(d.Normalized().Coord()) * np.sign(self.end - self.start)
            self.samples[t] = (np.array(p.Coord()), unit)
        return self.samples[t]

    def portion(self, endpoints):
        a, b = sorted(self.parameter(t) for t in endpoints)
        curve = BRep_Tool.Curve_s(self.edge.wrapped, 0.0, 0.0)
        return bd.Edge(BRepBuilderAPI_MakeEdge(curve, a, b).Edge())


def _coplanarity(a, b):
    p, tangent = a
    q, other = b
    span = q - p
    return float(
        np.dot(span, np.cross(tangent, other)) / max(np.linalg.norm(span), 1e-15)
    )


def _regular(a, b):
    span = b[0] - a[0]
    n0, n1 = np.cross(span, a[1]), np.cross(span, b[1])
    return (
        min(np.linalg.norm(n0), np.linalg.norm(n1)) > 1e-10 * np.linalg.norm(span)
        and np.dot(n0, n1) > 0
    )


def _match(fixed, rail, low, high, preferred):
    def residual(t):
        return _coplanarity(fixed, rail.sample(t))

    params = np.linspace(low, high, 41)
    values = np.array([residual(t) for t in params])
    if np.max(abs(values)) <= 1e-10:
        if _regular(fixed, rail.sample(preferred)):
            return preferred
        raise ValueError("可展截面的母线退化或在两条边界之间折返。")
    roots = [t for t, v in zip(params, values) if abs(v) < 1e-11]
    for a, b, fa, fb in zip(params, params[1:], values, values[1:]):
        if fa * fb < 0:
            roots.append(brentq(residual, a, b, xtol=1e-13))
    for i in range(1, len(params) - 1):
        if values[i - 1] * values[i + 1] > 0 and abs(values[i]) < min(
            abs(values[i - 1]), abs(values[i + 1])
        ):
            fit = minimize_scalar(
                lambda t: abs(residual(t)),
                bounds=(params[i - 1], params[i + 1]),
                method="bounded",
                options={"xatol": 1e-13},
            )
            if fit.fun < 1e-10:
                roots.append(fit.x)
    ordered = sorted(t for t in roots if _regular(fixed, rail.sample(t)))
    distinct = [t for i, t in enumerate(ordered) if i == 0 or t - ordered[i - 1] > 1e-7]
    if len(distinct) != 1:
        raise ValueError(
            f"可展截面找到 {len(distinct)} 个可用的切面对应位置，请调整边界端部或范围。"
        )
    return distinct[0]


def build(feature, boundaries):
    from .surface_editing import _meets, _profile_report

    (a, sa), (b, sb) = boundaries
    if a.is_closed or b.is_closed:
        raise ValueError("可展桥接需要两条开放边界。")
    reverse = feature.reverse_second
    if reverse is None:
        ends = [e.position_at(p) for e in (a, b) for p in (0, 1)]
        p, q, r, s = ends
        reverse = (p - s).length + (q - r).length < (p - r).length + (q - s).length
    left, right = Rail(a), Rail(b, reverse)
    spec = feature.developable
    intervals = []
    for t, action in ((0.0, spec.start), (1.0, spec.end)):
        s, r = t, t
        if action == "free_first":
            s = _match(right.sample(r), left, 0.0, 1.0, t)
        elif action == "free_second":
            r = _match(left.sample(s), right, 0.0, 1.0, t)
        elif abs(_coplanarity(left.sample(s), right.sample(r))) > 1e-8:
            raise ValueError(
                "固定端部的两条切线与连接线不共面，请释放对应端或修改边界。"
            )
        if not _regular(left.sample(s), right.sample(r)):
            raise ValueError("可展端部母线退化或截面在两条边界之间折返。")
        intervals.append((s, r))
    (s0, r0), (s1, r1) = intervals
    if min(s1 - s0, r1 - r0) <= 1e-8:
        raise ValueError("可展桥接的有效边界区间为空，请检查方向及自由端。")
    station_cache = {}

    def station(t):
        if t not in station_cache:
            first = left.sample(s0 + t * (s1 - s0))
            expected = r0 + t * (r1 - r0)
            r = expected if t in (0.0, 1.0) else _match(first, right, r0, r1, expected)
            second = right.sample(r)
            if np.linalg.norm(second[0] - first[0]) <= feature.position_tolerance:
                raise ValueError("可展截面的两端重合。")
            station_cache[t] = (r, np.stack((first[0], second[0])))
        return station_cache[t]

    req = continuity_request(feature)
    trims = (left.portion((s0, s1)), right.portion((r0, r1)))
    for count in (9, 17, 33, 65, 129):
        grid = np.linspace(0.0, 1.0, count)
        mid = (grid[:-1] + grid[1:]) / 2
        stations = [station(t) for t in grid]
        actual = [station(t) for t in mid]
        if any(
            stations[i][0] >= r or r >= stations[i + 1][0]
            for i, (r, _) in enumerate(actual)
        ):
            raise ValueError("可展截面的对应次序发生折返，请调整走向或裁剪边界。")
        spline = make_interp_spline(grid, np.asarray([p for _, p in stations]), k=5)
        if (
            np.max(
                np.linalg.norm(spline(mid) - np.asarray([p for _, p in actual]), axis=2)
            )
            > feature.position_tolerance
        ):
            continue
        patch = tensor_face(
            np.moveaxis(spline.c, 0, 1),
            ((0.0, 1.0), (2, 2), 1),
            _spline_description(spline),
        )
        if not patch.is_valid:
            continue
        try:
            gaussian_bound(patch, spec.max_gaussian_per_mm2)
        except ValueError:
            continue
        if all(
            _meets(
                _profile_report(edge, support or patch, patch, req), b.continuity, req
            )
            for edge, support, b in zip(
                trims, (sa, sb), (feature.first, feature.second)
            )
        ):
            return patch
    raise ValueError("可展桥接未达到曲率上界、边界精度或支撑连续性。")


def report(shapes, feature, face):
    from .surface_editing import _edge_fraction, one_edge

    edges = [one_edge(shapes, b)[0] for b in (feature.first, feature.second)]
    surface = BRep_Tool.Surface_s(face.wrapped)
    stations = []
    for t in np.linspace(0.0, 1.0, 5):
        points = [surface.Value(u, t).Coord() for u in np.linspace(0.0, 1.0, 17)]
        ratios = [
            _edge_fraction(e, p, feature.position_tolerance)
            for e, p in zip(edges, (points[0], points[-1]))
        ]
        if any(r is None for r in ratios):
            raise ValueError("可展截面端点未落在原始边界上。")
        length = float(np.linalg.norm(np.subtract(points[0], points[-1])))
        stations.append(
            {
                "first_ratio": ratios[0],
                "second_ratio": ratios[1],
                "section_mm": points,
                "end_derivatives_mm": [length, length],
            }
        )
    result = {
        "mode": "developable",
        "gaussian_bound_per_mm2": gaussian_bound(
            face, feature.developable.max_gaussian_per_mm2
        ),
        "stations": stations,
    }
    if feature.developable.flat_tolerance_mm is not None:
        from .developable_unfold import unfold

        result["flat_pattern"] = unfold(face, feature.developable.flat_tolerance_mm)
    return result
