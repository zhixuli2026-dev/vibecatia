"""Transform a published datum between two solved assembly occurrences."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import numpy as np
from pydantic import Field
from scipy.spatial.transform import Rotation

from . import assembly_model as assembly, model


Path = Annotated[tuple[model.Identifier, ...], Field(min_length=1, max_length=8)]


@dataclass(frozen=True)
class Pose:
    translation: np.ndarray
    rotation: Rotation

    def point(self, coordinates):
        return self.rotation.apply(coordinates) + self.translation

    def compose(self, local):
        return Pose(self.point(local.translation), self.rotation * local.rotation)


class Pair(model.Record):
    source: Path
    target: Path
    source_project_id: UUID
    source_revision: Annotated[int, Field(ge=1)]
    target_project_id: UUID


def catalogue(document, definitions, path=(), names=(), *, include_outputs=False):
    rows = []
    for instance in document.instances:
        chain, titles = (*path, instance.id), (*names, instance.name)
        source = instance.source
        if isinstance(source, assembly.PartSource):
            row = {"path": chain, "names": titles, "part": source.model_dump(mode="json")}
            if include_outputs:
                part = definitions[source][1]
                row.update(outputs=[key for key in part.outputs if key not in part.suppressed], parameters=list(part.parameters))
            rows.append(row)
        else:
            rows.extend(catalogue(definitions[source][1], definitions, chain, titles, include_outputs=include_outputs))
    return rows


def occurrences(identifier, revision, read, driven_placements=None, *, only=(), details=None):
    """Flatten pinned part occurrences with solved, composed transforms."""
    output = {}

    def visit(assembly_id, number, parent, path, names, ancestors):
        if assembly_id in ancestors or len(path) >= assembly.MAX_DEPTH:
            raise ValueError("无法解析装配上下文的层级或实例数量。")
        document, positions = read(assembly_id, number)
        if only and details is not None and any(path + target.path == only for hole in document.drilling for target in hole.targets):
            details["machined"] = True
        if driven_placements:
            positions = driven_placements.get("/".join(path), positions)
        for item in document.instances:
            current = (*path, item.id)
            if only and only[:len(current)] != current:
                continue
            if len(output) >= assembly.MAX_EXPANDED_INSTANCES:
                raise ValueError(f"装配上下文的零件实例数量超过 {assembly.MAX_EXPANDED_INSTANCES}。")
            value = positions.get(item.id)
            if value is None:
                raise ValueError(f"保存的装配位姿缺少实例 {item.id}。")
            pose = parent.compose(Pose(value["translation"], Rotation.from_euler("xyz", value["rotation"], degrees=True)))
            label = (*names, item.name)
            if isinstance(item.source, assembly.PartSource):
                output[current] = (label, item.source, pose)
                if only == current and details is not None:
                    details["color"] = item.color
            else:
                visit(item.source.assembly_id, item.source.revision, pose, current, label, (*ancestors, assembly_id))

    visit(identifier, revision, Pose(np.zeros(3), Rotation.identity()), (), (), ())
    return output


def relative(output, pair):
    left, right = output.get(pair.source), output.get(pair.target)
    if (left is None or right is None or left[1].project_id != pair.source_project_id
            or left[1].revision != pair.source_revision or right[1].project_id != pair.target_project_id
            or pair.source_project_id == pair.target_project_id):
        raise ValueError("所选装配实例与当前源修订或目标零件不匹配。")
    _, _, source = left
    _, _, target = right
    inverse = target.rotation.inv()
    translation = inverse.apply(source.translation - target.translation)
    rotation = (inverse * source.rotation).as_euler("xyz", degrees=True, suppress_warnings=True)
    return {"translation": translation.tolist(), "rotation": rotation.tolist()}
