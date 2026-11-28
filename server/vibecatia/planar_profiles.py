"""Build planar faces from closed boundaries with optional nested openings."""

from itertools import combinations

import build123d as bd


def faces_from_wires(wires, tolerance=1e-6):
    if any(first.distance_to(second) <= tolerance for first, second in combinations(wires, 2)):
        raise ValueError("轮廓边界重合、相交或相切。")
    filled = [bd.Face(wire) for wire in wires]
    if not all(face.is_valid and face.area > tolerance**2 for face in filled):
        raise ValueError("存在自交或无面积的轮廓。")
    parents = [
        [other for other, face in enumerate(filled) if other != index and face.is_inside(wire.position_at(0), tolerance)]
        for index, wire in enumerate(wires)
    ]
    faces = []
    for index, depth in enumerate(map(len, parents)):
        if depth % 2 == 1:
            continue
        holes = [wire for wire, family in zip(wires, parents) if len(family) == depth + 1 and index in family]
        face = bd.Face(wires[index], holes)
        if face.normal_at().Z < 0:
            face = bd.Face(face.wrapped.Reversed())
        faces.append(face)
    return faces
