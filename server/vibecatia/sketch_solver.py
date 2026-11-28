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
        self.circles = {entity.id: len(self.points) * 2 + index for index, entity in
                        enumerate(item for item in feature.entities if isinstance(item, model.SketchCircle))}
        self.seed = np.array([value for identifier in self.points for value in feature.points[identifier]] +
                             [self.entities[identifier].radius for identifier in self.circles], dtype=float)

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
            radius = variables[self.circles[entity.id]]
        else:
            radius = _norm(self.point(variables, entity.points[0]) - center)
        return center, radius

    def bounds(self):
        lower = np.full(self.seed.shape, -np.inf)
        for offset in self.circles.values():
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

    if isinstance(constraint, model.SketchRadius):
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
    references = {item.id: {"value": float(item.measure(coordinates)[0]), "unit": item.reference}
                  for item in inspect if item.reference}
    if references:
        report["reference_dimensions"] = references
    return report
