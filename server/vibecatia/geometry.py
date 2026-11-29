"""Build typed feature inputs into OpenCASCADE solids and exchange files."""

from copy import copy
from dataclasses import dataclass, field
from itertools import product
from math import radians, tan
from pathlib import Path
from uuid import UUID

import build123d as bd
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from . import (constrained_profiles, datum_geometry as datum, dxf_sketch, geometry_assets, knowledge, laminate, layout_view, machining, model, mold_tooling,
               part_operations as part, pmi, sheet_metal, sketch_edit, sketch_projection, surface_operations, surface_region_deform)
from .parameters import ANGLE, LENGTH, SCALAR, Quantity, report as parameter_report, resolve
from .hole_threads import Tap
from .sketch_solver import auto_dimensions, solve
from .topology import outward_face, resolve_edge, support_plane


class GeometryError(ValueError):
    def __init__(self, feature: str, message: str, guide_lines=None):
        super().__init__(message)
        self.feature = feature
        self.guide_lines = guide_lines

    def as_detail(self):
        return {"feature": self.feature, "message": str(self), **({"guide_lines": self.guide_lines} if self.guide_lines else {})}


def face_area(face):
    if face.geom_type == bd.GeomType.BSPLINE and face.inner_wires():
        # Integrate around the actual trimming curves, including rational conics after an affine repair.
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face.wrapped, properties, 1e-10)
        return properties.Mass()
    return face.area


@dataclass
class Result:
    shape: bd.Shape
    features: dict[str, bd.Shape]
    sketches: dict[str, dict]
    parameter_values: dict[str, dict]
    flat_profiles: dict[str, dict] = field(default_factory=dict)
    output_shapes: list[bd.Shape] = field(default_factory=list)
    publications: dict[str, dict] = field(default_factory=dict)
    engineering: dict = field(default_factory=dict)
    material: model.PartMaterial | None = None
    datum_frames: dict = field(default_factory=dict)
    manufacturing: list = field(default_factory=list)
    threads: list[Tap] = field(default_factory=list)

    def pickable_outputs(self, identifier):
        return ((shape.label, shape) for shape in self.output_shapes if identifier is None or shape.label == identifier)

    def measurements(self) -> dict:
        bounds = self.shape.bounding_box()
        solids = self.shape.solids()
        affine_sheet = any("radius_y" in mark for output in self.output_shapes
                           for mark in self.flat_profiles.get(output.label, {}).get("forming_marks", []))
        properties = [sheet_metal.volume_properties(solid) for solid in solids] if affine_sheet else None
        volumes = [item.Mass() for item in properties] if properties is not None else [solid.volume for solid in solids]
        volume = sum(volumes)
        result = {
            "unit": "mm",
            "size": tuple(bounds.size),
            "minimum": tuple(bounds.min),
            "maximum": tuple(bounds.max),
            "solid_count": len(solids),
            "volume": volume,
            **self.engineering,
        }
        if volume > 0:
            centers = ([bd.Vector(item.CentreOfMass()) for item in properties] if properties is not None
                       else [solid.center(bd.CenterOf.MASS) for solid in solids])
            centroid = sum((center * weight for center, weight in zip(centers, volumes)), bd.Vector()) / volume
            result["center_of_volume_mm"] = tuple(centroid)
            if self.material:
                result["mass_properties"] = {"material": self.material.name, "density_kg_m3": self.material.density_kg_m3,
                                             "mass_kg": volume * 1e-9 * self.material.density_kg_m3,
                                             "center_mm": tuple(centroid)}
        if self.sketches:
            result["sketches"] = self.sketches
        if self.parameter_values:
            result["parameter_values"] = self.parameter_values
        if self.flat_profiles:
            result["sheet_metal"] = self.flat_profiles
        if self.publications:
            result["publications"] = self.publications
        if self.manufacturing:
            result["manufacturing_marks"] = [report for _, report in self.manufacturing]
        if self.threads:
            result["threads"] = [tap.report() for tap in self.threads]
        open_geometry = [item for shape in self.output_shapes for item in geometry_assets.components(shape)
                         if not item.solids()]
        if open_geometry:
            result["surface_area"] = sum(face_area(face) for shape in open_geometry for face in shape.faces())
            result["curve_length"] = sum(edge.length for shape in open_geometry if not shape.faces() for edge in shape.edges())
        return result

    def export(self, path: Path, format: model.Format, *, selectable=None):
        if format == "step":
            exported = pmi.write(self.shape, self.manufacturing, path) if self.manufacturing else bd.export_step(self.shape, path)
        elif format == "iges":
            exported = geometry_assets.export_iges(self.shape, path)
        elif format == "stl":
            if not self.shape.faces():
                raise GeometryError("outputs", "线框没有可用于 STL 的面。请选择 STEP、IGES 或 GLB。")
            exported = bd.export_stl(self.shape, path)
        else:
            exported = self._glb(path, selectable)
        if not exported or not path.is_file():
            raise GeometryError("outputs", f"Could not export {format.upper()}")

    def _glb(self, path, selectable):
        from .gltf_lines import SELECTION_PREFIX, add_lines, tag_selection

        groups = selectable if selectable is not None else {shape.label: shape for shape in self.output_shapes if shape.label}
        labels = {}
        for identifier, shape in groups.items():
            marker = SELECTION_PREFIX + identifier
            labels[marker] = (identifier, shape.label)
            shape.label = marker
        try:
            outputs = [item for shape in self.output_shapes for item in geometry_assets.components(shape)] or [self.shape]
            faces, lines = [], []
            for output in outputs:
                (faces if output.faces() else lines).append(output)
            # Keep the glTF axis conversion above the CAD model's own rotation and translation.
            mesh_shape = bd.Compound(children=[copy(body) for body in ([self.shape] if not lines else faces)])
            exported = bd.export_gltf(mesh_shape, path, binary=True) if faces else True
            if exported and lines:
                add_lines(path, lines, append=bool(faces))
            if exported:
                tag_selection(path, labels)
            return exported
        finally:
            for identifier, shape in groups.items():
                shape.label = labels[SELECTION_PREFIX + identifier][1]


def _value(dimension: model.Dimension, values: dict[str, Quantity], expected=LENGTH) -> float:
    if isinstance(dimension, model.Parameter):
        if dimension.parameter not in values:
            raise ValueError(f"Unknown parameter {dimension.parameter}")
        quantity = values[dimension.parameter]
        if quantity.dimensions not in {expected, SCALAR}:
            unit = {LENGTH: "长度", ANGLE: "角度", SCALAR: "无量纲"}[expected]
            raise ValueError(f"参数 {dimension.parameter} 的量纲应为{unit}。")
        return quantity.value
    return dimension


def _positive(value: float, description: str) -> float:
    if value <= 0:
        raise ValueError(f"{description} must be greater than zero")
    return value


def _axis(name: model.AxisName) -> bd.Axis:
    return getattr(bd.Axis, name)


def _plane(name: model.PlaneName, offset: float) -> bd.Plane:
    return getattr(bd.Plane, name).offset(offset)


def _source(shapes: dict[str, bd.Shape], name: str, *, sketch: bool = False) -> bd.Shape:
    source = shapes.get(name)
    if source is None:
        raise ValueError(f"Feature {name} must exist earlier in the model")
    if sketch and not isinstance(source, bd.Sketch):
        raise ValueError(f"Feature {name} is not a sketch")
    if not sketch and len(source.solids()) == 0:
        raise ValueError(f"Feature {name} is not a solid")
    return source


def _profile(profile: model.Profile, dim, mode: bd.Mode):
    if isinstance(profile, model.Polygon):
        bd.Polygon(*[(dim(x), dim(y)) for x, y in profile.points], align=None, mode=mode)
    elif isinstance(profile, model.Rectangle):
        with bd.Locations(tuple(dim(coord) for coord in profile.center)):
            bd.Rectangle(_positive(dim(profile.width), "Width"),
                         _positive(dim(profile.height), "Height"), mode=mode)
    else:
        with bd.Locations(tuple(dim(coord) for coord in profile.center)):
            bd.Circle(_positive(dim(profile.diameter), "Diameter") / 2, mode=mode)


def _feature_plane(feature, shapes, datums, dim) -> bd.Plane:
    reference = feature.support
    offset = dim(feature.offset)
    if reference:
        return _geometry_plane(shapes, reference, datums).offset(offset)
    return _plane(feature.plane, offset)


def _geometry_plane(shapes, reference, datums):
    if isinstance(reference, model.DatumPlaneReference):
        return datum.plane(datums, reference)
    if isinstance(reference, (model.FixedPlane, model.LinkedPlane)):
        origin, rotation = datum.placed_frame(reference)
        return bd.Plane(origin, x_dir=tuple(rotation.apply(reference.frame.x_direction)),
                        z_dir=tuple(rotation.apply(reference.frame.direction)))
    shape = shapes.get(reference.source)
    if shape is None or not shape.faces():
        raise ValueError(f"基准面源 {reference.source} 缺少可引用的面。")
    return support_plane(shape, reference)


def _publications(entries, shapes, datums, dim, features):
    resolved = {}
    for name, item in entries.items():
        try:
            if isinstance(item, model.DatumPublication):
                resolved[name] = datum.publication(datums, item)
                continue
            if isinstance(item, model.RimPublication):
                source = shapes.get(item.reference.source)
                if source is None:
                    raise ValueError("需要圆边所属的有效几何。")
                edge = resolve_edge(source, item.reference)
                frame = {"kind": item.component, "origin": tuple(edge.arc_center)}
                if item.component == "axis":
                    frame["direction"] = tuple(_geometry_plane(shapes, item.reference.rim.plane, datums).z_dir)
                resolved[name] = frame
                continue
            if isinstance(item, model.HolePublication):
                feature = features.get(item.source)
                center = next((entry for entry in feature.centers if isinstance(entry, model.HoleCenter)
                               and entry.id == item.center), None) if isinstance(feature, model.Holes) else None
                if center is None:
                    raise ValueError(f"孔特征 {item.source} 缺少已命名孔位 {item.center}。")
                basis = _feature_plane(feature, shapes, datums, dim)
                origin = basis.from_local_coords(bd.Vector(*(dim(value) for value in center.point), 0))
                frame = {"kind": item.component, "origin": tuple(origin)}
                if item.component == "axis":
                    frame["direction"] = tuple(basis.z_dir)
                resolved[name] = frame
                continue
            if isinstance(item, model.PlanePublication):
                frame = datum.frame(_geometry_plane(shapes, item.reference, datums))
            elif isinstance(item, model.AxisPublication):
                frame = {"origin": tuple(map(dim, item.origin)), "direction": tuple(_axis(item.direction).direction)}
                if item.connector:
                    frame["connector"] = item.connector.model_dump(mode="json")
            else:
                frame = {"origin": tuple(map(dim, item.position))}
            resolved[name] = {"kind": item.kind, **frame}
        except (RuntimeError, ValueError) as error:
            raise GeometryError("publications", f"{name} · {error}") from error
    return resolved


def _sketch(feature: model.Sketch, plane: bd.Plane, dim) -> bd.Sketch:
    with bd.BuildSketch(plane) as builder:
        for profile in feature.profiles:
            _profile(profile, dim, bd.Mode.ADD)
        for opening in feature.openings:
            _profile(opening, dim, bd.Mode.SUBTRACT)
    return builder.sketch


def _solve_with_projections(feature, dimensions, plane, shapes, *, priority_point=None):
    prepared, locks = sketch_projection.prepare(feature, shapes, plane)
    result = solve(prepared, dimensions, lambda value: dimensions(value, ANGLE), priority_point=priority_point)
    result["redundant"] = [identifier for identifier in result["redundant"] if identifier not in locks]
    if result["status"] == "redundant" and not result["redundant"]:
        result["status"] = "underconstrained" if result["degrees_of_freedom"] else "fully_constrained"
    return prepared, result


def _sketch_report(feature, dim, plane, shapes, *, priority_point=None):
    prepared, result = _solve_with_projections(feature, dim, plane, shapes, priority_point=priority_point)
    if result["status"] == "inconsistent":
        return {**result, "profile": "unsolved"}
    if prepared.entities:
        result["curves"] = constrained_profiles.samples(prepared, result)
    try:
        constrained_profiles.build(prepared, result, plane)
    except constrained_profiles.OpenProfile:
        return {**result, "profile": "open", "open_points": constrained_profiles.open_points(prepared, result)}
    except (RuntimeError, TypeError, ValueError, AttributeError):
        return {**result, "profile": "invalid"}
    return {**result, "profile": "closed"}


def _sketch_context(feature, parameters, history, assets):
    values = resolve(parameters)

    def dimension(value, expected=LENGTH):
        return _value(value, values, expected)

    if history is None:
        return dimension, _plane(feature.plane, dimension(feature.offset)), {}
    prior = rebuild(history, assets)
    return dimension, _feature_plane(feature, prior.features, prior.datum_frames, dimension), prior.features


def solve_sketch(feature: model.ConstrainedSketch, parameters, history=None, assets=None) -> dict:
    return _sketch_report(feature, *_sketch_context(feature, parameters, history, assets))


def edit_sketch(feature, parameters, operation, history=None, assets=None):
    dimensions, plane, shapes = _sketch_context(feature, parameters, history, assets)
    if isinstance(operation, model.SketchAutoDimension):
        prepared, report = _solve_with_projections(feature, dimensions, plane, shapes)
        updated = auto_dimensions(feature, prepared, report, operation.entities, dimensions, lambda value: dimensions(value, ANGLE))
    elif isinstance(operation, model.SketchProject) and operation.entity:
        updated = sketch_projection.rebind(feature, operation, shapes, plane)
    else:
        solved = _sketch_report(feature, dimensions, plane, shapes)
        if isinstance(operation, model.SketchProject):
            updated = sketch_projection.insert(feature, solved, operation, shapes, plane)
        else:
            updated = sketch_edit.apply(feature, solved, operation, dimensions)
    moving = operation.point if isinstance(operation, model.SketchDragPoint) else None
    result = _sketch_report(updated, dimensions, plane, shapes, priority_point=moving)
    if isinstance(operation, model.SketchDragPoint):
        if result["status"] == "inconsistent":
            raise ValueError("拖动未找到满足原约束的位置。请缩短拖动距离或检查约束。")
        updated = updated.model_copy(update={"points": {identifier: tuple(point) for identifier, point in result["points"].items()}})
    return {"feature": updated.model_dump(mode="json"), "solution": result}


def _holes(feature: model.Holes, body: bd.Shape, plane: bd.Plane, dim, threads, *, from_entry=False) -> bd.Shape:
    radius = _positive(dim(feature.diameter), "Hole diameter") / 2
    if feature.depth is None:
        bounds = body.bounding_box()
        projections = [
            (bd.Vector(corner) - plane.origin).dot(plane.z_dir)
            for corner in product(*zip(tuple(bounds.min), tuple(bounds.max)))
        ]
        start = min(projections) - 1
        end = 0 if from_entry else max(projections) + 1
        depth = end - start
    else:
        depth = _positive(dim(feature.depth), "Hole depth")
        start = -depth
    seat = feature.seat
    recess = None
    seat_depth = 0.0
    seat_radius = radius
    if seat:
        seat_radius = dim(seat.diameter) / 2
        if seat_radius <= radius:
            raise ValueError("沉孔直径必须大于主孔直径。")
        align = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
        if isinstance(seat, model.Counterbore):
            seat_depth = _positive(dim(seat.depth), "Counterbore depth")
            recess = bd.Cylinder(seat_radius, seat_depth, align=align)
        else:
            angle = dim(seat.angle, ANGLE)
            if not 0 < angle < 180:
                raise ValueError("沉头孔夹角必须大于 0 且小于 180 度。")
            seat_depth = (seat_radius - radius) / tan(radians(angle / 2))
            recess = bd.Cone(radius, seat_radius, seat_depth, align=align)
        if feature.depth is not None and seat_depth >= depth:
            raise ValueError("沉孔深度必须小于主孔深度。")
        recess = recess.translate((0, 0, -seat_depth))
    thread = feature.thread
    if thread:
        nominal, pitch, length = (dim(value) for value in (thread.nominal_diameter, thread.pitch, thread.depth))
        if not (nominal > 2 * radius and 0 < pitch < nominal and length > 0):
            raise ValueError("公称直径须大于底孔直径，螺距和有效螺纹深须为有效正值。")
        if feature.depth is not None and length + seat_depth > depth + 1e-7:
            raise ValueError("有效螺纹深与孔座深度之和超过底孔深度。")
    for opening in feature.centers:
        x, y = opening.point if isinstance(opening, model.HoleCenter) else opening
        center = plane * bd.Pos(dim(x), dim(y), 0)
        cutter = center * bd.Pos(0, 0, start) * bd.Cylinder(
            radius, depth, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
        )
        cut = body.cut(cutter)
        if cut is None or not cut.solids() or cut.volume >= body.volume:
            world = plane.from_local_coords(bd.Vector(dim(x), dim(y), 0))
            coordinates = ", ".join(f"{value:.6g}" for value in world)
            direction = ", ".join(f"{value:.6g}" for value in plane.z_dir)
            extent = body.bounding_box()
            intervals = ", ".join(f"{axis} [{a:.6g}, {b:.6g}]" for axis, a, b in
                                  zip("XYZ", extent.min, extent.max, strict=True))
            raise ValueError(f"孔没有切除 {feature.body} 的材料。"
                             f"孔心全局坐标为 ({coordinates}) mm，基准法向为 ({direction})。"
                             f"当前实体包围范围为 {intervals} mm。面支撑的 offset 是相对面的附加距离，"
                             "请核对孔心坐标、切削深度和零件厚度方向。贯穿孔可省略 depth。")
        if recess:
            seated = cut.cut(center * recess)
            if seated is None or not seated.solids() or seated.volume >= cut.volume - 1e-9:
                raise ValueError("沉孔未切入材料，请检查基准面位置和方向。")
            cut = seated
        if thread:
            entry = plane.from_local_coords(bd.Vector(dim(x), dim(y), 0))
            tap = Tap(feature.id, tuple(entry), tuple(plane.z_dir), 2 * radius, depth if feature.depth is not None else None,
                      2 * seat_radius, seat_depth, nominal, pitch, length, thread.left_hand)
            if not tap.supported(cut):
                raise ValueError("实际底孔的连续圆柱壁不足以容纳有效螺纹深度。")
            threads.append(tap)
        body = cut
    return body


PLACEMENT_FEATURES = (model.Transform, model.Mirror, model.RectangularPattern, model.CircularPattern)


def _copies(feature, source, shapes, datums, dim):
    if isinstance(feature, model.Transform):
        axis = datum.axis(datums, feature.axis, (0, 0, 0))
        return [source.rotate(axis, dim(feature.angle, ANGLE)).translate(tuple(map(dim, feature.translation)))]
    if isinstance(feature, model.Mirror):
        mirrored = source.mirror(_feature_plane(feature, shapes, datums, dim))
        return [source, mirrored] if feature.keep_original else [mirrored]
    if isinstance(feature, model.RectangularPattern):
        directions = [(_axis(direction.axis).direction * dim(direction.spacing), direction.count)
                      for direction in feature.directions]
        if any(direction.length <= 1e-6 for direction, _ in directions):
            raise ValueError("阵列间距须非零。")
        return part.rectangular_copies(source, directions)
    axis = datum.axis(datums, feature.axis, tuple(map(dim, feature.origin)))
    return part.circular_copies(source, axis, feature.count, dim(feature.angle, ANGLE))


def _build(feature: model.Feature, shapes: dict[str, bd.Shape], datums, dim,
           assets: dict[UUID, Path], sheet_members) -> bd.Shape:
    if isinstance(feature, model.AssetImport):
        path = assets.get(feature.asset_id)
        if path is None:
            raise ValueError(f"{feature.format.upper()} 源文件缺失。")
        loader = {"step": bd.import_step, "iges": geometry_assets.import_iges, "dxf": dxf_sketch.read}
        return loader[feature.format](path)
    if isinstance(feature, surface_operations.OPERATIONS):
        return surface_operations.build(feature, shapes, dim, datums, sheet_members)
    if isinstance(feature, model.Sketch):
        return _sketch(feature, _feature_plane(feature, shapes, datums, dim), dim)
    if isinstance(feature, model.Extrude):
        profile = _source(shapes, feature.sketch, sketch=True)
        if feature.up_to:
            face = feature.up_to
            distance = part.extrusion_distance(profile, _geometry_plane(shapes, face, datums))
        else:
            distance = dim(feature.distance)
        return bd.extrude(profile, amount=distance, both=feature.both, taper=dim(feature.taper, ANGLE))
    if isinstance(feature, model.Revolve):
        axis = datum.axis(datums, feature.axis, tuple(map(dim, feature.origin)))
        return bd.revolve(_source(shapes, feature.sketch, sketch=True),
                          axis=axis, revolution_arc=dim(feature.angle, ANGLE))
    if isinstance(feature, model.Loft):
        return part.loft((_source(shapes, name, sketch=True) for name in feature.sections), feature.ruled)
    if isinstance(feature, model.Sweep):
        return part.sweep(_source(shapes, feature.sketch, sketch=True),
                          [tuple(map(dim, point)) for point in feature.path])
    if isinstance(feature, PLACEMENT_FEATURES):
        first, *copies = _copies(feature, _source(shapes, feature.source), shapes, datums, dim)
        return part.repeated_body(first, copies, getattr(feature, "merge", False)) if copies else first
    if isinstance(feature, model.Boolean):
        base = _source(shapes, feature.base)
        tool = _source(shapes, feature.tool)
        operations = {"union": base.fuse, "cut": base.cut, "intersect": base.intersect}
        return operations[feature.operation](tool)
    body = _source(shapes, feature.body)
    if isinstance(feature, model.Pocket):
        return part.pocket(body, _source(shapes, feature.sketch, sketch=True),
                           None if feature.depth is None else dim(feature.depth))
    if isinstance(feature, model.Groove):
        angle = dim(feature.angle, ANGLE)
        if not 0 < abs(angle) <= 360:
            raise ValueError("旋转切除角度必须大于零且不超过 360 度。")
        axis = datum.axis(datums, feature.axis, tuple(map(dim, feature.origin)))
        tool = bd.revolve(_source(shapes, feature.sketch, sketch=True), axis=axis, revolution_arc=angle)
        return part.machined(body, tool)
    if isinstance(feature, model.Rib):
        return part.rib(body, _feature_plane(feature, shapes, datums, dim),
                        [tuple(map(dim, point)) for point in feature.points], dim(feature.thickness), dim(feature.height))
    if isinstance(feature, model.DraftFaces):
        return part.draft_faces(body, feature.faces, _feature_plane(feature, shapes, datums, dim), dim(feature.angle, ANGLE))
    if isinstance(feature, model.Shell):
        solids = body.solids()
        if len(solids) != 1:
            raise ValueError("抽壳需要一个实体。")
        opening = outward_face(solids[0], model.PlanarFaceReference(source=feature.body, side=feature.opening))
        return bd.offset(solids[0], amount=-_positive(dim(feature.thickness), "Wall thickness"), openings=opening)
    edges = [resolve_edge(body, feature.edge_ref)] if feature.edge_ref else body.edges().filter_by(_axis(feature.parallel_to))
    if not edges:
        raise ValueError("No edges match the selected direction")
    size = _positive(dim(feature.size), "Edge treatment size")
    if feature.end_radius is not None:
        stations = [(0.0, size), *((station.at, dim(station.radius)) for station in feature.stations),
                    (1.0, dim(feature.end_radius))]
        return part.variable_fillet(body, edges[0], stations)
    if feature.kind == "fillet":
        return bd.fillet(edges, size)
    return bd.chamfer(edges, size)


def rebuild(document: model.Document, assets: dict[UUID, Path] | None = None) -> Result:
    try:
        values = knowledge.parameter_sets(document)
        checks = knowledge.evaluations(document.design_checks, values)
    except knowledge.KnowledgeError as error:
        raise GeometryError(error.item, str(error)) from error

    def dim(value, expected=LENGTH):
        return _value(value, values, expected)

    shapes, sketches, flat_profiles, datums, laminates, molds = {}, {}, {}, {}, {}, {}
    sheet_members = {}
    panel_retention = {}
    coupled_blends, developed_faces = {}, {}
    frame_reports = {}
    layouts = {}
    recognized_sheets = {}
    subdivision_cages = {}
    branched_cages = {}
    clouds, scan_surfaces, scan_patches = {}, {}, {}
    thread_history = {}
    region_deformations = {}
    short_edge_repairs = {}
    frozen_repairs = {}
    sources = assets or {}
    suppressed = set(document.suppressed)
    aliases = {}
    for feature in document.features:
        try:
            if feature.id in suppressed:
                fallback = model.suppression_source(feature)
                if fallback in shapes:
                    shapes[feature.id] = copy(shapes[fallback])
                    aliases[feature.id] = aliases.get(fallback, fallback)
                    if isinstance(feature, model.SurfaceCap) or fallback in sheet_members:
                        sheet_members[feature.id] = sheet_members.get(fallback, {fallback: shapes[fallback].faces()})
                    if fallback in thread_history:
                        thread_history[feature.id] = thread_history[fallback]
                continue
            blocked = sorted(set(model.references(feature)) & (suppressed - shapes.keys() - datums.keys()))
            if blocked:
                raise ValueError("依赖的特征已抑制 · " + ", ".join(blocked))
            if isinstance(feature, model.DATUM_FEATURES):
                if isinstance(feature, model.DatumPoint) and feature.layout:
                    anchor = feature.layout
                    try:
                        instance = layouts[anchor.source]["instances"][anchor.instance]
                        center = instance["holes"][anchor.hole]["position_mm"]
                    except KeyError as exc:
                        raise ValueError(f"无法解析布局孔 {anchor.source}/{anchor.instance}/{anchor.hole}") from exc
                    datums[feature.id] = (feature.kind, bd.Vector(*center))
                    continue
                datums[feature.id] = (feature.kind, datum.build(
                    feature, datums, dim, lambda reference: _geometry_plane(shapes, reference, datums),
                ))
                continue
            threads = []
            if thread_history:
                if isinstance(feature, PLACEMENT_FEATURES):
                    threads = [item for tap in thread_history.get(feature.source, ())
                               for item in _copies(feature, tap, shapes, datums, dim)]
                elif isinstance(feature, model.Boolean):
                    threads.extend(thread_history.get(feature.base, ()))
                    if feature.operation != "cut":
                        threads.extend(thread_history.get(feature.tool, ()))
                else:
                    threads.extend(thread_history.get(getattr(feature, "body", None), ()))
            if isinstance(feature, model.Holes):
                shape = _holes(feature, _source(shapes, feature.body), _feature_plane(feature, shapes, datums, dim), dim, threads)
            elif isinstance(feature, model.LayoutView):
                shape, layouts[feature.id] = layout_view.build(feature, _feature_plane(feature, shapes, datums, dim), dim)
            elif isinstance(feature, model.ConstrainedSketch):
                plane = _feature_plane(feature, shapes, datums, dim)
                prepared, report = _solve_with_projections(feature, dim, plane, shapes)
                if report["status"] == "inconsistent":
                    raise ValueError("草图约束冲突 · " + ", ".join(report["conflicts"]))
                shape = constrained_profiles.build(prepared, report, plane)
                sketches[feature.id] = {**report, "profile": "closed"}
            elif isinstance(feature, model.AssetImport) and feature.format == "xyz":
                from . import scan_fitting
                if feature.asset_id not in sources:
                    raise ValueError("XYZ 源扫描文件缺失。")
                points = scan_fitting.read_xyz(sources[feature.asset_id])
                clouds[feature.id] = points
                shape = bd.Compound([bd.Vertex(*point) for point in points])
            elif isinstance(feature, model.ScanFreeform):
                from . import scan_freeform
                shape, scan_patches[feature.id] = scan_freeform.rebuild(feature, clouds)
            elif isinstance(feature, model.ScanCylinder):
                from . import scan_fitting
                shape, scan_surfaces[feature.id] = scan_fitting.rebuild(feature, clouds)
            elif isinstance(feature, model.SubdivisionCage):
                from . import subdivision
                shape, subdivision_cages[feature.id] = subdivision.rebuild(feature)
            elif isinstance(feature, model.BranchedCage):
                from . import branched_cage
                shape, branched_cages[feature.id] = branched_cage.rebuild(feature)
            elif isinstance(feature, model.CircularFlange):
                from . import circular_flange
                shape, flange_blank = circular_flange.build(feature, shapes, dim)
                if flange_blank is not None:
                    flat_profiles[feature.id] = flange_blank
            elif isinstance(feature, model.ConicalHopper):
                from . import conical_hopper
                shape, flat_profiles[feature.id] = conical_hopper.build(feature, shapes, dim)
            elif isinstance(feature, model.RolledWall):
                from .rolled_wall import build_rolled_wall
                shape, flat_profiles[feature.id] = build_rolled_wall(feature, shapes, dim)
            elif isinstance(feature, model.SheetMetal):
                shape, flat_profiles[feature.id] = sheet_metal.rebuild(feature, dim)
            elif isinstance(feature, model.RecognizedSheet):
                from . import sheet_recognition
                shape, flat_profiles[feature.id], recognized_sheets[feature.id] = sheet_recognition.rebuild(feature, shapes[feature.source], dim)
            elif isinstance(feature, model.SheetTray):
                shape, flat_profiles[feature.id] = sheet_metal.rebuild_tray(feature, dim)
            elif isinstance(feature, model.SheetEmboss):
                original = flat_profiles.get(feature.body)
                shape, flat_profiles[feature.id] = sheet_metal.emboss(feature, shapes[feature.body], original, dim)
            elif isinstance(feature, model.CompositeLaminate):
                guide = shapes[feature.energy_drape.guide] if feature.energy_drape else None
                shape, laminates[feature.id] = laminate.build(feature, shapes[feature.surface], dim, guide)
                if feature.placement:
                    from . import ply_delivery
                    measured = laminates[feature.id]
                    alignment = ply_delivery.register(feature.placement, datums, dim)
                    measured["placement"] = ply_delivery.instructions(measured, alignment, feature.placement.chord_mm)
            elif isinstance(feature, model.MoldTooling):
                parting = shapes[feature.parting_surface] if feature.parting_surface else None
                shape, molds[feature.id] = mold_tooling.build(feature, shapes[feature.body], dim, parting_source=parting)
            elif isinstance(feature, model.StructuralFrame):
                from . import structural_frame
                skeleton = next((item for item in document.features if item.id == feature.skeleton), None)
                shape, frame_reports[feature.id] = structural_frame.build(feature, skeleton, dim)
            elif isinstance(feature, model.SurfaceCornerPatch) and feature.retention:
                shape = surface_operations.surface_corner_patch.patch(shapes, feature, panel_retention)
            elif isinstance(feature, model.SurfaceHeal) and feature.frozen_boundary:
                from .surface_editing import heal
                shape = heal(shapes, feature, frozen_repairs)
            elif isinstance(feature, model.SurfaceSimplify) and feature.short_edge_length is not None:
                from .surface_editing import simplify_short_edges
                shape, short_edge_repairs[feature.id] = simplify_short_edges(shapes[feature.surface], feature, dim(feature.short_edge_length))
            elif isinstance(feature, model.SurfaceRegionDeform):
                shape, region_deformations[feature.id] = surface_region_deform.deform(shapes[feature.surface], feature)
            else:
                shape = _build(feature, shapes, datums, dim, sources, sheet_members)
                if isinstance(feature, model.SurfaceDevelop):
                    from .trimmed_development import cut_pattern
                    developed_faces[feature.id] = cut_pattern(shape, feature.flat_tolerance_mm, tuple(map(dim,feature.seam_point)) if feature.seam_point is not None else None)
                if feature.kind == "surface_blend" and (report := surface_operations.surface_editing.coupling_report(shape,feature,shapes)):
                    coupled_blends[feature.id] = report
            if isinstance(shape, bd.ShapeList):
                shape = bd.Compound(children=list(shape))
            if shape is None or not shape.is_valid:
                raise ValueError("Operation produced invalid geometry")
            if isinstance(feature, (model.Sketch, model.ConstrainedSketch, *model.SURFACE_FEATURES)):
                if not shape.faces():
                    raise ValueError("Operation did not generate a valid face")
            elif isinstance(feature, model.AssetImport) and feature.format == "xyz":
                if not shape.vertices():
                    raise ValueError("点云中没有有效顶点。")
            elif isinstance(feature, (*model.CURVE_FEATURES, model.AssetImport, model.LayoutView)):
                if not shape.edges():
                    raise ValueError("Operation did not generate valid wire or body topology")
            elif not shape.solids():
                raise ValueError("Operation did not produce a solid")
            shapes[feature.id] = shape
            if threads:
                thread_history[feature.id] = list(dict.fromkeys(tap for tap in threads if tap.supported(shape)))
        except KeyError as error:
            raise GeometryError(feature.id, f"几何引用 {error.args[0]} 尚未定义或已不存在。") from error
        except (RuntimeError, TypeError, ValueError, AttributeError) as error:
            raise GeometryError(feature.id, str(error), getattr(error, "guide_lines", None)) from error
    outputs, seen = [], set()
    for identifier in document.outputs:
        canonical = aliases.get(identifier, identifier)
        if identifier not in shapes or canonical in seen:
            continue
        output = shapes[identifier]
        output.label = identifier
        outputs.append(output)
        seen.add(canonical)
    if not outputs:
        raise GeometryError("outputs", "抑制后没有可输出的几何。请保留一个有效输出。")
    result = outputs[0] if len(outputs) == 1 else bd.Compound(children=outputs)
    show_parameters = document.configurations or any(isinstance(value, (model.UnitValue, model.FormulaValue))
                                                    for value in document.parameters.values())
    engineering = {}
    if layouts:
        engineering["layouts"] = layouts
    if laminates:
        engineering["laminates"] = laminates
    if molds:
        engineering["molds"] = molds
    if frame_reports:
        engineering["structural_frames"] = frame_reports
    if recognized_sheets:
        engineering["recognized_sheets"] = recognized_sheets
    if clouds:
        engineering["point_clouds"] = {key: {"count": len(points)} for key, points in clouds.items()}
    if scan_patches:
        engineering["scan_patches"] = scan_patches
    if scan_surfaces:
        engineering["scan_surfaces"] = scan_surfaces
    if subdivision_cages:
        engineering["subdivision_cages"] = subdivision_cages
    if branched_cages:
        engineering["branched_cages"] = branched_cages
    if panel_retention:
        engineering["panel_retention"] = panel_retention
    if developed_faces:
        engineering["developed_faces"] = developed_faces
    if coupled_blends:
        engineering["coupled_blends"] = coupled_blends
    if short_edge_repairs:
        engineering["short_edge_repairs"] = short_edge_repairs
    if frozen_repairs:
        engineering["frozen_boundary_repairs"] = frozen_repairs
    if region_deformations:
        engineering["region_deformations"] = region_deformations
    if document.machining_plans:
        machining_reports = {}
        for plan in document.machining_plans:
            try:
                target = shapes.get(plan.target) if plan.target in document.outputs else None
                machining_reports[plan.id] = machining.verify(plan, target)
            except (RuntimeError, ValueError) as error:
                post = machining.turning.POST if isinstance(plan, model.TurningPlan) else machining.POST
                machining_reports[plan.id] = {"postprocessor": post, "verified": False,
                                              "issues": [{"description": str(error), "point_mm": None}]}
        engineering["machining"] = machining_reports
    if document.configurations:
        engineering["active_configuration"] = document.active_configuration
    if checks:
        engineering["design_checks"] = checks
    if datums:
        engineering["datums"] = {identifier: datum.report(kind, value) for identifier, (kind, value) in datums.items()}
    live_features = {feature.id: feature for feature in document.features if feature.id not in suppressed}
    try:
        manufacturing = pmi.resolve(document.manufacturing_marks, shapes)
    except ValueError as error:
        raise GeometryError("manufacturing_marks", str(error)) from error
    return Result(result, shapes, sketches, parameter_report(values) if show_parameters else {}, flat_profiles, outputs,
                  _publications(document.publications, shapes, datums, dim, live_features), engineering, document.material, datums,
                  manufacturing, [tap for output in outputs for tap in thread_history.get(output.label, ())])
