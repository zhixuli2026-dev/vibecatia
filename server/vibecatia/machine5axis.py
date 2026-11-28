"""XYZAC table-tilt kinematics, continuous axis guards and tool clearance."""

from dataclasses import dataclass
from math import cos, radians, sin

import build123d as bd
import numpy as np


EPS = 1e-7


@dataclass(frozen=True)
class Pose:
    point: tuple[float, float, float]
    a: float = 0.
    c: float = 0.
    cutting: bool = False

    def between(self, other, fraction):
        return Pose(tuple((1 - fraction) * x + fraction*y for x, y in zip(self.point, other.point)),
                    self.a + fraction*(other.a-self.a), self.c + fraction*(other.c-self.c), other.cutting)

    def travel(self, other):
        return float(np.linalg.norm(np.asarray(other.point) - self.point))

    def angle(self, other):
        return radians(abs(other.a - self.a) + abs(other.c - self.c))


def rotation(pose):
    a, c = radians(pose.a), radians(pose.c)
    ca, sa, cc, sc = cos(a), sin(a), cos(c), sin(c)
    tilt = np.array(((1., 0., 0.), (0., ca, -sa), (0., sa, ca)))
    spin = np.array(((cc, -sc, 0.), (sc, cc, 0.), (0., 0., 1.)))
    return tilt, spin


def axis(pose):
    tilt, spin = rotation(pose)
    return (tilt @ spin)[2]


def joints(pose, machine, work_origin, length):
    tilt, spin = rotation(pose)
    pivot = np.asarray(machine.pivot_mm)
    basis = np.asarray(machine.g54_machine_mm) - work_origin
    dy, dz = machine.rotary_offsets_mm
    offsets = np.array((0., dy, dz + length))
    return pivot + offsets + tilt @ (spin @ (np.asarray(pose.point) + basis - pivot) - offsets)


def volume_box(shape):
    envelope = shape.bounding_box()
    return np.asarray(tuple(envelope.min)), np.asarray(tuple(envelope.max))


def box_distance(first, second):
    return float(np.linalg.norm(np.maximum(0., np.maximum(first[0] - second[1], second[0] - first[1]))))


def _solids(pose, tool):
    direction = axis(pose)
    start = np.asarray(pose.point)
    radius = tool.diameter_mm / 2
    ball = start + direction * radius
    mount = start + direction * tool.gauge_mm
    cutter = bd.Solid.make_sphere(radius, bd.Plane(origin=tuple(ball)))
    flute = bd.Solid.make_cylinder(radius, tool.gauge_mm - radius, bd.Plane(origin=tuple(ball), z_dir=tuple(direction)))
    holder = bd.Solid.make_cylinder(tool.holder_diameter_mm / 2, tool.holder_length_mm,
                                    bd.Plane(origin=tuple(mount), z_dir=tuple(direction)))
    return cutter, flute, holder


class Guard:
    def __init__(self, plan, stock, fixtures):
        self.machine = plan.machine
        self.work_origin = np.asarray(plan.work_origin)
        self.linear_min = np.asarray(self.machine.linear_joint_limits.origin)
        self.linear_max = self.linear_min + self.machine.linear_joint_limits.size
        self.minimum = np.full(5, np.inf)
        self.maximum = np.full(5, -np.inf)
        self.stock = (stock, volume_box(stock))
        self.fixtures = [(item, volume_box(item)) for item in fixtures]
        self.segments = 0
        self.minimum_holder_clearance = np.inf

    def _collision(self, pose, tool, error):
        axis_direction = axis(pose)
        point = np.asarray(pose.point)
        position = point + axis_direction * tool.gauge_mm
        end = position + axis_direction * tool.holder_length_mm
        radius = tool.holder_diameter_mm / 2
        holder_box = (np.minimum(position, end) - radius, np.maximum(position, end) + radius)
        tool_end = point + axis_direction * (tool.gauge_mm + tool.holder_length_mm)
        tool_box = (np.minimum(point, tool_end) - radius, np.maximum(point, tool_end) + radius)
        components = None

        def clearance(bounds, obstacle, indices):
            nonlocal components
            stock, box = obstacle
            lower = box_distance(bounds, box)
            if lower > error + EPS:
                return lower
            if components is None:
                components = _solids(pose, tool)
            return min(component.distance_to(stock) for component in (components[i] for i in indices))

        stock_distance = clearance(holder_box, self.stock, (2,))
        if stock_distance <= EPS:
            return 0., "holder", None, stock_distance
        minimum = stock_distance
        for index, obstacle in enumerate(self.fixtures, 1):
            length = clearance(tool_box, obstacle, (0, 1, 2))
            if length <= EPS:
                return 0., "fixture", index, stock_distance
            minimum = min(minimum, length)
        if not pose.cutting:
            rapid_distance = clearance(tool_box, self.stock, (0, 1, 2))
            if rapid_distance <= EPS:
                return 0., "rapid_stock", None, stock_distance
            minimum = min(minimum, rapid_distance)
        return minimum, None, None, stock_distance

    def inspect(self, first, last, tool):
        # For G61 each interpolation interval is checked with an upper bound on rigid motion.
        for member, limits, letter in (("a", self.machine.a_limits_deg, "A"), ("c", self.machine.c_limits_deg, "C")):
            for pose in (first, last):
                if not limits[0] - EPS <= getattr(pose, member) <= limits[1] + EPS:
                    return {"code": "rotary_limit", "axis": letter, "point_mm": pose.point,
                            "description": f"{letter} 轴超出回转行程。"}
        self.segments += 1
        offset = np.asarray(self.machine.g54_machine_mm) - self.work_origin - self.machine.pivot_mm
        rotation_radius = max(np.linalg.norm(np.asarray(row.point) + offset) for row in (first, last)) + sum(
            abs(value) for value in self.machine.rotary_offsets_mm) + abs(tool.length_compensation_mm)
        height = tool.gauge_mm + tool.holder_length_mm + tool.holder_diameter_mm / 2
        pending = [(first, last, 0)]
        while pending:
            start, end, depth = pending.pop()
            middle = start.between(end, .5)
            distance = start.travel(end) / 2
            angle = start.angle(end) / 2
            axis_margin = distance + rotation_radius * angle
            body_margin = distance + height * angle
            state = joints(middle, self.machine, self.work_origin, tool.length_compensation_mm)
            rows = np.array([joints(row, self.machine, self.work_origin, tool.length_compensation_mm) for row in (start, middle, end)])
            if np.any(rows < self.linear_min - EPS) or np.any(rows > self.linear_max + EPS):
                violation = np.maximum(rows - self.linear_max, self.linear_min - rows)
                index, xyz = np.unravel_index(np.argmax(violation), violation.shape)
                return {"code": "joint_limit", "axis": "XYZ"[xyz], "point_mm": (start, middle, end)[index].point,
                        "joints_mm": rows[index].tolist(), "description": f"物理 {chr(88+xyz)} 轴超出滑台行程。"}
            if angle <= EPS:
                low, high = rows.min(axis=0), rows.max(axis=0)
            else:
                low, high = state - axis_margin, state + axis_margin
            remaining, cause, fixture, holder = self._collision(middle, tool, body_margin)
            if cause:
                descriptions = {"holder": "刀柄触及毛坯包络。", "fixture": f"刀具包络触及夹具 {fixture}。",
                                "rapid_stock": "非切削移动触及毛坯。"}
                return {"code": cause, "point_mm": middle.point, "fixture": fixture, "description": descriptions[cause]}
            if np.all(low >= self.linear_min - EPS) and np.all(high <= self.linear_max + EPS) and remaining > body_margin + EPS:
                self.minimum = np.minimum(self.minimum, np.r_[low, min(start.a, end.a), min(start.c, end.c)])
                self.maximum = np.maximum(self.maximum, np.r_[high, max(start.a, end.a), max(start.c, end.c)])
                self.minimum_holder_clearance = min(self.minimum_holder_clearance, holder - body_margin)
                continue
            if depth >= 12 or max(body_margin, axis_margin) <= 1e-5:
                return {"code": "uncertain", "point_mm": middle.point, "description": "刀姿区间的行程或碰撞净距无法得到验证。"}
            pending.extend(((middle, end, depth + 1), (start, middle, depth + 1)))
        return None

    def report(self):
        return {"segments_checked": self.segments,
                "certified_joint_ranges": {letter: [float(lo), float(hi)] for letter, lo, hi in
                                           zip("XYZAC", self.minimum, self.maximum) if np.isfinite(lo)},
                "holder_clearance_mm": float(self.minimum_holder_clearance) if np.isfinite(self.minimum_holder_clearance) else None}
