"""Recover editable prismatic cuts from a saved neutral solid."""

from dataclasses import dataclass

import build123d as bd

from . import model
from .geometry import GeometryError, rebuild


EPS = 1e-5


@dataclass
class Cut:
    profile: dict
    depth: float
    through: bool
    tool: bd.Shape


def _entry_frame(solid):
    faces = [face for face in solid.faces() if face.geom_type == bd.GeomType.PLANE and face.inner_wires()]
    if not faces:
        raise ValueError("未找到带封闭开口的平面。")
    entry = max(faces, key=lambda face: sum(bd.Face(wire).area for wire in face.inner_wires()))
    normal = entry.normal_at()
    straight = [edge for edge in entry.outer_wire().edges() if edge.geom_type == bd.GeomType.LINE]
    tangent = max(straight, key=lambda edge: edge.length).tangent_at() if straight else bd.Plane(entry).x_dir
    # Choose a consistent direction across equivalent imported edge orientations.
    if next(value for value in tangent if abs(value) > EPS) < 0:
        tangent = -tangent
    origin = normal * normal.dot(entry.center())
    plane = bd.Plane(origin, x_dir=tangent, z_dir=normal)
    return plane, bd.Face(plane.to_local_coords(entry.outer_wire()))


def _voids(solid, entry):
    bottom = solid.bounding_box().min.Z
    cuts = []
    for face in solid.faces():
        bounds = face.bounding_box()
        depth = -bounds.min.Z
        if depth <= EPS or bounds.max.Z > EPS:
            continue
        through = abs(bounds.min.Z - bottom) < EPS
        if face.geom_type == bd.GeomType.CYLINDER:
            axis = face.axis_of_rotation
            if abs(axis.direction.Z) < 1 - 1e-8:
                continue
            position = face.position_at(.5, .5)
            radial = bd.Vector(position.X - axis.position.X, position.Y - axis.position.Y, 0)
            if face.normal_at(position).dot(radial) >= 0:
                continue
            x, y, radius = axis.position.X, axis.position.Y, face.radius
            profile = {"kind": "circle", "center": [x, y], "diameter": 2 * radius}
            footprint = bd.Pos(x, y) * bd.Circle(radius)
        elif face.geom_type == bd.GeomType.PLANE and face.normal_at().Z > 1 - 1e-8 and not through:
            edges = face.outer_wire().edges()
            lines = [edge for edge in edges if edge.geom_type == bd.GeomType.LINE]
            if len(lines) < 4 or any(edge.geom_type not in (bd.GeomType.LINE, bd.GeomType.CIRCLE) for edge in edges):
                continue
            low, high = bounds.min, bounds.max
            # An intersecting bore may split a side or leave a circular notch in the floor.
            if not all(any(abs(getattr(edge.start_point(), coordinate) - value) < EPS and
                           abs(getattr(edge.end_point(), coordinate) - value) < EPS for edge in lines)
                       for coordinate, value in (("X", low.X), ("X", high.X), ("Y", low.Y), ("Y", high.Y))):
                continue
            x, y = (low.X + high.X) / 2, (low.Y + high.Y) / 2
            profile = {"kind": "rectangle", "center": [x, y], "width": high.X - low.X, "height": high.Y - low.Y}
            footprint = bd.Pos(x, y) * bd.Rectangle(profile["width"], profile["height"])
        else:
            continue
        if footprint.cut(entry).area > EPS or footprint.distance_to(entry.outer_wire()) <= EPS:
            continue
        tool = bd.extrude(footprint, amount=-depth)
        if _volume(solid.intersect(tool)) > EPS:
            continue
        dimensions = ("diameter",) if profile["kind"] == "circle" else ("width", "height")
        if any(other.profile["kind"] == profile["kind"] and abs(other.depth - depth) < EPS
               and all(abs(a - b) < EPS for a, b in zip(other.profile["center"], profile["center"]))
               and all(abs(other.profile[key] - profile[key]) < EPS for key in dimensions) for other in cuts):
            continue
        cuts.append(Cut(profile, depth, through, tool))
    if not cuts:
        raise ValueError("未找到可完整重建的圆孔或矩形盲腔。")
    return sorted(cuts, key=lambda cut: (cut.profile["kind"], *cut.profile["center"]))


def _volume(shape):
    return sum(solid.volume for solid in shape.solids()) if shape is not None else 0.


def _history(document, source, plane, cuts):
    features = []
    used = {feature.id for feature in document.features}

    def add(kind, prefix, **fields):
        index = 1
        while prefix + str(index) in used:
            index += 1
        identifier = prefix + str(index)
        used.add(identifier)
        features.append({"kind": kind, "id": identifier, **fields})
        return identifier

    support = {"kind": "fixed_plane", "frame": {"origin": tuple(plane.origin), "direction": tuple(plane.z_dir),
                                                "x_direction": tuple(plane.x_dir)}}
    base = source
    for cut in cuts:
        profile = add("sketch", "fillProfile", profiles=[cut.profile], support=support, offset=-cut.depth)
        plug = add("extrude", "fillVolume", sketch=profile, distance=cut.depth)
        base = add("boolean", "restoredStock", operation="union", base=base, tool=plug)
    candidates = []
    for cut in cuts:
        if cut.profile["kind"] == "circle":
            base = add("holes", "recognizedHole", body=base, centers=[cut.profile["center"]],
                       diameter=cut.profile["diameter"], support=support, **({} if cut.through else {"depth": cut.depth}))
        else:
            sketch = add("sketch", "pocketProfile", profiles=[cut.profile], support=support)
            base = add("pocket", "recognizedPocket", body=base, sketch=sketch, depth=cut.depth)
        candidates.append({"id": base, "profile": cut.profile, "depth": cut.depth, "through": cut.through})
    row = document.model_dump(mode="json")
    row["features"].extend(features)
    row["outputs"] = [base if item == source else item for item in row["outputs"]]
    return model.Document.model_validate(row), candidates


def recognize(document, source, assets=None):
    try:
        if source not in document.outputs or not any(
            item.id == source and item.kind == "step_import" and item.id not in document.suppressed for item in document.features
        ):
            raise ValueError("请选择当前输出中的 STEP 导入特征。")
        geometry = rebuild(document, assets).features[source]
        solids = geometry.solids()
        if len(solids) != 1 or len(geometry.faces()) != len(solids[0].faces()):
            raise ValueError("特征识别需要单个实体。")
        solid = solids[0]
        plane, entry = _entry_frame(solid)
        cuts = _voids(plane.to_local_coords(solid), entry)
        proposed, candidates = _history(document, source, plane, cuts)
        restored = rebuild(proposed, assets).features[candidates[-1]["id"]]
        difference = _volume(restored.cut(solid)) + _volume(solid.cut(restored))
        if len(restored.solids()) != 1 or difference > max(EPS, solid.volume * 1e-9):
            raise ValueError("重建与导入实体的差异超出容差，无法生成等价特征树。")
        boxes = [cut.tool.bounding_box() for cut in cuts]
        intersections = []
        for i, box in enumerate(boxes):
            for j in range(i):
                other = boxes[j]
                if min(box.max.X, other.max.X) <= max(box.min.X, other.min.X) or min(box.max.Y, other.max.Y) <= max(box.min.Y, other.min.Y):
                    continue
                if _volume(cuts[i].tool.intersect(cuts[j].tool)) > EPS:
                    intersections.append([candidates[i]["id"], candidates[j]["id"]])
        return {"document": proposed.model_dump(mode="json"), "candidates": candidates,
                "intersections": intersections, "difference_mm3": difference}
    except (ValueError, RuntimeError) as error:
        return {"error": error.as_detail() if isinstance(error, GeometryError) else str(error)}
