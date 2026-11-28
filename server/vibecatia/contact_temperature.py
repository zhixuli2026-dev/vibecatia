"""Transient heat balance on the deformed volumes of a sliding contact study."""

from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree


GRADIENT = np.array([[-1., -1., -1.], [1., 0, 0], [0, 1., 0], [0, 0, 1.]])
QUADRATURE = np.array([(2/3, 1/6, 1/6), (1/6, 2/3, 1/6), (1/6, 1/6, 2/3)])


@dataclass
class Interface:
    moving: np.ndarray
    stop: np.ndarray
    weight: np.ndarray
    area: float
    traction: float
    point: np.ndarray
    slip_mm: float


class ThermalMesh:
    def __init__(self, moving, stop, request):
        self.request = request
        self.nodes = moving.solid.nodes | stop.solid.nodes
        self.index = {tag: index for index, tag in enumerate(self.nodes)}
        self.points = np.array(list(self.nodes.values()))
        self.elements = []
        self.capacity = np.zeros(len(self.nodes))
        self.fixed = {}
        self.interfaces = []
        for mesh, geometry in ((moving, request.moving), (stop, request.stop)):
            corners = self.indices([tetra[:4] for tetra in mesh.solid.tetrahedra.values()])
            volume = abs(np.linalg.det(jacobian(self.points[corners]))) / 6
            # Newton millimetres per kelvin, using the undeformed mass.
            np.add.at(self.capacity, corners.ravel(), np.repeat(
                geometry.density_kg_m3 * geometry.specific_heat_j_kg_k * volume * 2.5e-7, 4))
            self.elements.append((corners, geometry.conductivity_w_m_k))
            for node in mesh.platen:
                index = self.index[node]
                if self.capacity[index] > 0:
                    self.fixed[index] = geometry.platen_temperature_c
            self.interfaces.append({key: self.indices(face) for key, face in mesh.contact.items()})
        self.fixed_nodes = np.array(list(self.fixed), dtype=int)
        self.free = np.setdiff1d(np.flatnonzero(self.capacity), self.fixed_nodes)
        self.temperature = np.full(len(self.nodes), request.initial_temperature_c, dtype=float)
        self.previous = self.points
        self.reference_inverse = [np.linalg.inv(jacobian(self.points[corners])) for corners, _ in self.elements]

    def indices(self, array):
        return np.vectorize(self.index.__getitem__, otypes=[int])(list(array))

    def interface(self, points, pressure):
        moving, stop = self.interfaces
        stops = np.array(list(stop.values()))
        triangles = points[stops, :2]
        centers = triangles.mean(axis=1)
        tree = cKDTree(centers)
        triangle_radius = np.linalg.norm(triangles - centers[:, None], axis=2).max()
        result = []
        for key, stresses in pressure.items():
            stresses = np.asarray(stresses)
            if not np.isfinite(stresses).all():
                raise ValueError("接触求解输出包含无效压力。")
            load = stresses[stresses[:, 0] > 0]
            if not len(load):
                continue
            nodes = moving[key]
            triangle = points[nodes]
            area = np.linalg.norm(np.cross(triangle[1] - triangle[0], triangle[2] - triangle[0])) / 2
            traction = float(np.linalg.norm(load[:, 1:], axis=1).mean())
            for moving_weights in QUADRATURE:
                position = moving_weights @ triangle
                xy = position[:2]
                candidates = tree.query_ball_point(xy, triangle_radius + 1e-8)
                for candidate in candidates:
                    master_weights = barycentric(triangles[candidate], xy)
                    if not np.all(master_weights >= -1e-8):
                        continue
                    master_nodes = stops[candidate]
                    relative = (moving_weights @ (points[nodes] - self.previous[nodes])
                                - master_weights @ (points[master_nodes] - self.previous[master_nodes]))
                    velocity = float(np.linalg.norm(relative[:2]))
                    result.append(Interface(nodes, master_nodes, np.r_[moving_weights, -master_weights],
                                            float(area / len(QUADRATURE)), traction, position, velocity))
                    break
        return result

    def step(self, displacement, pressure, dt, friction_storage):
        points = self.points + np.array([displacement[tag] for tag in self.nodes])
        if not np.isfinite(points).all():
            raise ValueError("接触求解输出包含无效位移。")
        node_rows, node_cols, values = [], [], []
        largest_strain = None

        def assemble(indices, stiffness):
            node_rows.append(np.broadcast_to(indices[:, :, None], stiffness.shape).ravel())
            node_cols.append(np.broadcast_to(indices[:, None, :], stiffness.shape).ravel())
            values.append(stiffness.ravel())

        for index, (corners, conductivity) in enumerate(self.elements):
            blocks = points[corners]
            transform = jacobian(blocks)
            deformation = transform @ self.reference_inverse[index]
            if np.min(np.linalg.det(deformation)) <= 0:
                raise ValueError("有限变形造成四面体反转，请修订夹紧力或网格。")
            gradient = GRADIENT @ np.linalg.inv(transform)
            volume = abs(np.linalg.det(transform)) / 6
            assemble(corners, conductivity * volume[:, None, None] * (gradient @ np.swapaxes(gradient, 1, 2)))
            if index == 0:
                strain = np.abs(np.log(np.linalg.svd(deformation, compute_uv=False))).max(axis=1)
                worst = int(np.argmax(strain))
                largest_strain = float(strain[worst]), blocks[worst].mean(axis=0)

        interface = self.interface(points, pressure)
        # Tangential penalty storage is evaluated at the interface quadrature, and its change is
        # removed from tangential work before the remaining energy is split as generated heat.
        storage = sum(item.traction**2 * item.area for item in interface) / (2 * self.request.tangential_penalty_mpa_mm)
        friction_work = sum(item.area * item.traction * item.slip_mm for item in interface)
        released = max(0., friction_work - (storage - friction_storage)) if friction_work else 0.
        source = np.zeros_like(self.temperature)
        for item in interface:
            indices = np.r_[item.moving, item.stop]
            conductance = item.area * self.request.interface_conductance_w_m2_k * 0.001
            assemble(indices[None, :], conductance * np.outer(item.weight, item.weight)[None, :, :])
            if friction_work:
                power = released * (item.area * item.traction * item.slip_mm) / (dt * friction_work)
                split = self.request.moving_heat_partition
                np.add.at(source, item.moving, power * split * item.weight[:3])
                np.add.at(source, item.stop, power * (split - 1) * item.weight[3:])

        shape = (len(self.nodes), len(self.nodes))
        conduct = coo_matrix((np.concatenate(values), (np.concatenate(node_rows), np.concatenate(node_cols))),
                             shape=shape).tocsr()
        capacity_rate = self.capacity / dt
        implicit = conduct + diags(capacity_rate)
        right_hand = source + capacity_rate * self.temperature
        new = self.temperature.copy()
        new[self.fixed_nodes] = list(self.fixed.values())
        new[self.free] = spsolve(implicit[self.free, :][:, self.free],
                                 right_hand[self.free] - implicit[self.free, :][:, self.fixed_nodes] @ new[self.fixed_nodes])
        if not np.isfinite(new).all():
            raise ValueError("热传导求解产生无效温度。")
        reservoir_power = (implicit @ new - right_hand)[self.fixed_nodes]
        stored = float(np.dot(self.capacity, new - self.temperature))
        thermal_balance = stored - dt * (sum(reservoir_power) + sum(source))
        interface_flux = sum(item.area * np.dot(item.weight, new[np.r_[item.moving, item.stop]]) for item in interface)
        interface_area = sum(item.area for item in interface)
        self.temperature, self.previous = new, points
        return (float(interface_flux * self.request.interface_conductance_w_m2_k * 1e-6), interface_area,
                storage, released, float(thermal_balance), largest_strain)


def jacobian(blocks):
    return np.swapaxes(blocks[:, 1:] - blocks[:, :1], 1, 2)


def barycentric(triangle, point):
    v1, v2 = triangle[1:] - triangle[0]
    delta = point - triangle[0]
    determinant = v1[0] * v2[1] - v1[1] * v2[0]
    if abs(determinant) < 1e-14:
        return np.array([-1., -1., -1.])
    first = (delta[0] * v2[1] - delta[1] * v2[0]) / determinant
    second = (v1[0] * delta[1] - v1[1] * delta[0]) / determinant
    return np.array([1 - first - second, first, second])
