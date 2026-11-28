"""Virtual joint trees and conservative validation of travel intervals."""

from itertools import pairwise, product
from math import atan2, ceil, cos, floor, isfinite, pi, radians, sqrt

import build123d as bd
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .assembly_context import Pose
from .assembly_model import InterferencePair
from .kinematic_intervals import ClosureEnclosure, displacement


def _axis(name):
    return np.eye(3)["XYZ".index(name)]


def _unit_axis(coordinates):
    vector = np.asarray(coordinates, dtype=float)
    vector /= np.abs(vector).max()
    return vector / np.linalg.norm(vector)


def _direction(joint):
    return _unit_axis(joint.axis_direction) if joint.axis_direction is not None else _axis(joint.axis)


def _value(drive, time):
    if not drive.knots:
        return drive.start + (drive.stop - drive.start) * time
    for (start, value), (stop, end) in pairwise(drive.profile()):
        if time <= stop:
            return value + (end - value) * ((time - start) / (stop - start))
    return drive.stop


def _rate(drive):
    return max(abs(end - value) / (stop - start) for (start, value), (stop, end) in pairwise(drive.profile()))


def _breaks(drives):
    return sorted({0.0, 1.0, *(knot.time for drive in drives for knot in drive.knots)})


class PlanarLoop:
    def __init__(self, request):
        self.spec = request.four_bar
        self.drive = next(item for item in request.drives if item.component == self.spec.input)
        self.axis = _direction(self.drive)
        self.ground, self.a, self.b, self.fixed = (np.asarray(getattr(self.spec, label)) for label in (
            "input_pivot", "input_end", "output_end", "output_pivot"))
        if any(abs((point - self.ground) @ self.axis) > 1e-7 for point in (self.a, self.b, self.fixed)):
            raise ValueError("四杆的四个转轴必须平行，指定支点须在同一运动平面。")
        self.link = float(np.linalg.norm(self.b - self.a))
        self.rocker = float(np.linalg.norm(self.b - self.fixed))
        input_radius, base = np.linalg.norm(self.a - self.ground), np.linalg.norm(self.fixed - self.ground)
        sign = np.cross(self.fixed - self.a, self.b - self.a) @ self.axis
        if min(self.link, self.rocker, input_radius, base) <= 1e-6 or abs(sign) <= 1e-8:
            raise ValueError("四杆不能采用重合转轴或死点作为参考位姿。")
        self.branch = 1 if sign > 0 else -1
        travel = [radians(value) for _, value in self.drive.profile()]
        low, high = min(travel), max(travel)
        initial = atan2(np.cross(self.fixed - self.ground, self.a - self.ground) @ self.axis,
                        (self.fixed - self.ground) @ (self.a - self.ground))
        phase = [low + initial, high + initial]
        phase.extend(index * pi for index in range(ceil(phase[0] / pi), floor(phase[1] / pi) + 1))
        distances = [sqrt(max(0, base**2 + input_radius**2 - 2 * base * input_radius * cos(value))) for value in phase]
        lowest, highest = min(distances), max(distances)
        if lowest <= abs(self.link - self.rocker) + 1e-7 or highest >= self.link + self.rocker - 1e-7 or lowest <= 1e-7:
            raise ValueError("给定四杆行程跨过死点或超出闭环可达范围。请缩短驱动范围。")
        cosine = max(abs((self.link**2 + self.rocker**2 - distance**2) / (2 * self.link * self.rocker))
                     for distance in (lowest, highest))
        self.input_speed = float(input_radius) * radians(_rate(self.drive))
        self.output_speed = self.input_speed / sqrt(1 - cosine**2)

    def _fit(self, start, end, first, last):
        original, target = end - start, last - first
        angle = atan2(np.cross(original, target) @ self.axis, original @ target)
        rotation = Rotation.from_rotvec(self.axis * angle)
        return Pose(first - rotation.apply(start), rotation)

    def poses(self, input_pose):
        a = input_pose.point(self.a)
        path = self.fixed - a
        length = np.linalg.norm(path)
        direction = path / length
        along = (self.link**2 - self.rocker**2 + length**2) / (2 * length)
        offset = self.branch * sqrt(max(0, self.link**2 - along**2))
        b = a + direction * along + np.cross(self.axis, direction) * offset
        return {self.spec.coupler: self._fit(self.a, self.b, a, b), self.spec.rocker: self._fit(self.fixed, self.b, self.fixed, b)}

    def speed(self, shape, name):
        if name == self.spec.coupler:
            return self.input_speed + _radius(shape, self.a, self.axis) * (self.input_speed + self.output_speed) / self.link
        return _radius(shape, self.fixed, self.axis) * self.output_speed / self.rocker


def _joint_pose(origin, direction, angular, value):
    if not angular:
        return Pose(value * direction, Rotation.identity())
    rotation = Rotation.from_rotvec(direction * value)
    return Pose(origin - rotation.apply(origin), rotation)


def _poses(drives, time, loop=None):
    result = {}
    for drive in drives:
        angular = drive.joint == "revolute"
        value = _value(drive, time)
        pose = _joint_pose(np.asarray(drive.origin), _direction(drive), angular, radians(value) if angular else value)
        result[drive.component] = result[drive.parent].compose(pose) if drive.parent else pose
    if loop is not None:
        result.update(loop.poses(result[loop.spec.input]))
    return result


class ClosureSolver:
    """Follow the selected branch from the reference configuration."""

    def __init__(self, request, components):
        self.driven = request.drives
        self.followers = request.followers
        self.joints = [(item, np.asarray(item.anchor), _unit_axis(item.axis_direction)) for item in request.closures]
        self.ground = Pose(np.zeros(3), Rotation.identity())
        referenced = {item.component for item in (*self.driven, *self.followers)}
        referenced.update(name for joint, _, _ in self.joints for name in (joint.first, joint.second) if name is not None)
        if missing := referenced - components:
            raise ValueError("当前装配修订缺少机构组件 " + "、".join(sorted(missing)))
        origins = np.array([*(item.origin for item in (*self.driven, *self.followers)), *(anchor for _, anchor, _ in self.joints)])
        self.scale = max(1.0, np.ptp(origins, axis=0).max())
        if not isfinite(self.scale):
            raise ValueError("机构参考点超出求解坐标范围。")
        self.kinematic = [(joint, np.asarray(joint.origin), _direction(joint), joint.joint == "revolute")
                          for joint in (*self.driven, *self.followers)]
        self.units = np.array([pi / 180 if item.joint == "revolute" else 1 / self.scale for item in self.followers])
        self.bounds = (np.array([item.minimum for item in self.followers]) * self.units,
                       np.array([item.maximum for item in self.followers]) * self.units)
        self.reference = np.array([item.reference if item.reference is not None else 0.0 for item in self.followers]) * self.units
        self.physical_scale = np.array([1 if item.joint == "revolute" else self.scale for item in self.followers])
        self.drive_units = np.array([pi / 180 if item.joint == "revolute" else 1 for item in self.driven])
        self.breaks = _breaks(self.driven)
        self.start = self.positions(0)
        self.maximum_step = np.array([radians(5) if item.joint == "revolute" else self.scale / 20 for item in self.driven])
        travel = np.diff([self.positions(time) for time in self.breaks], axis=0)
        effort = np.ceil(np.max(np.abs(travel) / self.maximum_step, axis=1)).sum()
        if effort + np.ceil(np.max(np.abs(self.start) / self.maximum_step)) > 256:
            raise ValueError("给定行程超出单次闭环求解范围，请缩短驱动范围。")

    def positions(self, time):
        return np.array([_value(drive, time) for drive in self.driven]) * self.drive_units

    def poses(self, drive_values, follower_values):
        result = {None: self.ground}
        values = (*drive_values, *(follower_values * self.physical_scale))
        for (joint, origin, direction, angular), value in zip(self.kinematic, values):
            relative = _joint_pose(origin, direction, angular, value)
            result[joint.component] = result[joint.parent].compose(relative)
        return result

    def errors(self, poses):
        locations, rotations = [], []
        for joint, anchor, axis in self.joints:
            first = poses.get(joint.first, self.ground)
            second = poses.get(joint.second, self.ground)
            separation = first.point(anchor) - second.point(anchor)
            if joint.joint == "prismatic":
                direction = first.rotation.apply(axis)
                separation -= direction * (separation @ direction)
            locations.append(separation)
            if joint.joint == "revolute":
                rotations.append(first.rotation.apply(axis) - second.rotation.apply(axis))
            elif joint.joint != "spherical":
                rotations.append((second.rotation.inv() * first.rotation).as_rotvec())
        return np.concatenate(locations), np.concatenate(rotations) if rotations else np.array([])

    def solve(self, drives, initial, label):
        def objective(followers):
            translation, rotation = self.errors(self.poses(drives, followers))
            return np.concatenate((translation / self.scale, rotation))

        result = least_squares(objective, initial, bounds=self.bounds, max_nfev=80, ftol=1e-12, xtol=1e-12, gtol=1e-12)
        poses = self.poses(drives, result.x)
        distance, angle = self.errors(poses)
        gap, rotation = np.abs(distance).max(), np.abs(angle).max(initial=0)
        if gap > 1e-5 or rotation > 1e-7:
            raise ValueError(f"机构在{label}处无法闭合或从动关节超限，位置残差 {gap:.6g} mm。")
        singular = np.linalg.svd(result.jac, compute_uv=False)
        if len(singular) < len(self.followers) or singular[-1] <= max(1e-9, singular[0] * 1e-8):
            raise ValueError(f"机构在{label}处欠约束或到达奇异位形，无法唯一确定从动关节。")
        return result.x, poses

    def steps(self, delta):
        return max(1, ceil(np.max(np.abs(delta) / self.maximum_step)))

    def initial(self):
        values, poses = self.solve(np.zeros(len(self.driven)), self.reference, "参考位形")
        if np.any(self.start):
            for fraction in np.linspace(0, 1, self.steps(self.start) + 1)[1:]:
                values, poses = self.solve(self.start * fraction, values, "驱动起点")
        return values, poses

    def advance(self, previous, time, values, poses):
        for boundary in (*[knot for knot in self.breaks if previous < knot < time], time):
            if boundary > previous:
                travel = self.positions(boundary) - self.positions(previous)
                for fraction in np.linspace(previous, boundary, self.steps(travel) + 1)[1:]:
                    values, poses = self.solve(self.positions(fraction), values, f"行程 {fraction:.3%}")
            previous = boundary
        return values, poses

    def follower_positions(self, values):
        return {joint.component: float(value) / unit for joint, value, unit in zip(self.followers, values, self.units)}

    def follow(self, times):
        previous = 0.0
        values, poses = self.initial()
        for time in times:
            values, poses = self.advance(previous, time, values, poses)
            previous = time
            yield {name: pose for name, pose in poses.items() if name is not None}, self.follower_positions(values)


class TranslationalClosure:
    """Resolve prismatic loops as a single affine system within each drive segment."""

    def __init__(self, request, components):
        self.drives, self.followers = request.drives, request.followers
        self.joints = [*request.drives, *request.followers]
        self.axes = {item.component: _direction(item) for item in self.joints}
        self.closures = [(item, _unit_axis(item.axis_direction)) for item in request.closures]
        if missing := request.components() - components:
            raise ValueError("当前装配修订缺少机构组件 " + "、".join(sorted(missing)))
        count = len(self.joints)
        columns = [self.residual(self.translations(values)) for values in np.eye(count)]
        self.matrix = np.asarray(columns).T
        driven_count = len(self.drives)
        self.effect, _, rank, singular = np.linalg.lstsq(self.matrix[:, driven_count:], -self.matrix[:, :driven_count], rcond=1e-8)
        if rank < len(self.followers) or singular[-1] <= 1e-9:
            raise ValueError("平移闭环欠约束，无法唯一确定从动关节。")
        self.breaks = _breaks(self.drives)
        for time in self.breaks:
            drive, follower = self.positions(time)
            if np.max(np.abs(self.matrix @ np.concatenate((drive, follower)))) > 1e-7 or any(
                    not row.minimum - 1e-8 <= value <= row.maximum + 1e-8 for row, value in zip(self.followers, follower)):
                raise ValueError(f"平移闭环在行程 {time:.1%} 的驱动端点不相容或从动关节超限。")

    def translations(self, values):
        offsets = {None: np.zeros(3)}
        for joint, value in zip(self.joints, values):
            offsets[joint.component] = offsets[joint.parent] + value * self.axes[joint.component]
        return offsets

    def residual(self, offsets):
        shifts = []
        for joint, axis in self.closures:
            delta = offsets.get(joint.first, offsets[None]) - offsets.get(joint.second, offsets[None])
            if joint.joint == "prismatic":
                delta -= axis * (axis @ delta)
            shifts.append(delta)
        return np.concatenate(shifts)

    def positions(self, time):
        drive = np.array([_value(item, time) for item in self.drives])
        return drive, self.effect @ drive

    def position(self, time):
        drive, follower = self.positions(time)
        shifts = self.translations((*drive, *follower))
        return shifts, {joint.component: float(value) for joint, value in zip(self.followers, follower)}


def _all_prismatic(request):
    return all(joint.joint == "prismatic" for joint in (*request.drives, *request.followers))


def _move(body, pose):
    vector = pose.rotation.as_rotvec(degrees=True)
    angle = np.linalg.norm(vector)
    if angle > 1e-9:
        body = body.rotate(bd.Axis((0, 0, 0), tuple(vector / angle)), angle)
    return body.translate(tuple(pose.translation))


def positioned(instances, request, time):
    loop = PlanarLoop(request) if request.four_bar else None
    if request.closures:
        if _all_prismatic(request):
            shifts, _ = TranslationalClosure(request, instances.keys()).position(time)
            return {name: shape.translate(tuple(shifts[name])) if name in shifts else shape for name, shape in instances.items()}
        poses, _ = next(ClosureSolver(request, instances.keys()).follow((time,)))
    else:
        poses = _poses(request.resolved_drives(), time, loop)
    missing = poses.keys() - instances.keys()
    if missing:
        raise ValueError("机构缺少驱动组件 " + "、".join(sorted(missing)))
    return {name: _move(shape, poses[name]) if name in poses else shape for name, shape in instances.items()}


def _radius(shape, origin, axis):
    box = shape.bounding_box()
    low, high = tuple(box.min), tuple(box.max)
    points = list(product(*zip(low, high)))
    return float(np.linalg.norm(np.cross(np.asarray(points) - origin, axis), axis=1).max())


def _speed(shape, name, drives):
    speed, shift = 0.0, 0.0
    while drive := drives.get(name):
        travel = _rate(drive)
        limit = max(abs(value) for _, value in drive.profile())
        if drive.joint == "prismatic":
            speed += travel
            shift += limit
        else:
            origin, axis = np.asarray(drive.origin), _direction(drive)
            radius = _radius(shape, origin, axis) + shift
            speed += radius * radians(travel)
            shift += min(2, radians(limit)) * radius
        name = drive.parent
    return speed


def inspect(instances, request, proximity):
    names = request.first, request.second
    if any(name not in instances or not instances[name].solids() for name in names):
        raise ValueError("机构检查需要两个有效的实体组件。")
    pair = InterferencePair(first=request.first, second=request.second)
    if request.closures:
        if _all_prismatic(request):
            return _inspect_translational(instances, request, pair, proximity)
        return _inspect_nonlinear(instances, request, pair, proximity)
    resolved = request.resolved_drives()
    drives = {drive.component: drive for drive in resolved}
    loop = PlanarLoop(request) if request.four_bar else None
    linked = {loop.spec.coupler, loop.spec.rocker} if loop is not None else set()
    if not (drives.keys() | linked) <= instances.keys():
        raise ValueError("当前装配修订缺少驱动组件。")
    limit = sum(loop.speed(instances[name], name) if name in linked else _speed(instances[name], name, drives) for name in names)
    samples = {}

    def sample(time):
        if time not in samples:
            poses = _poses(resolved, time, loop)
            geometry = {name: _move(instances[name], poses[name]) if name in poses else instances[name] for name in names}
            samples[time] = {**proximity(geometry, pair), "time": time}
            if request.transmissions:
                samples[time]["joint_values"] = {drive.component: _value(drive, time) for drive in resolved}
        return samples[time]

    def drift(left, right):
        return limit * (right - left) / 2

    if request.transmissions:
        sample(1.)
    result = _certify(request, sample, samples, _breaks(resolved), drift)
    if request.transmissions:
        result.update(method="transmission", samples=sorted(samples.values(), key=lambda item: item["time"]),
                      joint_units={d.component: "deg" if d.joint == "revolute" else "mm" for d in resolved})
    return result


def _inspect_translational(instances, request, pair, proximity):
    solver = TranslationalClosure(request, instances.keys())
    names = request.first, request.second
    samples = {}
    relative = {}

    def sample(time):
        if time not in samples:
            shifts, followers = solver.position(time)
            moved = {name: instances[name].translate(tuple(shifts[name])) if name in shifts else instances[name] for name in names}
            relative[time] = shifts.get(names[0], shifts[None]) - shifts.get(names[1], shifts[None])
            samples[time] = {**proximity(moved, pair), "time": time, "follower_values": followers,
                             "closure_error_mm": float(np.abs(solver.residual(shifts)).max()), "closure_orientation_error": 0}
        return samples[time]

    def drift(left, right):
        return float(np.linalg.norm(relative[right] - relative[left])) / 2 + 1e-8

    result = _certify(request, sample, samples, solver.breaks, drift)
    return {**result, "method": "affine_translation", "samples": sorted(samples.values(), key=lambda row: row["time"])}


def _inspect_nonlinear(instances, request, pair, proximity):
    solver = ClosureSolver(request, instances.keys())
    enclosure = ClosureEnclosure(solver)
    names = pair.first, pair.second
    corners = {}
    for name in names:
        bounds = instances[name].bounding_box()
        corners[name] = np.asarray(list(product(*zip(tuple(bounds.min), tuple(bounds.max)))))
    solutions = {0.0: solver.initial()}
    samples, failures = {}, {}
    certificates = {}

    def sample(time):
        if time in samples:
            return samples[time]
        if time not in solutions:
            previous = max(value for value in solutions if value < time)
            try:
                solutions[time] = solver.advance(previous, time, *solutions[previous])
            except ValueError as error:
                failures[time] = str(error)
                samples[time] = {"status": "indeterminate", "time": time, "gap_mm": 0, "overlap_mm3": 0, "points": []}
                return samples[time]
        values, poses = solutions[time]
        geometry = {name: _move(instances[name], poses[name]) if name in poses else instances[name] for name in names}
        distance, rotation = solver.errors(poses)
        samples[time] = {**proximity(geometry, pair), "time": float(time), "follower_values": solver.follower_positions(values),
                         "closure_error_mm": float(np.abs(distance).max()),
                         "closure_orientation_error": float(np.abs(rotation).max(initial=0))}
        return samples[time]

    def drift(left, right):
        middle = (left + right) / 2
        times = left, middle, right
        if any(time not in solutions for time in times):
            return float("inf")
        evidence = enclosure.certify([solver.positions(time) for time in times], [solutions[time][0] for time in times])
        if evidence is None:
            return float("inf")
        poses, contraction = evidence
        bound = sum(displacement(poses.get(name), solutions[middle][1].get(name), corners[name]) for name in names)
        certificates[left, right] = {"interval": [left, right], "motion_bound_mm": bound, "contraction": contraction,
                                    "clearance_lower_bound_mm": samples[middle]["gap_mm"] - bound}
        return bound

    result = _certify(request, sample, samples, solver.breaks, drift)
    return {**result, "method": "interval_closure", "samples": sorted(samples.values(), key=lambda row: row["time"]),
            "branch_evidence": [record for record in certificates.values() if record["clearance_lower_bound_mm"] > request.gap_tolerance],
            "solver_issues": [{"time": time, "message": message} for time, message in sorted(failures.items())]}


def _certify(request, sample, samples, breaks, drift):
    pending = list(reversed(list(pairwise(breaks))))
    unresolved = []
    certified = 0
    collision = None
    while pending and len(samples) < 129:
        left, right = pending.pop()
        middle = (left + right) / 2
        results = [sample(time) for time in (left, middle, right)]
        hit = next((result for result in results if result["status"] == "interference"), None)
        if hit is not None:
            if collision is None or hit["time"] < collision["time"]:
                collision = hit
            if right - left <= request.travel_resolution or hit["time"] == left:
                break
            pending.extend(((middle, right), (left, middle)))
        elif results[1]["gap_mm"] > drift(left, right) + request.gap_tolerance:
            certified += 1
        elif right - left <= request.travel_resolution:
            unresolved.append([left, right])
        else:
            pending.extend(((middle, right), (left, middle)))
    if collision is None:
        unresolved.extend([list(item) for item in pending])
    return {"status": "interference" if collision else "indeterminate" if unresolved else "clearance",
            "collision": collision, "unresolved": unresolved, "certified_intervals": certified,
            "evaluated_poses": len(samples), "minimum_sample": min(
                (record for record in samples.values() if record["status"] != "indeterminate"), key=lambda record: record["gap_mm"])}
