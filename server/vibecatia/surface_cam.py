"""Ball-end roughing and finishing for accessible native curved floors."""

from dataclasses import dataclass
from math import ceil

import build123d as bd
import numpy as np
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from scipy.optimize import brentq

from .machine5axis import EPS, Pose, axis
from .surface_editing import select_face


class Levels:
    def __init__(self, geometry, bottom, top):
        self.rays = IntCurvesFace_ShapeIntersector()
        self.rays.Load(geometry.wrapped, EPS)
        self.floor, self.ceiling = bottom, top

    def intersections(self, x, y):
        line = gp_Lin(gp_Pnt(float(x), float(y), self.floor), gp_Dir(0, 0, 1))
        self.rays.Perform(line, -EPS, self.ceiling - self.floor + EPS)
        if not self.rays.IsDone():
            raise ValueError("无法读取成品的竖向切削截面。")
        return tuple(sorted({round(self.rays.Pnt(index).Z(), 9) for index in range(1, self.rays.NbPnt() + 1)}))

    def height(self, x, y):
        values = self.intersections(x, y)
        return values[-1] if values else None


def _safe_tip(target, x, y, z, upper, radius, clearance):
    def gap(center):
        spine = bd.Edge.make_line((x, y, center), (x, y, upper + radius + 1))
        return spine.distance_to(target) - radius - clearance

    bottom, top = z + radius, upper + radius
    if gap(bottom) >= 0:
        return z
    return brentq(gap, bottom, top, xtol=2e-7) - radius


def _safe_segment(target, first, last, upper, radius):
    x, y, z = first
    u, v, w = last
    sides = bd.Wire.make_polygon(((x, y, z + radius), (u, v, w + radius),
                                  (u, v, upper), (x, y, upper)), close=True)
    return bd.Face(sides).distance_to(target) + EPS >= radius


def _tracks(lines, step, predicate):
    for line in lines:
        current = []
        for point in line:
            if point is None or (current and (abs(point[0] - current[-1][0]) > step * 1.6 or
                                              not predicate(current[-1], point))):
                if current:
                    yield current
                current = []
            if point is not None:
                current.append(point)
        if current:
            yield current


def grooves(operation, target, tool, top, safe, grid_size):
    floor = select_face(target, operation.support_point)
    extent = floor.bounding_box()
    width, height = extent.size.X, extent.size.Y
    radius = tool.diameter_mm / 2
    nx, ny = max(1, ceil(width / operation.step_over_mm)), max(1, ceil(height / operation.step_over_mm))
    if nx * ny > 10000 or width <= EPS or height <= EPS:
        raise ValueError("型面铺刀网格过密或底面无法沿 Z 轴进入。")
    xs = extent.min.X + (np.arange(nx) + .5) * width / nx
    ys = extent.min.Y + (np.arange(ny) + .5) * height / ny
    ceiling = safe + tool.gauge_mm
    cutter = Levels(target, target.bounding_box().min.Z, ceiling)
    finish = Levels(floor, extent.min.Z, ceiling)
    finish_rows = []
    wall_clearance = max(operation.finishing_clearance_mm, 0.0005)
    for column, y in enumerate(ys):
        line = []
        for x in (xs if column % 2 == 0 else xs[::-1]):
            z = finish.height(x, y)
            highest = cutter.height(x, y) if z is not None else None
            if z is None or highest is None or abs(highest - z) > 1e-6 or z >= top - EPS:
                line.append(None)
                continue
            tool_z = _safe_tip(target, x, y, z, ceiling, radius, wall_clearance)
            line.append((float(x), float(y), float(tool_z)) if tool_z < top - max(0.001, grid_size/4) else None)
        finish_rows.append(line)
    baseline = [position[2] for line in finish_rows for position in line if position is not None]
    if not baseline:
        raise ValueError("刀具无法进入所选型面或岛间通道。")
    levels = ceil((top - min(baseline) - operation.roughing_allowance_mm) / operation.step_down_mm)
    if levels > 64:
        raise ValueError("曲面粗加工最多 64 道深度层。")

    def connected(first, last):
        return _safe_segment(target, first, last, ceiling + radius, radius)

    phases = []
    for level in range(1, levels + 1):
        depth = max(top - level * operation.step_down_mm, min(baseline) + operation.roughing_allowance_mm)
        rough = [[(point[0], point[1], depth) if point and point[2] + operation.roughing_allowance_mm <= depth + EPS else None
                  for point in line] for line in finish_rows]
        phases.extend(("rough", part) for part in _tracks(rough, operation.step_over_mm, connected))
    phases.extend(("finish", part) for part in _tracks(finish_rows, operation.step_over_mm, connected))
    return phases, floor.area


@dataclass
class StockGrid:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    cell: np.ndarray
    target: np.ndarray
    removed: np.ndarray

    @classmethod
    def make(cls, stock, target, resolution):
        origins, lengths = np.asarray(stock.origin), np.asarray(stock.size)
        counts = np.ceil(lengths / resolution).astype(int)
        if np.prod(counts) > 4500000:
            raise ValueError("毛坯仿真网格过密，请增大网格尺寸。")
        increments = lengths / counts
        x, y, z = (origin + (np.arange(count) + .5) * step for origin, count, step in zip(origins, counts, increments))
        rays = Levels(target, origins[2], origins[2] + lengths[2])
        classifier = BRepClass3d_SolidClassifier(target.solids()[0].wrapped)
        wanted = np.zeros(tuple(counts), dtype=bool)
        for i, u in enumerate(x):
            for j, v in enumerate(y):
                levels = rays.intersections(u, v)
                if len(levels) % 2:
                    for k, w in enumerate(z):
                        classifier.Perform(gp_Pnt(float(u), float(v), float(w)), EPS)
                        wanted[i, j, k] = classifier.State() == TopAbs_IN
                    continue
                for first, last in zip(levels[::2], levels[1::2]):
                    wanted[i, j, :] |= (first <= z) & (z <= last)
        return cls(x, y, z, increments, wanted, np.zeros(tuple(counts), dtype=bool))

    def cut(self, pose, tool):
        tip = np.asarray(pose.point)
        direction = axis(pose)
        radius = tool.diameter_mm / 2
        upper = tip + tool.gauge_mm * direction
        low, high = np.minimum(tip, upper) - radius, np.maximum(tip, upper) + radius
        indices = tuple(slice(np.searchsorted(grid, a, side="left"), np.searchsorted(grid, b, side="right"))
                        for grid, a, b in zip((self.x, self.y, self.z), low, high))
        if any(item.start >= item.stop for item in indices):
            return
        x, y, z = np.ix_(self.x[indices[0]], self.y[indices[1]], self.z[indices[2]])
        dx, dy, dz = x - tip[0], y - tip[1], z - tip[2]
        along = dx*direction[0] + dy*direction[1] + dz*direction[2]
        radial_sq = dx*dx + dy*dy + dz*dz - along*along
        sphere = radial_sq + (along - radius)**2 <= radius*radius
        shaft = (radial_sq <= radius*radius) & (along >= radius) & (along <= tool.gauge_mm)
        self.removed[indices] |= sphere | shaft

    def segment(self, first, last, tool):
        radius = tool.diameter_mm / 2
        segments = max(1, ceil((first.travel(last) + first.angle(last)*tool.gauge_mm) / min(self.cell.min()/2, radius/2)))
        if segments > 9000:
            raise ValueError("多轴切削移动跨距过长，请拆分刀姿。")
        for fraction in np.linspace(0, 1, segments + 1):
            self.cut(first.between(last, fraction), tool)

    def volumes(self):
        cell = float(np.prod(self.cell))
        return {"overcut_mm3": cell * int((self.target & self.removed).sum()),
                "removed_mm3": cell * int(self.removed.sum()), "grid_cell_mm": self.cell.tolist()}
