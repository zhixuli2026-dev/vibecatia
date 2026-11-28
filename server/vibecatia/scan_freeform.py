"""Fit one bounded cubic B-spline height field and check a separate metrology station."""

from hashlib import sha256

import build123d as bd
import numpy as np
from scipy.interpolate import BSpline
from scipy.spatial import ConvexHull, QhullError

from .scan_fitting import registration
from .surface_parameters import tensor_face


def knot_vector(bounds, count):
    knots = np.linspace(*bounds, count - 2)
    multiplicities = [4, *([1] * (len(knots) - 2)), 4]
    full = np.repeat(knots, multiplicities)
    sites = np.array([full[i + 1 : i + 4].mean() for i in range(count)])
    return (knots.tolist(), multiplicities, 3), full, sites


def station(feature, placement, clouds, order):
    cloud = clouds.get(placement.source)
    if cloud is None:
        raise ValueError(f"{placement.source} 需要已导入的 XYZ 点云。")
    matrix, translation, rms = registration(placement, feature.tolerance_mm)
    world = cloud @ matrix.T + translation
    coordinates = world[:, order]
    low = [feature.u_range[0], feature.v_range[0]]
    high = [feature.u_range[1], feature.v_range[1]]
    inside = (
        (coordinates[:, :2] >= np.subtract(low, 1e-8))
        & (coordinates[:, :2] <= np.add(high, 1e-8))
    ).all(axis=1)
    return (
        world,
        coordinates,
        inside,
        {
            "source": placement.source,
            "count": len(cloud),
            "outside": int((~inside).sum()),
            "registration_rms_mm": rms,
        },
    )


def sample(indices, limit):
    if len(indices) <= limit:
        return indices
    return indices[np.linspace(0, len(indices) - 1, limit, dtype=int)]


def design(uv, u, v):
    # A narrow measured border can constrain the first and last polynomial spans.
    a = BSpline.design_matrix(uv[:, 0], u, 3, extrapolate=True).toarray()
    b = BSpline.design_matrix(uv[:, 1], v, 3, extrapolate=True).toarray()
    return (a[:, :, None] * b[:, None, :]).reshape(len(uv), -1)


def rebuild(feature, clouds):
    order = {"XY": [0, 1, 2], "XZ": [0, 2, 1], "YZ": [1, 2, 0]}[feature.plane]
    inverse = np.argsort(order)
    nu, nv = feature.control_counts
    u_spec, u, sites_u = knot_vector(feature.u_range, nu)
    v_spec, v, sites_v = knot_vector(feature.v_range, nv)
    # Content identity also catches a reimport of the same station under a new asset name.
    fingerprints = set()
    for placement in [*feature.scans, *feature.check_scans]:
        if placement.source not in clouds:
            raise ValueError(f"{placement.source} 需要已导入的 XYZ 点云。")
        points = clouds[placement.source]
        ordered = points[np.lexsort(points.T)]
        fingerprint = sha256(np.ascontiguousarray(ordered + 0.0)).digest()
        if fingerprint in fingerprints:
            raise ValueError("测站数据重复，独立检测需要使用另外采集的点云。")
        fingerprints.add(fingerprint)
    fit, stations = [], []
    corners = np.array([[x, y] for x in feature.u_range for y in feature.v_range])
    low, high = corners.min(axis=0), corners.max(axis=0)
    margin = 0.05 * (high - low)
    for placement in feature.scans:
        world, coords, inside, report = station(feature, placement, clouds, order)
        support = (
            (coords[:, :2] >= low - margin) & (coords[:, :2] <= high + margin)
        ).all(axis=1)
        valid = support.copy()
        for region in feature.exclusions:
            valid &= np.linalg.norm(world - region.center, axis=1) > region.radius
        indices = np.flatnonzero(valid)
        if len(indices) < 4:
            raise ValueError(f"{placement.source} 的矩形区间内有效拟合点不足。")
        # Retain the nearest measured point to each requested corner during subsampling.
        boundary = [
            indices[np.argmin(np.linalg.norm(coords[indices, :2] - corner, axis=1))]
            for corner in corners
        ]
        selected = np.union1d(sample(indices, 8000 // len(feature.scans) - 4), boundary)
        fit.append(coords[selected])
        stations.append(
            {
                **report,
                "used": len(selected),
                "border_support": int((~inside[selected]).sum()),
                "excluded": int((support & ~valid).sum()),
            }
        )
    training = np.vstack(fit)
    if len(training) < nu * nv:
        raise ValueError("独立拟合点数少于曲面控制点数。")
    try:
        hull = ConvexHull(training[:, :2])
    except QhullError as error:
        raise ValueError("拟合测点在所选投影平面内共线。") from error
    if np.max(corners @ hull.equations[:, :2].T + hull.equations[:, 2]) > 1e-6:
        raise ValueError("拟合点未覆盖整个交付矩形，请补测边界或缩小拟合区间。")
    weights = design(training[:, :2], u, v)
    coeffs, _, rank, singular = np.linalg.lstsq(weights, training[:, 2], rcond=1e-10)
    if rank != nu * nv or singular[-1] <= singular[0] * 1e-8:
        raise ValueError("测点分布不足以确定指定的控制网，请减少控制点或补测空白区域。")
    heights = coeffs.reshape(nu, nv)
    poles = [
        [np.array([x, y, heights[i, j]])[inverse] for j, y in enumerate(sites_v)]
        for i, x in enumerate(sites_u)
    ]
    face = tensor_face(poles, u_spec, v_spec)
    residuals, worst, checks = [], [], []
    for placement in feature.check_scans:
        world, coords, inside, report = station(feature, placement, clouds, order)
        indices = sample(np.flatnonzero(inside), 2048 // len(feature.check_scans))
        if len(indices) < 4:
            raise ValueError(f"独立测站 {placement.source} 在交付范围内的点不足。")
        # Height differences determine the side. Distances use the actual bounded OCCT face.
        predicted = design(coords[indices, :2], u, v) @ coeffs
        signs = np.where(coords[indices, 2] >= predicted, 1.0, -1.0)
        distances = np.array([face.distance_to(bd.Vertex(*world[i])) for i in indices])
        residuals.extend(distances)
        for idx in np.argsort(-distances)[:8]:
            i = indices[idx]
            worst.append(
                {
                    "source": placement.source,
                    "point_number": int(i) + 1,
                    "position_mm": world[i].tolist(),
                    "signed_mm": float(signs[idx] * distances[idx]),
                }
            )
        checks.append(
            {**report, "checked": len(indices), "maximum_mm": float(distances.max())}
        )
    maximum = float(max(residuals))
    return face, {
        "scans": stations,
        "check_scans": checks,
        "fit_count": len(training),
        "check_count": len(residuals),
        "control_counts": list(feature.control_counts),
        "fit_rms_height_mm": float(
            np.sqrt(np.mean((weights @ coeffs - training[:, 2]) ** 2))
        ),
        "rms_mm": float(np.sqrt(np.mean(np.square(residuals)))),
        "maximum_mm": maximum,
        "within_tolerance": maximum <= feature.tolerance_mm,
        "worst": sorted(worst, key=lambda item: -abs(item["signed_mm"]))[:8],
    }
