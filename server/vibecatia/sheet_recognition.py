"""Recover a uniform sheet with straight, parallel bend axes from its neutral solid."""

from math import atan2, degrees

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface

from . import model, sheet_metal


TOL = 1e-5


def location(point):
    return "(" + ", ".join(f"{v:.3f}" for v in point) + ") mm"


def strip(cap, up):
    edges = list(cap.outer_wire().order_edges())
    straight = [edge.geom_type == bd.GeomType.LINE for edge in edges]
    if any(edge.geom_type not in (bd.GeomType.LINE, bd.GeomType.CIRCLE) for edge in edges):
        raise ValueError("截面包含非直线或非圆弧边：" + location(cap.center()))
    count = len(edges)
    tips = [i for i in range(count) if straight[i-1] and straight[i] and straight[(i+1) % count]]
    if len(tips) != 2:
        spots = "、".join(location(edges[i].center()) for i in tips[:8]) or location(cap.center())
        raise ValueError("截面出现额外转折或变厚段，请检查 " + spots)
    # Start at the longer terminal panel to keep its identity after rigid relocation.
    start = max(tips, key=lambda i: (round(edges[i-1].length,5), tuple(-v for v in edges[i].center())))
    chain = edges[start:] + edges[:start]
    stop = (next(i for i in tips if i != start) - start) % count
    outer, inner = chain[1:stop], list(reversed(chain[stop+1:]))
    thick = chain[0].length
    if abs(thick - chain[stop].length) > TOL or len(outer) != len(inner):
        raise ValueError("端部板厚或壁数不一致，请检查 " + location(chain[stop].center()))
    if len(outer) < 3 or len(outer) % 2 != 1:
        raise ValueError("需要由平壁和相切圆弧交替组成的折弯板。")
    panels, turns = [], []
    start_point = chain[0].center()
    first_direction = None
    for i, (a, b) in enumerate(zip(outer, inner)):
        p0, p1 = a.position_at(0), a.position_at(1)
        q0, q1 = b.position_at(1), b.position_at(0)
        if abs((p0-q0).length-thick) > TOL or abs((p1-q1).length-thick) > TOL:
            raise ValueError("壁面间距发生变化，请检查 " + location((p1+q1)*.5))
        if a.geom_type != b.geom_type or (i % 2 == 0) != (a.geom_type == bd.GeomType.LINE):
            raise ValueError("壁面与折弯的配对不一致：" + location(a.center()))
        if a.geom_type == bd.GeomType.CIRCLE:
            if (a.arc_center-b.arc_center).length > TOL or abs(abs(a.radius-b.radius)-thick) > TOL:
                raise ValueError("内外折弯不同心或板厚变化：" + location(a.center()))
            turns.append(min(a.radius, b.radius))
            continue
        run = ((p1+q1)-(p0+q0))*.5
        direction = run.normalized()
        if first_direction is None:
            first_direction = direction
        if panels:
            previous = panels[-1].pop("direction")
            angle = degrees(atan2(direction.dot(previous.cross(up)), direction.dot(previous)))
            panels[-1]["bend"] = {"angle": angle, "radius": turns[-1]}
        panels.append({"id": f"wall{len(panels)+1}", "length": run.length, "direction": direction})
    panels[-1].pop("direction")
    basis = bd.Plane(origin=start_point, x_dir=first_direction, z_dir=first_direction.cross(up))
    return panels, thick, basis


def rebuild(feature, shape, dim):
    if len(shape.solids()) != 1:
        raise ValueError("折弯识别需要单个等厚实体。")
    cylinders = [f for f in shape.faces() if f.geom_type == bd.GeomType.CYLINDER]
    if not cylinders:
        raise ValueError("实体没有可识别的圆柱折弯。")
    def axis(face):
        return bd.Vector(BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction().Coord())
    up = axis(cylinders[0])
    if max(up, key=abs) < 0:
        up = -up
    for face in cylinders:
        if up.cross(axis(face)).length > TOL:
            raise ValueError("存在非平行圆柱轴，请检查 " + location(face.center()))
    ends = sorted((f for f in shape.faces() if f.geom_type == bd.GeomType.PLANE and
                   up.cross(f.normal_at()).length < TOL), key=lambda f: f.center().dot(up))
    if len(ends) != 2:
        spots = "、".join(location(face.center()) for face in ends[1:-1][:8])
        raise ValueError("找不到两个贯穿全宽的等截面端面。" + ("局部截面变化位于 " + spots if spots else ""))
    width = (ends[1].center()-ends[0].center()).dot(up)
    panels, thickness, basis = strip(ends[0], up)
    base = model.SheetMetal(id=feature.id, kind="sheet_metal", width=width, thickness=thickness, panels=panels,
                           k_factor=feature.k_factor)
    folded, _ = sheet_metal.rebuild(base, dim)
    original = basis * folded
    missing = [*(shape-original).solids(), *(original-shape).solids()]
    delta = sum(s.volume for s in missing)
    if delta > max(1e-5, shape.volume * 1e-7):
        raise ValueError(f"识别结果与输入相差 {delta:.6g} mm³，变厚或附加特征位于 " + location(max(missing, key=lambda s: s.volume).center()))
    bends = {p.id for p in base.panels if p.bend}
    if set(feature.open_bends) - bends:
        raise ValueError("所选折弯在当前源修订中不存在，请重新选择。")
    edited = model.SheetMetal.model_validate({**base.model_dump(), "holes": [h.model_dump() for h in feature.holes]})
    formed, pattern = sheet_metal.rebuild(edited, dim, open_bends=set(feature.open_bends))
    report = {"width_mm": width, "thickness_mm": thickness, "difference_mm3": delta, "panels": panels,
              "origin_mm": tuple(basis.origin), "along": tuple(basis.x_dir), "across": tuple(basis.y_dir),
              "open_bends": list(feature.open_bends)}
    return basis * formed, pattern, report
