"""Build corresponding folded cutters and exact planar manufacturing contours."""

from dataclasses import dataclass

import build123d as bd

from . import model


TOLERANCE = 1e-6


@dataclass(frozen=True)
class Cut:
    footprint: bd.Face
    solid: bd.Shape
    volume: float
    opening: dict | None = None
    relief: dict | None = None


def _positive(value, label):
    if value <= TOLERANCE:
        raise ValueError(f"{label}必须大于零。")
    return value


def _rectangle(left, near, right, far):
    plane = bd.Plane(origin=((left + right) / 2, (near + far) / 2, 0))
    return bd.Face.make_rect(right - left, far - near, plane)


def bulge_wire(points, bulges):
    """Build the DXF bulge wire exactly for the STEP blank and drawing views."""
    edges = []
    for p, q, bulge in zip(points, [*points[1:], points[0]], bulges, strict=True):
        a, b = bd.Vector(*p, 0), bd.Vector(*q, 0)
        if bulge:
            chord = b - a
            mid = (a + b) * 0.5 + bd.Vector(chord.Y, -chord.X, 0) * (bulge / 2)
            edges.append(bd.Edge.make_three_point_arc(a, mid, b))
        else:
            edges.append(bd.Edge.make_line(a, b))
    return bd.Wire(edges)


def opening_contour(item):
    """Vertices with the following arc's DXF bulge for each segment."""
    radius = item["width"] / 2
    slot = item["kind"] == "slot"
    half = (item["length"] - item["width"] if slot else item["length"]) / 2
    corners = [(-half, -radius, 0), (half, -radius, int(slot)), (half, radius, 0), (-half, radius, int(slot))]
    if item["direction"] == "across":
        corners = [(-y, x, bulge) for x, y, bulge in corners]
    return [(x + item["x"], y + item["y"], bulge) for x, y, bulge in corners]


def opening_face(item):
    if item["kind"] == "slot":
        face = bd.SlotOverall(item["length"], item["width"]).faces()[0]
    else:
        face = bd.Face.make_rect(item["length"], item["width"])
    if item["direction"] == "across":
        face = face.rotate(bd.Axis.Z, 90)
    return face.translate((item["x"], item["y"], 0))


def _on_panel(footprint, panel, thickness):
    local = footprint.translate((-panel.flat_start, 0, 0))
    plane = bd.Plane(origin=panel.start, x_dir=panel.direction, z_dir=panel.normal)
    cutter = bd.extrude(plane * local, amount=thickness + 0.5, both=True)
    return cutter, local.area * thickness


def _opening(cut, panel, board_width, thickness, dim):
    length = _positive(dim(cut.length), f"开口 {cut.id} 的长度")
    width = _positive(dim(cut.width), f"开口 {cut.id} 的宽度")
    if isinstance(cut, model.SheetOpening) and cut.kind == "slot" and length <= width + TOLERANCE:
        raise ValueError(f"长圆孔 {cut.id} 的总长必须大于宽度。")
    along, across = dim(cut.along), dim(cut.across)
    local_lengths = (length, width) if cut.direction == "along" else (width, length)
    if not (local_lengths[0] / 2 + TOLERANCE < along < panel.length - local_lengths[0] / 2 - TOLERANCE and
            local_lengths[1] / 2 + TOLERANCE < across < board_width - local_lengths[1] / 2 - TOLERANCE):
        raise ValueError(f"开口 {cut.id} 必须完整位于同一板段的直段内。")
    item = {"id": cut.id, "kind": cut.kind, "x": panel.flat_start + along, "y": across,
            "length": length, "width": width, "direction": cut.direction}
    footprint = opening_face(item)
    solid, volume = _on_panel(footprint, panel, thickness)
    return Cut(footprint, solid, volume, opening=item)


def _section_edge(before, after, arc, start, end):
    return [*([bd.Edge.make_line(start, arc.position_at(0))] if before > TOLERANCE else []),
            arc, *([bd.Edge.make_line(arc.position_at(1), end)] if after > TOLERANCE else [])]


def _bend_section(panel, following, arcs, before, after, thickness):
    tangent_in = panel.start + panel.direction * (panel.length - before)
    tangent_out = following.start + following.direction * after
    offsets = (thickness / 2, -thickness / 2)
    left = [tangent_in + panel.normal * offset for offset in offsets]
    right = [tangent_out + following.normal * offset for offset in offsets]
    edges = [edge for index, arc in enumerate(arcs)
             for edge in _section_edge(before, after, arc, left[index], right[index])]
    edges += [bd.Edge.make_line(*left), bd.Edge.make_line(*right)]
    return bd.Face(bd.Wire.combine(edges, tol=TOLERANCE)[0])


def _relief(cut, panels, bends, width, thickness, dim):
    depth = _positive(dim(cut.depth), f"避让 {cut.id} 的深度")
    if depth >= width - TOLERANCE:
        raise ValueError(f"避让 {cut.id} 必须保留连续的板宽。")
    near, far = (0, depth) if cut.side == "near" else (width - depth, width)
    panel = panels[cut.panel]
    if isinstance(cut, model.SheetCornerRelief):
        length = _positive(dim(cut.length), f"避让 {cut.id} 的长度")
        if length >= panel.length - TOLERANCE:
            raise ValueError(f"角部避让 {cut.id} 必须停在外侧直板段内。")
        along = panel.flat_start + (panel.length - length if cut.end == "end" else 0)
        left, right = along, along + length
        footprint = _rectangle(left, near, right, far)
        solid, volume = _on_panel(footprint, panel, thickness)
    else:
        before, after = dim(cut.before), dim(cut.after)
        next_panel, arcs = bends[cut.panel]
        following = panels[next_panel]
        if not (0 <= before < panel.length - TOLERANCE and 0 <= after < following.length - TOLERANCE):
            raise ValueError(f"折弯避让 {cut.id} 的两段延伸必须位于相邻直板段。")
        left, right = panel.flat_start + panel.length - before, following.flat_start + after
        footprint = _rectangle(left, near, right, far)
        section = _bend_section(panel, following, arcs, before, after, thickness)
        solid = bd.extrude(section.translate((0, near, 0)), amount=depth, dir=(0, 1, 0))
        volume = section.area * depth
    return Cut(footprint, solid, volume, relief={"id": cut.id, "left": left, "right": right, "near": near, "far": far})


def _cut(body, plan, identifier):
    revised = body.cut(plan.solid)
    if (revised is None or len(revised.solids()) != 1 or
            abs((body.volume - revised.volume) - plan.volume) > max(1e-4, plan.volume * 1e-7)):
        raise ValueError(f"加工 {identifier} 会切到相邻折弯、板段或破坏零件的连通性。")
    return revised


def apply(body, profile, cuts, panels, bends, dim):
    length, width, thickness = (profile[key] for key in ("length", "width", "thickness"))
    outline = _rectangle(0, 0, length, width)
    used = [(hole["id"], bd.Face(bd.Wire.make_circle(hole["diameter"] / 2, bd.Plane(origin=(hole["x"], hole["y"], 0)))))
            for hole in profile["holes"]]
    reliefs, openings = [], []
    for cut in cuts:
        if isinstance(cut, model.SheetOpening):
            plan = _opening(cut, panels[cut.panel], width, thickness, dim)
        else:
            plan = _relief(cut, panels, bends, width, thickness, dim)
        for identifier, previous in used:
            if plan.footprint.distance_to(previous) < TOLERANCE:
                raise ValueError(f"切口 {cut.id} 与 {identifier} 重叠或接触。")
        body = _cut(body, plan, cut.id)
        used.append((cut.id, plan.footprint))
        if plan.relief is not None:
            outline = outline.cut(plan.footprint)
            if not isinstance(outline, bd.Face) or not outline.is_valid:
                raise ValueError(f"避让 {cut.id} 破坏了展开轮廓的连通性。")
            reliefs.append(plan.relief)
        else:
            openings.append(plan.opening)

    if reliefs:
        profile["outline"] = [(edge.start_point().X, edge.start_point().Y) for edge in outline.outer_wire().order_edges()]
        for bend in profile["bends"]:
            matching = [relief for relief in reliefs if relief["left"] < bend["x"] < relief["right"]]
            if matching:
                bend["start_y"] = max((relief["far"] for relief in matching if relief["near"] == 0), default=0)
                bend["end_y"] = min((relief["near"] for relief in matching if relief["far"] == width), default=width)
    if openings:
        profile["cutouts"] = openings
    return body
