"""Constrained two-link reach motion and exact line of sight in a solved assembly."""

from math import acos, atan2, cos, degrees, hypot, pi, sin

import build123d as bd
import numpy as np

CONTACT_MM = 0.02


def unit(v):
    return v / np.linalg.norm(v)


def acos_clipped(x):
    return acos(float(np.clip(x, -1, 1)))


def in_solid(point, solid):
    return any(s.is_inside(tuple(point)) for s in solid.solids())


def visible(operator, target, bodies, up, forward):
    eye = np.array(operator.eye)
    line = target - eye
    extent = float(np.linalg.norm(line))
    if extent < 1e-6:
        raise ValueError("眼点与操作目标不能重合。")
    d = line / extent
    gaze = unit(np.array(operator.gaze))
    side = np.cross(gaze, up)
    if np.linalg.norm(side) < 1e-7:
        side = np.cross(gaze, forward)
    side = unit(side)
    vertical = np.cross(side, gaze)
    x, y, z = np.dot(d, gaze), np.dot(d, side), np.dot(d, vertical)
    yaw, pitch = degrees(atan2(y, x)), degrees(atan2(z, hypot(x, y)))
    inside = (
        abs(yaw) <= operator.horizontal_fov_deg / 2
        and abs(pitch) <= operator.vertical_fov_deg / 2
        and x >= -1e-10
    )
    hits = []
    axis = bd.Axis(tuple(eye), tuple(d))
    for key, shape in bodies.items():
        if in_solid(eye, shape):
            hits.append((0.0, key, eye.tolist()))
        else:
            for p, _ in shape.find_intersection_points(axis):
                distance = float(np.dot(np.array(tuple(p)) - eye, d))
                if 1e-6 < distance < extent - 1e-5:
                    hits.append((distance, key, list(p)))
    hit = min(hits, key=lambda h: h[0]) if hits else None
    return {
        "visible": bool(inside and not hit),
        "in_field": bool(inside),
        "yaw_deg": yaw,
        "pitch_deg": pitch,
        "first_obstruction": {"instance": hit[1], "distance_mm": hit[0], "point_mm": hit[2]} if hit else None,
        "line_mm": [eye.tolist(), target.tolist()],
    }


def motion_collision(operator, joints, start, end, obstacles):
    if not obstacles:
        return None
    # A bound on the speed of every point on both bones over the normalized motion.
    delta = np.abs(end - start)
    speed = (operator.upper_mm + operator.forearm_mm) * (delta[0] + delta[1]) + operator.forearm_mm * delta[2]
    time = 0.0
    for _ in range(4096):
        pose = joints(start + (end - start) * time)
        closest = None
        for segment, (a, b) in zip(("upper", "forearm"), zip(pose, pose[1:])):
            line = bd.Edge.make_line(tuple(a), tuple(b))
            for key, body in obstacles.items():
                distance, p, q = line.distance_to_with_closest_points(body)
                gap = distance - operator.radius_mm
                if closest is None or gap < closest[0]:
                    closest = (gap, key, segment, p, q)
        gap, key, segment, p, q = closest
        if gap <= CONTACT_MM:
            return {
                "time_fraction": time,
                "instance": key,
                "segment": segment,
                "gap_mm": gap,
                "axis_point_mm": list(p),
                "point_mm": list(q),
                "arm_mm": [v.tolist() for v in pose],
            }
        if time >= 1 or speed < 1e-9:
            return None
        # The entire remaining step is clear while the largest possible travel is below the current gap.
        time = min(1.0, time + gap / speed)
    raise ValueError("手臂接近相切时未能在容差内确认运动，请调整姿态或障碍物后重算。")


def inspect(study, instances, poses):
    target = np.asarray(poses[study.target_instance].point(study.target_local))
    solid = instances[study.target_instance]
    vertex = bd.Vertex(*target)
    if not any(face.distance_to(vertex) < 1e-4 for face in solid.faces()):
        raise ValueError("操作点须位于指定组件的实际表面。")
    obstacles = {key: instances[key] for key in study.obstacles}
    up = unit(np.array(study.up))
    lateral = unit(np.cross(up, study.forward))
    forward = np.cross(lateral, up)
    reports = {}
    for operator in study.operators:
        shoulder = np.array(operator.shoulder)
        offset = target - shoulder
        radius = float(np.linalg.norm(offset))
        a, b = operator.upper_mm, operator.forearm_mm
        sign = -1 if operator.elbow_side == "down" else 1

        def joints(angles):
            yaw, elevation, flex = angles
            horizontal = cos(yaw) * forward + sin(yaw) * lateral
            elbow = shoulder + a * (cos(elevation) * horizontal + sin(elevation) * up)
            lower = elevation - sign * flex
            return shoulder, elbow, elbow + b * (cos(lower) * horizontal + sin(lower) * up)

        rest = np.radians([operator.rest.yaw_deg, operator.rest.elevation_deg, operator.rest.flexion_deg])
        report = {
            "distance_mm": radius,
            "range_mm": [abs(a - b), a + b],
            "operator": operator.model_dump(mode="json"),
            "rest_mm": [p.tolist() for p in joints(rest)],
            "sight": visible(operator, target, {**obstacles, study.target_instance: solid}, up, forward),
        }
        reports[operator.id] = report
        if radius < max(abs(a - b) - 1e-7, 1e-8) or radius > a + b + 1e-7:
            report.update(status="out_of_reach", reachable=False)
            continue
        x, y, z = np.dot(offset, forward), np.dot(offset, lateral), np.dot(offset, up)
        yaw = atan2(y, x) if hypot(x, y) > 1e-8 else rest[0]
        pitch = atan2(z, hypot(x, y)) + sign * acos_clipped(
            (a * a + radius * radius - b * b) / (2 * a * radius)
        )
        flex = acos_clipped((radius * radius - a * a - b * b) / (2 * a * b))
        end = np.array([yaw, pitch, flex])
        # Pick the permitted yaw representative nearest the initial posture at the ±180° seam.
        alternatives = [
            v
            for v in (yaw - 2 * pi, yaw, yaw + 2 * pi)
            if operator.yaw_limits[0] - 1e-7 <= degrees(v) <= operator.yaw_limits[1] + 1e-7
        ]
        if alternatives:
            end[0] = min(alternatives, key=lambda v: abs(v - rest[0]))
        angles = np.degrees(end).tolist()
        limits = (operator.yaw_limits, operator.elevation_limits, operator.flexion_limits)
        names = ("yaw_deg", "elevation_deg", "flexion_deg")
        excluded = [
            name
            for name, value, (low, high) in zip(names, angles, limits)
            if not low - 1e-7 <= value <= high + 1e-7
        ]
        report.update(
            angles=dict(zip(names, angles)), arm_mm=[p.tolist() for p in joints(end)], outside_limits=excluded
        )
        if excluded:
            report.update(status="joint_limit", reachable=False)
            continue
        collision = motion_collision(operator, joints, rest, end, obstacles)
        report.update(
            status="collision" if collision else "reachable",
            reachable=collision is None,
            first_collision=collision,
        )
    return {
        "target_mm": target.tolist(),
        "target_instance": study.target_instance,
        "contact_tolerance_mm": CONTACT_MM,
        "operators": reports,
    }
