"""Associative port-to-port geometry for pipes and wiring harness segments."""

from math import acos, pi, tan
from collections import defaultdict

import build123d as bd

from .assembly_model import ComponentAxis, HarnessRoute, PipeRoute
from .assembly_solver import resolve_datum


TOLERANCE = 1e-6


def _end(port, geometries, publications, poses):
    datum = resolve_datum(ComponentAxis(instance=port.instance, publication=port.publication), geometries, publications)
    pose = poses[port.instance]
    direction = bd.Vector(tuple(pose.rotation.apply(datum.normal))).normalized()
    return bd.Vector(tuple(pose.point(datum.point))), -direction if port.reversed else direction


def _distinct(points):
    result = [points[0]]
    for point in points[1:]:
        if (point - result[-1]).length > TOLERANCE:
            result.append(point)
    return result


def _rounded(points, radius):
    points = _distinct(points)
    if len(points) < 2:
        raise ValueError("路线端口重合。")
    verts = [points[0]]
    for point, after in zip(points[1:], points[2:]):
        a, b = (point - verts[-1]).normalized(), (after - point).normalized()
        if a.dot(b) < 1 - 1e-10:
            verts.append(point)
    verts.append(points[-1])
    corners = {}
    for index in range(1, len(verts) - 1):
        previous, point, following = verts[index - 1:index + 2]
        a, b = (point - previous).normalized(), (following - point).normalized()
        cosine = max(-1.0, min(1.0, a.dot(b)))
        if cosine < -1 + 1e-10:
            raise ValueError("路线折返，无法满足端口方向。")
        trim = radius * tan(acos(cosine) / 2)
        start, end = point - a * trim, point + b * trim
        center = start + a.cross(b).normalized().cross(a) * radius
        middle = center + (start + end - 2 * center).normalized() * radius
        corners[index] = start, middle, end, trim
    edges = []
    for index, (point, following) in enumerate(zip(verts, verts[1:])):
        start = corners[index][2] if index in corners else point
        end = corners[index + 1][0] if index + 1 in corners else following
        used = (corners[index][3] if index in corners else 0) + (corners[index + 1][3] if index + 1 in corners else 0)
        if (following - point).length - used < TOLERANCE:
            raise ValueError("直段太短，无法保留给定弯曲半径。")
        edges.append(bd.Edge.make_line(start, end))
        if index + 1 in corners:
            edges.append(bd.Edge.make_three_point_arc(*corners[index + 1][:3]))
    return bd.Wire(edges), len(corners), edges


def _candidates(start, end, obstacles, padding):
    yield []
    if not obstacles:
        return
    bounds = [shape.bounding_box() for shape in obstacles]
    for axis in range(3):
        low = min(tuple(box.min)[axis] for box in bounds) - padding
        high = max(tuple(box.max)[axis] for box in bounds) + padding
        for value in (low, high):
            a, b = list(start), list(end)
            a[axis] = b[axis] = value
            yield [bd.Vector(a), bd.Vector(b)]


def resolve(route, geometries, publications, poses, placed, *, include_centerline=False):
    start, outgoing = _end(route.first, geometries, publications, poses)
    end, incoming = _end(route.second, geometries, publications, poses)
    begin, finish = start + outgoing * route.lead_mm, end + incoming * route.lead_mm
    radius = route.diameter_mm / 2
    obstacles = [placed[item] for item in route.obstacles]
    margin = radius + route.clearance_mm
    candidates = ([list(map(bd.Vector, route.via))] if route.via else
                  _candidates(begin, finish, obstacles, margin + route.bend_radius_mm))
    fits = []
    for via in candidates:
        try:
            spine, turns, edges = _rounded([start, begin, *via, finish, end], route.bend_radius_mm)
        except ValueError:
            if route.via:
                raise
            continue
        if all(spine.distance_to(shape) + TOLERANCE >= margin for shape in obstacles):
            fits.append((spine.length, spine, via, turns, edges))
    if not fits:
        raise ValueError("未找到满足端口方向、最小弯曲半径和避让要求的路线，请修改导入长度或指定经过点。")
    length, spine, via, turns, edges = min(fits, key=lambda item: item[0])
    frame = bd.Plane(origin=start, z_dir=outgoing)
    outer = bd.Wire(bd.Edge.make_circle(radius, frame))
    base = {"length_mm": length, "start_mm": tuple(start), "end_mm": tuple(end), "via_mm": [tuple(point) for point in via],
            "minimum_bend_radius_mm": route.bend_radius_mm if turns else None, "bend_count": turns, "diameter_mm": route.diameter_mm}
    inner_wires = []
    if include_centerline:
        base["centerline"] = [{"length_mm":edge.length, "tangent_start":tuple(edge.tangent_at(0)),
            "tangent_end":tuple(edge.tangent_at(1)),
            **({"radius_mm":edge.radius} if edge.geom_type == bd.GeomType.CIRCLE else {})} for edge in edges]
    if isinstance(route, PipeRoute):
        bore = route.diameter_mm - 2 * route.wall_mm
        inner_wires = [bd.Wire(bd.Edge.make_circle(bore / 2, frame))]
        base["bore_mm"] = bore
    if isinstance(route, HarnessRoute):
        fill = sum(wire.area_mm2 for wire in route.wires) / (pi * radius**2)
        if fill > 1:
            raise ValueError("线芯截面积合计超过线束截面积。")
        base["fill_ratio"] = fill
        base["wires"] = [{"id": wire.id, "first_pin": wire.first_pin, "second_pin": wire.second_pin,
                          "length_mm": length + 2 * wire.termination_extra_mm} for wire in route.wires]
    solid = bd.Solid.sweep(outer, spine, inner_wires=inner_wires)
    if not solid.is_valid or solid.volume <= TOLERANCE:
        raise ValueError("沿计算路径无法生成有效扫掠，请增大弯曲半径或调整经过点。")
    gaps = [(solid.distance_to(shape), name) for name, shape in zip(route.obstacles, obstacles)]
    if gaps:
        closest, name = min(gaps)
        if closest + TOLERANCE < route.clearance_mm:
            raise ValueError(f"扫掠轮廓与组件 {name} 的间隙低于要求。")
        base.update(minimum_clearance_mm=closest, closest_obstacle=name)
    return solid, base


def measure_circuit(circuit, routes, measurements):
    network = defaultdict(set)
    degree = defaultdict(int)
    legs = []
    for segment, first, second in circuit.edges(routes):
        network[first].add(second)
        network[second].add(first)
        degree[first] += 1
        degree[second] += 1
        wire = next(wire for wire in measurements[segment.route]["wires"] if wire["id"] == segment.wire)
        legs.append({"route": segment.route, "wire": segment.wire, "first": first, "second": second,
                     "cut_length_mm": wire["length_mm"]})
    current = [next(iter(network))]
    visited = set()
    while current:
        node = current.pop()
        if node not in visited:
            visited.add(node)
            current.extend(network[node] - visited)
    if len(visited) != len(network):
        first = min(network.keys() - visited)
        raise ValueError(f"回路存在未连接针脚 {first[0]}/{first[1]}。请按同一组件和公共针脚连接分支。")
    return {"cut_length_mm": sum(row["cut_length_mm"] for row in legs), "segments": legs,
            "terminals": [{"instance": instance, "pin": pin, "degree": count}
                          for (instance, pin), count in sorted(degree.items())],
            "branch_count": sum(count >= 3 for count in degree.values())}
