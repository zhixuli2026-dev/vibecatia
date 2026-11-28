"""One-dimensional slider contact with elastic compliance and conservative heat flow."""

from math import ceil, sqrt, tanh

import numpy as np
from scipy.integrate import solve_ivp


class Slab:
    def __init__(self, material, area):
        self.cells = material.thermal_cells
        self.depth_mm = material.depth_mm / self.cells
        self.initial = material.temperature_c
        self.capacity = material.heat_capacity_j_k / self.cells
        self.conductance = (material.conductivity_w_m_k or 0) * area * 1e-3 / self.depth_mm if self.cells > 1 else 0
        self.boundary_resistance = 0.5 / self.conductance if self.conductance else 0

    def temperatures(self, energy):
        return self.initial + energy / self.capacity

    def fluxes(self, temperatures, boundary):
        rate = np.zeros(self.cells)
        internal = self.conductance * np.diff(temperatures)
        rate[:-1] += internal
        rate[1:] -= internal
        rate[0] += boundary
        return rate

    def centers(self):
        return [(index + 0.5) * self.depth_mm for index in range(self.cells)]


def run(request, moving, stop):
    direction = moving.normal_at()
    if direction.dot(stop.normal_at()) > -1 + 1e-10:
        raise ValueError("滑块面和止挡面需要相对且平行。")
    gap = (stop.center() - moving.center()).dot(direction)
    if gap < -1e-7:
        raise ValueError("滑块与止挡已越过初始接触位置。")
    gap = max(0.0, gap)
    contact = moving.translate(direction * gap).intersect(stop)
    area = sum(face.area for item in contact or () for face in item.faces())
    if area < 1e-6:
        raise ValueError("两张接触面沿滑动方向没有面域交叠。")

    first, second = request.moving_material, request.stop_material
    stiffness = area / (first.depth_mm / first.modulus_mpa + second.depth_mm / second.modulus_mpa)
    friction_limit = request.guide_friction * request.guide_preload_n
    mass = request.mass_kg
    slab_moving, slab_stop = Slab(first, area), Slab(second, area)
    split = 6 + slab_moving.cells
    r_moving, r_stop = slab_moving.boundary_resistance, slab_stop.boundary_resistance
    coupling = request.conductance_w_k
    conductance = coupling / (1 + coupling * (r_moving + r_stop))
    frequency = sqrt(stiffness * 1000 / mass)
    thermal_rate = conductance * (1 / slab_moving.capacity + 1 / slab_stop.capacity) + max(
        4 * slab_moving.conductance / slab_moving.capacity, 4 * slab_stop.conductance / slab_stop.capacity,
    )
    friction_rate = friction_limit * 1000 / mass
    max_step = min(request.sample_step_s, 0.15 / max(frequency, thermal_rate, friction_rate))
    if request.duration_s / max_step > 50000:
        raise ValueError("接触或热传导时间尺度过短。请缩短求解范围或检查材料与导轨条件。")

    def forces(position, velocity):
        compression = max(0.0, position - gap)
        elastic = stiffness * compression
        reaction = max(0.0, elastic + request.damping_ns_mm2 * compression * velocity)
        guide = friction_limit * tanh(velocity)
        return compression, elastic, reaction, guide

    evaluations = 0

    def boundary(compression, dissipation, left, right):
        if compression <= 0:
            return 0.0, 0.0
        heat_moving = dissipation * request.heat_share_moving
        heat_stop = dissipation * (1 - request.heat_share_moving)
        transfer = conductance * (right - left + r_stop * heat_stop - r_moving * heat_moving)
        return heat_moving + transfer, heat_stop - transfer

    def derivatives(_, state):
        nonlocal evaluations
        evaluations += 1
        if evaluations > 800000:
            raise ValueError("求解迭代超出预算，请缩短求解时间或降低刚度比。")
        position, velocity = state[:2]
        compression, elastic, reaction, guide = forces(position, velocity)
        net = request.force_n - reaction - guide
        dissipation = (reaction - elastic) * velocity / 1000
        left, right = slab_moving.temperatures(state[6:split]), slab_stop.temperatures(state[split:])
        axial, block = boundary(compression, dissipation, left[0], right[0])
        return (velocity, net * 1000 / mass, request.force_n * velocity / 1000, guide * velocity / 1000, dissipation, net,
                *slab_moving.fluxes(left, axial), *slab_stop.fluxes(right, block))

    def touch(_, state):
        return state[0] - gap

    touch.direction = 1
    times = np.linspace(0, request.duration_s, ceil(request.duration_s / request.sample_step_s) + 1)
    initial = np.zeros(6 + slab_moving.cells + slab_stop.cells)
    initial[1] = request.initial_speed_mm_s
    result = solve_ivp(derivatives, (0, request.duration_s), initial, t_eval=times, events=touch,
                       max_step=max_step, rtol=1e-8, atol=1e-10, method="DOP853")
    if not result.success or not np.isfinite(result.y).all():
        raise ValueError("未能完成接触积分，请检查载荷和材料参数。")

    samples = []
    initial_energy = mass * (request.initial_speed_mm_s / 1000)**2 / 2
    for time, state in zip(result.t, result.y.T):
        position, velocity, work, guide_heat, contact_heat, impulse = state[:6]
        compression, elastic, reaction, _ = forces(position, velocity)
        stored = mass * (velocity / 1000)**2 / 2 + elastic * compression / 2000
        moving_heat, stop_heat = state[6:split].sum(), state[split:].sum()
        left, right = slab_moving.temperatures(state[6:split]), slab_stop.temperatures(state[split:])
        dissipation = (reaction - elastic) * velocity / 1000
        axial, block = boundary(compression, dissipation, left[0], right[0])
        samples.append({
            "time_s": float(time), "travel_mm": float(position), "speed_mm_s": float(velocity),
            "reaction_n": reaction, "pressure_mpa": reaction / area,
            "moving_temperature_c": float(first.temperature_c + moving_heat / first.heat_capacity_j_k),
            "stop_temperature_c": float(second.temperature_c + stop_heat / second.heat_capacity_j_k),
            "moving_surface_c": float(left[0] + axial * r_moving), "stop_surface_c": float(right[0] + block * r_stop),
            "moving_cells_c": left.tolist(), "stop_cells_c": right.tolist(),
            "external_work_j": float(work), "guide_heat_j": float(guide_heat), "contact_heat_j": float(contact_heat),
            "energy_residual_j": float(stored - initial_energy - work + guide_heat + contact_heat),
            "momentum_residual_ns": float(mass * (velocity - request.initial_speed_mm_s) / 1000 - impulse),
            "thermal_residual_j": float(moving_heat + stop_heat - contact_heat),
        })
    impacts = [float(time) for time, state in zip(result.t_events[0], result.y_events[0]) if state[1] > 1e-9 or
               (time <= 1e-10 and gap == 0 and initial[1] == 0 and request.force_n > 0)]
    return {"gap_mm": gap, "area_mm2": area, "stiffness_n_mm": stiffness, "direction": tuple(direction),
            "impact_times_s": impacts, "sampled_peak_reaction_n": max(sample["reaction_n"] for sample in samples),
            "thermal_depths_mm": {"moving": slab_moving.centers(), "stop": slab_stop.centers()},
            "samples": samples}
