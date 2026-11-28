"""Continuous collision checks for translating tooling pairs in a shared stage."""

from itertools import combinations

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface


EPS = 1e-6


def _could_overlap(moving, obstacle, by):
    return all(max(p1, p1 + shift) >= q0 - EPS and min(p0, p0 + shift) <= q1 + EPS
               for p0, p1, q0, q1, shift in zip(moving.min, moving.max, obstacle.min, obstacle.max, by))


def _tangent_prism(face, direction):
    if face.geom_type == bd.GeomType.PLANE:
        return abs(face.normal_at().dot(direction)) <= 1e-12
    if face.geom_type == bd.GeomType.CYLINDER:
        axis = bd.Vector(BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction().Coord())
        return axis.cross(direction).length <= 1e-12
    return False


def _sweep(moving, obstacle, by, intersect):
    bounds = obstacle.bounding_box()
    if not _could_overlap(moving.bounding_box(), bounds, by):
        return "clear", None
    uncertain = False
    residue = 0.0
    for shape in (moving, moving.translate(by)):
        try:
            overlaps = intersect(shape, obstacle)
        except (RuntimeError, ValueError):
            uncertain = True
            continue
        total = sum(piece.volume for piece in overlaps)
        if total > EPS:
            return "interference", max(overlaps, key=lambda item: item.volume)
        residue = max(residue, total)
    if by.length == 0:
        return ("indeterminate" if uncertain else "clear"), None
    direction = by.normalized()
    # The swept closed solid is covered by its initial pose and the prisms of its boundary faces.
    # A face tangent to the translation sweeps a set of zero volume.
    for face in moving.faces():
        if not _could_overlap(face.bounding_box(), bounds, by) or _tangent_prism(face, direction):
            continue
        try:
            prism = bd.Solid.extrude(face, by)
            if not prism.is_valid or prism.volume <= 0:
                uncertain = True
                continue
            overlaps = intersect(prism, obstacle)
        except (RuntimeError, ValueError):
            uncertain = True
            continue
        total = sum(piece.volume for piece in overlaps)
        if total > EPS:
            return "interference", max(overlaps, key=lambda item: item.volume)
        residue += total
    return ("indeterminate" if uncertain or residue > EPS else "clear"), None


def continuous(shapes, motions, intersect):
    outcomes, checked = [], 0
    still = bd.Vector()
    for first, second in combinations(shapes, 2):
        if first not in motions and second not in motions:
            continue
        if first not in motions:
            first, second = second, first
        moving, obstacle = shapes[first], shapes[second]
        a, b = motions[first], motions.get(second, still)
        delta = a - b
        status, hit = _sweep(moving, obstacle, delta, intersect)
        checked += 1
        if status == "clear":
            continue
        low, high = 0.0, 1.0
        if hit is not None:
            for _ in range(9):
                middle = (low + high) / 2
                earlier, localized = _sweep(moving.translate(delta * low), obstacle, delta * (middle - low), intersect)
                if earlier == "indeterminate":
                    break
                if earlier == "clear":
                    low = middle
                else:
                    high, hit = middle, localized
        entry = {"moving": first, "obstacle": second, "progress": [low, high], "status": status}
        if hit is not None:
            middle = (low + high) / 2
            pose = moving.translate(a * middle)
            try:
                actual = max(intersect(pose, obstacle.translate(b * middle)), key=lambda item: item.volume, default=None)
            except (RuntimeError, ValueError):
                actual = None
            if actual is not None and actual.volume > EPS:
                entry["witness"] = {"progress": middle, "overlap_mm3": actual.volume, "point_mm": tuple(actual.center())}
        outcomes.append(entry)
    state = ("interference" if any(entry["status"] == "interference" for entry in outcomes)
             else "indeterminate" if outcomes else "continuous_clear")
    return {"status": state, "pairs_checked": checked, "intervals": outcomes}
