"""Independent E59E benchmark using structured brick meshes and a Q1 heat model.

Run with the Linux solver image: python contact_fe_reference.py.
The reference has its own mesh, deck, output parser and thermal implementation.
"""

import json
from itertools import product
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


BRICK = ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))
FACE = np.array(BRICK)[:4, :2]
GAUSS = (0.5 - 0.5 / np.sqrt(3), 0.5 + 0.5 / np.sqrt(3))


def brick_grid(x, y, z, node_offset, element_offset):
    points = np.array(list(product(x, y, z)))
    tags = np.arange(1 + node_offset, 1 + node_offset + len(points)).reshape(len(x), len(y), len(z))
    elements = []
    for i, j, k in product(range(len(x) - 1), range(len(y) - 1), range(len(z) - 1)):
        element = len(elements) + 1 + element_offset
        elements.append((element, tuple(tags[i+a, j+b, k+c] for a, b, c in BRICK), k))
    return points, elements, tags[:, :, 0].ravel(), tags[:, :, -1].ravel()


def mechanical(directory, subdivisions, clamp):
    stop = brick_grid(*(np.linspace(-2.25, 2.25, 2 * subdivisions + 1),) * 2,
                      np.linspace(0, 2., subdivisions + 1), 0, 0)
    slider = brick_grid(*(np.linspace(-1., 1., subdivisions + 1),) * 2,
                        np.linspace(2.05, 4.05, subdivisions + 1), len(stop[0]), len(stop[1]))
    lines = ["*HEADING", "E59E independent structured brick verification", "*NODE,NSET=NODES"]
    lines.extend(f"{node},{x:.10g},{y:.10g},{z:.10g}" for node, (x, y, z) in
                 enumerate(np.vstack([stop[0], slider[0]]), 1))
    for name, grid, plane, thickness_index, side in (("BASE", stop, stop[2], subdivisions - 1, "S2"),
                                                     ("PAD", slider, slider[3], 0, "S1")):
        lines.append(f"*ELEMENT,TYPE=C3D8,ELSET={name}")
        lines.extend(",".join(map(str, (element, *nodes))) for element, nodes, _ in grid[1])
        lines.append(f"*NSET,NSET={name}_PLATEN")
        lines.extend(",".join(map(str, plane[i:i + 10])) for i in range(0, len(plane), 10))
        lines.append(f"*SURFACE,TYPE=ELEMENT,NAME={name}_FACE")
        lines.extend(f"{element},{side}" for element, _, level in grid[1] if level == thickness_index)
    lines += ["*MATERIAL,NAME=BASE", "*ELASTIC", "3000,0.3", "*SOLID SECTION,ELSET=BASE,MATERIAL=BASE",
              "*MATERIAL,NAME=PAD", "*HYPERELASTIC,NEO HOOKE", "10,0.02", "*SOLID SECTION,ELSET=PAD,MATERIAL=PAD",
              "*SURFACE INTERACTION,NAME=PAIR", "*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR", "1000",
              "*FRICTION", "0.22,200", "*CONTACT PAIR,INTERACTION=PAIR,TYPE=SURFACE TO SURFACE", "PAD_FACE,BASE_FACE"]
    leader = slider[3][0]
    for node in slider[3][1:]:
        lines += ["*EQUATION", "2", f"{node},3,1,{leader},3,-1"]
    for stage in range(3):
        lines += ["*STEP,NLGEOM,INC=180", "*STATIC", "0.1,1,0.00001,0.1", "*BOUNDARY,OP=NEW",
                  "BASE_PLATEN,1,3,0", "PAD_PLATEN,2,2,0", f"PAD_PLATEN,1,1,{0.35 if stage == 2 else 0}"]
        if stage == 0:
            lines.append(f"{leader},3,3,-0.09")
        elif stage == 1:
            lines += ["*CLOAD", f"{leader},3,{-clamp}"]
        lines += ["*NODE PRINT,NSET=NODES", "U", "*NODE PRINT,NSET=BASE_PLATEN,TOTALS=ONLY", "RF", "*END STEP"]
    (directory / "brick.inp").write_text("\n".join(lines) + "\n", encoding="ascii")
    with (directory / "brick.log").open("wb") as log:
        result = run(["ccx", "-i", "brick"], cwd=directory, timeout=120, check=False, stdout=log, stderr=log)
    if result.returncode:
        raise RuntimeError((directory / "brick.log").read_text()[-1800:])
    output = (directory / "brick.dat").read_text().splitlines()
    samples = []
    for index, line in enumerate(output):
        if line.startswith(" displacements"):
            values = [tuple(map(float, row.split()[1:])) for row in output[index + 2:index + 2 + len(stop[0]) + len(slider[0])]]
            samples.append([float(line.split()[-1]), np.array(values), None])
        elif line.startswith(" total force"):
            samples[-1][-1] = np.array(tuple(map(float, output[index + 2].split())))
    if len(samples) < 30 or samples[-1][0] != 3:
        raise RuntimeError("Incomplete independent contact histories")
    return stop, slider, samples


def brick_area(corners):
    a, b, c, d = corners
    return (np.linalg.norm(np.cross(b - a, c - a)) + np.linalg.norm(np.cross(c - a, d - a))) / 2


def quadrature():
    node_coordinates = np.array(BRICK)
    for location in product(GAUSS, repeat=3):
        factors = np.where(node_coordinates, location, 1 - np.array(location))
        values = np.prod(factors, axis=1)
        derivatives = values[:, None] * (2 * node_coordinates - 1) / factors
        yield values, derivatives


def sparse_blocks(blocks, nodes, size):
    rows = np.broadcast_to(nodes[:, :, None], blocks.shape)
    cols = np.broadcast_to(nodes[:, None, :], blocks.shape)
    return coo_matrix((blocks.ravel(), (rows.ravel(), cols.ravel())), shape=(size, size)).tocsr()


def conductance_links(points, base_grid, top_nodes, bottom_faces, contact_area):
    def face_weights(xy):
        return np.prod(np.where(FACE, xy, 1 - xy), axis=1)

    size = top_nodes.shape[0]
    links = []
    for face, area in zip(bottom_faces, contact_area):
        for location in product(GAUSS, repeat=2):
            pad_weights = face_weights(np.array(location))
            xy = pad_weights @ points[face, :2]
            i, j = np.searchsorted(base_grid, xy, side="right") - 1
            if min(i, j) < 0 or max(i, j) >= size - 1:
                continue
            start = base_grid[[i, j]]
            base_weights = face_weights((xy - start) / (base_grid[[i + 1, j + 1]] - start))
            base = [top_nodes[i+a, j+b] for a, b in FACE]
            links.append((np.r_[face, base], np.r_[pad_weights, -base_weights], area * 0.5 / 4))
    return links


def heat_history(stop, slider, samples, contact, subdivisions):
    points = np.vstack([stop[0], slider[0]])
    cells = np.array([nodes for _, nodes, _ in stop[1] + slider[1]]) - 1
    fixed = np.r_[stop[2], slider[3]] - 1
    free = np.setdiff1d(np.arange(len(points)), fixed)
    base_grid = np.linspace(-2.25, 2.25, 2 * subdivisions + 1)
    base_top = stop[3].reshape(len(base_grid), len(base_grid)) - 1
    compute = list(quadrature())
    mass = np.zeros((len(cells), 8, 8))
    for weights, gradient in compute:
        jac = np.swapaxes(points[cells], 1, 2) @ gradient
        mass += np.linalg.det(jac)[:, None, None] * np.outer(weights, weights) / 8
    capacity = sparse_blocks(mass, cells, len(points))
    theta = np.full(len(points), 20.)
    previous = 0.
    flow = []
    tip = slider[3][0] - 1
    for time, displacement, reaction in samples:
        geometry = points + displacement
        dt = time - previous
        previous = time
        stiffness = np.zeros_like(mass)
        for _, gradient in compute:
            jac = np.swapaxes(geometry[cells], 1, 2) @ gradient
            jac_inverse = np.linalg.inv(jac)
            gradient_global = gradient @ jac_inverse
            stiffness += np.linalg.det(jac)[:, None, None] * (gradient_global @ np.swapaxes(gradient_global, 1, 2)) / 8
        matrix = capacity / dt + sparse_blocks(stiffness, cells, len(points))
        links = []
        if -displacement[tip, 2] > 0.05 and reaction[2] > 0.1:
            areas = [brick_area(face) for face in geometry[contact]]
            links = conductance_links(geometry, base_grid, base_top, contact, areas)
            nodes, weights, coefficients = map(np.array, zip(*links))
            coupling = coefficients[:, None, None] * weights[:, :, None] * weights[:, None, :]
            matrix += sparse_blocks(coupling, nodes, len(points))
        right_hand = capacity @ theta / dt
        theta[fixed] = [20] * len(stop[2]) + [70] * len(slider[3])
        theta[free] = spsolve(matrix[free, :][:, free], right_hand[free] - matrix[free, :][:, fixed] @ theta[fixed])
        flow.append(sum(coefficient * np.dot(weights, theta[nodes]) for nodes, weights, coefficient in links) / 1000)
    return flow


def reference(subdivisions, clamp):
    with TemporaryDirectory() as directory:
        stop, slider, samples = mechanical(Path(directory), subdivisions, clamp)
        points = np.vstack([stop[0], slider[0]])
        contact = np.array([nodes[:4] for _, nodes, level in slider[1] if level == 0]) - 1
        top_node = slider[3][0] - 1
        summary = []
        heat = heat_history(stop, slider, samples, contact, subdivisions)
        for (time, displacement, reaction), flux in zip(samples, heat):
            sides = (points + displacement)[contact]
            area = sum(brick_area(face) for face in sides)
            approach = -displacement[top_node, 2]
            summary.append({"time_s": time, "approach_mm": approach, "normal_n": reaction[2],
                            "mean_pressure_mpa": max(0., reaction[2] / area), "tangent_n": np.linalg.norm(reaction[:2]),
                            "heat_flow_w": flux})
        return summary


if __name__ == "__main__":
    print(json.dumps({str(clamp): reference(5, clamp) for clamp in (50, 65)}, allow_nan=False))
