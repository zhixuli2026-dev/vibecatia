"""Equal-area spherical ply patterns and the strain of their prescribed drape."""

from math import cos, degrees, sin

import build123d as bd
import numpy as np
from OCP.gp import gp_Pnt, gp_Vec


def _vector(point):
    return np.array(point.Coord())


def sector(surface, bounds, inner, outer):
    u0, u1, low, high = bounds
    placement = surface.Position()
    center = bd.Vector(placement.Location().Coord())
    axis = bd.Vector(placement.Direction().Coord())
    radial = (bd.Vector(surface.Value(u0 if placement.Direct() else u1, 0).Coord()) - center).normalized()

    def at(radius, angle):
        return center + radius * (cos(angle) * radial + sin(angle) * axis)

    mid = (low + high) / 2
    external = bd.Edge.make_three_point_arc(at(outer, low), at(outer, mid), at(outer, high))
    internal = bd.Edge.make_three_point_arc(at(inner, high), at(inner, mid), at(inner, low))
    profile = [external, bd.Edge.make_line(at(outer, high), at(inner, high)),
               internal, bd.Edge.make_line(at(inner, low), at(outer, low))]
    return bd.Solid.revolve(bd.Face(bd.Wire(profile)), degrees(u1 - u0), bd.Axis(center, axis))


class Projection:
    def __init__(self, surface, bounds, config):
        self.surface = surface
        self.bounds = np.array(bounds).reshape(2, 2)
        self.config = config
        self.center = _vector(surface.Position().Location())
        self.base_radius = surface.Radius()
        u, v = self.bounds[:, 0] + np.ptp(self.bounds, axis=1) * config.seed
        seed, tangential, across = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(float(u), float(v), seed, tangential, across)
        self.normal = (_vector(seed) - self.center) / self.base_radius
        du = _vector(tangential)
        if np.linalg.norm(du) <= 1e-8:
            raise ValueError("铺放起点需要避开球面极点。")
        self.primary = du / np.linalg.norm(du)
        self.cross = np.cross(self.normal, self.primary)
        if self.cross @ _vector(across) < 0:
            self.cross = -self.cross

    def project(self, u, v, radius):
        points = np.array([_vector(self.surface.Value(float(lon), float(lat))) for lon, lat in zip(u, v)])
        normals = (points - self.center) / self.base_radius
        cosine = normals @ self.normal
        if min(cosine) <= 1e-6:
            raise ValueError("球面裁片须位于铺放起点所在的同一半球内。")
        xy = radius * np.sqrt(2 / (1 + cosine))[:, None] * (normals @ np.column_stack((self.primary, self.cross)))
        return xy, normals

    def tangents(self, xy, radius):
        x, y = xy.T
        # Analytical Jacobian of the inverse Lambert azimuthal equal-area map.
        k = np.sqrt(1 - (x*x + y*y) / (4 * radius**2))
        tangent = x[:, None] * self.primary + y[:, None] * self.cross
        derivative_u = k[:, None] * self.primary - (x / (4 * radius**2 * k))[:, None] * tangent - (x / radius)[:, None] * self.normal
        derivative_v = k[:, None] * self.cross - (y / (4 * radius**2 * k))[:, None] * tangent - (y / radius)[:, None] * self.normal
        return derivative_u, derivative_v

    def ply(self, bounds, radius, angle):
        u0, u1, v0, v1 = bounds
        axis = np.linspace(u0, u1, self.config.samples)
        meridian = np.linspace(v0, v1, self.config.samples)
        u, v = np.meshgrid(axis, meridian, indexing="ij")
        xy, normals = self.project(u.ravel(), v.ravel(), radius)
        derivative_u, derivative_v = self.tangents(xy, radius)
        warp = cos(angle) * derivative_u + sin(angle) * derivative_v
        weft = -sin(angle) * derivative_u + cos(angle) * derivative_v
        warp_length = np.linalg.norm(warp, axis=1)
        weft_length = np.linalg.norm(weft, axis=1)
        cosine = np.sum(warp * weft, axis=1) / (warp_length * weft_length)
        shear = np.abs(np.degrees(np.arcsin(np.clip(cosine, -1, 1))))
        strains = np.maximum(np.abs(warp_length - 1), np.abs(weft_length - 1)) * 100
        start = cos(angle) * self.primary + sin(angle) * self.cross
        rotation = np.cross(self.normal, normals)
        transported = start + np.cross(rotation, start) + np.cross(rotation, np.cross(rotation, start)) / (
            1 + normals @ self.normal)[:, None]
        departure = warp / warp_length[:, None]
        fiber = np.degrees(np.arctan2(np.linalg.norm(np.cross(transported, departure), axis=1),
                                     np.sum(transported * departure, axis=1)))

        def peak(values):
            index = int(np.argmax(values))
            return {"value": float(values[index]), "point_mm": (self.center + radius * normals[index]).tolist(),
                    "uv": [float(u.ravel()[index]), float(v.ravel()[index])]}

        count = max(65, self.config.samples * 2 + 1)
        lu, lv = np.linspace(u0, u1, count), np.linspace(v0, v1, count)
        outline, _ = self.project(
            np.concatenate((lu, np.full(count - 1, u1), lu[-2::-1], np.full(count - 2, u0))),
            np.concatenate((np.full(count, v0), lv[1:], np.full(count - 1, v1), lv[-2:0:-1])), radius)
        offset = outline.min(axis=0)
        width, height = outline.max(axis=0) - offset
        center, _ = self.project([(u0 + u1) / 2], [(v0 + v1) / 2], radius)
        return {
            "method": "lambert_equal_area", "seed": self.config.seed, "samples": self.config.samples,
            "maximum_shear": peak(shear), "maximum_yarn_strain": peak(strains), "maximum_fiber_deviation": peak(fiber),
            "within_limits": float(shear.max()) <= self.config.maximum_shear_deg and
                             float(strains.max()) <= self.config.maximum_strain_percent,
            "width_mm": float(width), "height_mm": float(height), "outline_mm": (outline - offset).tolist(),
            "flat_center_mm": (center[0] - offset).tolist(),
        }
