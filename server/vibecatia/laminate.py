"""Zoned laminates with native ply solids and traceable cut patterns."""

from io import StringIO
from itertools import combinations
from math import cos, degrees, pi, radians, sin

import build123d as bd
import ezdxf
from ezdxf import units
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_CylindricalSurface, Geom_Plane, Geom_SphericalSurface
from OCP.gp import gp_Vec

from . import spherical_drape
from .surface_editing import select_face


EPS = 1e-7
PLY_COLORS = ((0.24, 0.4, 0.55), (0.48, 0.32, 0.24), (0.23, 0.47, 0.46), (0.55, 0.5, 0.3))


def _rectangle(surface, bounds):
    return bd.Face(BRepBuilderAPI_MakeFace(surface, *bounds, EPS).Face())


def _position(point):
    return point.X(), point.Y(), point.Z()


def _overlap(first, second):
    return min(first[1], second[1]) > max(first[0], second[0]) + EPS and min(first[3], second[3]) > max(first[2], second[2]) + EPS


def _shared_edge(first, second, periodic):
    for index in (0, 2):
        cross = 2 - index
        low, high = max(first[cross], second[cross]), min(first[cross + 1], second[cross + 1])
        if high - low <= EPS:
            continue
        for a, b in ((first[index + 1], second[index]), (second[index + 1], first[index])):
            if abs(a - b) <= EPS or index == 0 and periodic and abs(a - b - 1) <= EPS:
                return index // 2, b, low, high
    return None


def _transition(first, second, witness, limits):
    a, b = first["plies"], second["plies"]
    angle = max((abs((p["angle_deg"] - q["angle_deg"] + 90) % 180 - 90) for p, q in zip(a, b)), default=0)
    material_changes = sum(p["material"] != q["material"] for p, q in zip(a, b))
    drop = abs(first["thickness_mm"] - second["thickness_mm"])
    return {"zones": [first["id"], second["id"]], "ply_count_change": abs(len(a) - len(b)),
            "angle_step_deg": angle, "thickness_step_mm": drop, "material_changes": material_changes, "point_mm": witness,
            "within_limits": not material_changes and angle <= limits.angle_limit_deg + EPS and drop <= limits.drop_limit_mm + EPS}


def _domain_slice(parent, subsection):
    a, b, c, d = parent
    p, q, r, s = subsection
    return a + p * (b - a), a + q * (b - a), c + r * (d - c), c + s * (d - c)


def _contains(bounds, u, v, tolerance=0):
    return bounds[0] - tolerance <= u <= bounds[1] + tolerance and bounds[2] - tolerance <= v <= bounds[3] + tolerance


def _ply_drops(zone, at, spacing_mm, feature):
    plies = zone["plies"]
    if all(ply["coverage"] == (0, 1, 0, 1) for ply in plies):
        return []
    drops = []
    for axis in (0, 1):
        along, across = axis * 2, (1 - axis) * 2
        stations = sorted({zone["bounds"][along], zone["bounds"][along + 1],
                           *(ply["bounds"][along + offset] for ply in plies for offset in (0, 1))})
        lanes = sorted({ply["bounds"][across + offset] for ply in plies for offset in (0, 1)})
        for index, station in enumerate(stations[1:-1], 1):
            for low, high in zip(lanes, lanes[1:]):
                cross = (low + high) / 2
                delta = min(station - stations[index - 1], stations[index + 1] - station) / 3
                first = (station - delta, cross) if axis == 0 else (cross, station - delta)
                second = (station + delta, cross) if axis == 0 else (cross, station + delta)
                left = [ply for ply in plies if _contains(ply["bounds"], *first)]
                right = [ply for ply in plies if _contains(ply["bounds"], *second)]
                if left == right:
                    continue
                start, end = sum(ply["thickness_mm"] for ply in left), sum(ply["thickness_mm"] for ply in right)
                drops.append({"axis": "UV"[axis], "station": station, "span": [low, high],
                              "point_mm": at(station, cross) if axis == 0 else at(cross, station),
                              "ply_count_change": abs(len(left) - len(right)), "thickness_step_mm": abs(start - end)})
    for step in drops:
        distances = [spacing_mm(step, other) for other in drops
                     if other["axis"] == step["axis"] and abs(other["station"] - step["station"]) > EPS and
                     min(other["span"][1], step["span"][1]) - max(other["span"][0], step["span"][0]) > EPS]
        spacing = min(distances, default=None)
        step["spacing_mm"] = spacing
        step["within_limits"] = step["thickness_step_mm"] <= feature.drop_limit_mm + EPS and (
            spacing is None or spacing + EPS >= feature.minimum_drop_spacing_mm)
    return drops


def build(feature, source, dim, guide=None):
    if feature.energy_drape:
        from .energy_laminate import build as build_energy_laminate

        return build_energy_laminate(feature, source, guide, dim)
    face = select_face(source, feature.point)
    surface = BRep_Tool.Surface_s(face.wrapped)
    sphere = isinstance(surface, Geom_SphericalSurface)
    if not isinstance(surface, (Geom_Plane, Geom_CylindricalSurface, Geom_SphericalSurface)):
        raise ValueError("当前支持平面、圆柱和矩形球面铺层。")
    if sphere != (feature.spherical_drape is not None):
        raise ValueError("球面铺层须启用球面铺放。平面或圆柱面使用精确展开。")
    domain = BRepTools.UVBounds_s(face.wrapped)
    perimeter = _rectangle(surface, domain)
    if face.inner_wires() or abs(perimeter.area - face.area) > max(EPS, face.area * 1e-8):
        raise ValueError("铺层区域需要矩形参数域且没有孔环的支撑面。")
    for a, b in combinations(feature.zones, 2):
        if _overlap(a.bounds, b.bounds):
            raise ValueError(f"铺层区域 {a.id} 与 {b.id} 重叠。")
    u0, u1, v0, v1 = domain
    if sphere and (u1 - u0 > pi or min(v0 + pi / 2, pi / 2 - v1) <= EPS):
        raise ValueError("球面铺层须使用小于半圈且避开极点的支撑区域。")
    projection = spherical_drape.Projection(surface, domain, feature.spherical_drape) if sphere else None
    periodic = isinstance(surface, Geom_CylindricalSurface) and abs(u1 - u0 - 2 * pi) <= EPS
    sign = -1 if feature.inward else 1
    placement = surface.Position()
    normal = bd.Vector(_position(placement.Direction()))
    origin = bd.Vector(_position(placement.Location()))
    solids, zones = [], []
    u_scale = (u1 - u0) * (surface.Radius() if isinstance(surface, Geom_CylindricalSurface) else 1)

    def at(u, v):
        return _position(surface.Value(u0 + u * (u1 - u0), v0 + v * (v1 - v0)))

    def drop_spacing(step, other):
        axis = step["axis"]
        separation = abs(other["station"] - step["station"])
        if not sphere:
            return separation * (u_scale if axis == "U" else v1 - v0)
        if axis == "V":
            return separation * (v1 - v0) * surface.Radius()
        low, high = max(step["span"][0], other["span"][0]), min(step["span"][1], other["span"][1])
        metric = min(cos(v0 + normalized * (v1 - v0)) for normalized in (low, high))
        return separation * (u1 - u0) * surface.Radius() * metric

    for zone in feature.zones:
        depth, items = 0.0, []
        for index, ply in enumerate(zone.plies):
            fractions = _domain_slice(zone.bounds, ply.coverage)
            bounds = _domain_slice(domain, fractions)
            a, b, c, d = bounds
            thickness = dim(ply.thickness)
            if thickness <= EPS:
                raise ValueError(f"铺层 {zone.id}/{ply.id} 厚度须大于零。")
            drape = None
            height = d - c
            if sphere:
                radius = surface.Radius()
                first, second = sorted([radius + sign * depth, radius + sign * (depth + thickness)])
                if first <= EPS:
                    raise ValueError("向内铺层的总厚度超出支撑球面的半径。")
                solid = spherical_drape.sector(surface, bounds, first, second)
                drape = projection.ply(bounds, (first + second) / 2, radians(ply.angle))
                width, height = drape["width_mm"], drape["height_mm"]
            elif isinstance(surface, Geom_CylindricalSurface):
                radius = surface.Radius()
                first, second = sorted([radius + sign * depth, radius + sign * (depth + thickness)])
                if first <= EPS:
                    raise ValueError("向内铺层的总厚度超出支撑圆柱的半径。")
                foot = origin + normal * c
                radial = bd.Vector(_position(surface.Value(a if placement.Direct() else b, c))) - foot
                frame = bd.Plane(origin=foot, x_dir=radial, z_dir=normal)
                angle = min(360.0, degrees(b - a))
                outer = bd.Solid.make_cylinder(second, d - c, frame, angle)
                inner = bd.Solid.make_cylinder(first, d - c, frame, angle)
                solid = outer.cut(inner)
                width = (first + second) / 2 * (b - a)
            else:
                patch = _rectangle(surface, bounds).translate(normal * (sign * depth))
                solid = bd.Solid.extrude(patch, normal * (sign * thickness))
                width = b - a
            if not solid.is_valid or len(solid.solids()) != 1:
                raise ValueError(f"铺层 {zone.id}/{ply.id} 无法形成有效实体。")
            mass = (solid.volume if sphere else width * height * thickness) * ply.density_kg_m3 * 1e-9
            solid.label = f"{zone.id}/{ply.id}"
            solid.color = bd.Color(*PLY_COLORS[index % len(PLY_COLORS)])
            solids.append(solid)
            item = {"id": ply.id, "material": ply.material, "angle_deg": ply.angle,
                    "thickness_mm": thickness, "width_mm": width, "height_mm": height, "mass_kg": mass,
                    "coverage": ply.coverage, "bounds": fractions}
            if feature.placement:
                from .ply_delivery import contact_path
                fiber = None
                if sphere:
                    contact = Geom_SphericalSurface(placement, radius + sign*depth)
                    contact_radius = radius + sign*depth
                    center, _ = projection.project([(a+b)/2], [(c+d)/2], contact_radius)
                    du, dv = projection.tangents(center, contact_radius)
                    fiber = cos(radians(ply.angle))*du[0] + sin(radians(ply.angle))*dv[0]
                elif isinstance(surface, Geom_CylindricalSurface):
                    contact = Geom_CylindricalSurface(placement, radius + sign*depth)
                else:
                    contact = surface.Translated(gp_Vec(*tuple(normal*(sign*depth))))
                item["contact_path"] = contact_path(contact, bounds, ply.angle, feature.placement.chord_mm, fiber)
            if drape:
                item["drape"] = drape
            items.append(item)
            depth += thickness
        zoned = {"id": zone.id, "bounds": zone.bounds, "thickness_mm": depth, "plies": items}
        drops = _ply_drops(zoned, at, drop_spacing, feature)
        if drops:
            zoned["drops"] = drops
        zones.append(zoned)
    joints = []
    for first, second in combinations(zones, 2):
        shared = _shared_edge(first["bounds"], second["bounds"], periodic)
        if shared:
            axis, line, low, high = shared
            across = 2 * (1 - axis)
            stations = sorted({low, high, *(ply["bounds"][index] for zone in (first, second) for ply in zone["plies"]
                                           for index in (across, across + 1) if low < ply["bounds"][index] < high)})

            def boundary(zone, u, v):
                active = [ply for ply in zone["plies"] if _contains(ply["bounds"], u, v, EPS) or
                          periodic and abs(u) <= EPS and _contains(ply["bounds"], 1, v, EPS)]
                return {**zone, "plies": active, "thickness_mm": sum(ply["thickness_mm"] for ply in active)}

            for start, end in zip(stations, stations[1:]):
                mid = (start + end) / 2
                u, v = (line, mid) if axis == 0 else (mid, line)
                joints.append(_transition(boundary(first, u, v), boundary(second, u, v), at(u, v), feature))
    report = {"support": feature.surface, "zones": zones, "transitions": joints, "ply_count": len(solids),
              "mass_kg": sum(ply["mass_kg"] for zone in zones for ply in zone["plies"])}
    if sphere:
        failed = [{"zone": zone["id"], "ply": ply["id"]} for zone in zones for ply in zone["plies"]
                  if not ply["drape"]["within_limits"]]
        report["drape"] = {"status": "exceeds_limits" if failed else "within_limits", "failed": failed,
                           "maximum_shear_deg": feature.spherical_drape.maximum_shear_deg,
                           "maximum_strain_percent": feature.spherical_drape.maximum_strain_percent}
    return bd.Compound(children=solids), report


def flat_dxf(report):
    drawing = ezdxf.new("R2010")
    drawing.units = units.MM
    for layer in ("PLY_CUT", "FIBER"):
        drawing.layers.new(layer)
    drawing.appids.new("VIBECATIA")
    canvas = drawing.modelspace()
    origin = 0
    for zone in report["zones"]:
        for ply in zone["plies"]:
            width, height = ply["width_mm"], ply["height_mm"]
            drape = ply.get("drape")
            points = drape["outline_mm"] if drape else [(0, 0), (width, 0), (width, height), (0, height)]
            outline = canvas.add_lwpolyline([(origin + x, y) for x, y in points], close=True, dxfattribs={"layer": "PLY_CUT"})
            metadata = [(1000, zone["id"]), (1000, ply["id"]), (1000, ply["material"]),
                        (1040, ply["angle_deg"]), (1040, ply["thickness_mm"])]
            if ply.get("coverage", (0, 1, 0, 1)) not in [(0, 1, 0, 1), [0, 1, 0, 1]]:
                metadata.append((1000, "UV=" + ",".join(f"{value:.9g}" for value in ply["coverage"])))
            energy = drape and drape.get("method") == "orthotropic_energy"
            if energy:
                metadata.extend([(1000, "ORTHOTROPIC_ENERGY"), (1000, ply["role"]), (1000, ply["source_ply"]),
                                 (1040, drape["maximum_shear"]["value"]), (1040, drape["maximum_yarn_strain"]["value"]),
                                 (1040, drape["maximum_slip"]["value"]), (1040, drape["wrinkle_amplitude"]["value"])])
            elif drape:
                metadata.extend([(1000, "LAMBERT_EQUAL_AREA"), (1040, drape["seed"][0]), (1040, drape["seed"][1]),
                                 (1040, drape["maximum_shear"]["value"]), (1040, drape["maximum_yarn_strain"]["value"])])
            outline.set_xdata("VIBECATIA", metadata)
            angle = 0 if energy else radians(ply["angle_deg"])
            length = min(width, height) * 0.35
            dx, dy = length * cos(angle), length * sin(angle)
            local_x, cy = drape["flat_center_mm"] if drape else (width / 2, height / 2)
            cx = origin + local_x
            canvas.add_line((cx - dx, cy - dy), (cx + dx, cy + dy), dxfattribs={"layer": "FIBER"})
            origin += width + 5
    stream = StringIO()
    drawing.write(stream)
    return stream.getvalue().encode("utf-8")
