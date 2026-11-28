"""Bound the absolute Gaussian curvature of a ruled polynomial B-spline face."""

from math import comb

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface


def _product(left, right, operation):
    m, n = len(left) - 1, len(right) - 1
    return np.array(
        [
            sum(
                comb(m, i) * comb(n, k - i) * operation(left[i], right[k - i])
                for i in range(max(0, k - n), min(k, m) + 1)
            )
            / comb(m + n, k)
            for k in range(m + n + 1)
        ]
    )


def _halve(poles):
    levels = [poles]
    while len(levels[-1]) > 1:
        previous = levels[-1]
        levels.append((previous[:-1] + previous[1:]) * 0.5)
    return np.asarray([p[0] for p in levels]), np.asarray(
        [p[-1] for p in reversed(levels)]
    )


def _bound(left, right, tolerance, depth=0):
    # R(u,v) = A(v) + u D(v). Its normal vector N is linear in u.
    # K = -(D' dot N)^2 / |N|^4. The numerator is constant along a ruling.
    span = right - left
    da = (len(left) - 1) * np.diff(left, axis=0)
    db = (len(right) - 1) * np.diff(right, axis=0)
    n0, n1 = (_product(span, d, np.cross) for d in (da, db))
    normals = np.vstack((n0, n1))
    center = np.mean(normals, axis=0)
    scale = np.max(np.linalg.norm(normals, axis=1))
    radius = np.linalg.norm(center)
    # Bernstein polynomials are nonnegative and sum to one on the span.
    floor = float(np.min(normals @ (center / radius))) if radius else 0.0
    floor -= 1e-12 * scale
    if floor > 0:
        triple = _product(n0, db - da, np.dot)
        error = (
            1e-12
            * scale
            * max(
                np.max(np.linalg.norm(da, axis=1)), np.max(np.linalg.norm(db, axis=1))
            )
        )
        maximum = ((np.max(np.abs(triple)) + error) / floor**2) ** 2
        if maximum <= tolerance:
            return float(maximum)
    if depth >= 9 or scale == 0:
        raise ValueError("直纹面含退化截面或高斯曲率超出给定上界。")
    return max(
        _bound(a, b, tolerance, depth + 1) for a, b in zip(_halve(left), _halve(right))
    )


def gaussian_bound(face, tolerance):
    surface = BRep_Tool.Surface_s(face.wrapped)
    if surface.NbUPoles() != 2 or surface.IsURational() or surface.IsVRational():
        raise ValueError("可展性核验需要横向一次的多项式直纹面。")
    if any(
        surface.VDegree() - surface.VMultiplicity(i) < 2
        for i in range(2, surface.NbVKnots())
    ):
        raise ValueError("可展性核验需要在纵向内部结点具有连续二阶导数。")
    spans = GeomConvert_BSplineSurfaceToBezierSurface(surface)
    maximum = 0.0
    for j in range(1, spans.NbVPatches() + 1):
        patch = spans.Patch(1, j)
        rows = [
            np.array([patch.Pole(i, k).Coord() for k in range(1, patch.NbVPoles() + 1)])
            for i in (1, 2)
        ]
        maximum = max(maximum, _bound(*rows, tolerance))
    return maximum
