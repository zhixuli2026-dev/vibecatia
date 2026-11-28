"""Machine selected occurrences in their solved assembly positions."""

from copy import copy
from dataclasses import replace
from uuid import uuid5

import build123d as bd
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from . import assembly_pmi, knowledge, model, pmi, topology
from .geometry import GeometryError, LENGTH, _holes, _value


def _entry(shape, origin, direction):
    cutter = IntCurvesFace_ShapeIntersector()
    cutter.Load(shape.wrapped, 1e-7)
    cutter.Perform(gp_Lin(gp_Pnt(*origin), gp_Dir(*direction)), -1e-6,
                   (shape.bounding_box().center() - origin).length + shape.bounding_box().diagonal + 1)
    hits = sorted((cutter.WParameter(i), i) for i in range(1, cutter.NbPnt() + 1))
    for _, i in hits:
        point = bd.Vector(cutter.Pnt(i))
        face = bd.Face(cutter.Face(i))
        if face.normal_at(point).dot(direction) < -1e-7:
            return point
    raise ValueError("钻孔轴线沿进给方向未进入所选实体。")


def _pose(poses):
    result = poses[0]
    for pose in poses[1:]:
        result = result.compose(pose)
    return result


def context_pick(work, parts, placements, item):
    from . import assembly_context, inspection

    matches = []
    for leaf in assembly_context.catalogue(work.document, work.definitions):
        path = leaf["path"]
        if item.source is not None and path[0] != item.source:
            continue
        key, poses = assembly_pmi.occurrence(work.document, work.definitions, placements, None, path)
        pose = _pose(poses)
        point = pose.rotation.inv().apply(item.point - pose.translation)
        outputs = parts[key].pickable_outputs(None)
        try:
            if item.kind == "face":
                hit = topology.select_face(outputs, point, pose.rotation.inv().apply(item.normal), contextual=True)
            elif item.kind == "edge":
                hit = topology.select_edge(outputs, point, item.tolerance)
            else:
                hit = inspection.select_vertex(outputs, point, item.tolerance)
        except ValueError:
            continue
        matches.append({"kind": item.kind, "path": path, "names": leaf["names"], "point_mm": item.point,
                        "document": work.origins.get(key, key).model_dump(mode="json"),
                        **{k: hit[k] for k in ("reference", "source", "coordinates", "surface") if k in hit}})
    if len(matches) != 1:
        raise ValueError("有多处几何匹配，请隔离组件或更换点击位置。" if matches else "该处未找到可引用的几何，请重选。")
    return matches[0]


def _leaf(document, binding, definitions, parts, placements, origins):
    try:
        key, poses = assembly_pmi.occurrence(document, definitions, placements, None, binding.path)
    except ValueError as error:
        raise ValueError(f"{'/'.join(binding.path)} 实例路径已失效，请重新绑定。") from error
    if origins.get(key, key) != binding.part:
        raise ValueError(f"{'/'.join(binding.path)} 已更换来源，请重绑装配孔。")
    return key, parts[key], _pose(poses)


def _replace_leaf(document, path, replacement, definitions, stamp):
    instances = []
    for item in document.instances:
        if item.id == path[0]:
            source = replacement
            if len(path) > 1:
                title, nested = definitions[item.source]
                derived = _replace_leaf(nested, path[1:], replacement, definitions, stamp)
                source = item.source.model_copy(update={"assembly_id": uuid5(item.source.assembly_id, stamp)})
                definitions[source] = title, derived
            item = item.model_copy(update={"source": source})
        instances.append(item)
    return document.model_copy(update={"instances": instances})


def apply(document, definitions, assets, origins, reports, parent_path):
    from .assembly import build

    operations = document.drilling
    document = document.model_copy(update={"drilling": []})
    for operation in operations:
        try:
            parts, placements = {}, {}
            build(document, definitions, assets, exported=(parts, placements))
            _, support, basis = _leaf(document, operation.guide, definitions, parts, placements, origins)
            reference = operation.guide.geometry
            face_shape = next((shape for _, shape in support.pickable_outputs(reference.source)), None)
            if face_shape is None:
                raise ValueError(f"定位面来源 {reference.source} 已不在成品实体中。")
            local = topology.support_plane(face_shape, reference)
            normal = bd.Vector(basis.rotation.apply(tuple(local.z_dir)))
            x_axis = bd.Vector(basis.rotation.apply(tuple(local.x_dir)))
            centers = [bd.Vector(basis.point(tuple(local.from_local_coords(bd.Vector(u, v, 0))))) for u, v in operation.centers]
            targets = []
            replacements = {}
            for target in operation.targets:
                key, original, pose = _leaf(document, target, definitions, parts, placements, origins)
                if target.path in replacements:
                    key, _ = replacements[target.path]
                    original = definitions[key][1]
                native = definitions[origins.get(key, key)][1]
                values = knowledge.parameter_sets(native)

                def dim(value, expected=LENGTH):
                    return _value(value, values, expected)

                body = next((item for item in original.output_shapes if item.label == target.body), None)
                if body is None:
                    raise ValueError(f"{'/'.join(target.path)} 缺少指定的成品实体 {target.body}。")
                before = body.volume
                rotation = pose.rotation.inv()
                outward = bd.Vector(rotation.apply(tuple(normal)))
                x_dir = bd.Vector(rotation.apply(tuple(x_axis)))
                marks = list(original.threads)
                entries = []
                for center in centers:
                    point = bd.Vector(rotation.apply(tuple(center - bd.Vector(pose.translation))))
                    start = _entry(body, point, -outward)
                    if target.depth is not None and not body.is_inside(start - outward * (target.depth + 1e-5)):
                        raise ValueError(f"{'/'.join(target.path)} 的指定盲孔深度无法保留孔底材料。")
                    plane = bd.Plane(origin=start, x_dir=x_dir, z_dir=outward)
                    feature = model.Holes(id=operation.id, kind="holes", body=target.body, centers=[(0, 0)],
                                          diameter=target.diameter, depth=target.depth, seat=target.seat, thread=target.thread)
                    body = _holes(feature, body, plane, dim, marks, from_entry=True)
                    entries.append(tuple(map(float, pose.point(tuple(start)))))
                body.label = target.body
                outputs = [body if item.label == target.body else copy(item) for item in original.output_shapes]
                shape = outputs[0] if len(outputs) == 1 else bd.Compound(children=outputs)
                shapes = {**original.features, target.body: body}
                result = replace(original, shape=shape, output_shapes=outputs, features=shapes,
                                 manufacturing=pmi.resolve(native.manufacturing_marks, shapes),
                                 threads=[tap for tap in marks if tap.supported(shape)])
                stamp = repr((key, parent_path, operation.model_dump_json(), target.path, entries, tuple(outward)))
                changed = key.model_copy(update={"project_id": uuid5(key.project_id, stamp)})
                origins[changed] = origins.get(key, key)
                definitions[changed] = definitions[key][0], result
                replacements[target.path] = changed, stamp
                targets.append({"path": list(target.path), "body": target.body, "entries_mm": entries,
                                "volume_removed_mm3": before - body.volume, "diameter_mm": target.diameter,
                                "depth_mm": target.depth, "threads": [tap.report() for tap in marks[len(original.threads):]]})
            for path, (changed, stamp) in replacements.items():
                document = _replace_leaf(document, path, changed, definitions, stamp)
            reports["/".join((*parent_path, operation.id))] = {"centers_mm": [tuple(c) for c in centers], "targets": targets}
        except (KeyError, ValueError, RuntimeError) as error:
            raise GeometryError(operation.id, f"装配孔 {operation.id} · {error}") from error
    return document
