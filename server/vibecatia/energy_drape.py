"""Energy minimization for cut woven plies applied to a curved mold."""

from itertools import product
from math import pi

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix


def _mesh_triangles(resolution):
    grid = np.arange(resolution**2).reshape(resolution, resolution)
    triangles = [(grid[u, v], grid[u+1, v], grid[u+1, v+1], grid[u, v+1])
                 for u, v in product(range(resolution-1), repeat=2)]
    return np.array([(a, b, c) for a, b, c, _ in triangles] + [(a, c, d) for a, _, c, d in triangles])


def _reference(points, warp, roll):
    mid = len(points) // 2
    du = points[mid+1, mid] - points[mid-1, mid]
    dv = points[mid, mid+1] - points[mid, mid-1]
    u = du / np.linalg.norm(du)
    cross = np.cross(du, dv)
    normal = cross / np.linalg.norm(cross)
    v = np.cross(normal, u)
    guide = warp - np.dot(warp, normal) * normal
    if np.linalg.norm(guide) < 1e-8:
        raise ValueError("铺放导轨在所选裁片的切平面上没有稳定方向。")
    angle = np.arctan2(np.dot(guide, v), np.dot(guide, u)) + roll
    twist = np.array([[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]])
    along_u = np.vstack((np.zeros(len(points)), np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=2), axis=0)))
    along_v = np.column_stack((np.zeros(len(points)), np.cumsum(np.linalg.norm(np.diff(points, axis=1), axis=2), axis=1)))
    along_u -= along_u[mid, :]
    along_v -= along_v[:, mid, None]
    shear = np.dot(u, dv) / np.linalg.norm(dv)
    chart = np.stack((along_u + shear * along_v, np.sqrt(1 - shear**2) * along_v), axis=2)
    return chart.reshape(-1, 2) @ twist.T


def _fabric_geometry(geometry, triangles):
    vertices = geometry[triangles]
    return np.swapaxes(vertices[:, 1:] - vertices[:, :1], 1, 2)


def _determinant(matrix):
    return matrix[:, 0, 0] * matrix[:, 1, 1] - matrix[:, 0, 1] * matrix[:, 1, 0]


def _cloth_strain(edge_map, pattern, triangles, area_min):
    m = _fabric_geometry(pattern, triangles)
    det = _determinant(m)
    safe_det = np.maximum(det, area_min)
    inverse = np.stack((m[:, 1, 1], -m[:, 0, 1], -m[:, 1, 0], m[:, 0, 0]), axis=-1).reshape(-1, 2, 2)
    inverse /= safe_det[:, None, None]
    strain = edge_map @ inverse
    stretch = np.linalg.norm(strain, axis=1)
    shear = np.arcsin(np.clip(np.einsum("ni,ni->n", strain[:, :, 0], strain[:, :, 1]) /
                             np.maximum(stretch[:, 0] * stretch[:, 1], 1e-14), -1., 1.))
    return stretch, shear, det, strain


def _boundary(grid):
    return np.r_[grid[:, 0], grid[-1, 1:], grid[-2::-1, -1], grid[0, -2:0:-1]]


def solve(sample_grid, guide, roll, material):
    """Fit an orientation-preserving pattern and evaluate yarn deformation and local buckling."""
    points = np.asarray(sample_grid, dtype=float)
    guide = np.asarray(guide, dtype=float)
    resolution = len(points)
    geometry = points.reshape(-1, 3)
    triangles = _mesh_triangles(resolution)
    spatial = _fabric_geometry(geometry, triangles)
    area = np.linalg.norm(np.cross(spatial[:, :, 0], spatial[:, :, 1]), axis=1) / 2
    if area.min() <= 1e-9:
        raise ValueError("裁片铺放网格存在奇异单元。")
    original = _reference(points, guide, roll)
    determinant = _determinant(_fabric_geometry(original, triangles))
    if determinant.min() <= 1e-8:
        raise ValueError("铺放初始网格折叠，请移动导轨或增加切口。")
    center = (resolution // 2) * (resolution + 1)
    free = np.delete(np.arange(2 * len(geometry)), [center*2, center*2+1])
    locking = material.lock_angle_deg * pi / 180
    size = np.sqrt(area.mean())
    weight = np.sqrt(area[:, None] / area.mean())
    stiffness = np.sqrt([material.warp_stiffness, material.weft_stiffness, material.shear_stiffness,
                         12 * material.shear_stiffness, 10 * max(material.warp_stiffness, material.weft_stiffness)])
    slip = np.sqrt(material.slip_stiffness) / size

    def pattern(parameters):
        flat = original.ravel().copy()
        flat[free] = parameters
        return flat.reshape(-1, 2)

    def errors(parameters):
        planar = pattern(parameters)
        stretch, shear, det, _ = _cloth_strain(spatial, planar, triangles, determinant * 0.01)
        strain = np.log(np.maximum(stretch, 1e-12))
        locked = np.maximum(abs(shear) - locking, 0.)
        inversion = np.maximum(0.15 - det / determinant, 0.)
        potential = np.column_stack((strain, shear, locked**2, inversion))
        return np.r_[(potential * weight * stiffness).ravel(), slip * (parameters - original.ravel()[free])]

    count = len(triangles)
    sparsity = lil_matrix((5 * count + len(free), 2 * len(geometry)), dtype=bool)
    for index, vertices in enumerate(triangles):
        sparsity[5*index:5*(index+1), np.column_stack((2 * vertices, 2 * vertices + 1)).ravel()] = True
    for row, column in enumerate(free):
        sparsity[5 * count + row, column] = True
    initial = original.ravel()[free]
    start = errors(initial)
    result = least_squares(errors, initial, jac_sparsity=sparsity.tocsr()[:, free], max_nfev=140,
                           ftol=2e-7, xtol=1e-8, gtol=2e-6)
    planar = pattern(result.x)
    stretch, shear, det, strain = _cloth_strain(spatial, planar, triangles, determinant * 0.01)
    if det.min() <= 1e-8 or not np.isfinite(stretch).all():
        raise ValueError("裁片铺放出现折叠网格，请移动导轨、增加切口或调整铺放区域。")
    strain_pct = 100 * np.log(stretch)
    lengths = np.linalg.norm(planar[triangles[:, 1:]] - planar[triangles[:, :1]], axis=2).mean(axis=1)
    compressive = np.maximum(0., 1. - stretch)
    yarn = np.array([material.warp_stiffness, material.weft_stiffness])
    wave = np.maximum(lengths * 2, material.wrinkle_wavelength_mm)
    critical = pi**2 * material.bending_stiffness / (wave[:, None]**2 * yarn)
    amplitudes = (2 * wave[:, None] / pi) * np.sqrt(np.maximum(0., compressive - critical))
    world = geometry[triangles].mean(axis=1)
    metrics = []
    for key, values in (("maximum_shear", abs(shear) * 180 / pi), ("maximum_yarn_strain", abs(strain_pct).max(axis=1)),
                        ("wrinkle_amplitude", amplitudes.max(axis=1))):
        index = int(values.argmax())
        metrics.append((key, {"value": float(values[index]), "point_mm": world[index].tolist()}))
    displacement = np.linalg.norm(planar - original, axis=1)
    index = int(displacement.argmax())
    metrics.append(("maximum_slip", {"value": float(displacement[index]), "point_mm": geometry[index].tolist()}))
    normals = np.cross(spatial[:, :, 0], spatial[:, :, 1]) / (2 * area[:, None])
    warp = strain[:, :, 0] / stretch[:, 0, None]
    local_guide = guide - (normals @ guide)[:, None] * normals
    lengths = np.linalg.norm(local_guide, axis=1)
    local_guide = np.divide(local_guide, lengths[:, None], out=warp.copy(), where=lengths[:, None] > 1e-10)
    reference = np.cos(roll) * local_guide + np.sin(roll) * np.cross(normals, local_guide)
    drift = np.degrees(np.arccos(np.clip(abs(np.einsum("ni,ni->n", warp, reference)), 0., 1.)))
    index = int(drift.argmax())
    metrics.append(("maximum_fiber_deviation", {"value": float(drift[index]), "point_mm": world[index].tolist()}))
    fiber = np.linspace(0, count - 1, min(count, 200), dtype=int)
    line = _boundary(np.arange(len(geometry)).reshape(resolution, resolution))
    return {
        **dict(metrics), "method": "orthotropic_energy", "converged": bool(result.success),
        "initial_energy": float(np.dot(start, start)), "final_energy": float(np.dot(result.fun, result.fun)),
        "grid_size": resolution, "pattern_nodes_mm": planar.tolist(), "seed_nodes_mm": original.tolist(),
        "surface_nodes_mm": geometry.tolist(),
        "fiber_samples": [{"point_mm": point.tolist(), "warp": axis.tolist(), "deviation_deg": float(angle)}
                          for point, axis, angle in zip(world[fiber], warp[fiber], drift[fiber])],
        "outline_mm": planar[line].tolist(), "outline_on_mold_mm": geometry[line].tolist(),
    }
