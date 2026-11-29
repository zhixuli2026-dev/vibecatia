"""Identify connected free-edge circuits by B-rep vertex identity and verify local caps."""

from collections import defaultdict
from copy import copy

import build123d as bd
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
from OCP.TopExp import TopExp


def free_boundaries(incidences):
    uses = defaultdict(list)
    for face, edge in incidences:
        uses[edge].append(face)
    return [(faces[0], edge) for edge, faces in uses.items()
            if len(faces) == 1 and not BRep_Tool.IsClosed_s(edge.wrapped, faces[0].wrapped)]


def _free(surface):
    return free_boundaries((face, edge) for face in surface.faces() for edge in face.edges() if edge.length > 1e-8)


def boundary_groups(free):
    """A periodic one-edge ring contributes two incidences at its single vertex."""
    vertices = []
    incident = defaultdict(list)
    for i, (_, edge) in enumerate(free):
        ends = tuple(bd.Vertex(v) for v in (TopExp.FirstVertex_s(edge.wrapped), TopExp.LastVertex_s(edge.wrapped))
                     if not v.IsNull())
        vertices.append(ends)
        for vertex in ends:
            incident[vertex].append(i)
    visited = set()
    groups = []
    for start in range(len(free)):
        if start in visited:
            continue
        group = []
        stack = [start]
        closed = True
        while stack:
            i = stack.pop()
            if i in visited:
                continue
            visited.add(i)
            group.append(i)
            ends = vertices[i]
            closed = closed and len(ends) == 2 and all(len(incident[v]) == 2 for v in ends)
            for v in ends:
                stack.extend(j for j in incident[v] if j not in visited)
        groups.append((sorted(group), closed))
    return groups


def opening_for_edge(surface, seed):
    free = _free(surface)
    for indices, closed in boundary_groups(free):
        if any(seed.is_same(free[i][1]) for i in indices):
            if not closed:
                raise ValueError("选中的开边在顶点处分支或中断，无法确定唯一闭环。")
            selected = set(indices)
            return [free[i] for i in indices], [edge for i, (_, edge) in enumerate(free) if i not in selected]
    raise ValueError("请选取需要修补的开口边，壳内共边和参数接缝不能确定开口。")


def affected_faces(surface, first):
    faces = list(surface.faces())
    uses = defaultdict(list)
    for face in faces:
        for edge in face.edges():
            uses[edge].append(face)
    group = {first}
    pending = [first]
    while pending:
        for edge in pending.pop().edges():
            for face in uses[edge]:
                if face not in group:
                    group.add(face)
                    pending.append(face)
    # Preserve the original TopoDS shells (including their orientation and shared edges)
    # of disconnected pieces. A neutral exchange file can also contain independent faces.
    others = []
    kept = set(group)
    for shell in surface.shells():
        members = set(shell.faces())
        if members.isdisjoint(group):
            others.append(shell)
            kept.update(members)
    others.extend(face for face in faces if face not in kept)
    return [face for face in faces if face in group], others


def resolve_opening_pick(result, reference, point, tolerance):
    from .topology import resolve_edge

    shape = result.features.get(reference.source)
    if shape is None:
        raise ValueError("当前修订中找不到开口所在曲面。")
    edge = resolve_edge(shape, reference)
    opening_for_edge(shape, edge)
    distance, snapped, _ = edge.distance_to_with_closest_points(bd.Vector(point))
    if distance > tolerance:
        raise ValueError("见证点与所引用的开口边不一致，请重新核对开口。")
    return {"reference": reference.model_dump(mode="json"), "point_on_edge": tuple(snapped)}


def verify_cap(surface, patch, boundary, tolerance):
    rim = bd.Compound(children=boundary)
    for face in surface.faces():
        overlap = BRepAlgoAPI_Common(face.wrapped, patch.wrapped)
        if not overlap.IsDone():
            raise ValueError("无法核对补片与原曲面的重合区域。")
        if any(f.area > max(1e-10, tolerance ** 2) for f in bd.Compound(overlap.Shape()).faces()):
            raise ValueError("补片覆盖了原有面，请选择缺失材料所在的开口。")
        section = BRepAlgoAPI_Section(face.wrapped, patch.wrapped)
        if not section.IsDone():
            raise ValueError("无法核对补片与原曲面的交线。")
        intersection = bd.Compound(section.Shape())
        samples = [v.center() for v in intersection.vertices()]
        samples.extend(edge.position_at(t) for edge in intersection.edges() for t in (0.25, 0.5, 0.75))
        if any(rim.distance_to(point) > tolerance for point in samples):
            raise ValueError("补片内部穿过原曲面，请检查开口与相邻面。")


def join_material(surfaces, sheet_members, tolerance):
    from .surface_quality import sewn_shell

    # Keep a previously sewn operand intact wherever possible. A cap stores the source shell
    # plus one new face. Two independently capped ends therefore share the original walls.
    parts = {name: sheet_members[name] if name in sheet_members else {name: shape.faces()}
             for name, shape in surfaces.items()}
    members = {}
    faces = []
    for name in sorted(surfaces, key=lambda key: len(parts[key]), reverse=True):
        material = parts[name]
        if members.keys().isdisjoint(material):
            faces.extend(surfaces[name].faces())
        else:
            for origin, region in material.items():
                if origin not in members:
                    faces.extend(region)
        members.update(material)
    for name in surfaces:
        if members.keys() == parts[name].keys():
            shells = surfaces[name].shells()
            if len(shells) == 1 and len(shells[0].faces()) == len(surfaces[name].faces()):
                return copy(shells[0]), members
    return sewn_shell(faces, tolerance), members


def verify_remaining(result, remaining, tolerance):
    current = [edge for _, edge in _free(result)]
    if len(current) == len(remaining):
        for edge in remaining:
            candidates = [i for i, other in enumerate(current) if abs(other.length - edge.length) <= tolerance
                          and all(other.distance_to(edge.position_at(t)) <= tolerance for t in (0, .25, .5, .75, 1))]
            if len(candidates) != 1:
                break
            current.pop(candidates[0])
        else:
            return
    raise ValueError("缝合后其他开边发生了变化，请检查修补容差。")
