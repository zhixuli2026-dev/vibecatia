"""Solve internal mate dimensions against external assembly planes."""

import numpy as np
from scipy.optimize import least_squares

from . import assembly_model as spec
from .assembly_solver import TOLERANCE, resolve_datum


def apply(document, definitions, assets, bindings, path, reports):
    from .assembly import build
    from .flexible_assembly import _driven_mates, variant_source

    by_id = {item.id: item for item in document.instances}
    internal = {}
    for instance, name, drive in bindings:
        child = definitions[by_id[instance].source][1]
        mate = next((entry for entry in child.mates if entry.id == name), None)
        if not isinstance(mate, spec.PlaneMate):
            raise ValueError(f"{instance}/{name} 需要来源中的平面间隙配合。")
        internal[instance, name] = mate

    def candidate(values):
        changes = {}
        for (instance, name, _), gap in zip(bindings, values):
            changes.setdefault(instance, {})[name] = float(gap)
        instances, variants = [], {}
        for item in document.instances:
            if item.id in changes:
                title, child = definitions[item.source]
                adjusted = _driven_mates(child, changes[item.id], (*path, item.id))
                source = variant_source(item.source, adjusted)
                variants[source] = title, adjusted
                item = item.model_copy(update={"source": source, "mate_drives": {}})
            instances.append(item)
        return document.model_copy(update={"instances": instances}), variants

    parts = {}
    def evaluate(values):
        active, variants = candidate(values)
        sources = {**definitions, **variants}
        positions, root_shapes = {}, {}
        build(active, sources, assets, exported=(parts, positions), local_shapes=root_shapes)
        members = {item.id: item for item in active.instances}
        publications = {item.id: parts[item.source].publications for item in active.instances if item.source in parts}
        errors = []
        for instance, name, drive in bindings:
            target = resolve_datum(drive.target, root_shapes, publications)
            target_pose = positions[None][target.instance]
            normal = target_pose.rotation.apply(target.normal)
            target_point = target_pose.point(target.point) + drive.offset * normal
            child = members[instance].source
            moving = getattr(internal[instance, name], drive.moving)
            member = next(item for item in sources[child][1].instances if item.id == moving.instance)
            if member.source in parts:
                geometry, published = parts[member.source].shape, parts[member.source].publications
            else:
                geometry = build(sources[member.source][1], sources, assets, exported=(parts, {}))[0]
                published = {}
            datum = resolve_datum(moving, {member.id: geometry}, {member.id: published})
            placed = positions[None][instance].compose(positions[child][member.id])
            if np.linalg.norm(np.cross(normal, placed.rotation.apply(datum.normal))) > TOLERANCE:
                raise ValueError(f"{instance}/{name} 的活动面与外部参考平面不平行。")
            errors.append(float(np.dot(placed.point(datum.point) - target_point, normal)))
        return np.array(errors)

    initial = np.array([internal[instance, name].gap for instance, name, _ in bindings], dtype=float)
    # The inner rigid solver has a geometric tolerance. Probe a resolvable displacement in millimetres.
    def jacobian(values):
        baseline = evaluate(values)
        step = 0.05
        return np.column_stack([(evaluate(values + axis * step) - baseline) / step for axis in np.eye(len(values))])

    solution = least_squares(evaluate, initial, jac=jacobian, max_nfev=30, ftol=1e-11, xtol=1e-11, gtol=1e-11)
    for (instance, name, drive), gap, error in zip(bindings, solution.x, solution.fun):
        if abs(error) > TOLERANCE:
            raise ValueError(f"{instance}/{name} 的外部平面约束无法满足，剩余距离 {abs(error):.6g} mm。")
        reports["/".join((*path, instance, name))] = {
            "target": drive.target.model_dump(mode="json"), "moving": drive.moving, "offset_mm": drive.offset,
            "resolved_gap_mm": float(gap), "residual_mm": float(error)}
    result, variants = candidate(solution.x)
    definitions.update(variants)
    return result
