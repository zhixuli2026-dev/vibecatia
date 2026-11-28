"""Three-axis drilling and milling with exact swept solids and a versioned post."""

from itertools import groupby, pairwise
from math import atan2, ceil, degrees, dist

import build123d as bd

from . import multi_axis_cam, pocket_machining, topology, turning
from .model import MillingOperation, PocketMilling, TurningPlan


POST = "linuxcnc-drill-v1"
MILL_POST = "linuxcnc-mill-v1"
POCKET_POST = "linuxcnc-pocket-v1"
POSTPROCESSORS = {POST, MILL_POST, POCKET_POST, multi_axis_cam.POST, turning.POST}
EPS = 1e-7


def _box(item):
    return bd.Box(*item.size, align=(bd.Align.MIN,) * 3).translate(item.origin)


def _volume(shape):
    if not shape:
        return 0
    items = shape if isinstance(shape, list) else [shape]
    return sum(solid.volume for item in items for solid in item.solids())


def _cylinder(x, y, z, top, diameter):
    return bd.Solid.make_cylinder(diameter / 2, top - z, bd.Plane(origin=(x, y, z)))


def _swept_line(first, last, z, top, diameter):
    x0, y0 = first
    x1, y1 = last
    profile = bd.SlotCenterToCenter(dist(first, last), diameter, rotation=degrees(atan2(y1 - y0, x1 - x0)))
    return bd.extrude(profile, amount=top - z).translate(((x0 + x1) / 2, (y0 + y1) / 2, z))


def _depths(step, end, top, origin_z, machine):
    count = max(1, ceil((top - end) / step - 1e-10))
    if count > 64:
        raise ValueError("单道铣削最多 64 层，请增大步深。")
    depths = [machine(max(end, top - step * index), 2) for index in range(1, count + 1)]
    if len(set(depths)) != len(depths) or any(value + origin_z >= top - EPS for value in depths):
        raise ValueError("步深小于当前后处理坐标精度。")
    return depths


def _sweep_edge(edge, bottom, top, diameter):
    if edge.geom_type == bd.GeomType.CIRCLE:
        return pocket_machining.arc_sweep(edge, diameter / 2, bottom, top)
    start, end = (tuple(edge.position_at(value))[:2] for value in (0, 1))
    return [_swept_line(start, end, bottom, top, diameter)]


def verify(plan, target):
    if isinstance(plan, TurningPlan):
        return turning.verify(plan, target, _volume)
    if plan.machine:
        return multi_axis_cam.verify(plan, target, _box, _volume)
    origin = plan.work_origin
    automatic = any(isinstance(operation, PocketMilling) for operation in plan.operations)
    precision = 9 if automatic else 6

    def machine(value, axis):
        return round(value - origin[axis], precision)

    safe = machine(plan.safe_z_mm, 2) + origin[2]
    stock = _box(plan.stock)
    top = stock.bounding_box().max.Z
    clamps = [_box(item) for item in plan.fixtures]
    issues, groups, cuts = [], [], []
    if safe <= max([top, *(box.bounding_box().max.Z for box in clamps)]) + EPS:
        issues.append({"description": "安全平面必须高于毛坯和所有夹具。", "point_mm": None})
    if target is None or len(target.solids()) != 1:
        issues.append({"description": "当前修订需为方案指定唯一的成品实体输出。", "point_mm": None})
    tools = {tool.number: tool for tool in plan.tools}
    postprocessor = POCKET_POST if automatic else POST
    travel = plan.travel_wcs

    def check_travel(operation, coords):
        if travel is None:
            return
        for x, y, z in coords:
            point = (x, y, z)
            if any(value < low - EPS or value > low + size + EPS for value, low, size in zip(point, travel.origin, travel.size)):
                issues.append({"operation": operation.id, "description": "刀尖越过 G54 设置的行程范围。",
                               "point_mm": tuple(value + shift for value, shift in zip(point, origin))})
                return

    for operation in plan.operations:
        tool = tools[operation.tool]
        pocket = isinstance(operation, PocketMilling)
        milling = isinstance(operation, (MillingOperation, PocketMilling))
        if milling and not automatic:
            postprocessor = MILL_POST
        if pocket:
            try:
                if target is None:
                    raise ValueError("型腔工序需要成品实体。")
                floor = topology.resolve_face(target, operation.floor)
                if (floor.normal_at() - bd.Vector(0, 0, 1)).length > EPS:
                    raise ValueError("自动型腔需要沿 +Z 方向可达的水平底面。")
                end = machine(floor.center().Z, 2) + origin[2]
            except ValueError as error:
                issues.append({"operation": operation.id, "description": str(error), "point_mm": None})
                continue
        else:
            end = machine(operation.bottom_mm, 2) + origin[2]
        if end >= top - EPS or safe <= end or top - end >= tool.gauge_mm - EPS:
            issues.append({"operation": operation.id, "description": "加工深度需要切入毛坯且刀柄不可进入毛坯。", "point_mm": None})
            continue
        group = {"operation": operation.id, "tool": tool.number, "spindle_rpm": operation.spindle_rpm,
                 "feed_mm_min": operation.feed_mm_min}
        if milling:
            try:
                depths = _depths(operation.step_down_mm, end, top, origin[2], machine)
            except ValueError as error:
                issues.append({"operation": operation.id, "description": str(error), "point_mm": None})
                continue
            milling_group = {**group, "kind": "mill", "depths_mm": depths, "plunge_mm_min": operation.plunge_mm_min}
            if pocket:
                try:
                    tracks = pocket_machining.channels(floor, radius=tool.diameter_mm / 2,
                                                       allowance=operation.wall_allowance_mm, step_over=operation.step_over_mm)
                    for number, track in enumerate(tracks, 1):
                        rendered = track.report(machine)
                        envelope = track.wire.bounding_box()
                        check_travel(operation, [(machine(envelope.min.X, 0), machine(envelope.min.Y, 1), depths[-1]),
                                                 (machine(envelope.max.X, 0), machine(envelope.max.Y, 1), machine(safe, 2))])
                        for edge in track.wire.edges():
                            cutting = _sweep_edge(edge, end, top, tool.diameter_mm)
                            cuts.extend(cutting)
                            if not clamps:
                                continue
                            cutter = _sweep_edge(edge, end, safe + tool.gauge_mm, tool.diameter_mm)
                            holder = _sweep_edge(edge, end + tool.gauge_mm, safe + tool.gauge_mm + tool.holder_length_mm,
                                                 tool.holder_diameter_mm)
                            for clamp_index, clamp in enumerate(clamps, 1):
                                if any(piece.distance_to(clamp) <= EPS for piece in [*cutter, *holder]):
                                    issues.append({"operation": operation.id, "position": number, "fixture": clamp_index,
                                                   "description": f"型腔刀具扫掠触及夹具 {clamp_index}。", "point_mm": tuple(edge.position_at(0))})
                        feed = operation.finish_feed_mm_min if track.phase == "finish" else operation.feed_mm_min
                        groups.append({**milling_group, **rendered, "feed_mm_min": feed})
                except (RuntimeError, ValueError) as error:
                    issues.append({"operation": operation.id, "description": str(error), "point_mm": None})
                continue
            path = [(machine(x, 0), machine(y, 1)) for x, y in operation.path]
            if any(dist(first, last) <= EPS for first, last in pairwise(path)):
                issues.append({"operation": operation.id, "description": "两个相邻刀路点在 G54 精度下重合。", "point_mm": None})
                continue
            check_travel(operation, [(x, y, value) for x, y in path for value in (depths[-1], machine(safe, 2))])
            world = [(x + origin[0], y + origin[1]) for x, y in path]
            for index, (first, last) in enumerate(pairwise(world), 1):
                cutter = _swept_line(first, last, end, safe + tool.gauge_mm, tool.diameter_mm)
                holder = _swept_line(first, last, end + tool.gauge_mm, safe + tool.gauge_mm + tool.holder_length_mm,
                                     tool.holder_diameter_mm)
                for clamp_index, clamp in enumerate(clamps, 1):
                    if min(cutter.distance_to(clamp), holder.distance_to(clamp)) <= EPS:
                        issues.append({"operation": operation.id, "position": index, "fixture": clamp_index,
                                       "description": f"铣刀或刀柄扫掠触及夹具 {clamp_index}。", "point_mm": (*first, end)})
                cuts.append(_swept_line(first, last, end, top, tool.diameter_mm))
            groups.append({**milling_group, "path_mm": path})
            continue
        points = []
        for index, (x_input, y_input) in enumerate(operation.centers, 1):
            coord = (machine(x_input, 0), machine(y_input, 1), machine(end, 2))
            x, y, z = (value + shift for value, shift in zip(coord, origin))
            cutter = _cylinder(x, y, z, max(safe, top) + tool.gauge_mm, tool.diameter_mm)
            holder = _cylinder(x, y, z + tool.gauge_mm, max(safe, top) + tool.gauge_mm + tool.holder_length_mm,
                               tool.holder_diameter_mm)
            for clamp_index, clamp in enumerate(clamps, 1):
                if min(cutter.distance_to(clamp), holder.distance_to(clamp)) <= EPS:
                    issues.append({"operation": operation.id, "position": index, "fixture": clamp_index,
                                   "description": f"刀具或刀柄扫掠触及夹具 {clamp_index}。", "point_mm": (x, y, z)})
            cuts.append(_cylinder(x, y, z, top, tool.diameter_mm))
            points.append(coord)
        check_travel(operation, [*points, *((x, y, machine(safe, 2)) for x, y, _ in points)])
        groups.append({**group, "positions_mm": points})
    report = {"postprocessor": postprocessor, "target": plan.target, "work_origin_mm": origin, "safe_z_mm": machine(safe, 2),
              "issues": issues, "operations": groups, "verified": False}
    if target is None or len(target.solids()) != 1:
        return report
    removed = stock.cut(*cuts) if cuts else stock
    residual = _volume(removed.cut(target)) if removed else 0
    overcut = _volume(target.cut(removed)) if removed else target.volume
    if residual > plan.volume_tolerance_mm3:
        issues.append({"description": "余料体积超过方案阈值。", "point_mm": None})
    if overcut > plan.volume_tolerance_mm3:
        issues.append({"description": "过切体积超过方案阈值。", "point_mm": None})
    report.update(residual_mm3=residual, overcut_mm3=overcut, removed_mm3=stock.volume - _volume(removed), verified=not issues)
    return report


def nc(report, project, revision, identifier):
    if report["postprocessor"] == turning.POST:
        return turning.nc(report,project,revision,identifier)
    if report["postprocessor"] == multi_axis_cam.POST:
        return multi_axis_cam.nc(report, project, revision, identifier)
    pocket = report["postprocessor"] == POCKET_POST

    def number(value):
        if value == 0:
            return "0"
        return f"{value:.{9 if pocket else 6}f}".rstrip("0").rstrip(".")

    lines = [f"(VibeCATIA {report['postprocessor']})", f"(Project {project} revision {revision} plan {identifier})",
             "G21 G17 G90 G94 G54 G40 G49 G80"]
    if pocket:
        lines.append("G91.1")
    if report["postprocessor"] in (MILL_POST, POCKET_POST):
        lines.append("G61")
    safe = number(report["safe_z_mm"])

    def mill_contour(group, depth):
        start, *path = group["path_mm"]
        feed = number(group["feed_mm_min"])
        lines.extend([f"G0 X{number(start[0])} Y{number(start[1])}",
                      f"G1 Z{number(depth)} F{number(group['plunge_mm_min'])}"])
        if moves := group.get("moves"):
            for move in moves:
                x, y = move["end_mm"]
                pair = f"X{number(x)} Y{number(y)}"
                if "ij_mm" in move:
                    i, j = move["ij_mm"]
                    code = "G2" if move["clockwise"] else "G3"
                    lines.append(f"{code} {pair} I{number(i)} J{number(j)} F{feed}")
                else:
                    lines.append(f"G1 {pair} F{feed}")
        else:
            lines.extend(f"G1 X{number(x)} Y{number(y)} F{feed}" for x, y in path)
        lines.append(f"G0 Z{safe}")

    active_tool = None
    for (_, phase), similar in groupby(report["operations"], lambda group: (group["operation"], group.get("phase"))):
        tracks = list(similar)
        group = tracks[0]
        number_id = group["tool"]
        if not pocket or number_id != active_tool:
            lines.extend([f"T{number_id} M6", f"G43 H{number_id}", f"G0 Z{safe}"])
        lines.append(f"S{group['spindle_rpm']} M3")
        active_tool = number_id
        if phase:
            lines.append(f"(Pocket {phase})")
        if group.get("kind") == "mill":
            for depth in group["depths_mm"]:
                for track in tracks:
                    mill_contour(track, depth)
        else:
            for x, y, z in group["positions_mm"]:
                lines.extend([f"G0 X{number(x)} Y{number(y)}", f"G1 Z{number(z)} F{number(group['feed_mm_min'])}", f"G0 Z{safe}"])
        lines.append("M5")
    return "\n".join([*lines, "M30", ""])
