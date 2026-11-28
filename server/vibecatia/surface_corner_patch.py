"""Fill a projected four-sided opening from the measured support-face jets."""

from dataclasses import dataclass
from itertools import product

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt2d
from scipy.interpolate import BPoly, make_interp_spline
from scipy.optimize import brentq

from .inspection_model import SurfaceContinuity
from . import surface_panel_retention
from .surface_editing import _meets, _profile_report, one_edge
from .surface_parameters import _spline_description, tensor_face
from .surface_quality import SurfaceError, _location, sewn_shell


LABELS = ("U 最小侧", "U 最大侧", "V 最小侧", "V 最大侧")
PROJECTIONS = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}


def _coordinates(point, axes):
    return np.asarray(point.Coord())[list(axes)]


@dataclass
class Seam:
    edge: bd.Edge
    face: bd.Face | None
    level: int
    axis: int
    high: bool
    axes: tuple[int, int, int]
    label: str

    def fail(self, message, location=None):
        at = _location(self.edge) if location is None else "(" + ", ".join(f"{value:.6g}" for value in location) + ") mm"
        return SurfaceError(f"{self.label}接缝在 {at} {message}", [self.edge])

    def load(self):
        if self.face is None or self.edge.is_closed or not any(self.edge.is_same(edge) for edge in self.face.outer_wire().edges()):
            raise self.fail("需要支撑面上的一条开放外边。")
        self.geometry = BRep_Tool.Surface_s(self.face.wrapped)
        self.interval = BRep_Tool.Range_s(self.edge.wrapped, self.face.wrapped)
        self.curve = BRep_Tool.CurveOnSurface_s(self.edge.wrapped, self.face.wrapped, *self.interval)
        if self.curve is None:
            raise self.fail("缺少原生修剪参数曲线。")
        self.points = np.asarray([self.point(t) for t in np.linspace(*self.interval, 33)])

    def point(self, parameter):
        uv = self.curve.Value(parameter)
        return _coordinates(self.geometry.Value(uv.X(), uv.Y()), self.axes)

    def jet(self, coordinate, span, *, check_side=False, origin=0.0):
        along = 1 - self.axis
        if abs(self.points[0, along] - coordinate) < 1e-9:
            parameter = self.interval[0]
        elif abs(self.points[-1, along] - coordinate) < 1e-9:
            parameter = self.interval[1]
        else:
            parameter = brentq(lambda t: self.point(t)[along] - coordinate, *self.interval, xtol=1e-13)
        path = np.zeros((3, 2))
        path[0, self.axis] = span
        return self.jet_at(parameter, path, check_side=check_side, origin=origin)

    def jet_at(self, parameter, path, *, check_side=False, origin=0.0):
        value = self.curve.Value(parameter)
        u, v = value.X(), value.Y()
        height = _coordinates(self.geometry.Value(u, v), self.axes)[2] - origin
        if not self.level and not check_side:
            return [height]

        def dn(first, second):
            return _coordinates(self.geometry.DN(u, v, first, second), self.axes)

        partials = np.column_stack((dn(1, 0), dn(0, 1)))
        jacobian = partials[:2]
        if np.linalg.cond(jacobian) > 1e9:
            raise self.fail("投影接近奇异，无法取得稳定的横向导数。")
        d1 = np.linalg.solve(jacobian, path[0])
        if check_side:
            shift = (-1 if self.high else 1) * 0.001 * d1
            if BRepClass_FaceClassifier(self.face.wrapped, gp_Pnt2d(u + shift[0], v + shift[1]), 1e-8).State() == TopAbs_IN:
                raise self.fail("的支撑面伸入待填区域。请选择开口边。")
        result = [height, partials[2] @ d1]
        if self.level >= 2:
            uu, uv, vv = dn(2, 0), dn(1, 1), dn(0, 2)
            hessian = np.array(((uu, uv), (uv, vv)))
            h11 = np.einsum("i,j,ijd->d", d1, d1, hessian)
            d2 = np.linalg.solve(jacobian, path[1] - h11[:2])
            result.append(h11[2] + partials[2] @ d2)
        if self.level == 3:
            first, second = d1
            cubic = (first**3 * dn(3, 0) + 3 * first**2 * second * dn(2, 1)
                     + 3 * first * second**2 * dn(1, 2) + second**3 * dn(0, 3))
            total = cubic + 3 * np.einsum("i,j,ijd->d", d1, d2, hessian)
            d3 = np.linalg.solve(jacobian, path[2] - total[:2])
            result.append(total[2] + partials[2] @ d3)
        return result[:self.level + 1]


def _rectangle(seams, tolerance):
    bounds = np.array([seam.points[:, seam.axis].mean() for seam in seams]).reshape(2, 2)
    spans = bounds[:, 1] - bounds[:, 0]
    for seam in seams:
        axis = seam.axis
        if spans[axis] <= tolerance * 10:
            raise seam.fail("与相对边过近或次序颠倒。")
        values = seam.points[:, axis]
        along = seam.points[:, 1 - axis]
        steps = np.diff(along)
        if np.max(abs(values - bounds[axis, int(seam.high)])) > tolerance / 8 or not (all(steps > 0) or all(steps < 0)):
            raise seam.fail("在所选平面上须投影为单调、轴向的开口边。")
        if max(abs(np.sort(along[[0, -1]]) - bounds[1 - axis])) > tolerance / 8:
            raise seam.fail("的投影端点与相邻边未闭合。")
        seam.jet(along.mean(), spans[axis], check_side=True)
    return bounds, spans


def _basis(grid, levels):
    sides = [(side, order) for side, level in enumerate(levels) for order in range(level + 1)]
    values = np.eye(len(sides))
    return BPoly.from_derivatives((0, 1), (values[:levels[0] + 1], values[levels[0] + 1:]))(grid), sides


def _height(seams, data, grid):
    left = np.concatenate(data[:2], axis=1)
    bottom = np.concatenate(data[2:], axis=1)
    hu, u_sides = _basis(grid, [seam.level for seam in seams[:2]])
    hv, v_sides = _basis(grid, [seam.level for seam in seams[2:]])
    vertical = make_interp_spline(grid, left, k=7)
    horizontal = make_interp_spline(grid, bottom, k=7)
    # Shared mixed derivatives at the four corners cancel the duplicate part
    # of the two Hermite interpolants. Seam checks arbitrate incompatible jets.
    u_mixed = np.array([horizontal(side, nu=order) for side, order in u_sides])
    v_mixed = np.array([vertical(side, nu=order) for side, order in v_sides]).T
    return hu @ left.T + bottom @ hv.T - hu @ ((u_mixed + v_mixed) / 2) @ hv.T


def _face(samples, axes, grid, seams, retention):
    degree = 7 if retention is None else surface_panel_retention.fit(samples, retention, [seam.level for seam in seams], grid)
    first = make_interp_spline(grid, samples[:, :, np.argsort(axes)], k=degree)
    second = make_interp_spline(grid, np.swapaxes(first.c, 0, 1), k=degree)
    return tensor_face(np.swapaxes(second.c, 0, 1), _spline_description(first), _spline_description(second))


def _tensor(seams, axes, bounds, spans, origin, grid, retention):
    data = []
    for seam in seams:
        axis = seam.axis
        # Small projected endpoint errors are allowed by the closure tolerance.
        low, high = sorted(seam.points[[0, -1], 1 - axis])
        data.append(np.array([seam.jet(low + fraction * (high - low), spans[axis], origin=origin)
                              for fraction in grid]))
    u, v = np.meshgrid(grid, grid, indexing="ij")
    samples = np.stack((bounds[0, 0] + spans[0] * u, bounds[1, 0] + spans[1] * v, origin + _height(seams, data, grid)), axis=-1)
    return _face(samples, axes, grid, seams, retention)


def _outline(seams, tolerance):
    matching = ((0, 0, 2, 0), (0, 1, 3, 0), (1, 0, 2, 1), (1, 1, 3, 1))
    endpoints = [seam.points[[0, -1]] for seam in seams]

    def gaps(flipped):
        return [np.linalg.norm(endpoints[a][i ^ flipped[a]] - endpoints[b][j ^ flipped[b]]) for a, i, b, j in matching]

    flipped = min(product((0, 1), repeat=4), key=lambda choice: sum(gaps(choice)))
    errors = gaps(flipped)
    if max(errors) > tolerance / 4:
        a, i, _, _ = matching[int(np.argmax(errors))]
        location = endpoints[a][i ^ flipped[a], np.argsort(seams[a].axes)]
        raise seams[a].fail("的端点与相邻开口边未闭合。", location)
    return [seam.interval[::-1] if reverse else seam.interval for seam, reverse in zip(seams, flipped)]


def _linear(t, order):
    t = np.asarray(t)
    if not order:
        return np.stack((1 - t, t), axis=-1)
    return np.broadcast_to((-1, 1) if order == 1 else (0, 0), (*t.shape, 2))


def _mapped(curves, corners, u, v, du=0, dv=0):
    a, b = _linear(u, du), _linear(v, dv)
    along_v = np.stack([curve(v, nu=dv) for curve in curves[:2]], axis=-2)
    along_u = np.stack([curve(u, nu=du) for curve in curves[2:]], axis=-2)
    return (np.einsum("...i,...id->...d", a, along_v) + np.einsum("...j,...jd->...d", b, along_u)
            - np.einsum("...i,ijd,...j->...d", a, corners, b))


def _folded(curves, corners):
    grid = np.linspace(0, 1, 81)
    du = _mapped(curves, corners, grid[:, None], grid[None, :], du=1)
    dv = _mapped(curves, corners, grid[:, None], grid[None, :], dv=1)
    determinant = du[..., 0] * dv[..., 1] - du[..., 1] * dv[..., 0]
    threshold = max(float(np.max(abs(determinant))) * 1e-6, 1e-10)
    if determinant.min() <= threshold and determinant.max() >= -threshold:
        return True
    # A regular local map also needs a simple outer contour to bound a single region.
    left, right, bottom, top = (curve(grid) for curve in curves)
    points = np.concatenate((bottom[:-1], right[:-1], top[:0:-1], left[:0:-1]))
    vectors = np.roll(points, -1, axis=0) - points
    offsets = points[None, :, :] - points[:, None, :]
    cross = lambda first, second: first[..., 0] * second[..., 1] - first[..., 1] * second[..., 0]
    side = cross(vectors[:, None, :], offsets)
    other = side + cross(vectors[:, None, :], vectors[None, :, :])
    crossings = (side * other < 0) & (side.T * other.T < 0)
    return bool(np.any(crossings))


def _curved_tensor(seams, axes, intervals, origin, grid, retention):
    parameters = [np.linspace(*interval, len(grid)) for interval in intervals]
    projected = [np.array([seam.point(t)[:2] for t in values]) for seam, values in zip(seams, parameters)]
    corners = (np.array([curve[[0, -1]] for curve in projected[:2]])
               + np.swapaxes([curve[[0, -1]] for curve in projected[2:]], 0, 1)) / 2
    for axis in range(2):
        for side in range(2):
            projected[2 * axis + side][[0, -1]] = corners[side] if axis == 0 else corners[:, side]
    curves = [make_interp_spline(grid, points, k=7) for points in projected]
    if _folded(curves, corners):
        raise SurfaceError("开口投影发生折返、交叉或退化。请选择另一投影平面或重选开口边。", [seam.edge for seam in seams])
    data = []
    for seam, values in zip(seams, parameters):
        side = int(seam.high)
        if seam.axis == 0:
            paths = [_mapped(curves, corners, side, grid, du=order) for order in (1, 2, 3)]
        else:
            paths = [_mapped(curves, corners, grid, side, dv=order) for order in (1, 2, 3)]
        data.append(np.array([seam.jet_at(t, path, origin=origin, check_side=0 < index < len(values) - 1)
                              for index, (t, path) in enumerate(zip(values, np.stack(paths, axis=1)))]))
    xy = _mapped(curves, corners, grid[:, None], grid[None, :])
    return _face(np.dstack((xy, origin + _height(seams, data, grid))), axes, grid, seams, retention)


def _panels(face, counts, tolerance):
    if counts == (1, 1):
        return face
    surface = BRep_Tool.Surface_s(face.wrapped)
    panels = []
    for u, v in product(*(range(count) for count in counts)):
        u_all, v_all = counts
        bounds = (u / u_all, (u + 1) / u_all, v / v_all, (v + 1) / v_all)
        geometry = surface.Copy()
        geometry.Segment(*bounds)
        panels.append(bd.Face(BRepBuilderAPI_MakeFace(geometry, 1e-7).Face()))
    return sewn_shell(panels, tolerance)


def _position_peak(seam, surface, bounds, spans):
    positions = (seam.points[:, :2] - bounds[:, 0]) / spans
    positions = np.clip(positions, 0, 1)
    positions[:, seam.axis] = int(seam.high)
    distance = [np.linalg.norm(_coordinates(surface.Value(*uv), seam.axes) - point)
                for uv, point in zip(positions, seam.points)]
    return seam.points[int(np.argmax(distance)), np.argsort(seam.axes)]


def _curved_position_peak(seam, surface, interval):
    points = seam.points if interval[0] < interval[1] else seam.points[::-1]
    positions = np.full((len(points), 2), int(seam.high), dtype=float)
    positions[:, 1 - seam.axis] = np.linspace(0, 1, len(points))
    distance = [np.linalg.norm(_coordinates(surface.Value(*uv), seam.axes) - point)
                for uv, point in zip(positions, points)]
    return points[int(np.argmax(distance)), np.argsort(seam.axes)]


def patch(shapes, feature, reports=None):
    axes = PROJECTIONS[feature.plane]
    seams = []
    for index, (label, boundary) in enumerate(zip(LABELS, (feature.u_min, feature.u_max, feature.v_min, feature.v_max))):
        edge, face = one_edge(shapes, boundary)
        seam = Seam(edge, face, int(boundary.continuity[-1]), index // 2, bool(index % 2), axes, label)
        seam.load()
        seams.append(seam)
    tolerance = feature.position_tolerance
    retention = (surface_panel_retention.OriginalPanels(shapes, feature.retention, axes, tolerance, [seam.edge for seam in seams])
                 if feature.retention else None)
    curved = feature.projection_mode == "curved"
    if curved:
        intervals = _outline(seams, tolerance)
    else:
        bounds, spans = _rectangle(seams, tolerance)
    origin = sum(seam.points[0, 2] for seam in seams) / 4
    for count in (17, 33):
        grid = np.linspace(0, 1, count)
        result = (_curved_tensor(seams, axes, intervals, origin, grid, retention) if curved
                  else _tensor(seams, axes, bounds, spans, origin, grid, retention))
        if not result.is_valid:
            raise SurfaceError("四边补片未生成有效曲面。请检查开口边。", [seam.edge for seam in seams])
        rejected = []
        surface = BRep_Tool.Surface_s(result.wrapped)
        for index, seam in enumerate(seams):
            request = SurfaceContinuity(first=feature.id, position_tolerance=tolerance, angle_tolerance=feature.angle_tolerance,
                curvature_tolerance=feature.curvature_tolerance if seam.level >= 2 else None,
                curvature_gradient_tolerance=feature.curvature_gradient_tolerance if seam.level == 3 else None)
            report = _profile_report(seam.edge, seam.face, result, request)
            if not _meets(report, f"g{seam.level}", request):
                if report is None:
                    location = (_curved_position_peak(seam, surface, intervals[index]) if curved
                                else _position_peak(seam, surface, bounds, spans))
                else:
                    location = None
                    metrics = (("angle_deg", "angle_at", feature.angle_tolerance),
                               ("curvature_difference_per_mm", "curvature_at", feature.curvature_tolerance),
                               ("curvature_gradient_difference_per_mm2", "curvature_gradient_at", feature.curvature_gradient_tolerance))
                    for value, point, limit in metrics[:seam.level]:
                        if report.get(value) is None or report[value] > limit:
                            location = report.get(point)
                            break
                rejected.append((seam, location))
        if not rejected:
            if retention:
                report = retention.measure(surface)
                if reports is not None:
                    reports[feature.id] = report
            return _panels(result, feature.panels, tolerance)
    seam, location = rejected[0]
    error = seam.fail(f"未达到 G{seam.level}。请检查相邻边的角部导数或修改连续性条件。", location)
    if len(rejected) > 1:
        raise SurfaceError(str(error) + " 其他超限接缝为" + "、".join(item.label for item, _ in rejected[1:]) + "。",
                           [item.edge for item, _ in rejected])
    raise error
