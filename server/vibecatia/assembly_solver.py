"""Solve rigid component placements from exact local datum geometry."""

from dataclasses import dataclass
from math import cos, radians

import numpy as np
from scipy.optimize import approx_fprime, least_squares
from scipy.spatial.transform import Rotation

from . import assembly_model as spec
from .assembly_context import Pose
from .model import PlanarFaceReference
from .topology import SIDES, support_plane


TOLERANCE = 1e-5
ANGULAR_WEIGHT = 20


@dataclass(frozen=True)
class Datum:
    instance: str
    point: tuple[float, float, float]
    normal: tuple[float, float, float] | None


def resolve_datum(reference, geometries, publications) -> Datum:
    if reference.publication:
        named = publications.get(reference.instance, {}).get(reference.publication)
        kind = "point" if isinstance(reference, spec.ComponentPoint) else "axis" if isinstance(reference, spec.ComponentAxis) else "plane"
        if named is None or named["kind"] != kind:
            raise ValueError(f"组件 {reference.instance} 缺少类型匹配的发布几何 {reference.publication}，请重新绑定。")
        return Datum(reference.instance, named["origin"], named.get("direction"))
    if isinstance(reference, spec.ComponentPoint):
        return Datum(reference.instance, reference.point, None)
    if isinstance(reference, spec.ComponentAxis):
        return Datum(reference.instance, reference.origin, SIDES["+" + reference.axis])
    plane = support_plane(geometries[reference.instance],
                          PlanarFaceReference(source=reference.instance, side=reference.side))
    return Datum(reference.instance, tuple(plane.origin), tuple(plane.z_dir))


@dataclass(frozen=True)
class Equation:
    mate: spec.Mate
    first: Datum
    second: Datum

    def values(self, poses: dict[str, Pose]):
        first, second = poses[self.first.instance], poses[self.second.instance]
        delta = second.point(self.second.point) - first.point(self.first.point)
        if isinstance(self.mate, spec.PointMate):
            return delta
        first_normal = first.rotation.apply(self.first.normal)
        second_normal = second.rotation.apply(self.second.normal)
        if isinstance(self.mate, spec.AngleMate):
            angle = self.mate.angle
            if angle in {0, 180}:
                sign = -1 if angle == 180 else 1
                return ANGULAR_WEIGHT * (first_normal - sign * second_normal)
            return (ANGULAR_WEIGHT * (first_normal @ second_normal - cos(radians(angle))),)
        sign = -1 if self.mate.opposite else 1
        alignment = ANGULAR_WEIGHT * (first_normal - sign * second_normal)
        if isinstance(self.mate, spec.PlaneMate):
            return np.append(alignment, first_normal @ delta - self.mate.gap)
        return np.concatenate((alignment, np.cross(delta, first_normal)))


def solve(document: spec.Assembly, geometries, publications=None, drag=None) -> tuple[dict[str, Pose], dict]:
    published = publications or {}
    initial = {item.id: Pose(np.asarray(item.translation), Rotation.from_euler("xyz", item.rotation, degrees=True))
               for item in document.instances}
    variable = [item.id for item in document.instances if not item.fixed]
    if drag is not None:
        if drag.instance not in variable:
            raise ValueError("所选组件已固定或不存在。")
        previous = initial[drag.instance]
        initial[drag.instance] = Pose(np.asarray(drag.translation), previous.rotation)
    values = np.asarray([np.concatenate((initial[name].translation, initial[name].rotation.as_rotvec()))
                         for name in variable], dtype=float).reshape(-1)
    equations = []
    for mate in document.mates:
        try:
            equations.append(Equation(mate, resolve_datum(mate.first, geometries, published), resolve_datum(mate.second, geometries, published)))
        except ValueError as error:
            raise ValueError(f"配合 {mate.id} · {error}") from error

    def placements(vector):
        return {**initial, **{name: Pose(row[:3], Rotation.from_rotvec(row[3:]))
                            for name, row in zip(variable, vector.reshape((-1, 6)))}}

    def residual(vector):
        poses = placements(vector)
        return np.concatenate([equation.values(poses) for equation in equations])

    poses, rank, conflicts, redundant = initial, 0, [], []
    if equations and values.size:
        prior = np.tile((1, 1, 1, ANGULAR_WEIGHT, ANGULAR_WEIGHT, ANGULAR_WEIGHT), len(variable)) * 1e-4
        if drag is not None:
            index = variable.index(drag.instance) * 6
            prior *= 0.1
            prior[index:index + 3] *= 40

        def objective(vector):
            return np.concatenate((residual(vector), prior * (vector - values)))

        solved = least_squares(objective, values, max_nfev=200, ftol=1e-11, xtol=1e-11, gtol=1e-11).x
        if np.max(np.abs(residual(solved))) > TOLERANCE:
            # A seed with exactly parallel or antiparallel axes can have a zero angle gradient.
            perturbed = values.copy().reshape((-1, 6))
            perturbed[:, 3:] += (0.031, 0.019, 0.047)
            alternate = least_squares(objective, perturbed.reshape(-1), max_nfev=200,
                                      ftol=1e-11, xtol=1e-11, gtol=1e-11).x
            if np.linalg.norm(residual(alternate)) < np.linalg.norm(residual(solved)):
                solved = alternate

        # Remove the small prior-induced error with a minimum-norm physical correction.
        for _ in range(4):
            errors = residual(solved)
            magnitude = np.max(np.abs(errors))
            if magnitude <= 1e-10:
                break
            jacobian = np.atleast_2d(approx_fprime(solved, residual, epsilon=1e-7))
            correction, *_ = np.linalg.lstsq(jacobian, -errors, rcond=1e-8)
            candidate = solved + correction
            if np.max(np.abs(residual(candidate))) >= magnitude:
                break
            solved = candidate
        poses = placements(solved)
        jacobian = np.atleast_2d(approx_fprime(solved, residual, epsilon=1e-7))
        rank = int(np.linalg.matrix_rank(jacobian, tol=1e-6))
        row = 0
        previous_rank = 0
        for equation in equations:
            group = equation.values(poses)
            row += len(group)
            group_rank = int(np.linalg.matrix_rank(jacobian[:row], tol=1e-6))
            attainable = 3 if isinstance(equation.mate, (spec.PointMate, spec.PlaneMate)) else (
                4 if isinstance(equation.mate, spec.AxisMate) else 2 if equation.mate.angle in {0, 180} else 1
            )
            if group_rank - previous_rank < attainable:
                redundant.append(equation.mate.id)
            previous_rank = group_rank

    for equation in equations:
        if np.max(np.abs(equation.values(poses))) > TOLERANCE:
            conflicts.append(equation.mate.id)

    degrees = values.size - rank
    status = "inconsistent" if conflicts else "underconstrained" if degrees else "fully_constrained"
    return poses, {"status": status, "degrees_of_freedom": degrees, "conflicts": conflicts, "redundant": redundant}
