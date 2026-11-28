"""Full-factorial trials on rebuilt solid parts, with a prismatic cantilever rule."""

import hashlib
import json
from itertools import product

import build123d as bd
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from .geometry import rebuild
from .parameters import resolve


METHOD = "full_factorial_prismatic_cantilever_v1"


def reports(document, assets):
    return {"experiments": {study.id: run(document, study, assets) for study in document.experiments}}


def cantilever(shape, rule, material):
    solids = shape.solids()
    if len(solids) != 1:
        raise ValueError("梁校核要求一个连续的实体。")
    body = solids[0]
    bounds = body.bounding_box()
    axes = [bd.Vector(1, 0, 0), bd.Vector(0, 1, 0), bd.Vector(0, 0, 1)]
    span, load = ("XYZ".index(name) for name in (rule.span_axis, rule.load_axis))
    bending = 3 - span - load
    length = tuple(bounds.size)[span]
    middle = (bounds.min + bounds.max) * .5
    plane = bd.Plane(origin=middle, z_dir=axes[span])
    faces = bd.section(body, section_by=plane).faces()
    if len(faces) != 1:
        raise ValueError("中截面应为一个连通区域，可包含内孔。")
    face = faces[0]
    prism = bd.Solid.extrude(face.translate(axes[span] * (-length / 2)), axes[span] * length)
    intersection = prism.intersect(body)
    common = sum(s.volume for group in intersection for s in group.solids()) if isinstance(intersection, list) else (
        sum(s.volume for s in intersection.solids()) if intersection is not None else 0)
    if prism.volume + body.volume - 2 * common > max(1e-7, body.volume * 1e-7):
        raise ValueError("重建的中截面棱柱与原实体存在体积差，本规则需要等截面直梁。")
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1e-10)
    inertia = props.MatrixOfInertia()
    moment = inertia.Value(bending + 1, bending + 1)
    product_moment = inertia.Value(load + 1, bending + 1)
    if abs(product_moment) > max(1e-8, moment * 1e-8):
        raise ValueError("所选载荷方向未沿截面主轴，当前弯曲规则要求主轴受载。")
    neutral = props.CentreOfMass().Coord()[load]
    distance = max(tuple(bounds.max)[load] - neutral, neutral - tuple(bounds.min)[load])
    stress = rule.end_force_n * length * distance / moment
    result = {"span_mm": length, "section_area_mm2": props.Mass(), "inertia_mm4": moment,
              "extreme_fiber_mm": distance, "bending_stress_mpa": stress}
    violations = ["弯曲应力超限"] if stress > rule.allowable_mpa else []
    if material.young_modulus_mpa is not None:
        deflection = rule.end_force_n * length**3 / (3 * material.young_modulus_mpa * moment)
        result["tip_deflection_mm"] = deflection
        if rule.deflection_limit_mm is not None and deflection > rule.deflection_limit_mm:
            violations.append("末端挠度超限")
    elif rule.deflection_limit_mm is not None:
        raise ValueError("挠度校核需要材料的弹性模量。")
    return result, violations


def run(document, study, assets):
    base = resolve(document.parameters)
    rows = []
    rule = study.cantilever.model_dump(mode="json")
    checks = [check.model_dump(mode="json") for check in document.design_checks]
    signature = json.dumps([METHOD, study.rule_version, rule, checks, document.material.model_dump() if document.material else None],
                           sort_keys=True, separators=(",", ":")).encode()
    for config in study.configurations or [None]:
        for levels in product(*(factor.levels for factor in study.factors)):
            overrides = {factor.parameter: value for factor, value in zip(study.factors, levels, strict=True)}
            row = {"trial": len(rows) + 1, "configuration": config, "levels": {
                key: val.model_dump(mode="json") if hasattr(val, "model_dump") else val for key, val in overrides.items()}}
            try:
                parameters = {**document.parameters, **document.configurations.get(config, {}), **overrides}
                if any(quantity.dimensions != base[key].dimensions for key, quantity in resolve(parameters).items()):
                    raise ValueError("试验水平的量纲必须与原参数一致。")
                trial = document.model_copy(update={"parameters": parameters, "configurations": {},
                                                    "active_configuration": None, "experiments": []})
                built = rebuild(trial, assets)
                measured = built.measurements()
                if not document.material or "mass_properties" not in measured:
                    raise ValueError("质量优化需要指定材料和有体积的实体。")
                row["mass_kg"] = measured["mass_properties"]["mass_kg"]
                section, violations = cantilever(built.shape, study.cantilever, document.material)
                row.update(section, status="infeasible" if violations else "feasible", reasons=violations)
            except (ValueError, RuntimeError) as error:
                row.update(status="invalid", reasons=[str(error)], feature=getattr(error, "feature", None))
            rows.append(row)
    optimum = min((row for row in rows if row["status"] == "feasible"), key=lambda row: row["mass_kg"], default=None)
    return {"method": METHOD, "rule_version": study.rule_version,
            "rule_sha256": hashlib.sha256(signature).hexdigest(), "rule": rule, "trials": rows,
            "winner": optimum["trial"] if optimum else None}
