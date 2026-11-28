"""Regenerate vector sheets from exact OpenCASCADE model revisions."""

import os
from collections import defaultdict
from pathlib import Path

import build123d as bd

from . import assembly_context, drawing_annotations, drawing_model as spec, drawing_sections, flexible_assembly, sheet_cutouts
from .assembly import build as assemble
from .drawing_annotations import line as _line, text as _text
from .geometry import GeometryError


DIRECTIONS = {
    "front": ((0, -1, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0)),
    "right": ((1, 0, 0), (0, 0, 1)), "isometric": ((1, -1, 1), (0, 0, 1)),
}
VIEW_TITLES = {"front": "主视图", "top": "俯视图", "right": "右视图", "isometric": "等轴测", "section": "剖切截面",
               "detail": "局部详图", "flat_pattern": "钣金展开", "stepped_section": "阶梯剖视",
               "auxiliary": "辅助视图", "broken": "断裂视图", "breakout": "局部剖视"}
PATTERN_LAYERS = {"BEND_UP", "BEND_DOWN", "FORM_UP", "FORM_DOWN", "RULINGS"}
SCALES = (10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 0.005, 0.002, 0.001)


def _project(shape, view):
    if view.kind == "section":
        cut = bd.section(shape, section_by=bd.Plane.XY, height=view.section_height)
        return list(cut.edges()), []
    direction, up = DIRECTIONS[view.kind]
    bounds = shape.bounding_box()
    point = bounds.center() + bd.Vector(direction).normalized() * max(bounds.diagonal * 10, 1)
    visible, hidden = shape.project_to_viewport(point, up, bounds.center())
    return list(visible), list(hidden)


def _projected_origin(view, origin):
    direction, vertical = map(bd.Vector, DIRECTIONS[view.kind])
    return origin.dot(vertical.cross(direction)), origin.dot(vertical)


def _detail(view, parent, origin, projected):
    dx, dy = _projected_origin(parent, origin)
    x, y = view.detail_center[0] - dx, view.detail_center[1] - dy
    width, height = view.detail_size
    area = bd.Face.make_rect(width, height, bd.Plane(origin=(x, y, 0)))
    visible, hidden = projected[parent.id]
    clipped = tuple([piece for edge in group for piece in (edge.intersect(area) or ()) if isinstance(piece, bd.Edge)]
                    for group in (visible, hidden))
    return (*clipped, area.bounding_box())


def _developed(profile):
    length, width = profile["length"], profile["width"]
    boundary = profile.get("outline", [(0, 0), (length, 0), (length, width), (0, width)])
    if bulges := profile.get("outline_bulges"):
        outline = sheet_cutouts.bulge_wire(boundary, bulges)
    else:
        outline = bd.Wire.make_polygon([(x, y, 0) for x, y in boundary])
    holes = [bd.Edge.make_circle(hole["diameter"] / 2, bd.Plane(origin=(hole["x"], hole["y"], 0))) for hole in profile["holes"]]
    cutouts = [edge for cut in profile.get("cutouts", ()) for edge in sheet_cutouts.opening_face(cut).edges()]
    trim_edges = []
    for index, loop in enumerate(profile.get("inner_contours", ())):
        bulges = profile.get("inner_contour_bulges")
        wire = sheet_cutouts.bulge_wire(loop, bulges[index]) if bulges else bd.Wire.make_polygon([(*p,0) for p in loop], close=True)
        trim_edges.extend(wire.edges())
    return [*outline.edges(), *holes, *cutouts, *trim_edges], [], outline.bounding_box()


def _scale_label(scale):
    if scale >= 1:
        return f"{scale:g}:1"
    return f"1:{1 / scale:g}"


def _dimension_lines(extent, measured, lines, texts):
    xmin, ymin, xmax, ymax = extent
    for index, value in enumerate(measured):
        if value <= 1e-6:
            continue
        if index == 0:
            ends = [(xmin, ymin), (xmax, ymin)]
            dim = [(xmin, ymin - 5), (xmax, ymin - 5)]
            position = ((xmin + xmax) / 2 - 3, ymin - 4)
        else:
            ends = [(xmin, ymin), (xmin, ymax)]
            dim = [(xmin - 5, ymin), (xmin - 5, ymax)]
            position = (xmin - 16, (ymin + ymax) / 2)
        lines.append(_line("DIMENSION", dim))
        for start, tip in zip(ends, dim):
            lines.append(_line("DIMENSION", [start, tip]))
            lines.append(_line("DIMENSION", [(tip[0] - 1, tip[1] - 1), (tip[0] + 1, tip[1] + 1)]))
        texts.append(_text(f"{value:.4f}".rstrip("0").rstrip("."), position, 2.4, "DIMENSION"))


def _visible_holes(shape, view, visible, threads):
    if view.kind not in ("top", "front", "right"):
        return {}
    direction, vertical = map(bd.Vector, DIRECTIONS[view.kind])
    x_axis = vertical.cross(direction)
    origin = shape.bounding_box().center()
    holes = []
    for face in shape.faces():
        if face.geom_type != bd.GeomType.PLANE or face.normal_at().dot(direction) < 1 - 1e-7:
            continue
        for wire in face.inner_wires():
            edges = wire.edges()
            if len(edges) == 1 and edges[0].geom_type == bd.GeomType.CIRCLE and edges[0].is_closed:
                vector = edges[0].arc_center - origin
                holes.append(((vector.dot(x_axis), vector.dot(vertical), edges[0].radius), edges[0].arc_center))
    result = {}
    for edge in visible:
        if edge.geom_type != bd.GeomType.CIRCLE or not edge.is_closed:
            continue
        center = edge.arc_center
        item = (center.X, center.Y, edge.radius)
        entries = [point for hole, point in holes if all(abs(a - b) < 1e-5 for a, b in zip(item, hole))]
        if entries and not any(all(abs(a - b) < 1e-5 for a, b in zip(item, found)) for found in result):
            front = max(entries, key=lambda point: point.dot(direction))
            labels = {tap.callout() for tap in threads if (bd.Vector(tap.entry) - front).length < 1e-5
                      and abs(tap.entry_diameter - 2 * edge.radius) < 1e-5 and direction.dot(bd.Vector(tap.normal)) > 1 - 1e-7}
            if len(labels) > 1:
                raise GeometryError(view.id, "同一孔口有多项不同的螺纹标注，请检查重合实体。")
            result[item] = next(iter(labels), None)
    return dict(sorted(result.items()))


def _hole_annotations(view, holes, paper, scale, cell, lines, texts):
    left, bottom, right, top = cell
    groups = defaultdict(list)
    for x, y, radius in holes:
        center = paper(x, y)
        length = max(radius * scale + 1.5, 2.5)
        if view.center_marks:
            px, py = center
            lines.extend([_line("CENTER", [(px - length, py), (px + length, py)]),
                          _line("CENTER", [(px, py - length), (px, py + length)])])
        groups[round(radius * 2, 6), holes[x, y, radius]].append(center)
    if view.hole_callouts:
        for index, ((diameter, thread), centers) in enumerate(groups.items()):
            text = (f"{len(centers)}×" if len(centers) > 1 else "") + (thread or f"Ø{diameter:g}")
            label_width = max(7, len(text) * 1.55)
            px, py = max(centers)
            sign = 1 if right - px >= diameter * scale / 2 + label_width + 12 else -1
            elbow_x = min(right - label_width - 5, max(left + label_width + 5, px + sign * (diameter * scale / 2 + 5)))
            elbow_y = min(top - 5, max(bottom + 7, py + 5 + index * 3))
            end = (elbow_x + sign * 4, elbow_y)
            lines.append(_line("HOLE", [(px, py), (elbow_x, elbow_y), end]))
            texts.append(_text(text, (end[0] + 1 if sign == 1 else end[0] - label_width, elbow_y + 0.6), 2.6, "HOLE"))
    return [{"diameter_mm": diameter, "count": len(centers), **({"thread": thread} if thread else {})}
            for (diameter, thread), centers in groups.items()]


def _bill_of_materials(width, rows, lines, texts):
    columns = (8, 23, width - 56, width - 34, width - 8)
    bottom = 33
    top = bottom + 5 * (len(rows) + 1)
    labels = ["件号", "名称", "修订", "数量"]
    for index, entries in enumerate([labels, *[[row["item"], row["name"], row["revision"], row["quantity"]] for row in rows]]):
        height = top - index * 5
        lines.append(_line("BOM", [(columns[0], height), (columns[-1], height)]))
        texts.extend(_text(str(value)[:58], (x + 1, height - 3.7), 2.6, "BOM") for x, value in zip(columns, entries))
    lines.append(_line("BOM", [(columns[0], bottom), (columns[-1], bottom)]))
    lines.extend(_line("BOM", [(x, bottom), (x, top)]) for x in columns)


def _projected_occurrences(occurrences, view, origin, paper):
    if not occurrences or view.kind not in DIRECTIONS:
        return {}
    direction, vertical = map(lambda value: bd.Vector(value).normalized(), DIRECTIONS[view.kind])
    x_axis = vertical.cross(direction).normalized()
    vertical = direction.cross(x_axis).normalized()
    return {path: {"path": path, "name": name, "item": item, "anchor": paper(*coordinates)}
            for path, name, item, point in occurrences
            for coordinates in [((point - origin).dot(x_axis), (point - origin).dot(vertical))]}


def sheet(shape, drawing: spec.Page, source_name: str, bom=(), occurrences=(), flat_profiles=None, source_revision=None,
          threads=(), frames=None, drilled=None, frame_reports=None, manufacturing=None, tooling_rows=()) -> dict:
    width, height = spec.PAPER_SIZES[drawing.paper]
    if drawing.include_bom and len(bom) > (12 if drawing.paper == "A4" else 20):
        raise GeometryError("bom", "明细表超出当前图幅容量，请增大图幅或调整装配分组。")
    reserve = 8 + 5 * len(bom) if drawing.include_bom else 0
    schedule_rows = []
    if drawing.include_frame_schedule:
        if not frame_reports:
            raise GeometryError("frame_schedule", "来源修订没有输出型材框架，请重新选择零件或关闭下料表。")
        for report in frame_reports.values():
            stock = f"{report['material']} {report['width_mm']:g}×{report['height_mm']:g}×{report['wall_mm']:g}"
            for member in report["members"]:
                angles = " / ".join(f"{angle:g}°" for angle in member["end_angles_deg"])
                schedule_rows.append(("member", member["mark"], stock, f"{member['cut_length_mm']:g} mm", angles))
            for weld in report["welds"]:
                schedule_rows.append(("weld", weld["id"], " / ".join(weld["members"]), f"{weld['length_mm']:g} mm",
                                      f"z{weld['leg_mm']:g}"))
        if len(schedule_rows) > (12 if drawing.paper == "A4" else 20):
            raise GeometryError("frame_schedule", "下料与焊缝表超出图幅容量，请选择更大图幅或拆分框架。")
        reserve += 8 + 5 * len(schedule_rows)
    if drawing.include_tooling_bom:
        if not tooling_rows:
            raise GeometryError("tooling_bom", "来源修订的输出没有模架组件。")
        row_count = (len(tooling_rows) + 1) // 2
        if row_count > (13 if drawing.paper == "A4" else 22):
            raise GeometryError("tooling_bom", "模架明细超出图幅容量，请增大图幅或拆分输出。")
        tooling_bottom = 33 + reserve
        reserve += 9 + 5 * row_count
    sheet_box = (8, 32 + reserve, width - 8, height - 8)
    columns = max(2, (len(drawing.views) + 1) // 2)
    cell_width, cell_height = (sheet_box[2] - sheet_box[0]) / columns, (sheet_box[3] - sheet_box[1]) / 2
    slots = ({"front": (1, 1), "right": (0, 1), "top": (1, 0), "isometric": (0, 0)}
             if drawing.projection == "first_angle" else
             {"front": (0, 0), "right": (1, 0), "top": (0, 1), "isometric": (1, 1)})
    used = {slots[view.kind] for view in drawing.views if view.kind in slots}
    candidates = iter((col, row) for row in (0, 1) for col in range(columns) if (col, row) not in used)
    model_origin = shape.bounding_box().center()
    views = {view.id: view for view in drawing.views}
    detail_boxes = [view for view in drawing.views if view.kind == "detail"]
    projected = {view.id: _project(shape, view) for view in drawing.views if not view.construction and view.kind not in ("detail", "flat_pattern")}
    specs = []
    fit = 10.0
    for view in drawing.views:
        profile = None
        custom = None
        if view.construction:
            try:
                custom = drawing_sections.project(shape, view.construction, frames or {}, drilled or {})
            except (ValueError, RuntimeError) as error:
                raise GeometryError(view.id, f"{VIEW_TITLES[view.kind]} {view.id} · {error}") from error
            visible, hidden = custom.visible, custom.hidden
            bounds = bd.Compound(children=[*visible, *hidden]).bounding_box() if visible else None
        elif view.kind == "detail":
            visible, hidden, bounds = _detail(view, views[view.detail_from], model_origin, projected)
        elif view.kind == "flat_pattern":
            profile = (flat_profiles or {}).get(view.flat_feature)
            if profile is None:
                raise GeometryError(view.id, f"模型修订中没有展开特征 {view.flat_feature}，请重新选择。")
            visible, hidden, bounds = _developed(profile)
        else:
            visible, hidden = projected[view.id]
            bounds = bd.Compound(children=[*visible, *hidden]).bounding_box() if visible else None
        if not visible:
            raise GeometryError(view.id, "无法在该位置生成有效视图。")
        magnification = view.magnification or 1
        drawn_width = custom.x(bounds.max.X) - custom.x(bounds.min.X) if custom else bounds.size.X
        fit = min(fit, (cell_width - 29) / max(drawn_width * magnification, 1e-6),
                  (cell_height - 25) / max(bounds.size.Y * magnification, 1e-6))
        specs.append((view, visible, hidden, bounds, magnification, profile, custom))
    sheet_scale = drawing.scale if drawing.scale is not None else next((choice for choice in SCALES if choice <= fit), fit)
    if sheet_scale > fit + 1e-8:
        raise GeometryError("sheet", "图框放不下当前比例，请减小比例或改用更大的图纸。")

    lines = [_line("FRAME", [(5, 5), (width - 5, 5), (width - 5, height - 5), (5, height - 5), (5, 5)]),
             _line("FRAME", [(5, 29), (width - 5, 29)])]
    texts = [_text(drawing.title, (10, 20), 5),
             _text(f"{source_name} · 修订 {source_revision if source_revision is not None else drawing.source.revision}", (10, 12), 3),
             _text(f"{drawing.paper}   {_scale_label(sheet_scale)}   mm   " +
                   ("第一角法" if drawing.projection == "first_angle" else "第三角法"), (width - 82, 12), 3)]
    summaries = []
    annotations = []
    point_count = 0
    for view, visible, hidden, bounds, magnification, profile, custom in specs:
        first_line, first_text = len(lines), len(texts)
        col, row = slots[view.kind] if view.kind in slots else next(candidates)
        scale = sheet_scale * magnification
        center = bounds.center()
        origin = (sheet_box[0] + (col + 0.5) * cell_width, sheet_box[1] + (row + 0.5) * cell_height + 4)

        def paper(x, y):
            offset_x = custom.x(x) - (custom.x(bounds.min.X) + custom.x(bounds.max.X)) / 2 if custom else x - center.X
            return origin[0] + offset_x * scale, origin[1] + (y - center.Y) * scale

        if schedule_rows and view.kind == "top":
            for report in frame_reports.values():
                for weld in report["welds"]:
                    delta = (bd.Vector(weld["start_mm"]) + bd.Vector(weld["end_mm"])) * .5 - model_origin
                    x, y = paper(delta.X, delta.Y)
                    elbow = (x + 5, y + 5)
                    lines.append(_line("WELD", [(x, y), elbow, (x + 16, y + 5)]))
                    lines.append(_line("WELD", [(x + 7, y + 5), (x + 7, y + 7.5), (x + 10, y + 5)]))
                    texts.append(_text(weld["id"], (x + 10.5, y + 5.5), 2.2, "WELD"))

        groups = [("VISIBLE", visible)]
        if drawing.hidden_lines:
            groups.append(("HIDDEN", hidden))
        if custom and custom.hatching:
            groups.append(("HATCH", custom.hatching))
        outlines = []
        for layer, edges in groups:
            for edge in edges:
                vertices = edge.positions(deflection=0.04 / scale)
                if len(vertices) < 2:
                    continue
                point_count += len(vertices)
                if point_count > 50_000:
                    raise GeometryError(view.id, "视图包含过多曲线点，请减少视图或降低比例。")
                line = _line(layer, [paper(point.X, point.Y) for point in vertices])
                if layer == "VISIBLE":
                    outlines.append(line["points"])
                if edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed:
                    arc_center = edge.arc_center
                    line["circle"] = {"center": paper(arc_center.X, arc_center.Y), "radius": edge.radius * scale}
                lines.append(line)
        low = paper(bounds.min.X, bounds.min.Y)
        high = paper(bounds.max.X, bounds.max.Y)
        measured = (bounds.size.X, bounds.size.Y)
        summary = {"id": view.id, "kind": view.kind, "size": measured,
                   "visible_edges": len(visible), "hidden_edges": len(hidden)}
        if custom:
            summary.update(custom.details)
            if custom.break_interval:
                for x in custom.break_interval[:2]:
                    px, top = paper(x, bounds.max.Y)
                    _, base = paper(x, bounds.min.Y)
                    mid = (base + top) / 2
                    lines.append(_line("BREAK", [(px, base - 1), (px, mid - 1.2), (px + 1.3, mid - 0.6),
                                                 (px - 1.3, mid + 0.6), (px, mid + 1.2), (px, top + 1)]))
        if view.kind in ("front", "top", "right"):
            x, y = _projected_origin(view, model_origin)
            summary["projection_center_mm"] = (x + center.X, y + center.Y)
        if profile is None:
            holes = _visible_holes(shape, view, visible, threads)
        else:
            holes = dict.fromkeys((hole["x"], hole["y"], hole["diameter"] / 2) for hole in profile["holes"])
            for start, end in profile.get("rulings", ()):
                lines.append(_line("RULINGS", [paper(*start), paper(*end)]))
            for bend in profile["bends"]:
                layer = "BEND_" + bend["direction"].upper()
                endpoints = bend.get("points") or ((bend["x"], bend.get("start_y", 0)), (bend["x"], bend.get("end_y", profile["width"])))
                start, end = (paper(*item) for item in endpoints)
                lines.append(_line(layer, [start, end]))
                texts.append(_text(("上折" if bend["direction"] == "up" else "下折") + f" {abs(bend['angle']):g}°",
                                   (end[0] + 1, end[1] + 1), 2.4, layer))
            for forming in profile.get("forming_marks", []):
                layer = "FORM_UP" if forming["height"] > 0 else "FORM_DOWN"
                anchor = paper(forming["x"], forming["y"])
                lines.append({"layer": layer, "points": [], "circle": {"center": anchor, "radius": forming["radius"] * scale}})
                texts.append(_text(f"成形 {forming['height']:+g} mm", anchor, 2.4, layer))
            summary["flat_feature"] = view.flat_feature
        if holes:
            origin_x, origin_y = (0, 0) if profile is not None else _projected_origin(view, model_origin)
            anchors = [((x + origin_x, y + origin_y), (x, y), radius) for x, y, radius in holes]
            summary["hole_anchors"] = [{"center_mm": anchor, "diameter_mm": radius * 2} for anchor, _, radius in anchors]
        else:
            anchors = []
        if view.center_marks or view.hole_callouts:
            left, bottom = sheet_box[0] + col * cell_width, sheet_box[1] + row * cell_height
            cell = (left, bottom, left + cell_width, bottom + cell_height)
            summary["holes"] = _hole_annotations(view, holes, paper, scale, cell, lines, texts)
        view_occurrences = _projected_occurrences(occurrences, view, model_origin, paper)
        if view_occurrences:
            summary["occurrences"] = list(view_occurrences.values())
        origin_x, origin_y = _projected_origin(view, model_origin) if view.kind in DIRECTIONS else (0, 0)
        edge_anchors = []
        seen_edges = set()
        if view.kind not in ("isometric", "detail"):
            for edge in custom.original_edges if custom and custom.original_edges is not None else visible:
                if edge.geom_type != bd.GeomType.LINE or edge.length <= 1e-5:
                    continue
                local = [(point.X, point.Y) for point in (edge.position_at(0), edge.position_at(1))]
                if custom and custom.break_interval and any(custom.break_interval[0] < x < custom.break_interval[1] for x, _ in local):
                    continue
                bounds_mm = [(x + origin_x, y + origin_y) for x, y in local]
                signature = tuple(sorted(bounds_mm))
                if signature not in seen_edges:
                    seen_edges.add(signature)
                    edge_anchors.append((bounds_mm, local))
                    if len(edge_anchors) >= 256:
                        break
            if edge_anchors:
                summary["edge_anchors"] = [external for external, _ in edge_anchors]
        for mark in drawing.annotations:
            if mark.view == view.id:
                line_index, text_index = len(lines), len(texts)
                if isinstance(mark, spec.ManufacturingProjection):
                    source = (manufacturing or {}).get(mark.source_mark)
                    if source is None:
                        raise GeometryError(mark.id, f"图纸标注 {mark.id} 在零件修订 {source_revision} 找不到三维标注 {mark.source_mark}，请重新关联。")
                    local = bd.Vector(source["position_mm"]) - model_origin
                    anchor = paper(*_projected_origin(view, local))
                    annotation = drawing_annotations.project_manufacturing(mark, source, source_revision, anchor, lines, texts)
                else:
                    annotation = drawing_annotations.render(mark, (bounds.min.X, bounds.min.Y, bounds.max.X, bounds.max.Y), paper,
                                                            anchors, outlines, view_occurrences, lines, texts, edge_anchors)
                annotations.append(annotation)
                for entity in (*lines[line_index:], *texts[text_index:]):
                    entity["annotation"] = mark.id
        summaries.append(summary)
        title = "可展板展开" if profile and "rulings" in profile else VIEW_TITLES[view.kind]
        if custom:
            title += " · " + view.id
            if view.kind == "breakout":
                title += f" · {view.construction.depth_mm:g} mm"
        if view.kind == "section":
            title += f" Z={view.section_height:g} mm"
        if view.kind == "detail":
            title += f" · {view.id} · {_scale_label(scale)}"
            summary["scale"] = scale
        for detail in (item for item in detail_boxes if item.detail_from == view.id):
            x, y = detail.detail_center
            dx, dy = _projected_origin(view, model_origin)
            w, h = (value / 2 for value in detail.detail_size)
            lx, ly, hx, hy = x - dx - w, y - dy - h, x - dx + w, y - dy + h
            lines.append(_line("DETAIL", [paper(lx, ly), paper(hx, ly), paper(hx, hy), paper(lx, hy), paper(lx, ly)]))
            px, py = paper(hx, hy)
            texts.append(_text(detail.id, (px + 0.8, py + 0.8), 2.4, "DETAIL"))
        texts.append(_text(title, (origin[0] - 7, sheet_box[1] + row * cell_height + 3), 3))
        if drawing.dimension_extents and view.kind not in ("isometric", "detail"):
            _dimension_lines((*low, *high), measured, lines, texts)
        for item in (*lines[first_line:], *texts[first_text:]):
            item["view"] = view.id

    texts.extend(_text(note.text, note.position, layer="NOTE") for note in drawing.notes)
    if drawing.include_bom:
        _bill_of_materials(width, bom, lines, texts)
    if schedule_rows:
        top = 33 + len(schedule_rows) * 5
        columns = [12, width * .26, width * .63, width * .82]
        for index, (role, *entries) in enumerate([("header", "件号 / 焊缝", "材料及截面 / 相邻件号", "下料长 / 焊长", "两端角 / 焊脚"), *schedule_rows]):
            y = top - index * 5
            layer = "WELD" if role == "weld" else "CUT_LIST"
            lines.append(_line("CUT_LIST", [(8, y+3.5), (width-8, y+3.5)]))
            texts.extend(_text(value, (x, y), 2.5, layer) for x, value in zip(columns, entries))
            if role == "weld":
                x = columns[-1]-5
                lines.append(_line(layer, [(x-1,y), (x+3,y), (x,y+3), (x,y), (x+4,y)]))
    if drawing.include_tooling_bom:
        middle = width / 2
        for index, row in enumerate(tooling_rows):
            y = tooling_bottom + 5 * (row_count - index % row_count)
            x = 8 if index < row_count else middle
            label = f"{row['feature']} / {row['id']}   ×{row['quantity']}"
            size = min(2.6, (middle - 14) / max(1, len(label)))
            texts.append(_text(label, (x + 2, y - 3.8), size, "BOM"))
        for step in range(row_count + 1):
            y = tooling_bottom + 5 * step
            lines.append(_line("BOM", [(8, y), (width - 8, y)]))
        for x in (8, middle, width-8):
            lines.append(_line("BOM", [(x, tooling_bottom), (x, tooling_bottom+5*row_count)]))
        state = "存在干涉或余量不足" if any(row["status"]=="conflict" for row in tooling_rows) else "已通过模架检查"
        texts.append(_text(f"模架明细  R{source_revision}  {state}", (10, tooling_bottom+5*row_count+1), 2.8, "BOM"))
    return {"width": width, "height": height, "scale": sheet_scale, "scale_label": _scale_label(sheet_scale),
            "views": summaries, "lines": lines, "texts": texts, **({"bom": bom} if drawing.include_bom else {}),
            **({"tooling_bom": tooling_rows} if drawing.include_tooling_bom else {}),
            **({"annotations": annotations} if annotations else {}), **({"frame_schedule": frame_reports} if schedule_rows else {})}


def _font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    name = "VibeCADChinese"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    candidates = [os.environ.get("VIBECATIA_DRAWING_FONT"), "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                  "C:/Windows/Fonts/NotoSansSC-VF.ttf"]
    for font in candidates:
        if font and Path(font).is_file():
            pdfmetrics.registerFont(TTFont(name, font))
            return name
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _pdf(pages, path):
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(path))
    font = _font()
    for page in pages:
        canvas.setPageSize((page["width"] * mm, page["height"] * mm))
        _pdf_page(page, canvas, font, mm)
        canvas.showPage()
    canvas.save()


def _pdf_page(data, canvas, font, mm):
    for line in data["lines"]:
        canvas.setLineWidth((0.28 if line["layer"] in {"VISIBLE", "FRAME"} else 0.14) * mm)
        if line["layer"] in {"HIDDEN", "CENTER", "DETAIL", *PATTERN_LAYERS}:
            canvas.setDash([1.5 * mm, 1.1 * mm])
        else:
            canvas.setDash()
        if "circle" in line:
            circle = line["circle"]
            canvas.circle(*(value * mm for value in circle["center"]), circle["radius"] * mm)
            continue
        vector = canvas.beginPath()
        first, *remaining = line["points"]
        vector.moveTo(first[0] * mm, first[1] * mm)
        for x, y in remaining:
            vector.lineTo(x * mm, y * mm)
        canvas.drawPath(vector)
    for text in data["texts"]:
        canvas.setFont(font, text["size"] * mm)
        x, y = text["position"]
        canvas.drawString(x * mm, y * mm, text["text"])

def _dxf(pages, path):
    import ezdxf
    from ezdxf import units

    document = ezdxf.new("R2010", setup=True)
    document.units = units.MM
    document.appids.add("VIBECATIA_VIEW")
    for name in ("FRAME", "VISIBLE", "HIDDEN", "DIMENSION", "LABEL", "NOTE", "CENTER", "HOLE", "BOM",
                 "DATUM", "TOLERANCE", "ROUGHNESS", "BALLOON", "DETAIL", "BREAK", "HATCH", "WELD", "CUT_LIST", *sorted(PATTERN_LAYERS)):
        document.layers.new(name, dxfattribs={"linetype": "DASHED" if name in {"HIDDEN", "CENTER", "DETAIL", *PATTERN_LAYERS} else "Continuous"})
    _dxf_page(pages[0], document.modelspace())
    for index, page in enumerate(pages[1:], 2):
        layout = document.layouts.new(f"Sheet {index}")
        layout.page_setup(size=(page["width"], page["height"]), margins=(0, 0, 0, 0), units="mm")
        _dxf_page(page, layout)
    document.saveas(path)


def _dxf_page(data, space):
    for line in data["lines"]:
        attributes = {"layer": line["layer"]}
        if "circle" in line:
            circle = line["circle"]
            entity = space.add_circle(circle["center"], circle["radius"], dxfattribs=attributes)
        elif len(line["points"]) == 2:
            start, end = line["points"]
            entity = space.add_line(start, end, dxfattribs=attributes)
        else:
            entity = space.add_lwpolyline(line["points"], dxfattribs=attributes)
        if "view" in line:
            entity.set_xdata("VIBECATIA_VIEW", [(1000, line["view"])])
    for text in data["texts"]:
        entity = space.add_text(text["text"], dxfattribs={"layer": text["layer"], "height": text["size"], "insert": text["position"]})
        if "view" in text:
            entity.set_xdata("VIBECATIA_VIEW", [(1000, text["view"])])


def _solved_occurrences(source, definitions, placements):
    sources = {(item.assembly_id, item.revision): item for item in definitions if hasattr(item, "assembly_id")}

    def read(identifier, revision):
        current = sources[identifier, revision]
        return definitions[current][1], {
            key: {"rotation": pose.rotation.as_euler("xyz", degrees=True, suppress_warnings=True),
                  "translation": pose.translation} for key, pose in placements[current].items()
        }

    return assembly_context.occurrences(source.assembly_id, source.revision, read)


def evaluate(drawing: spec.Drawing, root, definitions, assets, output=None, format=None):
    try:
        work = flexible_assembly.materialize(root, definitions, assets)
        root, definitions = work.document, work.definitions
        layouts = [drawing, *drawing.additional_pages]
        has_flat = any(view.kind == "flat_pattern" for page in layouts for view in page.views)
        has_bom = any(page.include_bom for page in layouts)
        has_schedule = any(page.include_frame_schedule for page in layouts)
        has_tooling = any(page.include_tooling_bom for page in layouts)
        hole_callouts = any(view.hole_callouts for page in layouts for view in page.views)
        has_frames = any(view.kind in ("auxiliary", "stepped_section") for page in layouts for view in page.views)
        has_pmi = any(isinstance(mark, spec.ManufacturingProjection) for page in layouts for mark in page.annotations)
        exported = ({}, {}) if has_bom or has_flat or hole_callouts or has_frames or has_schedule or has_pmi or has_tooling else None
        shape, _, _, _, quantities = assemble(root, definitions, assets, exported=exported)
        quantities = work.quantities(quantities)
        bom = [{"item": number, "name": definitions[source][0], "revision": source.revision, "quantity": count}
               for number, (source, count) in enumerate(quantities.items(), 1)] if has_bom else []
        occurrences, threads = [], []
        frames = {}
        if exported and drawing.source.kind == "assembly":
            parts, placements = exported
            if has_bom or has_frames or any(part.threads for part in parts.values()):
                numbers = {part: i for i, part in enumerate(quantities, 1)}
                for path, (names, part, pose) in _solved_occurrences(root.instances[0].source, definitions, placements).items():
                    if has_frames:
                        for name, frame in parts[part].publications.items():
                            frames[path, name] = {**frame, "origin": tuple(pose.point(frame["origin"])),
                                **{key: tuple(pose.rotation.apply(frame[key])) for key in ("direction", "x_direction") if key in frame}}
                    if has_bom:
                        center = pose.point(tuple(parts[part].shape.bounding_box().center()))
                        occurrences.append((path, " / ".join(names), numbers[work.origins.get(part, part)], bd.Vector(center)))
                    if hole_callouts:
                        threads.extend(tap.placed(pose.point, pose.rotation.apply) for tap in parts[part].threads)
        elif exported:
            part = exported[0][drawing.source]
            threads = part.threads if hole_callouts else []
            frames = {((), name): frame for name, frame in part.publications.items()} if has_frames else {}
        drilled = {hole.id: work.drilling[root.instances[0].id + "/" + hole.id]
                   for hole in getattr(definitions[drawing.source][1], "drilling", ())}
        flats = None
        if has_flat:
            part = exported[0][drawing.source]
            flats = spec.flat_profiles(part.flat_profiles, part.engineering.get("coupled_blends", {}), part.engineering.get("developed_faces", {}))
        manufacturing = {info["id"]: info for _, info in exported[0][drawing.source].manufacturing} if has_pmi else None
        frame_reports = {}
        if has_schedule:
            frame_reports = {key: report for key, report in exported[0][drawing.source].engineering.get("structural_frames", {}).items()
                             if key in definitions[drawing.source][1].outputs}
        tooling_rows = []
        if has_tooling:
            doc = definitions[drawing.source][1]
            reports = exported[0][drawing.source].engineering.get("molds", {})
            for feature in doc.features:
                if feature.id not in doc.outputs or not (equipment := reports.get(feature.id, {}).get("equipment")):
                    continue
                for row in equipment["bom"]:
                    member = feature.equipment_member
                    if member and row["id"] != member:
                        continue
                    if not member and feature.output != "both" and not (
                        row["id"] == feature.output or feature.output == "inserts" and row["id"].startswith("slide_")
                    ):
                        continue
                    tooling_rows.append({**row, "feature":feature.id, "revision":drawing.source.revision, "status":equipment["status"]})
        pages = []
        for index, layout in enumerate(layouts, 1):
            try:
                pages.append(sheet(shape, layout, definitions[drawing.source][0], bom, occurrences, flats, drawing.source.revision,
                                   threads, frames, drilled, frame_reports, manufacturing, tooling_rows))
            except (GeometryError, RuntimeError, ValueError) as error:
                if len(layouts) == 1:
                    raise
                raise GeometryError(getattr(error, "feature", "drawing"), f"第 {index} 页 · {error}") from error
        if output is not None:
            exporters = {"pdf": _pdf, "dxf": _dxf}
            exporters[format](pages, output)
        summaries = [{key: page[key] for key in ("width", "height", "scale", "scale_label", "views", "bom", "annotations", "frame_schedule", "tooling_bom") if key in page}
                     for page in pages]
        preview = {**pages[0], **({"additional_pages": pages[1:]} if len(pages) > 1 else {})}
        summary = {**summaries[0], **({"additional_pages": summaries[1:]} if len(pages) > 1 else {})}
        return {"sheet": preview, "measurements": summary}
    except (GeometryError, RuntimeError, ValueError) as error:
        return {"error": {"feature": getattr(error, "feature", "drawing"), "message": str(error)}}
