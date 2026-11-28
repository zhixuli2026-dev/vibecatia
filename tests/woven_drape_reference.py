"""Independent quadrilateral energy model for the E64D saddle and guided woven plies."""

from itertools import product
from math import pi, sqrt

import numpy as np
from scipy.integrate import quad, simpson
from scipy.optimize import brentq, minimize


def saddle(x, y, offset=0.):
    z = .0105*x*x - .0125*y*y + .009*x*y
    normal = np.stack((-.021*x - .009*y, .025*y - .009*x, np.ones_like(z)), axis=-1)
    return np.stack(np.broadcast_arrays(x, y, z), axis=-1) + offset * normal / np.linalg.norm(normal, axis=-1, keepdims=True)


def tangent(x, y, offset, axis):
    base = np.array([x, y], dtype=float)
    delta = np.eye(2)[axis] * 1e-5
    return (saddle(*(base + delta), offset) - saddle(*(base - delta), offset)) / 2e-5


def guide_curve():
    points = []
    for x in np.linspace(-7, 7, 61):
        target = np.array([x, 0, 0])
        result = minimize(lambda pos: np.square(saddle(*pos) - target).sum(), [x, 0], method="BFGS", tol=1e-9)
        points.append(saddle(*result.x))
    return np.asarray(points)


def seed_grid(x, y, points, offset, guide):
    middle = len(x)//2
    center = points[middle, middle]
    segments = np.diff(guide, axis=0)
    nearest = np.argmin(np.linalg.norm((guide[1:] + guide[:-1])/2 - center, axis=1))
    seed_guide = segments[nearest]
    du = tangent(x[middle], y[middle], offset, 0)
    dv = tangent(x[middle], y[middle], offset, 1)
    u = du / np.linalg.norm(du)
    n = np.cross(du, dv)
    n /= np.linalg.norm(n)
    v = np.cross(n, u)
    angle = np.arctan2(seed_guide @ v, seed_guide @ u)
    along_u = np.zeros((len(x), len(y)))
    along_v = np.zeros_like(along_u)
    for i, a in enumerate(x):
        for j, b in enumerate(y):
            samples = np.linspace(x[middle], a, 21)
            along_u[i, j] = simpson(np.linalg.norm(np.gradient(saddle(samples, b, offset), samples, axis=0), axis=1), x=samples) if i != middle else 0
            samples = np.linspace(y[middle], b, 21)
            along_v[i, j] = simpson(np.linalg.norm(np.gradient(saddle(a, samples, offset), samples, axis=0), axis=1), x=samples) if j != middle else 0
    shear = u @ dv / np.linalg.norm(dv)
    chart = np.stack((along_u + shear*along_v, sqrt(1-shear*shear)*along_v), axis=-1)
    cosine, sine = np.cos(angle), np.sin(angle)
    return chart.reshape(-1, 2) @ np.array([[cosine, -sine], [sine, cosine]]), seed_guide


def evaluate(bounds, offset, limit_deg, bending, resolution=9):
    x = np.linspace(*bounds[:2], resolution)
    y = np.linspace(*bounds[2:], resolution)
    points = saddle(x[:, None], y[None, :], offset)
    # saddle broadcasts the normal components against both independent axes.
    spatial = points.reshape(-1, 3)
    seed, guide = seed_grid(x, y, points, offset, guide_curve())
    indexing = np.arange(resolution**2).reshape(resolution, resolution)
    cell = np.array([indexing[:-1, :-1].ravel(), indexing[1:, :-1].ravel(),
                     indexing[1:, 1:].ravel(), indexing[:-1, 1:].ravel()]).T
    nodes = np.repeat(cell, 4, axis=0)
    sides = np.array([[-1., -1.], [1., -1.], [1., 1.], [-1., 1.]])
    gauss = np.array(list(product([-1/sqrt(3), 1/sqrt(3)], repeat=2)))
    d_basis = np.tile(np.array([np.column_stack((sides[:, 0]*(1+v*sides[:, 1]), sides[:, 1]*(1+u*sides[:, 0])))/4
                                for u, v in gauss]), (len(cell), 1, 1))
    form = spatial[nodes].transpose(0, 2, 1) @ d_basis
    cross = np.cross(form[..., 0], form[..., 1])
    area = np.linalg.norm(cross, axis=1)
    normal = cross / area[:, None]
    free = np.delete(np.arange(len(seed)), len(seed)//2)
    limit = np.deg2rad(limit_deg)
    material = np.array([150., 110.])
    original_det = np.linalg.det(seed[nodes].transpose(0, 2, 1) @ d_basis)

    def geometry(parameters):
        flat = seed.copy()
        flat[free] = parameters.reshape(-1, 2)
        jacobian = flat[nodes].transpose(0, 2, 1) @ d_basis
        return flat, jacobian, np.linalg.det(jacobian)

    def energy(parameters):
        flat, jacobian, determinant = geometry(parameters)
        if determinant.min() < 0.05 * original_det.min():
            return 1e6 + np.square(parameters - seed[free].ravel()).sum(), 2*(parameters - seed[free].ravel())
        inverse = np.linalg.inv(jacobian)
        deformation = form @ inverse
        sizes = np.linalg.norm(deformation, axis=1)
        logsize = np.log(sizes)
        unit = deformation / sizes[:, None, :]
        dot = np.einsum("ij,ij->i", *unit.transpose(2, 0, 1))
        shear = np.arcsin(np.clip(dot, -1+1e-10, 1-1e-10))
        excess = np.maximum(abs(shear) - limit, 0)
        distance = flat - seed
        potential = np.square(logsize) @ material + 2*shear**2 + 24*excess**4
        total = np.dot(area, potential) + .15*np.square(distance).sum()
        slope = (4*shear + 96*excess**3*np.sign(shear))/np.sqrt(np.maximum(1e-10, 1-dot*dot))
        bend = (unit[:, :, ::-1] - dot[:, None, None] * unit)/sizes[:, None, :]
        gradient = 2*unit*(logsize*material/sizes)[:, None, :] + slope[:, None, None]*bend
        pullback = -deformation.transpose(0, 2, 1) @ gradient @ inverse.transpose(0, 2, 1)
        local = (d_basis @ pullback.transpose(0, 2, 1)) * area[:, None, None]
        derivative = .3*distance
        np.add.at(derivative, nodes.ravel(), local.reshape(-1, 2))
        return total, derivative[free].ravel()

    minimum = minimize(energy, seed[free].ravel(), method="L-BFGS-B", jac=True,
                       options={"ftol": 1e-12, "gtol": 1e-7, "maxiter": 500})
    assert minimum.success, minimum.message
    flat, jacobian, _ = geometry(minimum.x)
    stretch = form @ np.linalg.inv(jacobian)
    magnitude = np.linalg.norm(stretch, axis=1)
    warp = stretch[:, :, 0] / magnitude[:, None, 0]
    g = guide - (normal @ guide)[:, None]*normal
    g /= np.linalg.norm(g, axis=1)[:, None]
    peak_fiber = np.degrees(np.arccos(np.clip(abs(np.einsum("ni,ni->n", g, warp)), 0, 1))).max()
    dimensions = np.linalg.norm(jacobian, axis=1) * 2
    wavelength = np.maximum(2, dimensions.sum(axis=1))
    critical = pi*pi*bending / (wavelength[:, None]**2*material)
    wrinkle = (2*wavelength[:, None]/pi) * np.sqrt(np.maximum(0, 1-magnitude-critical))
    return {"fiber_deg": float(peak_fiber), "slip_mm": float(np.linalg.norm(flat-seed, axis=1).max()),
            "wrinkle_mm": float(wrinkle.max())}


def samples():
    def width(x):
        distance, _ = quad(lambda a: np.linalg.norm(tangent(a, 0., .375, 0)), 0, x, epsabs=1e-8)
        return abs(distance)

    lap = (brentq(lambda x: width(x) - 1.2, -8, 0), brentq(lambda x: width(x) - 1.2, 0, 8), -8, 8)
    pieces = [((-8, 0, -8, 0), .125), ((-8, 0, 0, 8), .125), ((0, 8, -8, 8), .125), (lap, .375)]
    return {key: [evaluate(bounds, depth, angle, bending) for bounds, depth in pieces]
            for key, angle, bending in (("locked", .1, .0001), ("released", 8., 1.))}


if __name__ == "__main__":
    import json

    print(json.dumps(samples(), indent=2))
