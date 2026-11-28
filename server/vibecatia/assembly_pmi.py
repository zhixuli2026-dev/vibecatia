"""Resolve functional marks against the exact leaf occurrences of an assembly."""

from dataclasses import dataclass

import build123d as bd
import numpy as np

from . import assembly_model as spec, pmi, topology
from .geometry import GeometryError


@dataclass
class Target:
    part: spec.PartSource
    path: tuple[str, ...]
    entity: bd.Shape
    world_point: tuple[float, float, float]
    world_normal: np.ndarray | None

    def report(self, origins=None):
        source = (origins or {}).get(self.part, self.part)
        return {"position_mm": self.world_point, "path": self.path, "part": source.model_dump(mode="json")}


@dataclass
class Mark(Target):
    details: dict
    other_targets: tuple[Target, ...] = ()

    def report(self, origins=None):
        result = {**self.details, **super().report(origins)}
        if self.other_targets:
            result["other_targets"] = [target.report(origins) for target in self.other_targets]
        return result


def occurrence(document, definitions, positions, root, path):
    poses = []
    for index, identifier in enumerate(path):
        instance = next((item for item in document.instances if item.id == identifier), None)
        if instance is None:
            break
        poses.append(positions[root][identifier])
        source = instance.source
        last = index == len(path) - 1
        if isinstance(source, spec.PartSource) and last:
            return source, poses
        if isinstance(source, spec.AssemblySource) and not last:
            root, document = source, definitions[source][1]
        else:
            break
    raise ValueError("无法在当前总装找到该零件实例路径。")


def pick(document, definitions, parts, positions, request, origins=None):
    part, poses = occurrence(document, definitions, positions, None, request.path)
    point, normal = np.asarray(request.point), np.asarray(request.normal)
    for pose in poses:
        inverse = pose.rotation.inv()
        point = inverse.apply(point - pose.translation)
        normal = inverse.apply(normal)
    outputs = parts[part].pickable_outputs(None)
    selected = (topology.select_face(outputs, point, normal) if request.kind == "face"
                else topology.select_edge(outputs, point, request.tolerance, circular_rim=True))
    source = (origins or {}).get(part, part)
    return {"path": request.path, "part": source.model_dump(mode="json"), "geometry": selected["reference"]}


def _bound_target(mark, binding, document, definitions, parts, positions, root, origins):
    part, poses = occurrence(document, definitions, positions, root, binding.path)
    if (origins or {}).get(part, part) != binding.part:
        raise ValueError(f"{'/'.join(binding.path)} 的实例已换用其他零件或修订，请重新拾取并绑定几何。")
    reference = binding.geometry
    source = next((shape for _, shape in parts[part].pickable_outputs(reference.source)), None)
    if source is None:
        raise ValueError("该绑定引用的特征不再是成品几何。")
    if mark.kind == "datum" and isinstance(binding, spec.AssemblyEdgeReference):
        rim = topology.resolve_edge(source, reference)
        entity = pmi.cylindrical_face(source, rim)
        details = {"id": mark.id, "kind": "datum", "letter": mark.letter, "source": reference.source,
                   "value_mm": None, "position_mm": tuple(rim.position_at(0.25)), "datum_geometry": "cylinder"}
    else:
        entity, details = pmi.resolve_target(mark, reference, source)
    normal = np.asarray(tuple(entity.normal_at())) if entity.geom_type == bd.GeomType.PLANE else None
    point = details["position_mm"]
    for pose in reversed(poses):
        point = pose.rotation.apply(point) + pose.translation
        if normal is not None:
            normal = pose.rotation.apply(normal)
    return Target(part, binding.path, entity, tuple(map(float, point)), normal), details


def resolve(document, definitions, parts, positions, root=None, origins=None):
    letters = {item.id: item.letter for item in document.manufacturing_marks if item.kind == "datum"}
    datums = {}
    resolved = []

    def terms(frame):
        return [{"id": identifier, "letter": letters[identifier], **(
            {"boundary": frame.datum_boundaries[identifier]} if identifier in frame.datum_boundaries else {})}
            for identifier in frame.datums]

    for mark in document.manufacturing_marks:
        binding = mark.reference
        path = binding.path
        try:
            primary, details = _bound_target(mark, binding, document, definitions, parts, positions, root, origins)
            targets = [primary]
            for extra in getattr(mark, "other_targets", ()):
                target, _ = _bound_target(mark, extra, document, definitions, parts, positions, root, origins)
                if any(target.path == item.path and target.entity.is_same(item.entity) for item in targets):
                    raise ValueError("同一标注中的各几何目标须不同。")
                targets.append(target)
            if mark.kind == "datum":
                for target in targets:
                    selected = datums.setdefault(target.path, [])
                    if any(face.is_same(target.entity) for face in selected):
                        raise ValueError("同一实例中的基准字母须对应不同的面。")
                    selected.append(target.entity)
                for target in targets[1:]:
                    if (primary.world_normal is None or target.world_normal is None
                            or abs(float(primary.world_normal @ target.world_normal)) < 1 - 1e-9
                            or abs(float((np.asarray(target.world_point) - primary.world_point) @ primary.world_normal)) > 1e-5):
                        raise ValueError("组成同一基准的各几何面在总装中须共面。")
            if isinstance(mark, (spec.AssemblyPosition, spec.AssemblyOrientation)):
                details["datums"] = terms(mark)
            if isinstance(mark, spec.AssemblyPosition) and mark.refinements:
                details["refinements"] = [{"value_mm": row.value_mm, "material": row.material, "datums": terms(row)}
                                          for row in mark.refinements]
        except (KeyError, RuntimeError, ValueError) as error:
            raise GeometryError(mark.id, f"总装标注 {mark.id} · {'/'.join(path)} · {error}") from error
        resolved.append(Mark(primary.part, primary.path, primary.entity, primary.world_point, primary.world_normal, details, tuple(targets[1:])))
    return resolved
