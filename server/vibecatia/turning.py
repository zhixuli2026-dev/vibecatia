"""Axisymmetric external turning, blade grooving and cut-off in diameter mode."""

from itertools import pairwise
from math import ceil, hypot

import build123d as bd
import numpy as np

POST = "linuxcnc-lathe-xz-v1"
EPS = 1e-7


def _toolpath(plan, op, tool):
    safe = plan.stock_diameter_mm + 2 * plan.approach_mm
    targets = []

    def move(code, x, depth):
        position = [round(x, 6), round(-depth, 6)]
        if not targets or targets[-1]["xz_mm"] != position:
            targets.append({"code": code, "xz_mm": position})

    move("G0", safe, -plan.approach_mm)
    if op.kind == "outside":
        passes = ceil((plan.stock_diameter_mm - op.diameter_mm) / (2 * op.radial_step_mm))
        if passes > 128:
            raise ValueError("外圆走刀超过 128 层，请增大径向切深。")
        for i in range(1, passes + 1):
            diameter = max(op.diameter_mm, plan.stock_diameter_mm - 2 * i * op.radial_step_mm)
            move("G0", safe, op.start_mm)
            move("G1", diameter, op.start_mm)
            move("G1", diameter, op.end_mm)
            move("G1", safe, op.end_mm)
    else:
        first = op.start_mm + tool.width_mm
        intervals = max(0, ceil((op.end_mm - first - EPS) / tool.width_mm))
        if intervals > 128:
            raise ValueError("切槽跨度超过 128 个刀宽。")
        for depth in np.linspace(first, op.end_mm, intervals + 1):
            move("G0", safe, float(depth))
            move("G1", op.diameter_mm, float(depth))
            move("G1", safe, float(depth))
    move("G0", safe, -plan.approach_mm)
    return targets


def _remove(profile, lo, hi, radius):
    """Axis-aligned meridional sweeps leave piecewise-constant outside radii."""
    out = []
    for a, b, r in profile:
        x, y = max(a, lo), min(b, hi)
        if y <= x + EPS or radius >= r:
            out.append((a, b, r))
            continue
        if x > a + EPS:
            out.append((a, x, r))
        out.append((x, y, radius))
        if y < b - EPS:
            out.append((y, b, r))
    merged = []
    for a, b, r in out:
        if merged and abs(merged[-1][2] - r) < EPS:
            merged[-1] = (merged[-1][0], b, r)
        else:
            merged.append((a, b, r))
    return merged


def _interval_distance(a, b, c, d):
    return max(c - b, a - d, 0)


def _turret_clearance(tracks):
    first, second = tracks
    minimum = None
    for a, b in pairwise(first.poses):
        for c, d in pairwise(second.poses):
            start, stop = max(a.time_s, c.time_s), min(b.time_s, d.time_s)
            if start > stop:
                continue

            def at(p, q, t):
                v = (np.array(q.center_mm) - np.array(p.center_mm)) / (q.time_s - p.time_s)
                return np.array(p.center_mm) + (t - p.time_s) * v, v

            p, v = at(a, b, start)
            q, w = at(c, d, start)
            relative, velocity = p - q, v - w
            shift = (
                float(np.clip(-(relative @ velocity) / (velocity @ velocity), 0, stop - start))
                if velocity @ velocity > 0
                else 0.0
            )
            p, q = p + v * shift, q + w * shift
            gap = float(np.linalg.norm(p - q)) - first.envelope_radius_mm - second.envelope_radius_mm
            if minimum is None or gap < minimum["gap_mm"]:
                minimum = {"gap_mm": gap, "time_s": start + shift, "centers_mm": [p.tolist(), q.tolist()]}
    if minimum is None:
        raise ValueError("两个刀塔的轨迹没有共同时间区间。")
    return {"turrets": [first.id, second.id], **minimum}


def verify(plan, target, volume):
    tools = {t.number: t for t in plan.tools}
    profile = [(0.0, plan.stock_length_mm, plan.stock_diameter_mm / 2)]
    groups, issues = [], []

    def issue(op, text, point):
        if not any(x.get("operation") == op and x["description"] == text for x in issues):
            issues.append({"operation": op, "description": text, "point_mm": point})

    ox, oy, oz = plan.work_origin
    min_gap = None
    for op in plan.operations:
        tool = tools[op.tool]
        moves = _toolpath(plan, op, tool)
        groups.append(
            {
                "operation": op.id,
                "kind": op.kind,
                "tool": tool.number,
                "moves": moves,
                "spindle_rpm": op.spindle_rpm,
                "feed_mm_min": op.feed_mm_min,
            }
        )
        for previous, current in pairwise(moves):
            x0, z0 = previous["xz_mm"]
            x1, z1 = current["xz_mm"]
            r0, r1 = x0 / 2, x1 / 2
            d0, d1 = -z0, -z1
            lo, hi = min(d0, d1) - tool.width_mm, max(d0, d1)
            radius = min(r0, r1)
            point = [ox + radius, oy, oz - hi]
            holder_start = radius + tool.projection_mm
            blade_gap = hypot(
                _interval_distance(lo, hi, plan.stickout_mm, plan.stock_length_mm),
                _interval_distance(
                    radius,
                    max(r0, r1) + tool.projection_mm,
                    plan.stock_diameter_mm / 2,
                    plan.chuck_outer_diameter_mm / 2,
                ),
            )
            holder_lo = min(d0, d1) - tool.holder_width_mm / 2
            holder_hi = max(d0, d1) + tool.holder_width_mm / 2
            holder_gap = hypot(
                _interval_distance(holder_lo, holder_hi, plan.stickout_mm, plan.stock_length_mm),
                max(holder_start - plan.chuck_outer_diameter_mm / 2, 0),
            )
            gap = min(blade_gap, holder_gap)
            min_gap = gap if min_gap is None else min(min_gap, gap)
            if gap <= EPS:
                contact_radius = radius if blade_gap <= holder_gap else holder_start
                contact_depth = lo if blade_gap <= holder_gap else holder_lo
                witness = [
                    ox + max(contact_radius, plan.stock_diameter_mm / 2),
                    oy,
                    oz - max(contact_depth, plan.stickout_mm),
                ]
                issue(op.id, "刀片或刀架进入卡爪旋转包络。", witness)
            if any(
                min(b, holder_hi) > max(a, holder_lo) + EPS and holder_start < r - EPS for a, b, r in profile
            ):
                issue(op.id, "刀架进入棒料，需改变刀具悬伸或工序。", point)
            if current["code"] == "G0":
                if any(min(b, hi) > max(a, lo) + EPS and radius < r - EPS for a, b, r in profile):
                    issue(op.id, "快移穿过未切除材料。", point)
            else:
                profile = _remove(profile, lo, hi, radius)
    length = plan.operations[-1].start_mm
    sections = [(a, min(b, length), r) for a, b, r in profile if a < length - EPS and r > EPS]
    if not sections or target is None or len(target.solids()) != 1:
        raise ValueError("成品比较需要唯一的已保存轴件和非空切断件。")
    pieces = [bd.Solid.make_cylinder(r, b - a, bd.Plane(origin=(ox, oy, oz - b))) for a, b, r in sections]
    finished = pieces[0].fuse(*pieces[1:]) if len(pieces) > 1 else pieces[0]
    residual, overcut = volume(finished.cut(target)), volume(target.cut(finished))
    if residual > 1e-5 or overcut > 1e-5:
        issue(plan.operations[-1].id, "切断件与指定成品的实体差异超过阈值。", None)
    timing = _turret_clearance(plan.turrets) if plan.turrets else None
    if timing and timing["gap_mm"] <= EPS:
        issue("turrets", "两刀塔在共同运行时段的包络干涉。", timing["centers_mm"][0])
    return {
        "verified": not issues,
        "postprocessor": POST,
        "issues": issues,
        "residual_mm3": residual,
        "overcut_mm3": overcut,
        "work_origin_mm": plan.work_origin,
        "turning": {
            "sections": [{"start_mm": a, "end_mm": b, "diameter_mm": 2 * r} for a, b, r in sections],
            "chuck_gap_mm": min_gap,
            "cut_length_mm": length,
            "turrets": timing,
            "passes": groups,
        },
    }


def nc(report, project, revision, identifier):
    lines = [
        f"(VibeCATIA {POST})",
        f"(Project {project} revision {revision} plan {identifier})",
        "G21 G18 G7 G90 G94 G97 G54 G40 G49 G80 G61",
    ]
    current_tool = None
    for op in report["turning"]["passes"]:
        lines.append(f"(operation {op['operation']} {op['kind']})")
        if current_tool != op["tool"]:
            current_tool = op["tool"]
            lines.extend(["M5", f"T{current_tool} M6", f"G43 H{current_tool}"])
        lines.append(f"S{op['spindle_rpm']} M3")
        for move in op["moves"]:
            x, z = move["xz_mm"]
            feed = f" F{op['feed_mm_min']:.6f}" if move["code"] == "G1" else ""
            lines.append(f"{move['code']} X{x:.6f} Z{z:.6f}{feed}")
    return "\n".join([*lines, "M5", "M30", ""])
