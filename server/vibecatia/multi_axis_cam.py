"""Curve-pocket planning, machine verification and the XYZAC LinuxCNC post."""

from hashlib import sha256
from itertools import pairwise
from math import dist

from .machine5axis import EPS, Guard, Pose
from .model import SurfacePocket
from .surface_cam import StockGrid, grooves


POST = "linuxcnc-xyzac-v1"
PRECISION = 8
MINUTE_PRECISION = 9


def _approach(point, safe):
    return (*point[:2], safe)


def _paths(operation, target, tool, top, safe, grid):
    if isinstance(operation, SurfacePocket):
        rows, area = grooves(operation, target, tool, top, safe, grid)
        for phase, path in rows:
            feed = operation.finish_feed_mm_min if phase == "finish" else operation.feed_mm_min
            yield phase, [
                (Pose(_approach(path[0], safe)), feed),
                (Pose(path[0], cutting=True), operation.plunge_mm_min),
                *((Pose(point, cutting=True), feed) for point in path[1:]),
                (Pose(_approach(path[-1], safe), cutting=True), operation.plunge_mm_min),
            ], area
        return
    first, last = operation.poses[0], operation.poses[-1]
    if min(first.point_mm[2], last.point_mm[2]) < safe - EPS:
        raise ValueError("多轴路径的第一和最后一个刀姿须位于安全平面或上方。")
    yield "multi_axis", [(Pose(row.point_mm, row.a_deg, row.c_deg, row.cutting), operation.feed_mm_min)
                         for row in operation.poses], None


def _command(pose, origin):
    return dict(point_mm=[round(value - shift, PRECISION) for value, shift in zip(pose.point, origin)],
                a_deg=round(pose.a, PRECISION), c_deg=round(pose.c, PRECISION), cutting=pose.cutting)


def _pose(command, origin):
    return Pose(tuple(value + shift for value, shift in zip(command["point_mm"], origin)),
                command["a_deg"], command["c_deg"], command["cutting"])


def verify(plan, target, make_box, volume):
    origin = plan.work_origin
    safe = round(plan.safe_z_mm - origin[2], PRECISION) + origin[2]
    stock = make_box(plan.stock)
    fixtures = [make_box(item) for item in plan.fixtures]
    top = stock.bounding_box().max.Z
    machine = plan.machine
    issues = []
    operations = []
    home = _command(Pose((*plan.stock.origin[:2], safe)), origin)
    report = dict(postprocessor=POST, target=plan.target, work_origin_mm=origin, safe_z_mm=home["point_mm"][2],
                  issues=issues, operations=operations, verified=False, entry=home,
                  setup_sha256=sha256(plan.model_dump_json().encode()).hexdigest())

    def issue(code, description, operation=None):
        issues.append(dict(code=code, description=description, operation=operation, point_mm=None))

    if safe <= max([top, *(fixture.bounding_box().max.Z for fixture in fixtures)]) + EPS:
        issue("safe_plane", "安全平面必须高于毛坯和所有夹具。")
    if target is None or len(target.solids()) != 1:
        issue("target", "当前修订需为方案指定唯一的成品实体输出。")
    elif volume(target.cut(stock)) > max(1e-6, target.volume * 1e-9):
        issue("target_outside_stock", "成品实体超出毛坯。")
    if issues:
        return report

    guard = Guard(plan, stock, fixtures)
    tools = {tool.number: tool for tool in plan.tools}
    current = home
    segments = []
    for index, operation in enumerate(plan.operations):
        tool = tools[operation.tool]
        try:
            paths = list(_paths(operation, target, tool, top, safe, machine.simulation_grid_mm))
            if sum(len(rows) + 2 for _, rows, _ in paths) + len(segments) > 20000:
                raise ValueError("程序超过 20000 道刀姿，请拆分工序或增大步距。")
        except (ValueError, RuntimeError) as error:
            issue("path", str(error), operation.id)
            break
        for path_index, (phase, rows, area) in enumerate(paths):
            first = rows[0][0]
            last = rows[-1][0]
            # Every tool change and program exit is reached on the same checked trajectory.
            follow = plan.operations[index + 1].tool if index + 1 < len(plan.operations) else None
            poses = [(Pose(_approach(first.point, max(safe, first.point[2]))), operation.feed_mm_min),
                     *rows, (Pose(_approach(last.point, max(safe, last.point[2]))), operation.feed_mm_min)]
            if path_index == len(paths) - 1 and follow != tool.number:
                poses.append((_pose(home, origin), operation.feed_mm_min))
            start = current
            commands = []
            failure = None
            for point, feed in poses:
                command = _command(point, origin)
                if all(command[key] == current[key] for key in ("point_mm", "a_deg", "c_deg")):
                    continue
                left, right = _pose(current, origin), _pose(command, origin)
                travel = plan.travel_wcs
                if travel and any(coord < low - EPS or coord > low + length + EPS
                                  for row in (current, command)
                                  for coord, low, length in zip(row["point_mm"], travel.origin, travel.size)):
                    failure = dict(code="wcs_limit", point_mm=right.point, description="刀尖越过 G54 设置的行程范围。")
                else:
                    failure = guard.inspect(left, right, tool)
                if failure:
                    issues.append({**failure, "operation": operation.id, "position": len(commands) + 1})
                    break
                rotary = max(abs(right.a - left.a), abs(right.c - left.c))
                minutes = max(dist(left.point, right.point) / feed, rotary / machine.rotary_feed_deg_min, 1e-6)
                command["inverse_time"] = round(1 / minutes, MINUTE_PRECISION)
                commands.append(command)
                segments.append((left, right, tool))
                current = command
            if commands:
                operations.append(dict(kind="xyzac", operation=operation.id, tool=tool.number, spindle_rpm=operation.spindle_rpm,
                                       phase=phase, start=start, poses=commands, support_area_mm2=area))
            if failure:
                break
        if issues:
            break

    report["machine"] = guard.report()
    if issues:
        return report
    if not segments:
        issue("empty_program", "方案没有可以验证的移动。")
        return report
    estimates = []
    wanted_removal = stock.volume - target.volume
    try:
        for resolution in (machine.simulation_grid_mm, machine.simulation_grid_mm / 2):
            grid = StockGrid.make(plan.stock, target, resolution)
            for first, last, tool in segments:
                if last.cutting:
                    grid.segment(first, last, tool)
            estimate = grid.volumes()
            estimate["residual_mm3"] = max(0., wanted_removal - estimate["removed_mm3"] + estimate["overcut_mm3"])
            estimates.append(estimate)
    except (ValueError, RuntimeError) as error:
        issue("simulation_grid", str(error))
        return report
    report.update(estimates[-1], simulation=estimates, target_removal_mm3=wanted_removal)
    for key, label in (("residual_mm3", "余料"), ("overcut_mm3", "过切")):
        if max(result[key] for result in estimates) > plan.volume_tolerance_mm3:
            issue(key, f"{label}体积超过方案阈值。")
    report["verified"] = not issues
    return report


def _number(value):
    return "0" if value == 0 else f"{value:.{MINUTE_PRECISION}f}".rstrip("0").rstrip(".")


def _coordinates(command):
    return " ".join(f"{axis}{_number(value)}" for axis, value in
                    zip("XYZAC", (*command["point_mm"], command["a_deg"], command["c_deg"])))


def nc(report, project, revision, identifier):
    lines = [f"(VibeCATIA {POST})", f"(Project {project} revision {revision} plan {identifier})",
             f"(Setup SHA256 {report['setup_sha256']})",
             f"(Entry pose with active tool and G54: {_coordinates(report['entry'])})",
             "G21 G17 G90 G54 G40 G49 G80 G61", "G93", "G92.2", "G97"]
    active_tool = active_speed = active_phase = None
    for group in report["operations"]:
        tool = group["tool"]
        if tool != active_tool:
            lines.extend(["M5", f"T{tool} M6", f"G43 H{tool}", "M0"])
            active_tool = tool
            active_speed = None
        speed = group["spindle_rpm"]
        if speed != active_speed:
            lines.append(f"S{speed} M3")
            active_speed = speed
        phase = group["operation"], group["phase"]
        if phase != active_phase:
            lines.append(f"(Operation {phase[0]} {phase[1]})")
            active_phase = phase
        for pose in group["poses"]:
            lines.append(f"G1 {_coordinates(pose)} F{_number(pose['inverse_time'])}")
    return "\n".join([*lines, "M5", "M30", ""])
