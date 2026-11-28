"""Machine a two-plate mold base and check the occupied volume of its services."""

from math import hypot

import build123d as bd


CATALOGUE = {"M80-63": (80, 63), "M100-80": (100, 80), "M125-100": (125, 100)}


def tooling_frame(direction):
    x_ref = bd.Vector(1, 0, 0) if abs(direction.X) < 0.99 else bd.Vector(0, 1, 0)
    return bd.Plane(origin=(0, 0, 0), x_dir=x_ref - direction * x_ref.dot(direction), z_dir=direction)


def stock(x, y, low, width, depth, height):
    return bd.Solid.make_box(width, depth, height).translate((x - width / 2, y - depth / 2, low))


def drill(start, end, radius):
    start, end = bd.Vector(start), bd.Vector(end)
    direction = end - start
    if direction.length < 1e-6:
        raise ValueError("钻孔段的长度必须大于零。")
    return bd.Solid.make_cylinder(radius, direction.length, bd.Plane(origin=start, z_dir=direction))


def pin_at(x, y, low, high, radius):
    return drill((x, y, low), (x, y, high), radius)


def single(shape, name):
    bodies = (
        [solid for item in shape for solid in item.solids()]
        if isinstance(shape, list)
        else shape.solids()
        if shape is not None
        else []
    )
    if len(bodies) != 1 or not bodies[0].is_valid:
        raise ValueError(f"{name} 未形成单个有效实体，请检查相邻孔和板边界。")
    return bodies[0].clean()


def overlap(a, b):
    common = a.intersect(b)
    if common is None:
        return 0.0
    return sum(s.volume for g in (common if isinstance(common, list) else [common]) for s in g.solids())


def positive_gap(first, second):
    distance, p, q = first.distance_to_with_closest_points(second)
    volume = 0.0
    if distance < 1e-6:
        common = first.intersect(second)
        if common:
            solids = [s for item in (common if isinstance(common, list) else [common]) for s in item.solids()]
            volume = sum(s.volume for s in solids)
            if volume > 1e-6:
                p = q = max(solids, key=lambda s: s.volume).center()
    return {"gap_mm": distance, "witness_mm": [tuple(p), tuple(q)], "overlap_mm3": volume}


def body_hits(body, x, y, below):
    hits = body.find_intersection_points(bd.Axis((x, y, below - 1), (0, 0, 1)))
    return sorted(((p.Z, n.Z) for p, n in hits if p.Z > below), key=lambda v: v[0])


def build(settings, product, core, cavity, enclosure, direction, opening):
    frame = tooling_frame(direction)
    product, core, cavity = (frame.to_local_coords(s) for s in (product, core, cavity))
    enclosure = frame.to_local_coords(enclosure)
    bounds = bd.Compound(children=[core, cavity]).bounding_box()
    xmin, ymin, bottom = bounds.min
    xmax, ymax, top = bounds.max
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
    width, depth = settings.custom_size_mm or CATALOGUE[settings.series]
    plate, clearance, stroke = settings.plate_mm, settings.running_clearance_mm, settings.eject_stroke_mm
    if width < xmax - xmin or depth < ymax - ymin:
        raise ValueError("选用的模架夹板不足以支承分型毛坯。")
    rail = (xmax - xmin) * 0.13
    lower = bottom - stroke - plate - 2 * clearance
    parts = {
        "core": core,
        "cavity": cavity,
        "top_clamp": stock(cx, cy, top, width, depth, plate),
        "lower_clamp": stock(cx, cy, lower - plate, width, depth, plate),
        "left_rail": stock(xmin + rail / 2, cy, lower, rail, ymax - ymin, bottom - lower),
        "right_rail": stock(xmax - rail / 2, cy, lower, rail, ymax - ymin, bottom - lower),
        "retainer": stock(
            cx,
            cy,
            lower + clearance,
            xmax - xmin - 2 * rail - 2 * clearance,
            ymax - ymin - 2 * clearance,
            plate,
        ),
    }
    pins, guides, routes, feed_report, issues = {}, {}, {}, None, []
    core_cuts, cavity_cuts, retainer_cuts, clamp_cuts = [], [], [], []
    tools = {"core": core_cuts, "cavity": cavity_cuts}
    drilled_paths = []
    radius = settings.guide_diameter_mm / 2
    inset = 2 * radius + settings.minimum_web_mm
    if min(xmax - xmin, ymax - ymin) <= 2 * inset + 2 * radius:
        raise ValueError("导柱超出可用模架宽度。")
    for i, (x, y) in enumerate(
        (
            (xmin + inset, ymin + inset),
            (xmax - inset, ymin + inset),
            (xmin + inset, ymax - inset),
            (xmax - inset, ymax - inset),
        ),
        1,
    ):
        key = f"guide_{i}"
        guides[key] = parts[key] = pin_at(x, y, bottom, top, radius)
        core_cuts.append(pin_at(x, y, bottom - 0.1, top + 0.1, radius))
        cavity_cuts.append(pin_at(x, y, bottom - 0.1, top + 0.1, radius + clearance))
        product_gap = positive_gap(product, parts[key])
        if product_gap["overlap_mm3"] > 1e-6:
            issues.append({"first": key, "second": "product", "reason": "导柱侵入制件。", **product_gap})
    for pin in settings.ejectors:
        x, y = pin.center
        r = pin.diameter_mm / 2
        hr = 1.6 * r
        hh = min(plate * 0.45, r)
        if (
            abs(x - cx) + hr + clearance >= (xmax - xmin) / 2 - rail
            or abs(y - cy) + hr + clearance >= (ymax - ymin) / 2 - clearance
        ):
            raise ValueError(f"顶针 {pin.id} 的头部超出顶出板。")
        hits = body_hits(product, x, y, bottom)
        if len(hits) < 2 or abs(hits[0][1] + 1) > 1e-6 or hits[1][0] - hits[0][0] < 1e-5:
            raise ValueError(f"顶针 {pin.id} 未命中垂直于顶出方向的制件支承面。")
        tip = hits[0][0]
        contact_depth = min(0.05, (hits[1][0] - tip) / 3)
        contact = pin_at(x, y, tip, tip + contact_depth, r)
        if overlap(product, contact) < contact.volume * (1 - 1e-6):
            raise ValueError(f"顶针 {pin.id} 的端面未完全支承在制件上。")
        head_base = lower + clearance
        stem = pin_at(x, y, head_base + hh, tip, r)
        head = pin_at(x, y, head_base, head_base + hh, hr)
        key = "pin_" + pin.id
        parts[key] = single(head.fuse(stem), key)
        swept_stem = pin_at(x, y, head_base + hh, tip + stroke, r)
        swept = single(swept_stem.fuse(pin_at(x, y, head_base, head_base + hh + stroke, hr)), key)
        for other, obstacle in guides.items():
            gap = positive_gap(swept, obstacle)
            if gap["gap_mm"] <= 1e-6:
                issues.append({"first": key, "second": other, "reason": "顶出行程触及导柱。", **gap})
        for other in pins:
            gap = positive_gap(parts[key], parts[other])
            if gap["gap_mm"] <= 1e-6:
                issues.append({"first": key, "second": other, "reason": "顶针或针头相碰。", **gap})
        bore = pin_at(x, y, bottom - 0.1, tip, r + clearance)
        core_cuts.append(bore)
        retainer_cuts.extend(
            (
                pin_at(x, y, head_base - 0.1, head_base + plate + 0.1, r + clearance),
                pin_at(x, y, head_base - 0.1, head_base + hh, hr + clearance),
            )
        )
        pins[key] = {
            "shape": swept,
            "bore": bore,
            "center": (x, y),
            "report": {
                "diameter_mm": pin.diameter_mm,
                "tip_mm": tuple(frame.from_local_coords(bd.Vector(x, y, tip))),
                "tip_height_mm": tip,
                "wall_mm": hits[1][0] - tip,
            },
        }
        drilled_paths.append((key, bore))
    for circuit in settings.circuits:
        half = parts[circuit.half]
        r = circuit.diameter_mm / 2
        points = [bd.Vector(p) for p in circuit.points]
        if any(
            min(face.distance_to(p) for face in s.faces()) > 1e-5
            for p in (points[0], points[-1])
            for s in (half, enclosure)
        ):
            raise ValueError(f"冷却回路 {circuit.id} 的进出口必须落在所选模仁的毛坯外表面。")
        bits = [drill(a, b, r) for a, b in zip(points, points[1:])]
        # Keep the bore open through each change of direction, including the
        # outside of the elbow where two flat-ended cylinders would leave steel.
        bits.extend(bd.Solid.make_sphere(r, bd.Plane(origin=p)) for p in points[1:-1])
        passage = single(bits[0].fuse(*bits[1:]) if len(bits) > 1 else bits[0], circuit.id)
        actual = single(half.intersect(passage), circuit.id)
        if actual.volume < passage.volume * (1 - 1e-6):
            raise ValueError(f"冷却回路 {circuit.id} 穿出板壁或制件型面。")
        tools[circuit.half].append(passage)
        key = "water_" + circuit.id
        checks = []
        for pid, pin in pins.items():
            shift = bd.Vector(0, 0, opening if circuit.half == "cavity" else 0)
            test = positive_gap(pin["shape"], actual.translate(shift))
            x, y = pin["center"]
            axis = bd.Edge.make_line((x, y, lower), (x, y, pin["report"]["tip_height_mm"] + stroke))
            test.update(
                first=pid,
                second=key,
                steel_web_mm=pin["bore"].distance_to(actual),
                axis_distance_mm=min(
                    axis.distance_to(bd.Edge.make_line(a + shift, b + shift))
                    for a, b in zip(points, points[1:])
                ),
            )
            checks.append(test)
            if test["gap_mm"] < settings.minimum_web_mm:
                issues.append({**test, "reason": "水路与顶针扫掠体的钢壁余量不足。"})
        routes[key] = {
            "half": circuit.half,
            "diameter_mm": circuit.diameter_mm,
            "ports_mm": [tuple(points[0]), tuple(points[-1])],
            "length_mm": sum((b - a).length for a, b in zip(points, points[1:])),
            "void_volume_mm3": actual.volume,
            "connected": True,
            "pin_checks": checks,
        }
        drilled_paths.append((key, actual))
    if settings.feed:
        feed = settings.feed
        x, y = feed.inlet_xy
        gx, gy = feed.gate_xy
        hits = body_hits(product, gx, gy, bottom)
        if not hits or abs(hits[-1][1] - 1) > 1e-6:
            raise ValueError("浇口需要位于制件朝向凹模的平面。")
        gate = hits[-1][0]
        floor = (top + gate) / 2
        if floor - gate <= feed.runner_diameter_mm / 2 or hypot(gx - x, gy - y) <= feed.runner_diameter_mm / 2:
            raise ValueError("流道需要足够的凹模厚度与主浇道至浇口的间距。")
        sprue = pin_at(x, y, floor, top + plate, feed.sprue_diameter_mm / 2)
        runner = drill((x, y, floor), (gx, gy, floor), feed.runner_diameter_mm / 2)
        gate_tool = pin_at(gx, gy, gate, floor, feed.gate_diameter_mm / 2)
        inlet_joint = bd.Solid.make_sphere(
            min(feed.sprue_diameter_mm, feed.runner_diameter_mm) / 2, bd.Plane(origin=(x, y, floor))
        )
        gate_joint = bd.Solid.make_sphere(
            min(feed.gate_diameter_mm, feed.runner_diameter_mm) / 2, bd.Plane(origin=(gx, gy, floor))
        )
        feed_path = single(sprue.fuse(runner, gate_tool, inlet_joint, gate_joint), "浇口流道")
        if overlap(cavity, feed_path) + overlap(parts["top_clamp"], feed_path) < feed_path.volume * (1 - 1e-6):
            raise ValueError("浇注通路穿出模仁或型面，需要调整入口和浇口。")
        cavity_cuts.append(feed_path)
        clamp_cuts.append(sprue)
        feed_report = {
            "gate_mm": (gx, gy, gate),
            "inlet_mm": (x, y, top + plate),
            "connected": True,
            "passage_volume_mm3": feed_path.volume,
        }
        drilled_paths.append(("feed", feed_path))
    for idx, (first, bore) in enumerate(drilled_paths):
        for other, obstacle in [*guides.items(), *drilled_paths[:idx]]:
            gap = positive_gap(bore, obstacle)
            if gap["gap_mm"] < settings.minimum_web_mm:
                issues.append({"first": first, "second": other, "reason": "孔系间钢壁余量不足。", **gap})
    for key, cutters in (
        ("core", core_cuts),
        ("cavity", cavity_cuts),
        ("retainer", retainer_cuts),
        ("top_clamp", clamp_cuts),
    ):
        if cutters:
            parts[key] = single(parts[key].cut(*cutters), key)
    opened = parts["cavity"].translate((0, 0, opening))
    for key, pin in pins.items():
        check = positive_gap(pin["shape"], opened)
        pin["report"]["opened_cavity"] = check
        if check["gap_mm"] <= 1e-6:
            issues.append({"first": key, "second": "cavity", "reason": "开模后顶针行程触及凹模。", **check})
    for issue in issues:
        if issue.get("witness_mm"):
            issue["world_point_mm"] = tuple(frame.from_local_coords(bd.Vector(issue["witness_mm"][0])))
    report = {
        "series": settings.series,
        "stock_bounds_mm": [tuple(bounds.min), tuple(bounds.max)],
        "frame": {"origin_mm": [0, 0, 0], "x_direction": tuple(frame.x_dir), "z_direction": tuple(direction)},
        "status": "conflict" if issues else "clear",
        "issues": issues,
        "ejectors": {k: p["report"] for k, p in pins.items()},
        "circuits": routes,
        "feed": feed_report,
        "ejection_stroke_mm": stroke,
        "opening_mm": opening,
        "min_opened_cavity_gap_mm": min(p["report"]["opened_cavity"]["gap_mm"] for p in pins.values()),
        "bom": [
            {"id": key, "quantity": 1, "volume_mm3": s.volume, "size_mm": tuple(s.bounding_box().size)}
            for key, s in parts.items()
        ],
    }
    result = {}
    for key, piece in parts.items():
        result[key] = frame.from_local_coords(piece)
        result[key].label = key
    return result, report
