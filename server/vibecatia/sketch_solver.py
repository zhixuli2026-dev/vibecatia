"""Solve native planar sketch dimensions and entity relationships."""

from dataclasses import dataclass
from math import atan2, degrees
from typing import Callable

import numpy as np
from scipy.optimize import approx_fprime, least_squares

from . import model


TOLERANCE = 1e-6
RANK_TOLERANCE = 1e-7


@dataclass(frozen=True)
class Equation:
    id: str
    measure: Callable
    target: tuple[float, ...] = (0.0,)
    reference: str | None = None

    def residual(self, variables):
        return np.asarray(self.measure(variables)) - self.target


def _norm(vector):
    return np.linalg.norm(vector)


def _cross(first, second):
    return first[0] * second[1] - first[1] * second[0]


def _unit(vector):
    return vector / max(_norm(vector), 1e-10)


class Variables:
    def __init__(self, feature):
        self.points = {identifier: index * 2 for index, identifier in enumerate(sorted(feature.points))}
        self.entities = {entity.id: entity for entity in feature.entities}
        sized = [item for item in feature.entities if isinstance(item, (model.SketchCircle, model.SketchSlot, model.SketchEllipse))]
        self.sizes = {entity.id: len(self.points) * 2 + index for index, entity in enumerate(sized)}
        self.seed = np.array([value for identifier in self.points for value in feature.points[identifier]] +
                             [item.minor_radius if isinstance(item, model.SketchEllipse) else item.radius for item in sized], dtype=float)

    def point(self, variables, identifier):
        offset = self.points[identifier]
        return variables[offset:offset + 2]

    def delta(self, variables, points):
        first, second = points
        return self.point(variables, second) - self.point(variables, first)

    def line(self, variables, entity):
        return self.point(variables, entity.points[0]), self.delta(variables, entity.points)

    def circle(self, variables, entity):
        center = self.point(variables, entity.center)
        if isinstance(entity, model.SketchCircle):
            radius = variables[self.sizes[entity.id]]
        else:
            radius = _norm(self.point(variables, entity.points[0]) - center)
        return center, radius

    def bounds(self):
        lower = np.full(self.seed.shape, -np.inf)
        for offset in self.sizes.values():
            lower[offset] = min(1e-8, self.seed[offset] / 2)
        return lower, np.full(self.seed.shape, np.inf)


def _dimension(constraint, measure, dim, unit="mm", bounded=False):
    if constraint.reference:
        return Equation(constraint.id, measure, reference=unit)
    target = dim(constraint.value)
    if (unit == "deg" and not 0 < target < 180) or (bounded and target <= 0):
        raise ValueError(f"约束 {constraint.id} 的目标尺寸超出有效范围。")
    return Equation(constraint.id, measure, (target,))


def _point_constraint(constraint, state, dim):
    if isinstance(constraint, model.SketchCoordinate):
        axis = 0 if constraint.kind == "coordinate_x" else 1
        return _dimension(constraint, lambda x: (state.point(x, constraint.point)[axis],), dim)
    if isinstance(constraint, model.SketchAnchor):
        return Equation(constraint.id, lambda variables: state.point(variables, constraint.point),
                        tuple(map(dim, constraint.position)))

    def measure(variables):
        delta = state.delta(variables, constraint.points)
        if constraint.kind == "coincident":
            return delta
        if constraint.kind in {"horizontal", "delta_y"}:
            return (delta[1],)
        if constraint.kind in {"vertical", "delta_x"}:
            return (delta[0],)
        return (_norm(delta),)

    if isinstance(constraint, model.SketchDimension):
        return _dimension(constraint, measure, dim, bounded=constraint.kind == "distance")
    return Equation(constraint.id, measure)


def _line_relation(kind, first, second):
    if kind == "parallel":
        return (_cross(_unit(first), _unit(second)),)
    if kind == "perpendicular":
        return (float(_unit(first) @ _unit(second)),)
    if kind == "equal_length":
        return (_norm(first) - _norm(second),)
    return (degrees(atan2(abs(_cross(first, second)), float(first @ second))),)


def _entity_constraint(constraint, state, dim, angle_dim):
    references = [state.entities[identifier] for identifier in model.constraint_entities(constraint)]
    first = references[0]

    if isinstance(constraint, model.SketchDirection):
        def direction(x):
            dx, dy = state.delta(x, first.points)
            return degrees(atan2(dy, dx))
        if constraint.reference:
            return Equation(constraint.id, lambda x: (direction(x),), reference="deg")
        desired = angle_dim(constraint.value)
        return Equation(constraint.id, lambda x: ((direction(x) - desired + 180) % 360 - 180,))
    if isinstance(constraint, model.SketchRadius):
        if constraint.kind == "semi_major":
            return _dimension(constraint, lambda x: (_norm(state.delta(x, first.points)),), dim, bounded=True)
        if constraint.kind == "semi_minor" or isinstance(first, model.SketchSlot):
            factor = 2 if constraint.kind == "diameter" else 1
            return _dimension(constraint, lambda x: (factor * x[state.sizes[first.id]],), dim, bounded=True)
        factor = 2 if constraint.kind == "diameter" else 1
        return _dimension(constraint, lambda x: (factor * state.circle(x, first)[1],), dim, bounded=True)
    if isinstance(constraint, model.SketchPointOn):
        def on_entity(x):
            point = state.point(x, constraint.point)
            if isinstance(first, model.SketchLine):
                origin, direction = state.line(x, first)
                return (_cross(point - origin, _unit(direction)),)
            center, radius = state.circle(x, first)
            return (_norm(point - center) - radius,)

        return Equation(constraint.id, on_entity)
    if isinstance(constraint, model.SketchSymmetry):
        def symmetric(x):
            a, b = (state.point(x, identifier) for identifier in constraint.points)
            origin, direction = state.line(x, first)
            unit = _unit(direction)
            return (_cross((a + b) / 2 - origin, unit), float((a - b) @ unit))

        return Equation(constraint.id, symmetric)

    second = references[1]
    if isinstance(first, model.SketchLine) and isinstance(second, model.SketchLine):
        def compare_lines(x):
            return _line_relation(constraint.kind, state.line(x, first)[1], state.line(x, second)[1])

        if isinstance(constraint, model.SketchAngle):
            return _dimension(constraint, compare_lines, angle_dim, unit="deg")
        return Equation(constraint.id, compare_lines)
    if isinstance(first, model.SketchLine) or isinstance(second, model.SketchLine):
        line, circle = (first, second) if isinstance(first, model.SketchLine) else (second, first)
        center, _ = state.circle(state.seed, circle)
        origin, direction = state.line(state.seed, line)
        side = -1 if _cross(center - origin, direction) < 0 else 1

        def tangent_to_line(x):
            center, radius = state.circle(x, circle)
            origin, direction = state.line(x, line)
            return (_cross(center - origin, _unit(direction)) - side * radius,)

        return Equation(constraint.id, tangent_to_line)

    def compare_round_entities(x):
        center_a, radius_a = state.circle(x, first)
        center_b, radius_b = state.circle(x, second)
        if constraint.kind == "concentric":
            return center_a - center_b
        if constraint.kind == "equal_radius":
            return (radius_a - radius_b,)
        target = abs(radius_a - radius_b) if constraint.tangent_mode == "internal" else radius_a + radius_b
        return (_norm(center_a - center_b) - target,)

    return Equation(constraint.id, compare_round_entities)


def _arc_constraint(arc, state):
    def equal_radii(variables):
        center, radius = state.circle(variables, arc)
        end = state.point(variables, arc.points[1])
        return (_norm(end - center) - radius,)

    return Equation("arc-" + arc.id, equal_radii)


def auto_dimensions(feature, prepared, report, entities, dim, angle_dim):
    if report["status"] in {"inconsistent", "redundant"}:
        raise ValueError("请先移除冗余或冲突的草图约束。")
    state = Variables(prepared)
    x = state.seed.copy()
    for point, position in report["points"].items():
        state.point(x, point)[:] = position
    for identifier, offset in state.sizes.items():
        x[offset] = report["radii"][identifier]

    def equation(item):
        return (_entity_constraint(item, state, dim, angle_dim) if model.constraint_entities(item)
                else _point_constraint(item, state, dim))

    equations = [equation(item) for item in prepared.constraints if not getattr(item, "reference", False)]
    equations.extend(_arc_constraint(item, state) for item in prepared.entities if isinstance(item, model.SketchArc))
    gradients = [np.atleast_2d(approx_fprime(x, item.measure, epsilon=1e-7)) for item in equations]
    if gradients:
        _, singular, right = np.linalg.svd(np.vstack(gradients), full_matrices=False)
        basis = list(right[singular > RANK_TOLERANCE])
    else:
        basis = []
    result = list(feature.constraints)
    used = {item.id for item in prepared.constraints}
    sequence = 1

    def add(kind, **fields):
        nonlocal sequence
        while f"auto{sequence}" in used:
            sequence += 1
        identifier = f"auto{sequence}"
        if kind == "axis_angle":
            typ = model.SketchDirection
        elif "entity" in fields:
            typ = model.SketchRadius
        elif "points" in fields:
            typ = model.SketchDimension
        else:
            typ = model.SketchCoordinate
        item = typ(kind=kind, id=identifier, **fields)
        gradient = approx_fprime(x, equation(item).measure, epsilon=1e-7).ravel()
        for vector in basis:
            gradient -= (gradient @ vector) * vector
        length = _norm(gradient)
        if length <= RANK_TOLERANCE:
            return
        if len(result) >= 96:
            raise ValueError("自动标注超出草图约束数上限，请缩小选区。")
        basis.append(gradient / length)
        result.append(item)
        used.add(identifier)

    for identifier in dict.fromkeys(entities):
        item = state.entities.get(identifier)
        if item is None:
            raise ValueError(f"草图中找不到待标注的图元 {identifier}。")
        points = model.entity_points(item)
        if item.kind == "ellipse":
            add("semi_major", entity=identifier, value=float(_norm(state.delta(x, item.points))))
            add("semi_minor", entity=identifier, value=report["radii"][identifier])
        elif item.kind in {"circle", "arc", "slot"}:
            add("radius", entity=identifier, value=report["radii"][identifier])
        if item.kind in {"line", "slot", "ellipse"}:
            dx, dy = state.delta(x, item.points)
            if item.kind != "ellipse":
                add("distance", points=item.points, value=float(np.hypot(dx, dy)))
            add("axis_angle", entity=identifier, value=degrees(atan2(dy, dx)))
        for point in points:
            u, v = report["points"][point]
            add("coordinate_x", point=point, value=u)
            add("coordinate_y", point=point, value=v)
    return feature.model_copy(update={"constraints": result})


def solve(feature: model.ConstrainedSketch, dim, angle_dim=None, *, priority_point=None) -> dict:
    state = Variables(feature)
    inspect = [
        _entity_constraint(item, state, dim, angle_dim or dim) if model.constraint_entities(item)
        else _point_constraint(item, state, dim) for item in feature.constraints
    ]
    intrinsic = [_arc_constraint(entity, state) for entity in feature.entities if isinstance(entity, model.SketchArc)]
    equations = [*intrinsic, *(equation for equation in inspect if not equation.reference)]
    coordinates, rank, redundant, conflicts = state.seed, 0, [], []
    if equations:
        weights = np.full(state.seed.shape, 1e-5)
        if priority_point is not None:
            weights.fill(1e-8)
            offset = state.points[priority_point]
            weights[offset:offset + 2] = 1e-5

        def residual(variables):
            return np.concatenate([equation.residual(variables) for equation in equations])

        def objective(variables):
            return np.concatenate((residual(variables), weights * (variables - state.seed)))

        lower, upper = state.bounds()
        result = least_squares(objective, state.seed, bounds=(lower, upper), max_nfev=250,
                               ftol=1e-11, xtol=1e-11, gtol=1e-11)
        coordinates = result.x
        errors = residual(coordinates)
        jacobian = np.atleast_2d(approx_fprime(coordinates, residual, epsilon=1e-7))
        if 1e-13 < np.max(np.abs(errors)) <= TOLERANCE:
            # Reduce the seed penalty's error without imposing constraints on free variables.
            correction, *_ = np.linalg.lstsq(jacobian, -errors, rcond=RANK_TOLERANCE)
            corrected = np.maximum(lower, coordinates + correction)
            physical = residual(corrected)
            if np.linalg.norm(physical) < np.linalg.norm(errors):
                coordinates, errors = corrected, physical
                jacobian = np.atleast_2d(approx_fprime(coordinates, residual, epsilon=1e-7))
        offset = 0
        for equation in equations:
            size = len(equation.residual(coordinates))
            if np.any(np.abs(errors[offset:offset + size]) > TOLERANCE):
                conflicts.append(equation.id)
            new_rank = int(np.linalg.matrix_rank(jacobian[:offset + size], tol=RANK_TOLERANCE))
            if new_rank - rank < size and equation not in intrinsic:
                redundant.append(equation.id)
            rank = new_rank
            offset += size
    degrees = state.seed.size - rank
    status = "inconsistent" if conflicts else "redundant" if redundant else "underconstrained" if degrees else "fully_constrained"
    report = {
        "points": {name: state.point(coordinates, name).tolist() for name in state.points},
        "degrees_of_freedom": degrees, "status": status, "conflicts": conflicts, "redundant": redundant,
    }
    if feature.entities:
        report["radii"] = {entity.id: float(state.circle(coordinates, entity)[1]) for entity in feature.entities
                           if isinstance(entity, (model.SketchCircle, model.SketchArc))}
        report["radii"].update({entity.id: float(coordinates[state.sizes[entity.id]]) for entity in feature.entities
                                if isinstance(entity, (model.SketchEllipse, model.SketchSlot))})
    references = {item.id: {"value": float(item.measure(coordinates)[0]), "unit": item.reference}
                  for item in inspect if item.reference}
    if references:
        report["reference_dimensions"] = references
    return report
