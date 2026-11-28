"""Mold stock, split tooling, and opening checks from a native part."""

from itertools import product
from math import asin, degrees

import build123d as bd
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec

from . import mold_equipment
from .mold_parting import PartingSurface
from .mold_motion import continuous


EPS = 1e-6


def _draft(body, direction, signed_height, minimum):
    risks, worst = [], None
    for index, face in enumerate(body.faces(), 1):
        surface = BRepAdaptor_Surface(face.wrapped, True)
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
        orientation = -1 if face.wrapped.Orientation() == TopAbs_REVERSED else 1
        lowest = None
        for u in np.linspace(u0, u1, 7)[1:-1]:
            for v in np.linspace(v0, v1, 7)[1:-1]:
                if BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), EPS).State() not in (TopAbs_IN, TopAbs_ON):
                    continue
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surface.D1(u, v, point, du, dv)
                vector = du.Crossed(dv)
                if vector.Magnitude() <= EPS:
                    continue
                position = bd.Vector(point.X(), point.Y(), point.Z())
                signed = signed_height(position)
                if abs(signed) <= EPS:
                    continue
                normal = bd.Vector(vector.X(), vector.Y(), vector.Z()).normalized() * orientation
                cosine = normal.dot(direction) * (1 if signed > 0 else -1)
                angle = degrees(asin(max(-1.0, min(1.0, cosine))))
                if lowest is None or angle < lowest[0]:
                    lowest = angle, tuple(position), "cavity" if signed > 0 else "core"
        if lowest is not None:
            angle, position, half = lowest
            worst = angle if worst is None else min(worst, angle)
            if angle + 1e-8 < minimum:
                risks.append({"face": index, "half": half, "angle_deg": angle, "point_mm": position})
    return worst, risks


def _half(shape, plane, keep):
    kept = shape.split(plane, keep=keep)
    pieces = kept.solids() if kept else []
    if len(pieces) != 1 or not pieces[0].is_valid:
        raise ValueError("指定分型面未形成独立有效的凸模或凹模。")
    return pieces[0]


def _overlap(first, second):
    return sum(solid.volume for solid in _intersection(first, second))


def _intersection(first, second):
    common = first.intersect(second)
    return [solid for item in common or () for solid in item.solids()]


def _motion_direction(values):
    scale = max(map(abs, values))
    if scale == 0:
        raise ValueError("脱模方向需要非零向量。")
    return bd.Vector(tuple(value / scale for value in values)).normalized()


def _insert_zone(origin, size, direction, axis):
    start = bd.Vector(origin)
    spans = [bd.Vector(tuple(size[index] if index == coordinate else 0 for coordinate in range(3))) for index in range(3)]
    first, second = [vector for index, vector in enumerate(spans) if index != axis]
    profile = bd.Face(bd.Wire.make_polygon([start, start + first, start + first + second, start + second], close=True))
    return bd.Solid.extrude(profile, direction * (size[axis] / tuple(direction)[axis]))


def _inserts(cut, stock, pulls, main_direction, dim):
    pending = []
    for pull in pulls:
        index = "XYZ".index(pull.side[1])
        positive = pull.side[0] == "+"
        opening = getattr(bd.Axis, pull.side[1]).direction * (1 if positive else -1)
        direction = _motion_direction(pull.direction) if pull.direction is not None else opening
        if direction.dot(opening) <= EPS or direction.cross(main_direction).length <= EPS:
            raise ValueError(f"侧抽芯 {pull.id} 的退出方向须朝所选毛坯外侧，并与主开模方向相交成角。")
        origin, size = [tuple(map(dim, values)) for values in (pull.origin, pull.size)]
        stroke = dim(pull.stroke_mm)
        if min(*size, stroke) <= EPS:
            raise ValueError(f"侧抽芯 {pull.id} 的尺寸和行程须大于零。")
        zone = (_insert_zone(origin, size, direction, index) if pull.direction is not None
                else bd.Box(*size, align=(bd.Align.MIN,) * 3).translate(origin))
        common = cut.intersect(zone)
        hits = [solid for item in common or () for solid in item.solids()]
        if len(hits) != 1 or not hits[0].is_valid:
            raise ValueError(f"侧抽芯 {pull.id} 须从毛坯裁出贯通外侧的连续实体。")
        insert = hits[0]
        side = "max" if positive else "min"
        if abs(tuple(getattr(insert.bounding_box(), side))[index] - tuple(getattr(stock.bounding_box(), side))[index]) > EPS:
            raise ValueError(f"侧抽芯 {pull.id} 的选区须抵达所选毛坯外侧。")
        insert.label = f"Mold slide {pull.id}"
        insert.color = bd.Color(0.21, 0.57, 0.45)
        cut = cut.cut(zone)
        if isinstance(cut, list):
            cut = bd.Compound(children=list(cut))
        if not cut or not cut.solids():
            raise ValueError(f"侧抽芯 {pull.id} 裁掉了全部模具毛坯。")
        pending.append((pull, insert, direction, stroke))
    return cut, pending


def _sequential_pulls(cut, body, pending, samples):
    moved, reports = [], []
    for i, (pull, insert, outward, stroke) in enumerate(pending):
        other = [shape for _, shape, _, _ in pending[i + 1:]]
        travel = []
        for distance in np.linspace(0, stroke, samples):
            shifted = insert.translate(outward * distance)
            travel.append({"travel_mm": float(distance), "product_overlap_mm3": _overlap(shifted, body),
                           "tooling_overlap_mm3": sum(_overlap(shifted, item) for item in [cut, *other, *moved])})
        moved.append(insert.translate(outward * stroke))
        report = {"id": pull.id, "side": pull.side, "stroke_mm": stroke, "volume_mm3": insert.volume,
                  "point_mm": tuple(insert.center()), "samples": travel, "maximum_overlap_mm3": max(
                      max(row["product_overlap_mm3"], row["tooling_overlap_mm3"]) for row in travel)}
        if pull.direction is not None:
            report["direction"] = tuple(outward)
        reports.append(report)
    return moved, reports


def build(feature, source, dim, *, parting_source=None):
    solids = source.solids()
    if len(solids) != 1:
        raise ValueError("制模需要一个连续零件实体。")
    body = solids[0]
    offset, stock_margin, travel = dim(feature.parting_offset), dim(feature.stock_margin), dim(feature.opening_mm)
    if min(stock_margin, travel) <= EPS:
        raise ValueError("模具毛坯余量和开模行程须大于零。")
    direction = (_motion_direction(feature.opening_direction) if feature.opening_direction is not None
                 else getattr(bd.Axis, feature.axis).direction)
    bounds = body.bounding_box()
    padding = bd.Vector(stock_margin, stock_margin, stock_margin)
    if feature.equipment:
        frame = mold_equipment.tooling_frame(direction)
        corners = [tuple(frame.to_local_coords(bd.Vector(p))) for p in product(*zip(bounds.min, bounds.max))]
        low = bd.Vector(*(min(axis) for axis in zip(*corners))) - padding
        high = bd.Vector(*(max(axis) for axis in zip(*corners))) + padding
        box = frame.from_local_coords(bd.Solid.make_box(*(high-low)).translate(low))
    else:
        box = bd.Box(*(bounds.size + 2 * padding), align=(bd.Align.MIN,) * 3).translate(bounds.min - padding)
    if parting_source is not None:
        parting = PartingSurface(parting_source, direction, box)
        section_faces, outlines = parting.product_section(body)
        signed_height = parting.signed_height
    else:
        projections = [bd.Vector(corner).dot(direction) for corner in product(*zip(bounds.min, bounds.max))]
        if not min(projections) - EPS <= offset <= max(projections) + EPS:
            raise ValueError("分型面必须与源零件相交。")
        plane = bd.Plane(origin=direction * offset, z_dir=direction)
        section_faces = bd.section(body, section_by=plane).faces()
        outlines = [wire for face in section_faces for wire in [face.outer_wire(), *face.inner_wires()]]
        if not outlines or any(not wire.is_closed for wire in outlines):
            raise ValueError("分型面未取得闭合分型线。")

        def signed_height(position):
            return position.dot(direction) - offset

    cut, pending = _inserts(box.cut(body), box, feature.side_pulls, direction, dim)
    inserts = [insert for _, insert, _, _ in pending]
    cavity, core = (parting.halves(cut) if parting_source is not None
                    else (_half(cut, plane, side) for side in (bd.Keep.TOP, bd.Keep.BOTTOM)))
    for half, name, color in ((core, "Mold core", (0.22, 0.42, 0.57)), (cavity, "Mold cavity", (0.53, 0.41, 0.27))):
        half.label = name
        half.color = bd.Color(*color)
    sequence = None
    if feature.opening_sequence or feature.opening_interlocks or feature.continuous_opening:
        checks, pulls, sequence = _staged_opening(feature, body, core, cavity, direction, pending, travel, dim)
    else:
        checks, pulls = _ordinary_opening(body, core, cavity, direction, cut, pending, travel, feature.opening_samples)
    angle, risks = _draft(body, direction, signed_height, feature.minimum_draft_deg)
    report = {
        "source": feature.body, "axis": feature.axis, "parting_offset_mm": offset, "parting_loops": len(outlines),
        "parting_length_mm": sum(wire.length for wire in outlines), "parting_area_mm2": sum(face.area for face in section_faces),
        "parting_point_mm": tuple(outlines[0].position_at(0)), "stock_volume_mm3": box.volume, "product_volume_mm3": body.volume,
        "core_volume_mm3": core.volume, "cavity_volume_mm3": cavity.volume, "minimum_sampled_draft_deg": angle,
        "draft_risks": risks, "opening_samples": checks,
        "maximum_overlap_mm3": max((max(sample["core_overlap_mm3"], sample["cavity_overlap_mm3"]) for sample in checks), default=0.0),
    }
    if pulls:
        report["side_pulls"] = pulls
        report["maximum_overlap_mm3"] = max(report["maximum_overlap_mm3"], *(row["maximum_overlap_mm3"] for row in pulls),
            *(max(row.get("core_insert_overlap_mm3", 0), row.get("cavity_insert_overlap_mm3", 0)) for row in checks))
    if sequence is not None:
        report["opening_program"] = sequence
    if feature.opening_direction is not None:
        report["opening_direction"] = tuple(direction)
    if feature.parting_surface:
        report["parting_surface"] = feature.parting_surface
        report["parting_faces"] = len(section_faces)
        del report["parting_offset_mm"]
    if feature.equipment:
        members, detail = mold_equipment.build(feature.equipment, body, core, cavity, box, direction, travel)
        report["equipment"] = detail
        for pull, insert, _, _ in pending:
            key = "slide_" + pull.id
            insert.label = key
            members[key] = insert
            detail["bom"].append({"id":key, "quantity":1, "volume_mm3":insert.volume, "size_mm":tuple(insert.bounding_box().size)})
        report.update(core_volume_mm3=members["core"].volume, cavity_volume_mm3=members["cavity"].volume)
        if feature.equipment_member:
            if feature.equipment_member not in members:
                raise ValueError(f"模架中找不到选定件号 {feature.equipment_member}。")
            return members[feature.equipment_member], report
        if feature.output == "both":
            return bd.Compound(children=list(members.values())), report
        core, cavity = members["core"], members["cavity"]
    output = {"both": [core, cavity, *inserts], "core": [core], "cavity": [cavity], "inserts": inserts}[feature.output]
    return bd.Compound(children=[*output, *outlines]), report


def _ordinary_opening(body, core, cavity, direction, cut, pending, travel, samples):
    retracted, pulls = _sequential_pulls(cut, body, pending, samples)
    checks = []
    for distance in np.linspace(0, travel, samples):
        entry = {"travel_mm": float(distance)}
        for key, half, sign in (("core", core, -1), ("cavity", cavity, 1)):
            moving = half.translate(direction * (sign * distance))
            entry[key + "_overlap_mm3"] = _overlap(moving, body)
            if retracted:
                entry[key + "_insert_overlap_mm3"] = sum(_overlap(moving, insert) for insert in retracted)
        checks.append(entry)
    return checks, pulls


def _staged_opening(feature, body, core, cavity, direction, pending, travel, dim):
    limits = {pull.id: stroke for pull, _, _, stroke in pending}
    limits["halves"] = travel
    schedule = [{move.component: dim(move.target_mm) for move in (step, *step.co_moves)}
                for step in feature.opening_sequence] or [{name: target} for name, target in limits.items()]
    targets = dict.fromkeys(limits, 0.0)
    requirements = {name: [] for name in limits}
    for rule in feature.opening_interlocks:
        required = dim(rule.minimum_mm)
        if not EPS < required <= limits[rule.requires] + EPS:
            raise ValueError(f"{rule.component} 的互锁阈值须大于零且在 {rule.requires} 的可用行程内。")
        requirements[rule.component].append((rule.requires, required))
    for stage in schedule:
        for name, target in stage.items():
            if target <= targets[name] + EPS or target > limits[name] + EPS:
                raise ValueError(f"{name} 的阶段目标须递增且不超过最大行程。")
        targets.update(stage)
    if any(abs(targets[name] - limit) > EPS for name, limit in limits.items()):
        raise ValueError("开模顺序须将每个部件送达设置的终点。")

    solids = {pull.id: (insert, axis) for pull, insert, axis, _ in pending}
    solids.update(core=(core, -direction), cavity=(cavity, direction))
    positions = dict.fromkeys(limits, 0.0)
    traces = {name: [] for name in limits}
    stages = []
    controllers = {name: "halves" if name in ("core", "cavity") else name for name in solids}
    for stage in schedule:
        ranges = {name: (positions[name], target) for name, target in stage.items()}
        primary, (start, target) = next(iter(ranges.items()))
        result = {"component": primary, "from_mm": start, "to_mm": target, "status": "sampled_clear"}
        if len(ranges) > 1:
            result["co_moves"] = [{"component": name, "from_mm": old, "to_mm": new}
                                  for name, (old, new) in ranges.items() if name != primary]
        stages.append(result)
        blocked = [{"component": other, "minimum_mm": limit, "actual_mm": positions[other]}
                   for name in stage for other, limit in requirements[name] if positions[other] < limit - EPS]
        if blocked:
            result.update(status="blocked", blocking=blocked)
            break
        origins = {name: shape.translate(axis * positions[controllers[name]]) for name, (shape, axis) in solids.items()}
        motions = {name: axis * (stage[controller] - positions[controller])
                   for name, (_, axis) in solids.items() if (controller := controllers[name]) in stage}
        validate = feature.continuous_opening or len(stage) > 1
        worst = None
        for fraction in np.linspace(0, 1, feature.opening_samples):
            current = {name: shape.translate(motions[name] * fraction) if name in motions else shape
                       for name, shape in origins.items()}
            entries = {name: {"travel_mm": float(old + (new - old) * fraction)} for name, (old, new) in ranges.items()}
            for key in motions:
                shape = current[key]
                product_overlap = _overlap(shape, body)
                overlaps = {other: _overlap(shape, obstacle) for other, obstacle in current.items()
                            if other != key and (validate or other not in motions)}
                pair, volume = max({"product": product_overlap, **overlaps}.items(), key=lambda row: row[1])
                name = controllers[key]
                entry = entries[name]
                if volume > EPS and (worst is None or volume > worst["overlap_mm3"]):
                    contact = max(_intersection(shape, body if pair == "product" else current[pair]), key=lambda item: item.volume)
                    worst = {"moving": key, "obstacle": pair, "overlap_mm3": volume, "travel_mm": entry["travel_mm"],
                             "point_mm": tuple(contact.center())}
                if name == "halves":
                    entry[key + "_overlap_mm3"] = product_overlap
                    entry[key + "_insert_overlap_mm3"] = sum(overlaps.values())
                else:
                    entry.update(product_overlap_mm3=product_overlap, tooling_overlap_mm3=sum(overlaps.values()))
            for name, entry in entries.items():
                traces[name].append(entry)
        if validate:
            collision = continuous({**origins, "product": body}, motions, _intersection)
            result.update(status=collision["status"], continuous=collision)
        if worst:
            result.update(status="interference", worst=worst)
        positions.update(stage)
    reports = []
    for pull, insert, axis, stroke in pending:
        samples = traces[pull.id]
        reports.append({"id": pull.id, "side": pull.side, "direction": tuple(axis), "stroke_mm": stroke,
                        "volume_mm3": insert.volume, "point_mm": tuple(insert.center()), "samples": samples,
                        "maximum_overlap_mm3": max((max(row["product_overlap_mm3"], row["tooling_overlap_mm3"])
                                                     for row in samples), default=0.0)})
    statuses = {stage["status"] for stage in stages}
    state = next(status for status in ("blocked", "interference", "indeterminate", "sampled_clear", "continuous_clear") if status in statuses)
    return traces["halves"], reports, {"status": state, "stages": stages, "positions_mm": positions}
