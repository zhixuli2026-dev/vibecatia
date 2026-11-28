"""Synchronous rigid component motions in assembly coordinates, with bounded contact timing."""

from itertools import combinations, product
from math import ceil, radians

import build123d as bd

from . import assembly_model as spec
from .service_path import interval, unite


def pose(shape, motion, fraction):
    if motion is None or fraction == 0:
        return shape
    if isinstance(motion, spec.RemovalTranslation):
        return shape.translate(bd.Vector(motion.by) * fraction)
    return shape.rotate(bd.Axis(motion.origin, motion.axis), motion.degrees * fraction)


def speed_bound(shape, motion):
    if motion is None:
        return 0.0
    if isinstance(motion, spec.RemovalTranslation):
        return bd.Vector(motion.by).length
    axis = bd.Vector(motion.axis).normalized()
    origin = bd.Vector(motion.origin)
    bounds = shape.bounding_box()
    radius = max(
        (bd.Vector(*corner) - origin).cross(axis).length
        for corner in product(*zip(tuple(bounds.min), tuple(bounds.max), strict=True))
    )
    return radius * radians(abs(motion.degrees))


def pair_trace(bodies, motions, first, second, proximity):
    pair = spec.InterferencePair(first=first, second=second)
    moves = [motions.get(name) for name in (first, second)]
    if all(move is None or isinstance(move, spec.RemovalTranslation) for move in moves):
        a, b = [bd.Vector(move.by) if move else bd.Vector(0, 0, 0) for move in moves]
        relative_speed = (a - b).length
    else:
        relative_speed = sum(
            speed_bound(bodies[name], move)
            for name, move in zip((first, second), moves, strict=True)
        )
    values = {}

    def sample(t):
        if t not in values:
            shapes = {
                name: pose(bodies[name], motions.get(name), t)
                for name in (first, second)
            }
            values[t] = {**proximity(shapes, pair), "fraction": t}
        return values[t]

    pending = [(0.0, 1.0)]
    unresolved = []
    certified = []
    collision = None
    while pending and len(values) < 192:
        low, high = pending.pop()
        if collision and low >= collision["fraction"]:
            continue
        mid = (low + high) / 2
        start, middle, end = [sample(t) for t in (low, mid, high)]
        hit = next(
            (item for item in (start, middle, end) if item["status"] == "interference"),
            None,
        )
        if hit and (collision is None or hit["fraction"] < collision["fraction"]):
            collision = hit
        if hit and hit["fraction"] == low:
            continue
        # For every time within the interval, each point moves by at most its speed bound times dt.
        bound = middle["gap_mm"] - relative_speed * (high - low) / 2 - 1e-7
        if not hit and bound > 1e-6:
            certified.append(bound)
        elif high - low <= 1 / 1024:
            unresolved.append((low, high))
        else:
            pending.extend([(mid, high), (low, mid)])
    unresolved.extend(pending)
    lower = min((low for low, _ in unresolved), default=None)
    worst = collision or min(values.values(), key=lambda entry: entry["gap_mm"])
    status = (
        "interference" if collision else "indeterminate" if unresolved else "clearance"
    )
    return {
        **worst,
        "status": status,
        "obstacle": second,
        "sample_count": len(values),
        "gap_lower_bound_mm": max(0.0, min(certified))
        if status == "clearance"
        else 0.0,
        "unresolved_intervals": sorted(unresolved),
        "first_impact": (
            [
                min(lower, collision["fraction"])
                if lower is not None
                else collision["fraction"],
                collision["fraction"],
            ]
            if collision
            else None
        ),
    }


def coordinated_travel(instances, path, proximity):
    if {path.moving, *path.obstacles} - instances.keys():
        raise ValueError("协同动作引用了不存在的装配组件。")
    bodies = {name: instances[name] for name in [path.moving, *path.obstacles]}
    if any(not body.solids() for body in bodies.values()):
        raise ValueError("协同拆装需要每个被检查的组件含有实体。")
    segments, sweeps = [], []
    for number, step in enumerate(path.steps, 1):
        motions = (
            {entry.component: entry.motion for entry in step.moves}
            if isinstance(step, spec.CoordinatedStep)
            else {path.moving: step}
        )
        try:
            pieces = []
            for name, move in motions.items():
                count = (
                    ceil(abs(move.degrees) / 60)
                    if isinstance(move, spec.RemovalRotation)
                    else 1
                )
                pieces.extend(
                    interval(bodies[name], move, i / count, (i + 1) / count)
                    for i in range(count)
                )
            swept = unite(pieces)
            checks = [
                pair_trace(bodies, motions, a, b, proximity)
                for a, b in combinations(bodies, 2)
                if a in motions or b in motions
            ]
        except (RuntimeError, ValueError) as error:
            raise ValueError(f"协同拆装第 {number} 段计算失败：{error}") from error
        segments.append(
            {
                "step": number,
                "kind": step.kind,
                "moving": list(motions),
                "volume_mm3": swept.volume,
                "checks": checks,
            }
        )
        sweeps.append(swept)
        for name, move in motions.items():
            bodies[name] = pose(bodies[name], move, 1.0)
    report = [(s["step"], c) for s in segments for c in s["checks"]]
    hits = [(number, c) for number, c in report if c["first_impact"]]
    unknown = [(number, c) for number, c in report if c["status"] == "indeterminate"]
    first_contact = None
    if hits:
        number, contact = min(
            hits, key=lambda item: (item[0], item[1]["first_impact"][1])
        )
        # Competing uncertain intervals are reported alongside the first witnessed interference.
        competitors = [
            {
                "step": n,
                "components": c["components"],
                "intervals": c["unresolved_intervals"],
            }
            for n, c in report
            if c is not contact
            and c["unresolved_intervals"]
            and (n, c["unresolved_intervals"][0][0])
            < (number, contact["first_impact"][1])
        ]
        first_contact = {
            "step": number,
            "components": contact["components"],
            "fraction": contact["first_impact"],
            "position_mm": contact["points"][0],
            "unresolved_competitors": competitors,
        }
    envelope = unite(sweeps)
    return envelope, {
        "method": "synchronous_rigid_motion",
        "segments": segments,
        "first_impact": first_contact,
        "status": "interference"
        if hits
        else "indeterminate"
        if unknown
        else "clearance",
        "interfering_steps": sorted({n for n, _ in hits}),
        "touching_steps": [],
        "swept_volume_mm3": envelope.volume,
        "minimum_gap_mm": min(c["gap_mm"] for _, c in report),
        "gap_lower_bound_mm": min(c["gap_lower_bound_mm"] for _, c in report),
    }
