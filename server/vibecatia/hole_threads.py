"""Semantic metric taps bound to the actual cylindrical wall of a pilot hole."""

from dataclasses import asdict, dataclass, replace
from math import pi

import build123d as bd


@dataclass(frozen=True)
class Tap:
    feature: str
    entry: tuple[float, float, float]
    normal: tuple[float, float, float]
    bore_diameter: float
    bore_depth: float | None
    entry_diameter: float
    seat_depth: float
    nominal_diameter: float
    pitch: float
    depth: float
    left_hand: bool

    def placed(self, point, direction):
        return replace(self, entry=tuple(point(self.entry)), normal=tuple(direction(self.normal)))

    def translate(self, shift):
        return replace(self, entry=tuple(bd.Vector(self.entry) + bd.Vector(shift)))

    def rotate(self, axis, angle):
        def rotate_direction(vector):
            return bd.Vector(vector).rotate(bd.Axis((0, 0, 0), axis.direction), angle)

        return self.placed(lambda point: axis.position + rotate_direction(bd.Vector(point) - axis.position), rotate_direction)

    def mirror(self, plane):
        def reflect(vector):
            vector = bd.Vector(vector)
            return vector - plane.z_dir * (2 * vector.dot(plane.z_dir))

        moved = self.placed(lambda point: plane.origin + reflect(bd.Vector(point) - plane.origin), reflect)
        return replace(moved, left_hand=not self.left_hand)

    def supported(self, shape):
        direction = bd.Vector(self.normal)
        center = bd.Vector(self.entry) - direction * self.seat_depth
        radius = self.bore_diameter / 2
        probe = bd.Solid.make_cylinder(radius, self.depth, bd.Plane(origin=center, z_dir=-direction))
        wall = probe.faces().filter_by(bd.GeomType.CYLINDER)[0]
        area = 0.0
        for face in shape.faces().filter_by(bd.GeomType.CYLINDER):
            axis = face.axis_of_rotation
            if abs(face.radius - radius) > 1e-6 or axis.direction.cross(direction).length > 1e-7:
                continue
            if (axis.position - center).cross(direction).length > 1e-6:
                continue
            if (face.position_at(0.5, 0.5) - center).dot(face.normal_at(0.5, 0.5)) >= 0:
                continue
            area += sum(piece.area for piece in face.intersect(wall) or ())
        return abs(area - wall.area) <= max(1e-7, 2 * pi * radius * self.depth * 1e-7)

    def callout(self):
        hand = " LH" if self.left_hand else ""
        return f"M{self.nominal_diameter:g}×{self.pitch:g}{hand} ↧{self.depth:g}"

    def report(self):
        return {**asdict(self), "callout": self.callout()}
