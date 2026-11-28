"""Enclose the selected nonlinear closure branch over one linear drive interval."""

from dataclasses import dataclass
from math import ceil, cos, floor, inf, nextafter, pi, sin, sqrt

import numpy as np
from scipy.linalg import qr


@dataclass(frozen=True, slots=True)
class Interval:
    low: float
    high: float

    @staticmethod
    def point(value):
        return value if isinstance(value, Interval) else Interval(float(value), float(value))

    @staticmethod
    def outward(low, high):
        return Interval(nextafter(low, -inf), nextafter(high, inf))

    @property
    def zero(self):
        return self.low == self.high == 0

    @property
    def magnitude(self):
        return max(abs(self.low), abs(self.high))

    def contains(self, other):
        return self.low < other.low <= other.high < self.high

    def __add__(self, other):
        if isinstance(other, Jet):
            return NotImplemented
        other = Interval.point(other)
        if self.zero or other.zero:
            return other if self.zero else self
        return Interval.outward(self.low + other.low, self.high + other.high)

    __radd__ = __add__

    def __neg__(self):
        return Interval(-self.high, -self.low)

    def __sub__(self, other):
        return self + -other

    def __rsub__(self, other):
        return other + -self

    def __mul__(self, other):
        if isinstance(other, Jet):
            return NotImplemented
        other = Interval.point(other)
        if self.zero or other.zero:
            return ZERO
        products = (self.low * other.low, self.low * other.high, self.high * other.low, self.high * other.high)
        return Interval.outward(min(products), max(products))

    __rmul__ = __mul__


ZERO = Interval(0.0, 0.0)
ONE = Interval(1.0, 1.0)


def triangle(values, function, maximum_at):
    if values.high - values.low >= 2 * pi or values.magnitude > 10000:
        return Interval(-1.0, 1.0)
    endpoints = [function(values.low), function(values.high)]
    # Include nearby extrema despite floating-point phase conversion and libm rounding.
    phase_slack = 2e-12 * max(1.0, values.magnitude)
    def includes(start):
        return ceil((values.low - start - phase_slack) / (2 * pi)) <= floor((values.high - start + phase_slack) / (2 * pi))
    low = -1.0 if includes(maximum_at + pi) else max(-1.0, min(endpoints) - 8e-15)
    high = 1.0 if includes(maximum_at) else min(1.0, max(endpoints) + 8e-15)
    return Interval(low, high)


@dataclass(frozen=True, slots=True)
class Jet:
    value: Interval
    gradient: tuple[Interval, ...]

    def __add__(self, other):
        if isinstance(other, Jet):
            return Jet(self.value + other.value, tuple(a + b for a, b in zip(self.gradient, other.gradient)))
        return Jet(self.value + other, self.gradient)

    __radd__ = __add__

    def __neg__(self):
        return Jet(-self.value, tuple(-entry for entry in self.gradient))

    def __sub__(self, other):
        return self + -other

    def __rsub__(self, other):
        return other + -self

    def __mul__(self, other):
        if isinstance(other, Jet):
            return Jet(self.value * other.value, tuple(a * other.value + self.value * b for a, b in zip(self.gradient, other.gradient)))
        return Jet(self.value * other, tuple(term * other for term in self.gradient))

    __rmul__ = __mul__

    def sin(self):
        derivative = triangle(self.value, cos, 0.0)
        return Jet(triangle(self.value, sin, pi / 2), tuple(term * derivative for term in self.gradient))

    def cos(self):
        derivative = -triangle(self.value, sin, pi / 2)
        return Jet(triangle(self.value, cos, 0.0), tuple(term * derivative for term in self.gradient))


_IDENTITY = np.eye(3, dtype=object)
_ORIGIN = np.zeros(3, dtype=object)


class ClosureEnclosure:
    def __init__(self, solver):
        self.solver = solver
        self.count = len(solver.followers)
        self.spec = []
        for joint, origin, direction, angular in solver.kinematic:
            x, y, z = map(float, direction)
            crossed = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]], dtype=object)
            axis = np.array([x, y, z], dtype=object)
            self.spec.append((joint.component, joint.parent, np.array(list(map(float, origin)), dtype=object), axis,
                              crossed, angular))
        self.closures = [(joint, np.array(list(map(float, anchor)), dtype=object), np.array(list(map(float, axis)), dtype=object))
                         for joint, anchor, axis in solver.joints]

    def _poses(self, drives, followers):
        poses = {None: (_IDENTITY, _ORIGIN)}
        values = [*drives, *(entry * float(unit) for entry, unit in zip(followers, self.solver.physical_scale))]
        for (component, parent, origin, axis, crossed, angular), value in zip(self.spec, values):
            base, offset = poses[parent]
            if angular:
                sine, cosine = value.sin(), value.cos()
                rotation = np.array([[cosine * (i == j) + (1 - cosine) * (axis[i] * axis[j]) + sine * crossed[i, j]
                                      for j in range(3)] for i in range(3)], dtype=object)
                translation = origin - rotation @ origin
                poses[component] = (base @ rotation, base @ translation + offset)
            else:
                translation = np.array([value * component for component in axis], dtype=object)
                poses[component] = (base, base @ translation + offset)
        return poses

    def _evaluate(self, drives, followers, differentiate=False):
        zeros = (ZERO,) * self.count
        parameters = [Jet(value, zeros) for value in drives]
        unknowns = [Jet(value, tuple(ONE if i == j and differentiate else ZERO for j in range(self.count)))
                    for i, value in enumerate(followers)]
        poses = self._poses(parameters, unknowns)
        result, tolerances = [], []
        for joint, anchor, axis in self.closures:
            a, origin_a = poses.get(joint.first, poses[None])
            b, origin_b = poses.get(joint.second, poses[None])
            difference = a @ anchor + origin_a - (b @ anchor + origin_b)
            if joint.joint == "prismatic":
                direction = a @ axis
                along = difference @ direction
                difference = np.array([value - along * direction[i] for i, value in enumerate(difference)], dtype=object)
            result.extend(value * (1 / self.solver.scale) for value in difference)
            tolerances.extend([1e-5 / self.solver.scale] * 3)
            if joint.joint == "revolute":
                result.extend(a @ axis - b @ axis)
                tolerances.extend([1e-7] * 3)
            elif joint.joint != "spherical":
                result.extend((a - b).flat)
                tolerances.extend([2e-8] * 9)
        values = [term if isinstance(term, Jet) else Jet(Interval.point(term), zeros) for term in result]
        return values, tolerances, poses

    @staticmethod
    def _drives(first, last):
        rows = []
        for low, high in zip(np.minimum(first, last), np.maximum(first, last)):
            margin = 8e-15 * max(1.0, abs(low), abs(high))
            rows.append(Interval.outward(low - margin, high + margin))
        return rows

    def certify(self, drives, followers):
        first, center, last = followers
        drive_box = self._drives(drives[0], drives[2])
        points = [Interval.point(item) for item in center]
        centered, tolerances, _ = self._evaluate(self._drives(drives[1], drives[1]), points, True)
        jacobian = np.asarray([[(cell.low + cell.high) / 2 for cell in row.gradient] for row in centered])
        _, _, pivot = qr(jacobian.T, pivoting=True, mode="economic")
        if jacobian.shape[0] < self.count:
            return None
        indices = sorted(pivot[:self.count])
        square = jacobian[indices]
        if np.linalg.cond(square) >= 1e9:
            return None
        inverse = np.linalg.inv(square).astype(object)

        def correction(residual):
            return inverse @ np.array([residual[i].value for i in indices], dtype=object)

        moving, _, _ = self._evaluate(drive_box, points)
        shift = correction(moving)
        span = np.maximum(np.maximum(np.abs(first - center), np.abs(last - center)), [item.magnitude for item in shift])
        low_limit, high_limit = self.solver.bounds
        radius = np.maximum(2e-7, span * 1.45)
        for _ in range(6):
            box = [Interval.outward(q - d, q + d) for q, d in zip(center, radius)]
            if any(item.low < low or item.high > high for item, low, high in zip(box, low_limit, high_limit)):
                return None
            slopes, _, _ = self._evaluate(drive_box, box, True)
            residual_jacobian = np.array([slopes[i].gradient for i in indices], dtype=object)
            remainder = np.eye(self.count, dtype=object) - inverse @ residual_jacobian
            norm = max(sum(term.magnitude for term in row) for row in remainder)
            if norm >= 0.95:
                return None
            enclosure = self._image(center, box, shift, remainder)
            if not all(home.contains(image) for home, image in zip(box, enclosure)):
                needed = [(image - float(entry)).magnitude for entry, image in zip(center, enclosure)]
                radius = np.maximum(radius, np.asarray(needed) * 1.4 + 2e-7)
                continue
            if not self._anchored(box, remainder, correction, drives, followers):
                return None
            checked, _, poses = self._evaluate(drive_box, enclosure)
            if any(term.value.magnitude > limit for i, (term, limit) in enumerate(zip(checked, tolerances)) if i not in indices):
                return None
            return poses, norm
        return None

    @staticmethod
    def _image(center, box, shift, remainder):
        radius = np.array([item - float(raw) for item, raw in zip(box, center)], dtype=object)
        return [float(raw) - correction + tail for raw, correction, tail in zip(center, shift, remainder @ radius)]

    def _anchored(self, box, remainder, correction, drives, followers):
        # The neighboring intervals share a verified endpoint root near the same numerical witness.
        for drive, values in zip(drives, followers):
            small = [Interval.outward(value - 1e-8, value + 1e-8) for value in values]
            if not all(home.contains(inner) for home, inner in zip(box, small)):
                return False
            residual, _, _ = self._evaluate(self._drives(drive, drive), [Interval.point(item) for item in values])
            images = self._image(values, small, correction(residual), remainder)
            if not all(inner.contains(image) for inner, image in zip(small, images)):
                return False
        return True


def displacement(interval_pose, midpoint, corners):
    if interval_pose is None:
        return 0.0
    rotation, translation = interval_pose
    target_rotation = midpoint.rotation.as_matrix()
    target_location = midpoint.translation
    delta = np.array([[value.value if isinstance(value, Jet) else Interval.point(value) for value in row] for row in rotation], dtype=object)
    delta -= target_rotation.astype(object)
    shift = np.array([value.value if isinstance(value, Jet) else Interval.point(value) for value in translation], dtype=object)
    shift -= target_location.astype(object)
    spans = [sqrt(sum(term.magnitude**2 for term in delta @ point + shift)) for point in corners.astype(object)]
    return max(spans) + 1e-8
