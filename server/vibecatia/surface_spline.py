"""Continue the boundary Bézier span of an exact B-spline surface."""

from math import isfinite

from OCP.collections import Array1_double, Array1_int, Array2_double, Array2_gp_Pnt
from OCP.Geom import Geom_BSplineSurface
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Pnt


def _array(kind, values):
    result = kind(1, len(values))
    for index, value in enumerate(values, 1):
        result.SetValue(index, value)
    return result


def _continued(points, start, end):
    """Reparameterize a rational Bézier span via its homogeneous blossom."""
    degree = len(points) - 1
    output = []
    for index in range(degree + 1):
        values = points
        for parameter in [start] * (degree - index) + [end] * index:
            values = [tuple((1 - parameter) * left + parameter * right for left, right in zip(a, b))
                      for a, b in zip(values, values[1:])]
        output.append(values[0])
    return output


def extend(geometry, bounds, index, interval):
    surface = geometry.Copy() if isinstance(geometry, Geom_BSplineSurface) else GeomConvert.SurfaceToBSplineSurface_s(geometry)
    surface.Segment(*bounds, 1e-9, 1e-9)
    along_v = index >= 2
    if along_v:
        surface.ExchangeUV()
    upper = index % 2 == 1
    degree = surface.UDegree()
    internal = (surface.NbUKnots() - 1) if upper else 2
    if surface.NbUKnots() > 2:
        surface.IncreaseUMultiplicity(internal, degree)
    uk = [surface.UKnot(i) for i in range(1, surface.NbUKnots() + 1)]
    um = [surface.UMultiplicity(i) for i in range(1, len(uk) + 1)]
    vk = [surface.VKnot(i) for i in range(1, surface.NbVKnots() + 1)]
    vm = [surface.VMultiplicity(i) for i in range(1, len(vk) + 1)]
    if um[0] != degree + 1 or um[-1] != degree + 1:
        raise ValueError("样条延伸需要有界且端点夹持的曲面。")
    span = (uk[-1] - uk[-2]) if upper else (uk[1] - uk[0])
    ratio = interval / span
    if not isfinite(ratio) or ratio <= 0:
        raise ValueError("样条延伸边界的参数范围无效。")
    width, height = surface.NbUPoles() + degree, surface.NbVPoles()
    poles = Array2_gp_Pnt(1, width, 1, height)
    weights = Array2_double(1, width, 1, height)
    for j in range(1, height + 1):
        column = []
        for i in range(1, surface.NbUPoles() + 1):
            point = surface.Pole(i, j)
            weight = surface.Weight(i, j)
            column.append((point.X() * weight, point.Y() * weight, point.Z() * weight, weight))
        if upper:
            values = [*column, *_continued(column[-degree - 1:], 1, 1 + ratio)[1:]]
        else:
            values = [*_continued(column[:degree + 1], -ratio, 0)[:-1], *column]
        for i, (x, y, z, w) in enumerate(values, 1):
            if w <= 1e-10 or not all(isfinite(value) for value in (x, y, z, w)):
                raise ValueError("样条延伸出现无效权重或奇点，请缩短延伸距离。")
            poles.SetValue(i, j, gp_Pnt(x / w, y / w, z / w))
            weights.SetValue(i, j, w)
    if upper:
        seam = len(uk)
        uk, um = [*uk, uk[-1] + interval], [*um[:-1], degree, degree + 1]
    else:
        seam = 2
        uk, um = [uk[0] - interval, *uk], [degree + 1, degree, *um[1:]]
    extended = Geom_BSplineSurface(poles, weights, _array(Array1_double, uk), _array(Array1_double, vk),
                                   _array(Array1_int, um), _array(Array1_int, vm),
                                   degree, surface.VDegree(), False, surface.IsVPeriodic())
    extended.RemoveUKnot(seam, max(0, degree - 1), 1e-8)
    if along_v:
        extended.ExchangeUV()
    return extended
