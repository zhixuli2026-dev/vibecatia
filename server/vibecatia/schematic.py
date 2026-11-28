"""Reconcile schematic line numbers and declared ports with native route measurements."""

from collections import defaultdict, deque
from xml.etree.ElementTree import Element, SubElement, tostring
from .assembly_model import HarnessRoute, PipeRoute
from .schematic_model import PipeLine


EPS = 1e-6


def _port(label, terminal, port, connector, expected_kind, nominal):
    if (terminal.instance, terminal.publication) != (port.instance, port.publication):
        return f"{label}端口已变更为 {port.instance}/{port.publication}。"
    if not connector or connector["kind"] != expected_kind or connector["standard"] != terminal.connector:
        return f"{label}接头须采用 {terminal.connector}。"
    if expected_kind == "pipe" and abs(connector["nominal_mm"] - nominal) > EPS:
        return f"{label}接头的公称尺寸与原理图不符。"
    if expected_kind == "electrical" and terminal.pin not in connector["pins"]:
        return f"{label}接头缺少 {terminal.pin} 针脚。"
    return None


def _line(line, routes, measured, publications, sources):
    route = routes.get(line.route)
    pipe = isinstance(line, PipeLine)
    if not isinstance(route, PipeRoute if pipe else HarnessRoute):
        return None, "缺少对应的实体管段或线束。"
    report = measured[route.id]
    ends = []
    for label, terminal, port, point in zip(("起点", "终点"), (line.first, line.second), (route.first, route.second),
                                            (report["start_mm"], report["end_mm"])):
        frame = publications.get(port.instance, {}).get(port.publication, {})
        connector = frame.get("connector")
        error = _port(label, terminal, port, connector, "pipe" if pipe else "electrical", line.nominal_mm if pipe else None)
        if error:
            return None, error
        ends.append({**terminal.model_dump(mode="json"), "point_mm": point, "connector_data": connector,
                     "source": sources[port.instance]})
    if route.bend_radius_mm + EPS < line.minimum_bend_mm:
        return None, f"弯曲半径小于 {line.minimum_bend_mm:g} mm。"
    if min(route.clearance_mm, report.get("minimum_clearance_mm", float("inf"))) + EPS < line.minimum_clearance_mm:
        return None, f"净距小于 {line.minimum_clearance_mm:g} mm。"
    physical = {"length_mm": report["length_mm"], "bend_radius_mm": report["minimum_bend_radius_mm"],
                "clearance_mm": report.get("minimum_clearance_mm"), "first": ends[0], "second": ends[1]}
    if pipe:
        if abs(route.diameter_mm - line.outside_mm) > EPS:
            return None, f"外径须为 {line.outside_mm:g} mm。"
        physical.update(outside_mm=route.diameter_mm, bore_mm=report["bore_mm"])
    else:
        wire = next((item for item in route.wires if item.id == line.wire), None)
        if wire is None or (wire.first_pin, wire.second_pin) != (line.first.pin, line.second.pin):
            return None, f"线芯 {line.wire} 的针脚走向已断开或改变。"
        if wire.area_mm2 + EPS < line.minimum_area_mm2:
            return None, f"线芯截面积小于 {line.minimum_area_mm2:g} mm²。"
        physical.update(area_mm2=wire.area_mm2, cut_length_mm=next(
            item["length_mm"] for item in report["wires"] if item["id"] == wire.id))
    return {"id": line.id, "route": route.id, "kind": line.kind, **physical}, None


def validate(diagram, routes, measured, publications, instances):
    lines, errors = [], []
    sources = {instance.id: instance.source.model_dump(mode="json") for instance in instances}
    for line in diagram.lines:
        result, error = _line(line, routes, measured, publications, sources)
        if error:
            errors.append(f"{line.id} · {error}")
        else:
            lines.append(result)
    if errors:
        raise ValueError("连接示意图未通过实物校验。 " + " ".join(errors))
    return {"name": diagram.name, "lines": lines, "total_length_mm": sum(row.get("cut_length_mm", row["length_mm"]) for row in lines),
            "layout": layout(lines, instances)}


def layout(lines, instances):
    links = defaultdict(list)
    connections = defaultdict(int)
    for line in lines:
        first, second = line["first"]["instance"], line["second"]["instance"]
        links[first].append(second)
        links[second].append(first)
        connections[tuple(sorted((first, second)))] += 1
    names = {instance.id: instance.name for instance in instances}
    nodes, remaining, row = [], set(links), 0
    for first in links:
        if first not in remaining:
            continue
        pending = deque([(first, 0)])
        remaining.remove(first)
        columns = defaultdict(int)
        while pending:
            name, column = pending.popleft()
            nodes.append({"id": name, "name": names[name], "x": 100 + 270 * column, "y": 105 + 120 * (row + columns[column])})
            columns[column] += 1
            for adjacent in links[name]:
                if adjacent in remaining:
                    remaining.remove(adjacent)
                    pending.append((adjacent, column + 1))
        row += max(columns.values())
    return {"nodes": nodes, "width": max(node["x"] for node in nodes) + 100,
            "height": max(node["y"] for node in nodes) + max(90, 18 * max(connections.values()) + 40)}


def svg(report, revision):
    layout = report["layout"]
    root = Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "viewBox": f"0 0 {layout['width']} {layout['height']}",
                           "font-family": "sans-serif", "role": "img"})
    SubElement(root, "title").text = f"{report['name']} · 修订 {revision}"
    marker = SubElement(SubElement(root, "defs"), "marker", {"id": "direction", "viewBox": "0 0 10 10", "refX": "9",
                                                          "refY": "5", "markerWidth": "6", "markerHeight": "6", "orient": "auto"})
    SubElement(marker, "path", {"d": "M 0 0 L 10 5 L 0 10 Z", "fill": "#135976"})
    SubElement(root, "rect", {"width": "100%", "height": "100%", "fill": "#f8fafb"})
    SubElement(root, "text", {"x": "24", "y": "36", "font-size": "18", "fill": "#172631"}).text = f"{report['name']} · 修订 {revision}"
    locations = {node["id"]: node for node in layout["nodes"]}
    lane = defaultdict(int)
    for line in report["lines"]:
        first, second = (locations[line[key]["instance"]] for key in ("first", "second"))
        pair = tuple(sorted((first["id"], second["id"])))
        angle = lane[pair] * 18
        lane[pair] += 1
        x, y = (first["x"] + second["x"]) / 2, (first["y"] + second["y"]) / 2 + angle
        color = "#135976" if line["kind"] == "pipe" else "#9a5024"
        if first["x"] != second["x"]:
            offset = 70 if second["x"] > first["x"] else -70
            start, end = (first["x"] + offset, first["y"]), (second["x"] - offset, second["y"])
        else:
            offset = 15 if second["y"] > first["y"] else -15
            start, end = (first["x"], first["y"] + offset), (second["x"], second["y"] - offset)
            x += angle
        path = f"M {start[0]} {start[1]} Q {x} {y + angle} {end[0]} {end[1]}"
        style = {"d": path, "stroke": color, "stroke-width": "2", "fill": "none", "data-line": line["id"]}
        if line["kind"] == "pipe":
            style["marker-end"] = "url(#direction)"
        edge = SubElement(root, "path", style)
        SubElement(edge, "title").text = " → ".join(
            f"{line[key]['instance']}/{line[key]['publication']}" + (f"/{line[key]['pin']}" if "pin" in line[key] else "")
            for key in ("first", "second"))
        SubElement(root, "text", {"x": str(x), "y": str(y - 7), "text-anchor": "middle", "fill": color,
                                  "font-size": "13"}).text = line["id"]
    for node in layout["nodes"]:
        x, y = node["x"], node["y"]
        SubElement(root, "rect", {"x": str(x - 70), "y": str(y - 15), "width": "140", "height": "30",
                                  "rx": "4", "fill": "white", "stroke": "#365263"})
        title = SubElement(root, "text", {"x": str(x), "y": str(y + 5), "text-anchor": "middle",
                                          "font-size": "13", "fill": "#172631"})
        title.text = node["name"][:18]
        SubElement(title, "title").text = node["name"]
    return tostring(root, encoding="utf-8")
