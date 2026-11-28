"""Fit a shared relief field to the original panels while preserving the support jets."""

from math import comb

import build123d as bd
import numpy as np
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from .surface_quality import SurfaceError


class OriginalPanels:
    def __init__(self, shapes, settings, axes, tolerance, guides):
        references = [shapes[source] for source in settings.sources]
        if any(not item.faces() or item.solids() for item in references):
            raise SurfaceError("原面参考需要两个以上的曲面或曲面壳。", guides)
        shape = bd.Compound(children=references)
        self.ray = IntCurvesFace_ShapeIntersector()
        self.ray.Load(shape.wrapped, max(1e-7, tolerance / 4))
        box = shape.bounding_box()
        self.limits = tuple(box.min)[axes[2]] - 1, tuple(box.max)[axes[2]] + 1
        self.axes = axes
        self.world_axes = np.argsort(axes)
        self.direction = gp_Dir(*(1 if axis == axes[2] else 0 for axis in range(3)))
        self.tolerance = tolerance
        self.guides = guides
        self.limit = settings.maximum_deviation

    def world(self, point):
        return tuple(float(point[axis]) for axis in self.world_axes)

    def heights(self, projected):
        heights = []
        for x, y in projected.reshape(-1, 2):
            origin = self.world((x, y, 0))
            self.ray.Perform(gp_Lin(gp_Pnt(*origin), self.direction), *self.limits)
            values = ([self.ray.WParameter(i) for i in range(1, 1 + self.ray.NbPnt())] if self.ray.IsDone() else [])
            if not values or max(values) - min(values) > self.tolerance:
                point = ", ".join(f"{value:.6g}" for value in origin)
                raise SurfaceError(f"原面在投影位置 ({point}) mm 缺失或有多层覆盖。请检查参考面。", self.guides)
            heights.append(sum(values) / len(values))
        return np.asarray(heights).reshape(projected.shape[:-1])

    def measure(self, surface):
        grid = np.linspace(0, 1, 21)
        points = np.asarray([[surface.Value(u, v).Coord() for v in grid] for u in grid])[..., list(self.axes)]
        originals = self.heights(points[..., :2])
        deviation = abs(points[..., 2] - originals)
        peak = np.unravel_index(np.argmax(deviation), deviation.shape)
        measured = float(deviation[peak])
        location = self.world(points[peak])
        if measured > self.limit + 1e-8:
            raise SurfaceError(f"联动调整在 ({', '.join(f'{value:.6g}' for value in location)}) mm 的"
                               f"曲面偏差 {measured:.6g} mm 超过 {self.limit:.6g} mm。", self.guides)
        return {"maximum_deviation_mm": measured, "maximum_at": location,
                "rms_deviation_mm": float(np.sqrt(np.mean(deviation**2))), "sample_count": int(deviation.size)}


def fit(samples, reference, levels, grid):
    def basis(low, high):
        exponent = low + high + 2
        maximum_at = (low + 1) / exponent
        scale = maximum_at**(low + 1) * (1 - maximum_at)**(high + 1)
        window = grid**(low + 1) * (1 - grid)**(high + 1) / scale
        return np.column_stack([window * comb(3, index) * grid**index * (1 - grid)**(3 - index)
                                for index in range(4)])

    u, v = basis(*levels[:2]), basis(*levels[2:])
    weights = np.einsum("ia,jb->ijab", u, v).reshape(len(grid)**2, 16)
    desired = (reference.heights(samples[..., :2]) - samples[..., 2]).ravel()
    coefficients = np.linalg.lstsq(np.vstack((weights, np.eye(16) * 1e-6)), np.r_[desired, np.zeros(16)], rcond=None)[0]
    samples[..., 2] += (weights @ coefficients).reshape(len(grid), len(grid))
    # Keep sufficient degree for the support jet windows after multiplying the cubic relief.
    degree = max(7, sum(levels[:2]) + 5, sum(levels[2:]) + 5)
    return degree if degree % 2 else degree + 1
