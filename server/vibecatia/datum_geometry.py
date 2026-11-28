"""Build construction frames and use their exact transforms in model history."""

from math import radians

import build123d as bd
import numpy as np
from scipy.spatial.transform import Rotation

from . import model
from .parameters import ANGLE, SCALAR


def _get(datums, name):
    if name not in datums:
        raise ValueError(f"基准 {name} 须位于当前特征之前并可解析。")
    return datums[name]


def point(datums, value, dim):
    if not isinstance(value, model.DatumPointReference):
        return bd.Vector(tuple(map(dim, value)))
    kind, item = _get(datums, value.source)
    if kind == "datum_point":
        return item
    if kind == "coordinate_system":
        return item.origin
    raise ValueError(f"基准 {value.source} 缺少点坐标。")


def plane(datums, reference):
    kind, item = _get(datums, reference.source)
    if kind == "datum_plane":
        return item
    if kind == "coordinate_system":
        directions = {"XY": (item.x_dir, item.z_dir), "XZ": (item.x_dir, -item.y_dir), "YZ": (item.y_dir, item.x_dir)}
        x, z = directions[reference.plane]
        return bd.Plane(item.origin, x_dir=x, z_dir=z)
    raise ValueError(f"基准 {reference.source} 缺少可用平面。")


def axis(datums, definition, origin):
    if isinstance(definition, str):
        return bd.Axis(origin, getattr(bd.Axis, definition).direction)
    kind, item = _get(datums, definition.source)
    if kind == "datum_axis":
        return item
    if kind == "coordinate_system":
        return bd.Axis(item.origin, getattr(item, definition.axis.lower() + "_dir"))
    raise ValueError(f"基准 {definition.source} 缺少可用轴线。")


def placed_frame(reference):
    if reference.frame is None:
        raise ValueError(f"发布基准「{reference.publication}」缺少已验证的坐标。")
    rotation = Rotation.from_euler("xyz", reference.rotation, degrees=True)
    return tuple(rotation.apply(reference.frame.origin) + reference.translation), rotation


def build(feature, datums, dim, support_plane):
    if isinstance(feature, model.DatumPoint):
        if feature.link:
            origin, _ = placed_frame(feature.link)
            return bd.Vector(origin)
        return point(datums, feature.position, dim)
    if isinstance(feature, model.DatumAxis):
        if feature.link:
            origin, rotation = placed_frame(feature.link)
            return bd.Axis(origin, tuple(rotation.apply(feature.link.frame.direction)))
        start, end = (point(datums, value, dim) for value in (feature.start, feature.end))
        if (end - start).length < 1e-8:
            raise ValueError("轴线的两个基准点需要不同位置。")
        return bd.Axis(start, end - start)
    if isinstance(feature, model.CoordinateSystem):
        x, z = (bd.Vector(tuple(dim(entry, SCALAR) for entry in value))
                for value in (feature.x_direction, feature.z_direction))
        if min(x.length, z.length) < 1e-8 or x.cross(z).length < 1e-8:
            raise ValueError("坐标系需要有效且不共线的 X、Z 方向。")
        return bd.Plane(point(datums, feature.origin, dim), x_dir=x, z_dir=z)
    if feature.through:
        first, second, third = (point(datums, value, dim) for value in feature.through)
        x = second - first
        z = x.cross(third - first)
        if x.length < 1e-8 or z.length < 1e-8:
            raise ValueError("平面需要三个不共线的基准点。")
        basis = bd.Plane(first, x_dir=x, z_dir=z)
    else:
        basis = support_plane(feature.support) if feature.support else getattr(bd.Plane, feature.plane)
        if feature.origin is not None:
            basis = bd.Plane(point(datums, feature.origin, dim), x_dir=basis.x_dir, z_dir=basis.z_dir)
    angle = dim(feature.tilt, ANGLE)
    if abs(angle) > 1e-12:
        direction = basis.x_dir if feature.about == "X" else basis.y_dir
        rotation = Rotation.from_rotvec(np.asarray(tuple(direction)) * radians(angle))
        basis = bd.Plane(basis.origin, x_dir=tuple(rotation.apply(tuple(basis.x_dir))),
                         z_dir=tuple(rotation.apply(tuple(basis.z_dir))))
    return basis.offset(dim(feature.offset))


def frame(item):
    return {"origin": tuple(item.origin), "direction": tuple(item.z_dir), "x_direction": tuple(item.x_dir)}


def report(kind, item):
    if kind == "datum_axis":
        return {"kind": "axis", "origin": tuple(item.position), "direction": tuple(item.direction)}
    if kind == "datum_point":
        return {"kind": "point", "origin": tuple(item)}
    return {"kind": "system" if kind == "coordinate_system" else "plane", **frame(item)}


def publication(datums, item):
    kind, value = _get(datums, item.source)
    component = item.component
    if kind != "coordinate_system":
        if component is not None:
            raise ValueError("分量选择只用于坐标系。")
        return report(kind, value)
    if component == "origin":
        return {"kind": "point", "origin": tuple(value.origin)}
    if component in ("X", "Y", "Z"):
        return report("datum_axis", axis(datums, model.DatumAxisReference(kind="datum_axis", source=item.source, axis=component), (0, 0, 0)))
    reference = model.DatumPlaneReference(kind="datum_plane", source=item.source, plane=component or "XY")
    return {"kind": "plane", **frame(plane(datums, reference))}
