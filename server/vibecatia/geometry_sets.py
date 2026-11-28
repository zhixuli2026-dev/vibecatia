"""Named hybrid geometry sets and dependency-preserving history edits."""

from collections import defaultdict, deque
from heapq import heapify, heappop, heappush
from typing import Annotated, Literal

from pydantic import Field

from . import model


class DefineSet(model.Record):
    kind: Literal["define_geometry_set"]
    id: model.Identifier
    name: model.PublicationName
    set_type: Literal["geometrical", "ordered"] = "geometrical"
    parent: model.Identifier | None = None


class MoveMember(model.Record):
    kind: Literal["move_geometry_member"]
    feature: model.Identifier
    destination: model.Identifier | None
    before: model.Identifier | None = None


Edit = Annotated[DefineSet | MoveMember, Field(discriminator="kind")]


class Preview(model.Record):
    document: model.Document
    edit: Edit


def ordered_features(features, groups):
    """Keep the existing history order whenever geometric and ordered-set constraints permit."""
    by_id = {g.id: g for g in groups}
    if len(by_id) != len(groups):
        raise ValueError("几何集 ID 重复。")
    positions = {f.id: n for n, f in enumerate(features)}
    edges = {f.id: set(model.references(f)) for f in features}
    assigned = set()
    for group in groups:
        ancestors = {group.id}
        parent = group.parent
        while parent is not None:
            if parent not in by_id:
                raise ValueError(f"几何集 {group.id} 的上级 {parent} 不存在。")
            if parent in ancestors:
                raise ValueError(f"几何集 {parent} 的层级出现循环。")
            ancestors.add(parent)
            parent = by_id[parent].parent
        for member in group.members:
            if member not in edges:
                raise ValueError(f"几何集 {group.id} 中的特征 {member} 不存在。")
            if member in assigned:
                raise ValueError(f"特征 {member} 重复归组。")
            assigned.add(member)
        if group.kind == "ordered":
            for first, second in zip(group.members, group.members[1:]):
                edges[second].add(first)
    children = defaultdict(list)
    ready = [positions[key] for key, deps in edges.items() if not deps]
    heapify(ready)
    for key, deps in edges.items():
        for dep in deps:
            if dep not in edges:
                raise ValueError(f"特征 {key} 的依赖 {dep} 不存在。")
            children[dep].append(key)
    result = []
    while ready:
        current = features[heappop(ready)]
        result.append(current)
        for child in children[current.id]:
            edges[child].remove(current.id)
            if not edges[child]:
                heappush(ready, positions[child])
    if len(result) != len(features):
        blocked = "、".join(key for key, deps in edges.items() if deps)
        raise ValueError(f"有序几何集与特征依赖形成循环，受阻特征为 {blocked}。")
    return result


def apply(features, groups, edit):
    indexed = {g.id: g for g in groups}
    if isinstance(edit, DefineSet):
        old = indexed.get(edit.id)
        indexed[edit.id] = model.GeometrySet(
            id=edit.id,
            name=edit.name,
            kind=edit.set_type,
            parent=edit.parent,
            members=old.members if old else [],
        )
    else:
        if edit.feature not in {f.id for f in features}:
            raise ValueError(f"特征 {edit.feature} 不存在。")
        if edit.destination is not None and edit.destination not in indexed:
            raise ValueError(f"目标几何集 {edit.destination} 不存在。")
        if edit.before is not None and (
            edit.destination is None
            or edit.before == edit.feature
            or edit.before not in indexed[edit.destination].members
        ):
            members = indexed[edit.destination].members if edit.destination else []
            anchors = "、".join(key for key in members if key != edit.feature)
            raise ValueError(f"将 {edit.feature} 移入 {edit.destination} 时，{edit.before} 不能作为插入位置。"
                             f"可选的前置位置为 {anchors or '无'}，留空会追加到末尾。")
        for group in groups:
            members = [key for key in group.members if key != edit.feature]
            if group.id == edit.destination:
                position = members.index(edit.before) if edit.before is not None else len(members)
                members.insert(position, edit.feature)
            if members != group.members:
                indexed[group.id] = group.model_copy(update={"members": members})
    updated = list(indexed.values())
    return ordered_features(features, updated), updated


def preview(document, edit):
    features, groups = apply(document.features, document.geometry_sets, edit)
    updated = model.Document.model_validate(
        {**document.model_dump(), "features": features, "geometry_sets": groups}
    )
    starting = (
        [edit.feature] if isinstance(edit, MoveMember) else next(g.members for g in groups if g.id == edit.id)
    )
    downstream = defaultdict(list)
    for feature in features:
        for source in model.references(feature):
            downstream[source].append(feature.id)
    pending = deque(starting)
    pending.extend(f.id for f, old in zip(features, document.features, strict=True) if f.id != old.id)
    affected = set()
    while pending:
        current = pending.popleft()
        if current not in affected:
            affected.add(current)
            pending.extend(downstream[current])

    def source(publication):
        return getattr(publication, "source", None) or getattr(
            getattr(publication, "reference", None), "source", None
        )

    return {
        "document": updated,
        "features": [f.id for f in features if f.id in affected],
        "publications": [name for name, pub in document.publications.items() if source(pub) in affected],
        "marks": [mark.id for mark in document.manufacturing_marks if mark.reference.source in affected],
    }
