"""E61B reference with a distinct solid discretization and independent elastic springback.

The forming stage uses the same nominal tools and material on a denser standard
brick mesh. Unloading uses a separately assembled three-dimensional elasticity
problem on the deformed mesh and its integration-point stresses.
"""

import json
from itertools import product
from os import environ
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

from vibecatia.sheet_forming_model import SheetFormingStudy
from vibecatia.sheet_forming_solver import _meshes, _write


CORNERS = np.array(((-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                    (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)))


def _formed(directory, request):
    bodies = _meshes(request, 30, 4, 0.6)
    path = directory / "reference.inp"
    _write(path, request, bodies, 0.6)
    definition = path.read_text().replace("TYPE=C3D8I", "TYPE=C3D8").split("*END STEP")[0]
    path.write_text(definition + "*EL PRINT,ELSET=SHEET\nS\n*END STEP\n", encoding="ascii")
    with (directory / "reference.log").open("w") as log:
        process = run(["ccx", "-i", "reference"], cwd=directory, stdout=log, stderr=log, timeout=220,
                      env={**environ, "LD_LIBRARY_PATH": "/opt/vibecatia/solvers", "OMP_NUM_THREADS": "1",
                           "OPENBLAS_NUM_THREADS": "1"})
    if process.returncode:
        raise RuntimeError((directory / "reference.log").read_text()[-1400:])
    blank = bodies[0][1]
    lines = (directory / "reference.dat").read_text().splitlines()
    xyz = np.full((blank.tags.size, 3), np.nan)
    stress = np.full((len(blank.cells), 8, 6), np.nan)
    for index, line in enumerate(lines):
        if not line.rstrip().endswith("0.1000000E+01"):
            continue
        if "displacements" in line:
            for node, *values in (item.split() for item in lines[index+2:index+2+len(xyz)]):
                xyz[int(node) - 1] = values
        elif "stresses" in line:
            for element, point, *values in (item.split() for item in lines[index+2:index+2+8*len(stress)]):
                stress[int(element)-1, int(point)-1] = values
    if not np.isfinite(xyz).all() or not np.isfinite(stress).all():
        raise RuntimeError("Independent forming solution has incomplete state at full tooling stroke")
    return blank, blank.points.reshape(-1, 3) + xyz, stress


def _release(shape, deformed, stress, young, poisson):
    dofs = 3 * len(deformed)
    rhs = np.zeros(dofs)
    rows, columns, weights = [], [], []
    mu = young / (2*(1 + poisson))
    lam = 2*mu*poisson / (1 - 2*poisson)
    material = np.diag([2*mu]*3 + [mu]*3)
    material[:3, :3] += lam
    # CalculiX orders the two-point integrations with r changing first.
    stations = [tuple(reversed(coords)) for coords in product((-1/np.sqrt(3), 1/np.sqrt(3)), repeat=3)]
    derivatives = []
    for station in stations:
        shape_functions = 1 + CORNERS * station
        derivatives.append(np.prod(shape_functions, axis=1)[:, None] * CORNERS / (8 * shape_functions))
    for tag, connectivity, _ in shape.cells:
        nodes = np.array(connectivity) - 1
        point_dofs = (3 * nodes[:, None] + np.arange(3)).ravel()
        matrix = np.zeros((24, 24))
        for point, dN in enumerate(derivatives):
            jac = deformed[nodes].T @ dN
            volume = np.linalg.det(jac)
            if volume <= 0:
                raise RuntimeError("Reference sheet contains an inverted cell")
            dx, dy, dz = (dN @ np.linalg.inv(jac)).T
            B = np.zeros((6, 24))
            B[0, 0::3], B[1, 1::3], B[2, 2::3] = dx, dy, dz
            B[3, 0::3], B[3, 1::3] = dy, dx
            B[4, 0::3], B[4, 2::3] = dz, dx
            B[5, 1::3], B[5, 2::3] = dz, dy
            matrix += B.T @ material @ B * volume
            rhs[point_dofs] -= B.T @ stress[tag-1, point] * volume
        rows.extend(np.repeat(point_dofs, 24))
        columns.extend(np.tile(point_dofs, 24))
        weights.extend(matrix.ravel())
    nx, ny, _ = shape.tags.shape
    guarded = np.r_[3*(shape.tags[nx//2].ravel()-1), 3*(shape.tags[:, ny//2].ravel()-1)+1,
                    3*(shape.tags[nx//2, ny//2, 0]-1)+2]
    free = np.setdiff1d(np.arange(dofs), guarded)
    stiffness = coo_matrix((weights, (rows, columns)), shape=(dofs, dofs)).tocsr()
    movement = np.zeros(dofs)
    movement[free] = spsolve(stiffness[free, :][:, free], rhs[free])
    return deformed + movement.reshape(-1, 3)


def _observations(original, loaded, released):
    middle = lambda state: (state[:, :, 0, :] + state[:, :, -1, :]) / 2
    first, last = middle(loaded), middle(released)
    def direction(grid):
        dx = (grid[2:, 1:-1] - grid[:-2, 1:-1]) / (original[2:, 1:-1, 0, 0] - original[:-2, 1:-1, 0, 0])[:, :, None]
        dy = (grid[1:-1, 2:] - grid[1:-1, :-2]) / (original[1:-1, 2:, 0, 1] - original[1:-1, :-2, 0, 1])[:, :, None]
        return dx, dy
    normal = np.cross(*direction(first))
    normal /= np.linalg.norm(normal, axis=-1)[:, :, None]
    thickness = np.einsum("ijk,ijk->ij", loaded[1:-1, 1:-1, -1] - loaded[1:-1, 1:-1, 0], normal)
    delta = last[:, first.shape[1]//2, 2] - first[:, first.shape[1]//2, 2]
    delta -= delta[len(delta)//2]
    risk = []
    for surface in (loaded[:, :, 0], loaded[:, :, -1]):
        derivatives = np.stack(direction(surface), axis=-1)
        a, b = np.linalg.svd(derivatives, compute_uv=False).transpose(2, 0, 1)
        limits = np.interp(np.log(b), [-0.25, 0, 0.25], [0.4, 0.06, 0.4])
        risk.extend(abs(surface[1:-1, 1:-1, 0][np.log(a) > limits]).tolist())
    return {"springback_mm": float(np.max(abs(delta))), "minimum_thickness_mm": float(thickness.min()),
            "risk_abs_x_mm": [float(min(risk)), float(max(risk))] if risk else []}


def reference(direction, depth):
    request = SheetFormingStudy(blank="blank", material={
        "name": "Independent reference", "rolling_direction": direction, "young_mpa": 70000, "poisson": 0.32,
        "yield_mpa": 180, "hardening_mpa": 2000, "plastic_strain_ratios": [1.7, 1.1, 2.2],
        "forming_limit": [[-0.25, 0.4], [0, 0.06], [0.25, 0.4]],
    }, tool={"punch_width_mm": 9, "punch_radius_mm": 2, "die_opening_mm": 12, "die_radius_mm": 2,
             "stroke_mm": depth, "clamp_length_mm": 3, "friction": 0.08},
        in_plane_size_mm=1.05, through_thickness_elements=4)
    with TemporaryDirectory() as folder:
        blank, loaded, stress = _formed(Path(folder), request)
        released = _release(blank, loaded, stress, 70000, 0.32)
        return _observations(blank.points, loaded.reshape(blank.points.shape), released.reshape(blank.points.shape))


if __name__ == "__main__":
    for direction, depth in (("X", 3.0), ("Y", 1.8)):
        print(json.dumps({"rolling": direction, "depth_mm": depth, **reference(direction, depth)}, allow_nan=False), flush=True)
