"""Fold constant-width sheet sections and develop them along their neutral axis."""

from dataclasses import dataclass
from math import cos, hypot, pi, radians, sin

import build123d as bd
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from . import model, sheet_cutouts
from .parameters import ANGLE, SCALAR


TOLERANCE = 1e-6
CORNER_ENDS = {
    "x_min_y_min": (("x_min", 1), ("y_min", 0)),
    "x_min_y_max": (("x_min", 0), ("y_max", 1)),
    "x_max_y_min": (("x_max", 0), ("y_min", 1)),
    "x_max_y_max": (("x_max", 1), ("y_max", 0)),
}


@dataclass(frozen=True)
class Panel:
    start: bd.Vector
    direction: bd.Vector
    normal: bd.Vector
    length: float
    flat_start: float


def _positive(value, label):
    if value <= TOLERANCE:
        raise ValueError(f"{label}必须大于零。")
    return value


def volume_properties(shape):
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, properties, 1e-10)
    return properties


def _direction(angle):
    return bd.Vector(cos(angle), 0, sin(angle))


def _normal(angle):
    return bd.Vector(-sin(angle), 0, cos(angle))


def _allowance_table(rows, dim):
    table = []
    for row in rows:
        thickness = _positive(dim(row.thickness), f"补偿项 {row.id} 的板厚")
        radius = _positive(dim(row.radius), f"补偿项 {row.id} 的半径")
        angle = dim(row.angle, ANGLE)
        if not 0.001 < angle < 180:
            raise ValueError(f"补偿项 {row.id} 的角度须大于 0.001 且小于 180 度。")
        allowance = _positive(dim(row.allowance), f"补偿项 {row.id} 的折弯余量")
        if _find_allowance(table, thickness, radius, angle):
            raise ValueError(f"补偿项 {row.id} 的板厚、半径与角度组合重复。")
        table.append((thickness, radius, angle, row.id, allowance))
    return table


def _find_allowance(table, thickness, radius, angle):
    return [entry for entry in table if all(abs(a - b) <= TOLERANCE for a, b in zip(entry[:3], (thickness, radius, angle)))]


def rebuild(feature: model.SheetMetal, dim, *, open_bends=()):
    width = _positive(dim(feature.width), "钣金宽度")
    thickness = _positive(dim(feature.thickness), "板厚")
    factor = dim(feature.k_factor, SCALAR)
    if not 0 <= factor <= 1:
        raise ValueError("K 因子必须在 0 与 1 之间。")
    table = _allowance_table(feature.allowance_table, dim)
    offsets = (thickness / 2, -thickness / 2)
    profiles: tuple[list[bd.Edge], list[bd.Edge]] = ([], [])
    start, angle = bd.Vector(0, 0, 0), 0.0
    flat, folded_length = 0.0, 0.0
    panels, bend_lines, bend_geometry = {}, [], {}
    for index, panel in enumerate(feature.panels):
        length = _positive(dim(panel.length), f"板段 {panel.id} 的切点间长度")
        direction, normal = _direction(angle), _normal(angle)
        panels[panel.id] = Panel(start, direction, normal, length, flat)
        end = start + direction * length
        for side, offset in zip(profiles, offsets):
            side.append(bd.Edge.make_line(start + normal * offset, end + normal * offset))
        flat += length
        folded_length += length
        if panel.bend is None:
            continue
        bend_angle = dim(panel.bend.angle, ANGLE)
        if not 0.001 < abs(bend_angle) < 180:
            raise ValueError(f"折弯 {panel.id} 的角度绝对值须大于 0.001 且小于 180 度。")
        rotation = radians(bend_angle)
        radius = _positive(dim(panel.bend.radius), f"折弯 {panel.id} 的内半径")
        allowance = abs(rotation) * (radius + factor * thickness)
        selected = {}
        if table:
            matches = _find_allowance(table, thickness, radius, abs(bend_angle))
            if len(matches) != 1:
                raise ValueError(f"折弯 {panel.id} 需要一条唯一的板厚、内半径和绝对角度补偿记录。")
            _, _, _, row, allowance = matches[0]
            selected["allowance_row"] = row
        bend_lines.append({"id": panel.id, "x": flat + allowance / 2, "angle": bend_angle, "radius": radius,
                           "allowance": allowance, "direction": "up" if rotation > 0 else "down", **selected})
        flat += allowance
        if panel.id in open_bends:
            start = end + direction * allowance
            for side, offset in zip(profiles, offsets):
                side.append(bd.Edge.make_line(end + normal * offset, start + normal * offset))
            bend_lines[-1]["opened"] = True
            folded_length += allowance
            continue
        sign = 1 if rotation > 0 else -1
        middle_radius = radius + thickness / 2
        center = end + normal * (sign * middle_radius)
        arcs = []
        for side, offset in zip(profiles, offsets):
            arc_radius = sign * middle_radius - offset
            points = [center - _normal(angle + rotation * fraction) * arc_radius for fraction in (0, 0.5, 1)]
            arc = bd.Edge.make_three_point_arc(*points)
            side.append(arc)
            arcs.append(arc)
        bend_geometry[panel.id] = (feature.panels[index + 1].id, arcs)
        angle += rotation
        start = center - _normal(angle) * (sign * middle_radius)
        folded_length += abs(rotation) * middle_radius

    closes = [bd.Edge.make_line(profiles[0][position].position_at(at), profiles[1][position].position_at(at))
              for position, at in ((0, 0), (-1, 1))]
    outlines = bd.Wire.combine([*profiles[0], *profiles[1], *closes], tol=TOLERANCE)
    if len(outlines) != 1 or not outlines[0].is_closed:
        raise ValueError("无法生成闭合的板材截面。")
    section = bd.Face(outlines[0])
    if not section.is_valid or abs(section.area - folded_length * thickness) > max(1e-5, folded_length * thickness * 1e-7):
        raise ValueError("折弯后板材截面发生自交，请检查折弯方向和切点间长度。")
    body = bd.extrude(section, amount=width, dir=(0, 1, 0))

    flat_holes = []
    for hole in feature.holes:
        panel = panels[hole.panel]
        diameter = _positive(dim(hole.diameter), f"孔 {hole.id} 的直径")
        radius = diameter / 2
        along, across = dim(hole.along), dim(hole.across)
        if not (radius + TOLERANCE < along < panel.length - radius - TOLERANCE and
                radius + TOLERANCE < across < width - radius - TOLERANCE):
            raise ValueError(f"孔 {hole.id} 必须完整位于同一板段内，且与板边和折弯区留有间距。")
        x = panel.flat_start + along
        if any(hypot(x - other["x"], across - other["y"]) < radius + other["diameter"] / 2 + TOLERANCE
               for other in flat_holes):
            raise ValueError(f"孔 {hole.id} 与另一孔重叠。")
        center = panel.start + panel.direction * along + bd.Vector(0, across, 0)
        cutting_plane = bd.Plane(center, x_dir=(0, 1, 0), z_dir=panel.normal)
        cutter = cutting_plane * bd.Cylinder(radius, thickness + 2)
        drilled = body.cut(cutter)
        if drilled is None or not drilled.solids() or drilled.volume >= body.volume:
            raise ValueError(f"无法加工板段 {hole.panel} 上的孔 {hole.id}。")
        body = drilled
        flat_holes.append({"id": hole.id, "panel": hole.panel, "x": x, "y": across, "diameter": diameter})
    profile = {"length": flat, "width": width, "thickness": thickness,
               "k_factor": factor, "bends": bend_lines, "holes": flat_holes}
    if table:
        profile["allowance_method"] = "table"
    if feature.cuts:
        body = sheet_cutouts.apply(body, profile, feature.cuts, panels, bend_geometry, dim)
    return body, profile


def _bend_screening(material, flange, bend, thickness):
    half = thickness / 2
    curvature = 1 / (bend["radius"] + half)
    core = min(half, material.yield_mpa / (material.modulus_mpa * curvature))
    moment = 2 * (material.modulus_mpa * curvature * core**3 / 3
                  + material.yield_mpa * (half**2 - core**2) / 2)
    recovery = min(1.0, moment / (material.modulus_mpa * thickness**3 / 12 * curvature))
    direction = flange.side[0].upper()
    limit = material.parallel_strain_limit if direction == material.rolling_direction else material.transverse_strain_limit
    strain = half * curvature
    return {"outer_strain": strain, "strain_limit": limit, "strain_direction": direction, "crack_risk": strain > limit,
            "springback_deg": abs(bend["angle"]) * recovery, "released_angle_deg": bend["angle"] * (1 - recovery)}


def rebuild_tray(feature, dim):
    length = _positive(dim(feature.length), "基板长度")
    width = _positive(dim(feature.width), "基板宽度")
    thickness = _positive(dim(feature.thickness), "板厚")
    datum = {
        "x_max": ((length, 0, 0), 0, width, length),
        "y_max": ((length, width, 0), 90, length, width),
        "x_min": ((0, width, 0), 180, width, length),
        "y_min": ((0, 0, 0), -90, length, width),
    }
    align = (bd.Align.MIN, bd.Align.MIN, bd.Align.CENTER)
    base = bd.Box(length, width, thickness, align=align)
    blank = sheet_cutouts._rectangle(0, 0, length, width)
    wings, bends = {}, []
    setback = {}
    clearances = {}
    present = {flange.side for flange in feature.flanges}
    for joint in feature.corner_joints:
        ends = CORNER_ENDS[joint.corner]
        if any(side not in present for side, _ in ends):
            raise ValueError(f"角接 {joint.id} 需要两条相邻法兰。")
        cut, required = dim(joint.setback), dim(joint.minimum_clearance)
        if cut < 0 or required < 0:
            raise ValueError(f"角接 {joint.id} 的避让和最小间隙须为非负值。")
        setback.update({end: cut for end in ends})
        clearances[joint.id] = required
    for flange in feature.flanges:
        origin, rotation, edge_length, cross_length = datum[flange.side]
        leading, trailing = dim(flange.start_setback), dim(flange.end_setback)
        if min(leading, trailing) < 0:
            raise ValueError(f"法兰 {flange.id} 的角部避让须为非负值。")
        leading = max(leading, setback.get((flange.side, 0), 0))
        trailing = max(trailing, setback.get((flange.side, 1), 0))
        span = edge_length - leading - trailing
        if min(leading, trailing) < 0 or span <= TOLERANCE:
            raise ValueError(f"法兰 {flange.id} 的角部避让超出基板边长。")
        anchor = min(5, cross_length / 2)
        strip = model.SheetMetal(kind="sheet_metal", id=flange.id, width=span, thickness=thickness, k_factor=feature.k_factor,
                                 panels=[model.SheetPanel(id="base", length=anchor, bend=flange.bend),
                                         model.SheetPanel(id="flange", length=flange.length)],
                                 allowance_table=feature.allowance_table)
        folded, flat = rebuild(strip, dim)

        def placed(shape):
            return shape.rotate(bd.Axis.Z, rotation).translate(origin)

        added = placed(folded.translate((-anchor, leading, 0))).cut(base)
        if not added or not added.solids():
            raise ValueError(f"法兰 {flange.id} 成形后没有有效的基板外区域。")
        for other in wings.values():
            common = added.intersect(other)
            if common and sum(item.volume for item in common.solids()) > 1e-6:
                raise ValueError(f"法兰 {flange.id} 与相邻法兰重叠，请增加角部避让。")
        wings[flange.side] = added
        blank = blank.fuse(placed(sheet_cutouts._rectangle(0, leading, flat["length"] - anchor, leading + span)))
        bend = flat["bends"][0]
        line = placed(bd.Edge.make_line((bend["x"] - anchor, leading, 0), (bend["x"] - anchor, leading + span, 0)))
        screening = {"forming": _bend_screening(feature.process, flange, bend, thickness)} if feature.process else {}
        bends.append({**bend, "id": flange.id, "points": [tuple(line.position_at(item))[:2] for item in (0, 1)], **screening})
    joints = []
    for joint in feature.corner_joints:
        sides = [side for side, _ in CORNER_ENDS[joint.corner]]
        distance, first, second = wings[sides[0]].distance_to_with_closest_points(wings[sides[1]])
        required = clearances[joint.id]
        joints.append({"id": joint.id, "corner": joint.corner, "clearance_mm": distance, "required_mm": required,
                       "within_limit": distance + TOLERANCE >= required, "points_mm": (tuple(first), tuple(second))})
    body = base.fuse(*wings.values())
    if not body.is_valid or len(body.solids()) != 1:
        raise ValueError("分支法兰与基板无法形成一个有效实体。")
    outlines = blank.faces()
    if len(outlines) != 1 or outlines[0].inner_wires():
        raise ValueError("展开轮廓不连通或存在未定义内环。")
    bounds = blank.bounding_box()
    x, y, _ = bounds.min
    vertices = [edge.position_at(0) for edge in outlines[0].outer_wire().order_edges()]
    outline = [(point.X - x, point.Y - y) for point in vertices]
    for bend in bends:
        bend["points"] = [(a - x, b - y) for a, b in bend["points"]]
        bend["x"] = sum(a for a, _ in bend["points"]) / 2
    profile = {"length": bounds.size.X, "width": bounds.size.Y, "thickness": thickness,
               "k_factor": dim(feature.k_factor, SCALAR), "bends": bends, "holes": [], "outline": outline,
               "base_size": (length, width), "base_origin": (-x, -y)}
    if joints:
        profile["corner_joints"] = joints
    if feature.process:
        profile["forming_material"] = feature.process.model_dump()
    return body, profile


def _emboss_thickness(dome, arcs, x, y, scale, thickness):
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(dome.wrapped, 1e-7)
    samples = []
    for arc in arcs:
        for fraction in (0.2, 0.5, 0.8):
            point, tangent = arc.position_at(fraction), arc.tangent_at(fraction)
            radial, vertical = -tangent.Z, tangent.X
            if vertical < 0:
                radial, vertical = -radial, -vertical
            for sector in range(8):
                angle = sector * pi / 4
                cx, cy = cos(angle), sin(angle)
                start = (x + point.X * cx, y + point.X * scale * cy, point.Z)
                inward = gp_Dir(-radial * cx, -radial * cy / scale, -vertical)
                ray.Perform(gp_Lin(gp_Pnt(*start), inward), 1e-6, 5 * thickness)
                if ray.IsDone() and ray.NbPnt():
                    samples.append((min(ray.WParameter(index) for index in range(1, ray.NbPnt() + 1)), start))
    if not samples:
        raise ValueError("压凸过渡区未取得有效测厚样点。请检查比例与厚度。")
    minimum, witness = min(samples)
    return {"count": len(samples), "minimum_mm": minimum, "maximum_mm": max(value for value, _ in samples),
            "minimum_at_mm": witness}


def emboss(feature, body, flat, dim):
    if flat is None or "base_origin" not in flat:
        raise ValueError("压凸需要多边法兰钣金的平坦基板。")
    radius, height = _positive(dim(feature.radius), "压凸半径"), dim(feature.height)
    radius_y = _positive(dim(feature.radius_y), "压凸 Y 向半径") if feature.radius_y is not None else radius
    scale = radius_y / radius
    x, y = map(dim, feature.center)
    thickness = flat["thickness"]
    base_x, base_y = flat["base_size"]
    if not (radius < x < base_x - radius and radius_y < y < base_y - radius_y):
        raise ValueError("压凸圈必须完整位于基板平坦区内。")
    offset_x, offset_y = flat["base_origin"]
    marks = flat.get("forming_marks", [])
    if marks:
        outline = bd.Face(bd.Wire(bd.Edge.make_ellipse(radius, radius_y))).translate((x + offset_x, y + offset_y, 0))
        for mark in marks:
            prior_edge = bd.Edge.make_ellipse(mark["radius"], mark.get("radius_y", mark["radius"]))
            prior = bd.Face(bd.Wire(prior_edge)).translate((mark["x"], mark["y"], 0))
            if outline.distance_to(prior) <= TOLERANCE:
                raise ValueError("压凸区域与已有成形区域重叠。")
    angle = pi / 4
    curve_radius = abs(height) / (2 * (1 - cos(angle)))
    crown_radius = radius - 2 * curve_radius * sin(angle)
    if curve_radius <= thickness / 2 + TOLERANCE or crown_radius <= TOLERANCE:
        raise ValueError("压凸高度、半径和厚度无法构造连续的过渡。请扩大半径或调整高度。")
    start, direction = bd.Vector(crown_radius, 0, height), 0.0
    offsets = thickness / 2, -thickness / 2
    edges = [[bd.Edge.make_line((0, 0, height + offset), start + bd.Vector(0, 0, offset))] for offset in offsets]
    for sign in (-1, 1) if height > 0 else (1, -1):
        rotation = sign * angle
        center = start + sign * curve_radius * _normal(direction)
        for row, offset in zip(edges, offsets):
            arc_radius = sign * curve_radius - offset
            points = [center - _normal(direction + rotation * fraction) * arc_radius for fraction in (0, 0.5, 1)]
            row.append(bd.Edge.make_three_point_arc(*points))
        direction += rotation
        start = center - _normal(direction) * (sign * curve_radius)
    connectors = [bd.Edge.make_line(edges[0][position].position_at(at), edges[1][position].position_at(at))
                  for position, at in ((0, 0), (-1, 1))]
    wires = bd.Wire.combine([*edges[0], *edges[1], *connectors], tol=TOLERANCE)
    if len(wires) != 1 or not wires[0].is_closed:
        raise ValueError("压凸截面无法闭合。")
    dome = bd.Solid.revolve(bd.Face(wires[0]), 360, bd.Axis.Z)
    cylinder = bd.Cylinder(radius, thickness + 2, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.CENTER))
    if scale != 1:
        matrix = bd.Matrix([[1, 0, 0, 0], [0, scale, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        dome = dome.transform_geometry(matrix)
        cylinder = cylinder.transform_geometry(matrix)
    dome = dome.translate((x, y, 0))
    cylinder = cylinder.translate((x, y, 0))
    patch = body.intersect(cylinder)
    expected = pi * radius * radius_y * thickness
    if not patch or abs(sum(volume_properties(item).Mass() for item in patch.solids()) - expected) > max(1e-5, expected * 5e-7):
        raise ValueError("压凸定位区域含有孔、台阶或其他既有结构。")
    result = body.cut(cylinder).fuse(dome)
    if not result.is_valid or len(result.solids()) != 1:
        raise ValueError("压凸与基板无法连接为有效实体。")
    mark = {"id": feature.id, "x": x + offset_x, "y": y + offset_y, "radius": radius, "height": height}
    if scale != 1:
        mark["radius_y"] = radius_y
        mark["thickness_samples"] = _emboss_thickness(dome, edges[0][1:], x, y, scale, thickness)
    return result, {**flat, "forming_marks": [*marks, mark]}


def export_flat(profile: dict, path):
    import ezdxf
    from ezdxf import units

    drawing = ezdxf.new("R2010", setup=True)
    drawing.units = units.MM
    for layer in ("CUT", "BEND_UP", "BEND_DOWN"):
        drawing.layers.new(layer, dxfattribs={"linetype": "Continuous" if layer == "CUT" else "DASHED"})
    canvas = drawing.modelspace()
    length, width = profile["length"], profile["width"]
    outline = profile.get("outline", [(0, 0), (length, 0), (length, width), (0, width)])
    def cut_loop(points, bulges=None):
        vertices = [(*p,b) for p,b in zip(points,bulges,strict=True)] if bulges else points
        return canvas.add_lwpolyline(vertices,format="xyb" if bulges else "xy",close=True,dxfattribs={"layer":"CUT"})

    perimeter = cut_loop(outline, profile.get("outline_bulges"))
    if flange := profile.get("circular_flange"):
        drawing.appids.new("VIBECATIA")
        perimeter.set_xdata("VIBECATIA", [(1000,"circular_flange"),(1000,flange["stock_method"]),(1000,flange["side"]),
                            (1040,flange["stock_radius_mm"]),(1040,flange["edge_circumference_change"])])
    if hopper := profile.get("hopper"):
        drawing.appids.new("VIBECATIA")
        perimeter.set_xdata("VIBECATIA", [(1000,"conical_hopper"), (1040,hopper["sector_inner_radius_mm"]),
                              (1040,hopper["sector_outer_radius_mm"]), (1040,hopper["sector_angle_deg"]),
                              (1040,hopper["seam_deg"]), *((1010,p) for p in hopper["seam_line_mm"])])
    inner_bulges = profile.get("inner_contour_bulges")
    for i,loop in enumerate(profile.get("inner_contours", ())):
        cut_loop(loop, inner_bulges[i] if inner_bulges else None)
    if rulings := profile.get("rulings"):
        drawing.layers.new("RULINGS", dxfattribs={"linetype": "DASHED"})
        for start, end in rulings:
            canvas.add_line(start, end, dxfattribs={"layer": "RULINGS"})
    if roll := profile.get("roll"):
        drawing.appids.new("VIBECATIA")
        perimeter.set_xdata("VIBECATIA", [
            (1000, "rolled_wall"), (1040, roll["inner_radius_mm"]), (1040, roll["neutral_radius_mm"]),
            (1040, roll["sweep_deg"]), (1040, roll["seam_deg"]),
            (1010, roll["seam_line_mm"][0]), (1010, roll["seam_line_mm"][1]), (1010, roll["flat_direction"]),
        ])
    if material := profile.get("forming_material"):
        drawing.layers.new("GRAIN", dxfattribs={"linetype": "Continuous"})
        drawing.appids.new("VIBECATIA")
        attributes = [
            (1000, "forming_material"), (1000, material["name"]), (1000, material["rolling_direction"]),
            (1040, material["modulus_mpa"]), (1040, material["yield_mpa"]),
        ]
        if "forming_limit" in material:
            attributes += [(1000, "hill48_ratios"), *((1040, value) for value in material["hill48_ratios"]),
                           (1000, "forming_limit_minor_major"),
                           *((1040, value) for pair in material["forming_limit"] for value in pair)]
        else:
            attributes += [(1040, material["parallel_strain_limit"]), (1040, material["transverse_strain_limit"])]
        perimeter.set_xdata("VIBECATIA", attributes)
        ox, oy = profile["base_origin"]
        bx, by = profile["base_size"]
        horizontal = material["rolling_direction"] == "X"
        dx, dy = (bx * 0.2, 0) if horizontal else (0, by * 0.2)
        cx, cy = ox + bx / 2, oy + by / 2
        arrow = (cx + dx, cy + dy)
        attrs = {"layer": "GRAIN"}
        canvas.add_line((cx - dx, cy - dy), arrow, dxfattribs=attrs)
        for sign in (-1, 1):
            canvas.add_line(arrow, (arrow[0] - 0.25 * dx + 0.125 * sign * dy,
                                    arrow[1] - 0.25 * dy + 0.125 * sign * dx), dxfattribs=attrs)
    for bend in profile["bends"]:
        endpoints = bend.get("points") or ((bend["x"], bend.get("start_y", 0)), (bend["x"], bend.get("end_y", width)))
        canvas.add_line(*endpoints, dxfattribs={"layer": "BEND_" + bend["direction"].upper()})
    for hole in profile["holes"]:
        canvas.add_circle((hole["x"], hole["y"]), hole["diameter"] / 2, dxfattribs={"layer": "CUT"})
    for cut in profile.get("cutouts", ()):
        canvas.add_lwpolyline(sheet_cutouts.opening_contour(cut), format="xyb", close=True, dxfattribs={"layer": "CUT"})
    if profile.get("forming_marks"):
        for layer in ("FORM_UP", "FORM_DOWN"):
            drawing.layers.new(layer, dxfattribs={"linetype": "DASHED"})
        for mark in profile["forming_marks"]:
            x_radius, y_radius = mark["radius"], mark.get("radius_y", mark["radius"])
            attrs = {"layer": "FORM_UP" if mark["height"] > 0 else "FORM_DOWN"}
            if x_radius == y_radius:
                canvas.add_circle((mark["x"], mark["y"]), x_radius, dxfattribs=attrs)
            else:
                major = (x_radius, 0, 0) if x_radius >= y_radius else (0, y_radius, 0)
                canvas.add_ellipse((mark["x"], mark["y"]), major, min(x_radius, y_radius) / max(x_radius, y_radius),
                                   dxfattribs=attrs)
    drawing.saveas(path)
