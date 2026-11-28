"""Resolve rigid assemblies, exact solid measurements and component proximity."""

from collections import Counter
from math import degrees, dist
from pathlib import Path
from uuid import UUID

import build123d as bd

from . import assembly_model as spec, assembly_pmi, contact_simulation, flexible_assembly, inspection_model, kinematics, model, routing, schematic, tolerance_analysis
from .assembly_solver import solve
from .appearance_model import RenderRequest
from .supplier_model import SupplierRequest
from .conversation import BoundarySelection, FaceSelection
from .geometry import GeometryError, Result, rebuild
from .nonlinear_contact_model import NonlinearContact
from .topology import resolve_face


def _place(shape, pose):
    angle = pose.rotation.magnitude()
    if angle > 1e-12:
        axis = bd.Axis((0, 0, 0), tuple(pose.rotation.as_rotvec() / angle))
        shape = shape.rotate(axis, degrees(angle))
    return shape.translate(tuple(pose.translation))


def build(document: spec.Assembly, definitions, assets: dict[UUID, Path], drag=None, exported=None, leaf_paths=None,
          tolerance_reports=None, local_shapes=None, route_reports=None, route_shapes=None, circuit_reports=None,
          manufacturing=None, schematic_reports=None, origins=None):
    parts = {} if exported is None else exported[0]
    positions = {} if exported is None else exported[1]
    quantities = Counter()

    def compose(assembly: spec.Assembly, target=None, assembly_source=None):
        unplaced = {}
        published = {}
        nested = {}
        for instance in assembly.instances:
            part = instance.source
            _, source = definitions[part]
            try:
                if isinstance(part, spec.PartSource):
                    if part not in parts:
                        parts[part] = source if isinstance(source, Result) else rebuild(source, assets)
                    shape = parts[part].shape
                    published[instance.id] = parts[part].publications
                    quantities[part] += 1
                else:
                    shape, _, _, _, leaves = compose(source, assembly_source=part)
                    nested[instance.id] = leaves
            except (GeometryError, RuntimeError, ValueError) as error:
                raise GeometryError(instance.id, f"{instance.name} · {error}") from error
            unplaced[instance.id] = shape
        poses, constraints = solve(assembly, unplaced, published, target)
        if constraints["conflicts"]:
            conflicting = ", ".join(constraints["conflicts"])
            raise GeometryError(constraints["conflicts"][0], "装配配合冲突 · " + conflicting)
        if assembly_source is None and tolerance_reports is not None:
            tolerance_reports.update({stack.id: tolerance_analysis.evaluate(stack, unplaced, published, poses)
                                      for stack in assembly.tolerance_stacks})
        if assembly_source is None and local_shapes is not None:
            local_shapes.update(unplaced)
        if exported is not None or manufacturing is not None:
            positions[assembly_source] = poses
        if manufacturing is not None and assembly.manufacturing_marks:
            manufacturing[assembly_source] = assembly_pmi.resolve(assembly, definitions, parts, positions, assembly_source, origins)

        children = {}
        leaves = {}
        for instance in assembly.instances:
            pose = poses[instance.id]
            shape = _place(unplaced[instance.id], pose)
            shape.label = instance.name
            if instance.color is not None:
                shape.color = bd.Color(*instance.color)
            children[instance.id] = shape
            if leaf_paths is not None:
                if instance.id in nested:
                    leaves.update({(instance.id, *path): _place(leaf, pose) for path, leaf in nested[instance.id].items()})
                else:
                    leaves[(instance.id,)] = shape
        routed, measured_routes = {}, {}
        board_routes = {leg.route for circuit in assembly.harness_circuits if circuit.formboard for leg in circuit.segments}
        for route in assembly.routes:
            try:
                shape, report = routing.resolve(route, unplaced, published, poses, children, include_centerline=route.id in board_routes)
            except (RuntimeError, ValueError) as error:
                lines = [line.id for diagram in assembly.schematics for line in diagram.lines if line.route == route.id]
                impact = " · 受影响线号 " + "、".join(lines) if lines else ""
                raise GeometryError(route.id, f"路线 {route.name} · {error}{impact}") from error
            shape.label = route.name
            shape.color = bd.Color(0.11, 0.47, 0.65) if isinstance(route, spec.PipeRoute) else bd.Color(0.56, 0.25, 0.12)
            children["route:" + route.id] = shape
            routed[route.id] = shape
            measured_routes[route.id] = report
        if assembly_source is None and route_reports is not None:
            route_reports.update(measured_routes)
        routes_by_id = {route.id: route for route in assembly.routes}
        for diagram in assembly.schematics:
            try:
                report = schematic.validate(diagram, routes_by_id, measured_routes, published, assembly.instances)
            except ValueError as error:
                raise GeometryError(diagram.id, f"{diagram.name} · {error}") from error
            if assembly_source is None and schematic_reports is not None:
                schematic_reports[diagram.id] = report
        for circuit in assembly.harness_circuits:
            try:
                report = routing.measure_circuit(circuit, routes_by_id, measured_routes)
                if circuit.formboard:
                    from . import formboard
                    report["formboard"] = formboard.flatten(circuit, report, measured_routes)
            except ValueError as error:
                raise GeometryError(circuit.id, f"回路 {circuit.name} · {error}") from error
            if assembly_source is None and circuit_reports is not None:
                circuit_reports[circuit.id] = report
        if route_shapes is not None and routed:
            route_shapes[assembly_source] = routed
        return bd.Compound(children=list(children.values())), children, poses, constraints, leaves

    shape, children, poses, constraints, leaves = compose(document, drag)
    if leaf_paths is not None:
        leaf_paths.update(leaves)
    return shape, children, poses, constraints, quantities


def evaluate(document: spec.Assembly, definitions, assets: dict[UUID, Path],
             path: Path | None = None, format: model.Format = "step",
             pair: spec.InterferencePair | inspection_model.Section | inspection_model.Motion | inspection_model.MotionPose | inspection_model.Occurrence |
             inspection_model.Mechanism | inspection_model.MechanismPose | spec.ServicePath | spec.ContactRun | NonlinearContact | spec.DragTarget | spec.Explosion |
             spec.ManufacturingGeometryPick | FaceSelection | BoundarySelection | RenderRequest | SupplierRequest | None = None,
             label: str = "VibeCATIA Assembly"):
    try:
        authored, authored_definitions = document, definitions
        work = flexible_assembly.materialize(document, definitions, assets)
        document, definitions = work.document, work.definitions
        drag = pair if isinstance(pair, spec.DragTarget) else None
        pick = isinstance(pair, spec.ManufacturingGeometryPick)
        step_output = path is not None and format == "step" and not isinstance(pair, spec.Explosion)
        contextual = isinstance(pair, (FaceSelection, BoundarySelection))
        has_deliveries = bool(document.supplier_releases) and pair is None and path is None
        exported = ({}, {}) if pick or contextual or step_output or work.driven_paths or has_deliveries or isinstance(pair,SupplierRequest) else None
        leaf_paths = {} if isinstance(pair, (inspection_model.Occurrence, inspection_model.MotionPose)) or (
            isinstance(pair, inspection_model.Motion) and (pair.moving_path or pair.obstacle_path)) else None
        tolerances = {} if pair is None or drag is not None else None
        has_scenes = bool(document.render_scenes) and pair is None and path is None
        local_shapes = {} if isinstance(pair, (spec.ContactRun, NonlinearContact, RenderRequest)) or has_scenes else None
        routes = {} if pair is None or drag is not None else None
        circuits = {} if routes is not None else None
        schematics = {} if routes is not None else None
        routed = {} if exported is not None else None
        manufacturing = {} if document.manufacturing_marks or any(
            item.manufacturing_marks for _, item in definitions.values() if isinstance(item, spec.Assembly)) else None
        shape, instances, poses, constraints, quantities = build(document, definitions, assets, drag, exported, leaf_paths,
                                                                 tolerance_reports=tolerances, local_shapes=local_shapes,
                                                                 route_reports=routes, route_shapes=routed, circuit_reports=circuits,
                                                                 manufacturing=manufacturing, schematic_reports=schematics, origins=work.origins)
        if isinstance(pair,SupplierRequest):
            from .supplier_delivery import generate
            release=next((s for s in document.supplier_releases if s.id==pair.release),None)
            if not release or path is None:
                raise GeometryError(pair.release,"找不到可导出的供应商清单。")
            return generate(release,document,definitions,exported,pair,path)
        if isinstance(pair, RenderRequest):
            from .appearance import render
            scene = next((item for item in document.render_scenes if item.id == pair.scene),None)
            if scene is None or path is None:
                raise GeometryError(pair.scene, "未找到外观场景或输出目标。")
            return render(scene, local_shapes, poses, {k:v for k,v in instances.items() if k not in local_shapes},
                          path, {"scene":scene.id, "assembly":pair.assembly_id, "revision":pair.revision})
        if pick:
            return assembly_pmi.pick(document, definitions, *exported, pair, work.origins)
        if contextual:
            from .assembly_drilling import context_pick
            return context_pick(work, *exported, pair)
        if isinstance(pair, NonlinearContact):
            from . import nonlinear_contact

            bodies, planes = [], []
            for side in (pair.moving, pair.stop):
                local = local_shapes.get(side.instance)
                if local is None or len(local.solids()) != 1:
                    raise GeometryError(side.instance, "指定的装配实例须包含一个实体。")
                bodies.append(instances[side.instance].solids()[0])
                references = [model.PlanarFaceReference(source=side.instance, side=face) if isinstance(face, str) else face
                              for face in (side.contact, side.platen)]
                planes.append([_place(resolve_face(local.solids()[0], reference), poses[side.instance])
                               for reference in references])
            return nonlinear_contact.run(pair, *bodies, *planes)
        if isinstance(pair, spec.ContactRun):
            faces = []
            for selector in (pair.moving, pair.stop):
                if selector.instance not in local_shapes:
                    raise GeometryError(selector.instance, "该装配修订缺少接触分析的组件。")
                reference = model.PlanarFaceReference(source=selector.instance, side=selector.side)
                face = resolve_face(local_shapes[selector.instance], reference)
                faces.append(_place(face, poses[selector.instance]))
            return contact_simulation.run(pair, *faces)
        if isinstance(pair, inspection_model.Occurrence):
            selected = leaf_paths.get(pair.path)
            if selected is None:
                raise GeometryError("/".join(pair.path), "当前装配修订没有这个叶实例。")
            identifier = "/".join(pair.path)
            isolated = Result(selected, {identifier: selected}, {}, {}, output_shapes=[selected])
            if path is not None:
                isolated.export(path, format, selectable={identifier: selected})
            return {"measurements": isolated.measurements()}
        if isinstance(pair, spec.Explosion):
            shape, instances = explode(instances, pair)
            result = Result(shape, instances, {}, {})
            if path is not None:
                result.export(path, format, selectable=instances)
            return {"measurements": result.measurements()}
        if isinstance(pair, spec.InterferencePair):
            return {"proximity": proximity(instances, pair)}
        if isinstance(pair, inspection_model.Mechanism):
            return kinematics.inspect(instances, pair, proximity)
        if isinstance(pair, spec.ServicePath):
            from .service_path import travel
            envelope, report = travel(instances, pair, proximity)
            if path is not None:
                envelope.label = pair.name
                Result(envelope, {pair.id: envelope}, {}, {}).export(path, format)
            return report
        if isinstance(pair, inspection_model.MechanismPose):
            moved = kinematics.positioned(instances, pair.mechanism, pair.position)
            geometry = Result(bd.Compound(children=list(moved.values())), moved, {}, {})
            if path is not None:
                geometry.export(path, format, selectable=moved)
            return {"measurements": geometry.measurements()}
        if isinstance(pair, inspection_model.MotionPose):
            inspection = pair.motion
            moving = inspection.moving_path or (inspection.moving,)
            obstacle = inspection.obstacle_path or (inspection.obstacle,)
            moved = {key: _move_sample(body, inspection, pair.sample) if key[0] == inspection.moving else body
                     for key, body in leaf_paths.items()}
            if not (any(key[:len(moving)] == moving for key in moved) and any(key[:len(obstacle)] == obstacle for key in moved)):
                raise GeometryError("motion", "该装配修订缺少行程检查中的叶实例。")
            components = {}
            for key, body in moved.items():
                color = ((0.24, 0.63, 0.9) if key[:len(moving)] == moving else
                         (0.89, 0.28, 0.2) if key[:len(obstacle)] == obstacle else (0.48, 0.52, 0.56))
                body.color = bd.Color(*color)
                components["/".join(key)] = body
            geometry = Result(bd.Compound(children=list(components.values())), components, {}, {})
            if path is not None:
                geometry.export(path, format, selectable=components)
            return {"measurements": geometry.measurements()}
        if isinstance(pair, inspection_model.Motion):
            if leaf_paths is not None:
                for identifier, occurrence in ((pair.moving, pair.moving_path), (pair.obstacle, pair.obstacle_path)):
                    if occurrence:
                        if occurrence not in leaf_paths:
                            raise GeometryError(identifier, "行程检查的叶实例路径不可用。")
                        instances[identifier] = leaf_paths[occurrence]
            return motion(instances, pair)
        if isinstance(pair, inspection_model.Section):
            from .inspection import section

            selected = instances.get(pair.component) if pair.component else shape
            if selected is None:
                raise ValueError("该修订缺少所选剖切组件。")
            return section(selected, pair)
        output = Result(shape, instances, {}, {})
        if step_output:
            from .step_export import write

            if not write(path, document, label, definitions, *exported, routes=routed, manufacturing=manufacturing):
                raise GeometryError("assembly", "无法写入 STEP 装配结构。")
        elif path is not None:
            output.export(path, format, selectable=instances)
        quantities = work.quantities(quantities)
        bom = []
        for source,count in quantities.items():
            name,original = authored_definitions.get(source,definitions[source])
            row = {"project_id":str(source.project_id),"revision":source.revision,"name":name,"quantity":count}
            if origin := getattr(original,"catalog_origin",None):
                row["catalog_origin"] = origin.model_dump(mode="json")
                row["part_number"] = origin.part_number
            bom.append(row)
        def placements_of(solved):
            return {identifier: {"translation": pose.translation.tolist(),
                                 "rotation": pose.rotation.as_euler("xyz", degrees=True, suppress_warnings=True).tolist()}
                    for identifier, pose in solved.items()}
        placements = placements_of(poses)
        response = {"measurements": {**output.measurements(), "instance_count": sum(quantities.values()), "bom": bom,
                                     "placements": placements, "constraints": constraints}}
        if has_scenes:
            from .appearance import binding_map
            for scene in document.render_scenes:
                try:
                    binding_map(scene, local_shapes)
                except ValueError as error:
                    raise GeometryError(scene.id, str(error)) from error
        if document.reach_studies and pair is None and path is None:
            from .ergonomics import inspect as inspect_reach
            reports = {}
            for study in document.reach_studies:
                try:
                    reports[study.id] = inspect_reach(study, instances, poses)
                except (ValueError,RuntimeError) as error:
                    raise GeometryError(study.id,str(error)) from error
            response["measurements"]["reach_studies"] = reports
        if has_deliveries:
            from .supplier_delivery import generate
            reports={}
            for release in document.supplier_releases:
                try:
                    reports[release.id]=generate(release,document,definitions,exported)
                except (ValueError,RuntimeError) as error:
                    raise GeometryError(release.id,str(error)) from error
            response["measurements"]["supplier_releases"] = reports
        if document.service_paths and path is None:
            from .service_path import travel
            response["measurements"]["service_paths"] = {
                entry.id: travel(instances, entry, proximity)[1] for entry in document.service_paths
            }
        if work.drilling:
            response["measurements"]["drilling"] = work.drilling
        if work.external_drives:
            response["measurements"]["external_drives"] = work.external_drives
        if work.driven_paths:
            response["measurements"]["subassembly_bom"] = work.subassembly_bom
            response["measurements"]["driven_placements"] = {
                path: placements_of(exported[1][source]) for path, source in work.driven_paths.items()
            }
        if tolerances:
            response["measurements"]["tolerance_stacks"] = tolerances
        if routes:
            response["measurements"]["routes"] = routes
        if circuits:
            response["measurements"]["harness_circuits"] = circuits
        if schematics:
            response["measurements"]["schematics"] = schematics
        if manufacturing and None in manufacturing:
            response["measurements"]["manufacturing_marks"] = [item.report(work.origins) for item in manufacturing[None]]
        if drag is not None:
            candidate = authored.model_copy(update={"instances": [
                item if item.fixed else item.model_copy(update={
                    "translation": tuple(placements[item.id]["translation"]), "rotation": tuple(placements[item.id]["rotation"]),
                }) for item in authored.instances
            ]})
            solved = placements[drag.instance]["translation"]
            if work.drilling:
                response = evaluate(candidate, authored_definitions, assets, path, format, label=label)
                if "error" in response:
                    return response
            response.update(document=candidate.model_dump(mode="json"), drag={"requested": drag.translation, "solved": solved,
                                                                              "distance_mm": dist(drag.translation, solved)})
        return response
    except (GeometryError, RuntimeError, ValueError) as error:
        return {"error": {"feature": getattr(error, "feature", "assembly"), "message": str(error)}}


def explode(instances, request):
    if len(instances) < 2:
        raise ValueError("爆炸视图需要至少两个组件。")
    direction = getattr(bd.Axis, request.axis).direction
    coordinate = "XYZ".index(request.axis)
    bounds = {key: shape.bounding_box() for key, shape in instances.items()}
    order = sorted(instances, key=lambda key: (tuple(bounds[key].center())[coordinate], key))
    children = {}
    cursor = None
    for identifier in order:
        box = bounds[identifier]
        start, end = tuple(box.min)[coordinate], tuple(box.max)[coordinate]
        shift = 0 if cursor is None else max(0, cursor + request.spacing - start)
        children[identifier] = instances[identifier].translate(direction * shift)
        cursor = end + shift
    return bd.Compound(children=list(children.values())), children


def proximity(instances: dict[str, bd.Shape], pair: spec.InterferencePair) -> dict:
    if pair.first not in instances or pair.second not in instances:
        raise ValueError("请在当前装配中选取两个不同的组件。")
    left, right = instances[pair.first], instances[pair.second]
    common = left.intersect(right)
    regions = common if isinstance(common, list) else [common] if common else []
    intersection = [solid for region in regions for solid in region.solids()]
    overlap = sum(solid.volume for solid in intersection)
    result = {"components": [pair.first, pair.second], "overlap_mm3": overlap}
    if overlap > 1e-8:
        bounds = bd.Compound(children=intersection).bounding_box()
        return {**result, "status": "interference", "gap_mm": 0,
                "points": [tuple(bounds.center())]}
    gap, first, second = left.distance_to_with_closest_points(right)
    return {**result, "status": "contact" if gap <= 1e-6 else "clearance",
            "gap_mm": gap, "points": [tuple(first), tuple(second)]}


def _sample_position(request, index):
    return request.start + (request.stop - request.start) * index / (request.samples - 1)


def _move_sample(shape, request, index):
    value = _sample_position(request, index)
    direction = getattr(bd.Axis, request.axis).direction
    return (shape.rotate(bd.Axis(request.origin, direction), value) if request.joint == "revolute" else
            shape.translate(direction * value))


def motion(instances, request):
    moving = instances.get(request.moving)
    obstacle = instances.get(request.obstacle)
    if moving is None or obstacle is None or not moving.solids() or not obstacle.solids():
        raise ValueError("行程检查需要两个有效实体组件。")
    pair = spec.InterferencePair(first=request.moving, second=request.obstacle)
    samples = []
    for index in range(request.samples):
        close = proximity({request.moving: _move_sample(moving, request, index), request.obstacle: obstacle}, pair)
        samples.append({**close, "position": _sample_position(request, index)})
    collision = next((sample for sample in samples if sample["status"] == "interference"), None)
    minimum = min(samples, key=lambda sample: sample["gap_mm"])
    return {"joint": request.joint, "axis": request.axis, "unit": "deg" if request.joint == "revolute" else "mm",
            "samples": samples, "first_collision": collision, "minimum": minimum,
            "request": request.model_dump(mode="json"),
            "moving_path": list(request.moving_path or (request.moving,)),
            "obstacle_path": list(request.obstacle_path or (request.obstacle,))}
