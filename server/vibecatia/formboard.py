"""Unroll measured circular bends and straight runs of a branched wiring circuit."""

from collections import defaultdict, deque
from io import StringIO
from itertools import combinations
from math import atan2, cos, degrees, pi, radians, sin

import build123d as bd
import ezdxf
import numpy as np


def laid_segment(profile, origin, heading, reverse, mirrored):
    point = np.array(origin, dtype=float)
    normal = None
    traces = []
    for segment in reversed(profile) if reverse else profile:
        length = segment["length_mm"]
        first = -np.array(segment["tangent_end"]) if reverse else np.array(segment["tangent_start"])
        last = -np.array(segment["tangent_start"]) if reverse else np.array(segment["tangent_end"])
        direction = np.array([cos(heading), sin(heading)])
        begin = point.copy()
        radius = segment.get("radius_mm")
        if radius is None:
            point = point + length * direction
            curve = {"kind": "line"}
        else:
            bend = np.cross(first, last)
            bend /= np.linalg.norm(bend)
            sign = -1 if normal is not None and bend @ normal < 0 else 1
            normal = sign * bend
            turn = sign * (-1 if mirrored else 1)
            center = begin + turn * radius * np.array([-direction[1], direction[0]])
            delta = turn * length / radius
            heading += delta
            point = center + turn * radius * np.array([sin(heading), -cos(heading)])
            curve = {"kind": "arc", "center": center.tolist(), "radius_mm": radius, "sweep_deg": degrees(delta)}
        traces.append({**curve, "first": begin.tolist(), "second": point.tolist(), "length_mm": length})
    return traces, point.tolist(), heading


def edge_of(curve):
    def vector(point):
        return bd.Vector(*point, 0)

    first, last = vector(curve["first"]), vector(curve["second"])
    if curve["kind"] == "line":
        return bd.Edge.make_line(first, last)
    center = vector(curve["center"])
    mid = first.rotate(bd.Axis(center, (0, 0, 1)), curve["sweep_deg"] / 2)
    return bd.Edge.make_three_point_arc(first, mid, last)


def outside_joint(edges, skip_start, skip_end):
    length = sum(edge.length for edge in edges)
    limit = length - skip_end
    if limit < skip_start + 1e-7:
        return []
    result = []
    station = 0
    for edge in edges:
        begin = max(0, skip_start - station)
        end = min(edge.length, limit - station)
        if end - begin > 1e-7:
            if begin < 1e-7 and end > edge.length - 1e-7:
                result.append(edge)
            else:
                result.append(edge.trim(begin / edge.length, end / edge.length))
        station += edge.length
    return result


def overlaps(branches, settings):
    issues = []
    curves = {row["route"]: [edge_of(c) for c in row["curves"]] for row in branches}
    for a, b in combinations(branches, 2):
        terminals_a = (a["from"], a["to"])
        terminals_b = (b["from"], b["to"])

        def trim(row, other):
            skip = [settings.junction_mm if t in other else 0 for t in (row["from"], row["to"])]
            return outside_joint(curves[row["route"]], *skip)

        left, right = trim(a, terminals_b), trim(b, terminals_a)
        if not left or not right:
            continue
        distance, p, q = bd.Compound(children=left).distance_to_with_closest_points(bd.Compound(children=right))
        gap = distance - (a["diameter_mm"] + b["diameter_mm"]) / 2
        if gap < settings.clearance_mm - 1e-6:
            issues.append(
                {
                    "first": a["route"],
                    "second": b["route"],
                    "gap_mm": gap,
                    "point_mm": [(p.X + q.X) / 2, (p.Y + q.Y) / 2],
                }
            )
    return issues


def flatten(circuit, report, routes):
    settings = circuit.formboard
    root = (settings.root_instance, settings.root_pin)
    graph = defaultdict(list)
    settings_by_route = {item.route: item for item in settings.branches}
    ids = set()
    for segment in report["segments"]:
        a, b = tuple(segment["first"]), tuple(segment["second"])
        rid = segment["route"]
        if rid in ids:
            raise ValueError("同一钉板上的物理分支应只出现一次。")
        ids.add(rid)
        graph[a].append((rid, b, False, segment))
        graph[b].append((rid, a, True, segment))
    if root not in graph or settings_by_route.keys() - ids:
        raise ValueError("钉板根针脚或设定朝向的分支已失去连接。")
    if len(ids) != len(graph) - 1:
        raise ValueError("带闭环的回路须先划分独立线束树，才能确定板上端点。")
    positions = {root: [0, 0]}
    work = deque([(root, None, 0.0)])
    branches = []
    while work:
        vertex, parent, bearing = work.popleft()
        children = sorted((s for s in graph[vertex] if s[1] != parent), key=lambda s: s[0])
        for i, (rid, end, reverse, segment) in enumerate(children):
            angle = (
                2 * pi * i / len(children)
                if parent is None
                else bearing + (i - (len(children) - 1) / 2) * pi / max(2, len(children))
            )
            setting = settings_by_route.get(rid)
            angle = radians(setting.heading_deg) if setting else angle
            route = routes[rid]
            allowance = settings.junction_mm * sum(len(graph[v]) > 1 for v in (vertex, end))
            if allowance >= route["length_mm"] - 1e-6:
                raise ValueError(f"{rid} 的接头共束长度用尽了整段，请缩短共束范围。")
            traces, point, exit_heading = laid_segment(
                route["centerline"], positions[vertex], angle, reverse, setting and setting.mirrored
            )
            positions[end] = point
            work.append((end, vertex, exit_heading))
            branches.append(
                {
                    "route": rid,
                    "wire": segment["wire"],
                    "from": vertex,
                    "to": end,
                    "curves": traces,
                    "entry_deg": degrees(angle),
                    "exit_deg": degrees(exit_heading),
                    "diameter_mm": route["diameter_mm"],
                    "entry_direction_3d": (-np.array(route["centerline"][-1]["tangent_end"])).tolist()
                    if reverse
                    else route["centerline"][0]["tangent_start"],
                    "exit_direction_3d": (-np.array(route["centerline"][0]["tangent_start"])).tolist()
                    if reverse
                    else route["centerline"][-1]["tangent_end"],
                    "centerline_mm": route["length_mm"],
                    "cut_length_mm": segment["cut_length_mm"],
                    "minimum_bend_radius_mm": route["minimum_bend_radius_mm"],
                }
            )
    conflicts = overlaps(branches, settings)
    pegs = []
    for branch in branches:
        for index, curve in enumerate(branch["curves"], 1):
            if curve["kind"] != "arc":
                continue
            inner = curve["radius_mm"] - (branch["diameter_mm"] + settings.peg_diameter_mm) / 2
            if inner < 0:
                raise ValueError(f"{branch['route']} 的板钉过粗，无法贴合弯头内侧。")
            cx, cy = curve["center"]
            x, y = curve["first"]
            middle = atan2(y - cy, x - cx) + radians(curve["sweep_deg"]) / 2
            pegs.append(
                {
                    "route": branch["route"],
                    "curve": index,
                    "center": [cx + inner * cos(middle), cy + inner * sin(middle)],
                    "diameter_mm": settings.peg_diameter_mm,
                }
            )
    return {
        "status": "overlap" if conflicts else "clear",
        "issues": conflicts,
        "branches": branches,
        "terminals": [{**t, "point_mm": positions[t["instance"], t["pin"]]} for t in report["terminals"]],
        "pegs": pegs,
        "junction_mm": settings.junction_mm,
        "required_gap_mm": settings.clearance_mm,
    }


def board_dxf(report, assembly_id, revision, circuit):
    document = ezdxf.new("R2010")
    document.units = ezdxf.units.MM
    for layer in ("BUNDLE", "JIG", "PIN", "WIRE_LIST"):
        document.layers.new(layer)
    document.appids.new("VIBECATIA")
    space = document.modelspace()
    meta = [(1000, str(assembly_id)), (1071, revision), (1000, circuit)]
    for item in report["branches"]:
        for curve in item["curves"]:
            if curve["kind"] == "arc":
                center = curve["center"]
                start = degrees(atan2(curve["first"][1] - center[1], curve["first"][0] - center[0]))
                end = start + curve["sweep_deg"]
                if curve["sweep_deg"] < 0:
                    start, end = end, start
                entity = space.add_arc(center, curve["radius_mm"], start, end, dxfattribs={"layer": "BUNDLE"})
            else:
                entity = space.add_line(curve["first"], curve["second"], dxfattribs={"layer": "BUNDLE"})
            entity.set_xdata("VIBECATIA", [*meta, (1000, item["route"]), (1000, item["wire"])])
    for terminal in report["terminals"]:
        p = terminal["point_mm"]
        mark = space.add_point(p, dxfattribs={"layer": "JIG"})
        mark.set_xdata("VIBECATIA", [*meta, (1000, terminal["instance"]), (1000, terminal["pin"])])
        space.add_text(
            terminal["instance"] + "/" + terminal["pin"],
            dxfattribs={"layer": "PIN", "insert": (p[0] + 1, p[1] + 1), "height": 2},
        )
    for peg in report["pegs"]:
        entity = space.add_circle(peg["center"], peg["diameter_mm"] / 2, dxfattribs={"layer": "JIG"})
        entity.set_xdata("VIBECATIA", [*meta, (1000, peg["route"]), (1071, peg["curve"])])
    ys = [edge.bounding_box().min.Y for row in report["branches"] for edge in map(edge_of, row["curves"])]
    y = min(ys) - 8
    rows = [
        f"{circuit}  R{revision}  {report['status']}",
        "Route / Wire   Terminals   Bundle (mm)   Cut (mm)   Bend R (mm)",
    ]
    for b in report["branches"]:
        radius = f"{b['minimum_bend_radius_mm']:.3f}" if b["minimum_bend_radius_mm"] is not None else "-"
        rows.append(
            f"{b['route']} / {b['wire']}   {'/'.join(b['from'])} - {'/'.join(b['to'])}   "
            f"{b['centerline_mm']:.3f}   {b['cut_length_mm']:.3f}   {radius}"
        )
    for text in rows:
        space.add_text(text, dxfattribs={"layer": "WIRE_LIST", "insert": (0, y), "height": 2.5})
        y -= 5
    stream = StringIO()
    document.write(stream)
    return stream.getvalue().encode("utf-8")
