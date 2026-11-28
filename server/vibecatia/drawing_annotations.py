"""Resolve drafting annotations against each regenerated vector view."""

from math import acos, degrees, dist, hypot

from . import drawing_model as spec
from .geometry import GeometryError


def line(layer, points):
    return {"layer": layer, "points": points}


def text(value, position, size=3, layer="LABEL"):
    return {"text": str(value), "position": position, "size": size, "layer": layer}


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _hole(anchor, holes, identifier):
    matches = [item for item in holes if dist(anchor, item[0]) <= 1e-5]
    if len(matches) != 1:
        raise GeometryError(identifier, f"标注 {identifier} 找不到唯一的圆孔中心，请重新选择孔。")
    return matches[0]


def _leader(start, end, layer, lines):
    length = dist(start, end)
    if length < 1e-5:
        return
    x, y = ((end[index] - start[index]) / length for index in range(2))
    lines.extend([line(layer, [start, end]), line(layer, [
        (start[0] + 2.2 * x - 0.6 * y, start[1] + 2.2 * y + 0.6 * x), start,
        (start[0] + 2.2 * x + 0.6 * y, start[1] + 2.2 * y - 0.6 * x),
    ])])


def _dim_label(value, tolerance):
    if tolerance is None:
        return value
    minus, plus = tolerance
    if abs(minus - plus) < 1e-12:
        return f"{value} ±{_number(plus)}"
    return f"{value} +{_number(plus)}/−{_number(minus)}"


def _dimension(mark, bounds, paper, holes, lines, texts):
    xmin, ymin, xmax, ymax = bounds
    layer = "DIMENSION"
    if mark.hole is None:
        x, y = xmax, ymax
    else:
        _, (x, y), radius = _hole(mark.hole, holes, mark.id)
    if mark.measure == "hole_diameter":
        value = radius * 2
        leader = paper(x + radius * 0.7071067812, y + radius * 0.7071067812)
        end = (leader[0] + mark.offset, leader[1] + mark.offset)
        _leader(leader, end, layer, lines)
        label = _dim_label("Ø" + _number(value), mark.tolerance)
        texts.append(text(label, (end[0] + 1, end[1]), 2.6, layer))
        return {"text": label, "value_mm": value}

    if mark.measure in ("width", "hole_x"):
        value = x - xmin
        a, b = paper(xmin, ymin), paper(x, y if mark.hole else ymin)
        offset_plane = a[1] - mark.offset
        ends = [(a[0], offset_plane), (b[0], offset_plane)]
        label_position = ((a[0] + b[0]) / 2 - 3, offset_plane + 1.2)
    else:
        value = y - ymin
        a, b = paper(xmin, ymin), paper(x if mark.hole else xmin, y)
        offset_plane = a[0] - mark.offset
        ends = [(offset_plane, a[1]), (offset_plane, b[1])]
        label_position = (offset_plane + 1.2, (a[1] + b[1]) / 2 + 1.2)
    lines.append(line(layer, ends))
    for start, tip in zip((a, b), ends):
        lines.extend([line(layer, [start, tip]),
                      line(layer, [(tip[0] - 0.8, tip[1] - 0.8), (tip[0] + 0.8, tip[1] + 0.8)])])
    label = _dim_label(_number(value), mark.tolerance)
    texts.append(text(label, label_position, 2.6, layer))
    return {"text": label, "value_mm": value}


def _edge_dimension(mark, anchors, paper, lines, texts):
    selected = []
    for target in mark.edges:
        matches = [local for external, local in anchors if any(
            max(dist(a, b) for a, b in zip(target, direction)) <= 1e-5 for direction in (external, external[::-1]))]
        if len(matches) != 1 or matches[0] in selected:
            raise GeometryError(mark.id, f"尺寸 {mark.id} 的投影边缺失或有歧义，请重新选择。")
        selected.append(matches[0])
    layer = "DIMENSION"
    a, b = selected[0]
    first = paper(*a)
    second = paper(*b)
    delta = (b[0] - a[0], b[1] - a[1])
    length = hypot(*delta)
    if mark.measure == "edge_length":
        shift = (-delta[1] * mark.offset / length, delta[0] * mark.offset / length)
        tips = [(point[0] + shift[0], point[1] + shift[1]) for point in (first, second)]
        lines.append(line(layer, tips))
        for point, end in zip((first, second), tips):
            lines.append(line(layer, [point, end]))
        position = tuple((a + b) / 2 + 1 for a, b in zip(*tips))
        label = _dim_label(_number(length), mark.tolerance)
        result = {"value_mm": length}
    else:
        c, d = selected[1]
        other = (d[0] - c[0], d[1] - c[1])
        cosine = abs(sum(a * b for a, b in zip(delta, other))) / (length * hypot(*other))
        angle = degrees(acos(min(1, cosine)))
        midpoints = [paper(*((a + b) / 2 for a, b in zip(start, end))) for start, end in selected]
        position = (max(point[0] for point in midpoints) + mark.offset, max(point[1] for point in midpoints) + mark.offset)
        for point in midpoints:
            _leader(point, position, layer, lines)
        label = _dim_label(_number(angle) + "°", mark.tolerance)
        result = {"value_deg": angle}
    texts.append(text(label, position, 2.6, layer))
    return {"text": label, **result}


def _edge_point(mark, points, extent):
    transverse = 0 if mark.side in ("bottom", "top") else 1
    along = 1 - transverse
    positive = mark.side in ("top", "right")
    low, high = extent[transverse], extent[transverse + 2]
    coordinate = low + (high - low) * mark.fraction
    candidates = []
    for vertices in points:
        for start, end in zip(vertices, vertices[1:]):
            a, b = start[transverse], end[transverse]
            if not min(a, b) - 1e-7 <= coordinate <= max(a, b) + 1e-7:
                continue
            if abs(a - b) <= 1e-7:
                candidates.extend((start[along], end[along]))
            else:
                fraction = min(1, max(0, (coordinate - a) / (b - a)))
                candidates.append(start[along] + fraction * (end[along] - start[along]))
    if candidates:
        boundary = max(candidates) if positive else min(candidates)
        return (coordinate, boundary) if transverse == 0 else (boundary, coordinate)
    # A cut across the sheet can pass between disjoint silhouettes of an assembly.
    # Snap to the closest visible contour, favoring the requested side at a tie.
    nearest = min((point for vertices in points for point in vertices),
                  key=lambda point: (abs(point[transverse] - coordinate), -point[along] if positive else point[along]),
                  default=None)
    if nearest is None:
        raise GeometryError(mark.id, f"标注 {mark.id} 的轮廓锚点已失效，请调整附着边或位置。")
    return nearest


def _box(x, y, width, height, layer, lines):
    lines.append(line(layer, [(x, y), (x + width, y), (x + width, y + height), (x, y + height), (x, y)]))


def _circle(layer, center, radius):
    return {"layer": layer, "points": [], "circle": {"center": center, "radius": radius}}


SYMBOLS = {
    "flatness": [[(0, -1), (2, 1), (5, 1), (3, -1), (0, -1)]],
    "parallelism": [[(0, -1.2), (2.7, 1.2)], [(2, -1.2), (4.7, 1.2)]],
    "perpendicularity": [[(0, -1), (4.5, -1)], [(2.25, -1), (2.25, 1.5)]],
    "position": [[(0.1, 0), (4.6, 0)], [(2.35, -1.8), (2.35, 1.8)]],
}


def _tolerance(mark, anchor, lines, texts):
    layer = "TOLERANCE"
    x, y = mark.position
    label = ("Ø" if mark.diametral else "") + _number(mark.value_mm)
    _leader(anchor, (x, y), layer, lines)
    value_width = max(10, 1.65 * len(label) + 2)
    _box(x, y - 2.5, 8 + value_width + 6 * len(mark.datums), 5, layer, lines)
    for border in [x + 8, *(x + 8 + value_width + 6 * index for index in range(len(mark.datums)))]:
        lines.append(line(layer, [(border, y - 2.5), (border, y + 2.5)]))
    for symbol in SYMBOLS[mark.characteristic]:
        lines.append(line(layer, [(x + 1.5 + dx, y + dy) for dx, dy in symbol]))
    if mark.characteristic == "position":
        lines.append(_circle(layer, (x + 3.85, y), 1.25))
    texts.append(text(label, (x + 9, y - 1), 2.5, layer))
    texts.extend(text(letter, (x + 10 + value_width + 6 * index, y - 1), 2.5, layer)
                 for index, letter in enumerate(mark.datums))
    return {"text": " · ".join([label, *mark.datums]), "value_mm": mark.value_mm}


def render(mark, bounds, paper, holes, outlines, occurrences, lines, texts, edge_anchors=()):
    if isinstance(mark, spec.Dimension):
        result = (_edge_dimension(mark, edge_anchors, paper, lines, texts) if mark.edges else
                  _dimension(mark, bounds, paper, holes, lines, texts))
    elif isinstance(mark, spec.Balloon):
        item = occurrences.get(mark.occurrence)
        if item is None:
            raise GeometryError(mark.id, f"件号 {mark.id} 的装配实例已失效，请重新选择。")
        x, y = mark.position
        px, py = item["anchor"]
        length = hypot(px - x, py - y)
        radius = 3.0 if item["item"] < 100 else 3.8
        if length > radius:
            _leader(item["anchor"], (x + (px - x) * radius / length, y + (py - y) * radius / length), "BALLOON", lines)
        lines.append(_circle("BALLOON", mark.position, radius))
        label = str(item["item"])
        texts.append(text(label, (x - 0.75 * len(label), y - 0.9), 2.6, "BALLOON"))
        result = {"text": label, "item": item["item"]}
    else:
        anchor = (paper(*_hole(mark.hole, holes, mark.id)[1]) if mark.hole is not None else
                  _edge_point(mark, outlines, (*paper(*bounds[:2]), *paper(*bounds[2:]))))
        x, y = mark.position
        if isinstance(mark, spec.GeometricTolerance):
            result = _tolerance(mark, anchor, lines, texts)
        elif isinstance(mark, spec.Datum):
            layer = "DATUM"
            _leader(anchor, (x, y), layer, lines)
            _box(x, y - 2.4, 5, 4.8, layer, lines)
            texts.append(text(mark.letter, (x + 1.5, y - 1.0), 2.6, layer))
            result = {"text": mark.letter}
        else:
            layer = "ROUGHNESS"
            label = "Ra " + _number(mark.ra_um)
            _leader(anchor, (x, y), layer, lines)
            lines.append(line(layer, [(x - 1.7, y + 2), (x, y), (x + 3, y + 5), (x + 11, y + 5)]))
            texts.append(text(label, (x + 3.6, y + 5.6), 2.5, layer))
            result = {"text": label, "ra_um": mark.ra_um}
    return {"id": mark.id, "kind": mark.kind, "view": mark.view, **result}
