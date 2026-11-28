"""Reusable local 2D components, their working plane and revision-bound DXF."""

from io import StringIO
from math import cos, radians, sin

import build123d as bd
import ezdxf

from .parameters import ANGLE


def build(feature, plane, dim):
    def xy(value):
        return [dim(v) for v in value]

    details = {}
    for item in feature.details:
        holes = {h.id: {"center": xy(h.center), "diameter": dim(h.diameter)} for h in item.holes}
        if any(h["diameter"] <= 0 for h in holes.values()):
            raise ValueError("布局定位孔的直径必须为正。")
        outline = [xy(pt) for pt in item.outline]
        if outline:
            wire = bd.Wire.make_polygon([(*p, 0) for p in outline], close=True)
            if not wire.is_valid or not bd.Face(wire).is_valid:
                raise ValueError("细部外框应为有效的闭合多边形。")
        details[item.id] = {"holes": holes, "outline": outline}
    shapes, instances = [], {}
    for item in feature.instances:
        origin = xy(item.origin)
        angle = dim(item.angle, ANGLE)
        c, s = cos(radians(angle)), sin(radians(angle))

        def place(pt):
            return [origin[0] + c * pt[0] - s * pt[1], origin[1] + s * pt[0] + c * pt[1]]

        detail = details[item.detail]
        centers = {}
        for name, hole in detail["holes"].items():
            u, v = place(hole["center"])
            center = plane.from_local_coords(bd.Vector(u, v, 0))
            hole_plane = bd.Plane(origin=center, x_dir=plane.x_dir, z_dir=plane.z_dir)
            shapes.append(bd.Edge.make_circle(hole["diameter"] / 2, plane=hole_plane))
            centers[name] = {"uv": [u, v], "position_mm": tuple(center), "diameter_mm": hole["diameter"]}
        outline = [place(pt) for pt in detail["outline"]]
        if outline:
            shapes.append(
                bd.Wire.make_polygon([plane.from_local_coords(bd.Vector(*pt, 0)) for pt in outline], close=True)
            )
        instances[item.id] = {
            "detail": item.detail,
            "origin": origin,
            "angle_deg": angle,
            "holes": centers,
            "outline": outline,
        }
    frame = {
        "origin": tuple(plane.origin),
        "u": tuple(plane.x_dir),
        "v": tuple(plane.y_dir),
        "normal": tuple(plane.z_dir),
    }
    return bd.Compound(children=shapes), {"frame": frame, "details": details, "instances": instances}


def drawing(view, project, revision, feature):
    doc = ezdxf.new("R2013", setup=True)
    doc.units = 4
    for name in ("LOCATORS", "OUTLINES", "DETAILS", "DIMENSIONS"):
        doc.layers.new(name)
    doc.appids.new("VIBECATIA")
    model = doc.modelspace()

    def identify(entity, *names):
        entity.set_xdata(
            "VIBECATIA",
            [(1000, str(project)), (1071, revision), (1000, feature), *((1000, name) for name in names)],
        )

    for name, item in view["details"].items():
        # Symbol names in the neutral file are case insensitive. The prefix keeps native IDs distinct.
        block = doc.blocks.new("DETAIL_" + name.encode("utf-8").hex())
        for hole, data in item["holes"].items():
            circle = block.add_circle(data["center"], data["diameter"] / 2, dxfattribs={"layer": "LOCATORS"})
            identify(circle, name, hole)
        if item["outline"]:
            outline = block.add_lwpolyline(item["outline"], close=True, dxfattribs={"layer": "OUTLINES"})
            identify(outline, name)
    for name, item in view["instances"].items():
        u, v = item["origin"]
        ref = model.add_blockref(
            "DETAIL_" + item["detail"].encode("utf-8").hex(),
            (u, v),
            dxfattribs={"rotation": item["angle_deg"], "layer": "DETAILS"},
        )
        identify(ref, name, item["detail"])
        for axis, offset, direction in ((0, (0, v - 5), 0), (1, (u - 5, 0), 90)):
            if abs(item["origin"][axis]) < 1e-8:
                continue
            dim = model.add_linear_dim(
                base=offset, p1=(0, 0), p2=(u, v), angle=direction, dxfattribs={"layer": "DIMENSIONS"}
            )
            dim.render()
            identify(dim.dimension, name, "uv"[axis])
    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
