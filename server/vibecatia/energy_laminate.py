"""Guide-driven laminate cuts and continuous native overlap bands on a spline mold."""

from itertools import combinations, pairwise, product
from math import radians

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import Geom_OffsetSurface
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomAdaptor import GeomAdaptor_Curve
from OCP.TopAbs import TopAbs_REVERSED
from OCP.gp import gp_Pnt
from scipy.optimize import brentq

from . import energy_drape
from .laminate import EPS, PLY_COLORS, _domain_slice, _overlap, _position, _rectangle, _shared_edge, _transition
from .surface_editing import select_face


def _guide_points(guide, surface, domain):
    edges = guide.edges() if guide is not None else []
    if not edges:
        raise ValueError("能量铺放需要已有的导轨曲线。")
    result = []
    for edge in edges:
        for fraction in np.linspace(0, 1, 13):
            source = gp_Pnt(*tuple(edge.position_at(float(fraction))))
            projected = GeomAPI_ProjectPointOnSurf(source, surface, *domain, EPS)
            if not projected.NbPoints():
                raise ValueError("铺放导轨无法投影到所选模面。")
            result.append(np.asarray(_position(projected.NearestPoint())))
    if len(result) < 2 or np.linalg.norm(np.diff(result, axis=0), axis=1).max() < 1e-5:
        raise ValueError("导轨投影长度不足。")
    return np.array(result)


def _piece_bounds(limits, cuts):
    breakpoints = []
    for axis, offset in (("U", 0), ("V", 2)):
        start, end = limits[offset:offset+2]
        stations = sorted({cut.station for cut in cuts if cut.axis == axis and start + EPS < cut.station < end - EPS})
        breakpoints.append(list(pairwise([start, *stations, end])))
    return [first + second for first, second in product(*breakpoints)]


def _distance(surface, domain, axis, a, b, cross):
    start, end = domain[axis*2:axis*2+2]
    other_start, other_end = domain[(1-axis)*2:(1-axis)*2+2]
    value = other_start + cross * (other_end - other_start)
    curve = surface.VIso(value) if axis == 0 else surface.UIso(value)
    first, second = sorted((start + a * (end - start), start + b * (end - start)))
    return GCPnts_AbscissaPoint.Length_s(GeomAdaptor_Curve(curve), first, second, 1e-7)


def _band(surface, domain, source, receiver, joint, width):
    axis, seam, low, high = joint
    cross = (low + high) / 2
    offsets = []
    for zone in (source, receiver):
        outer = max(zone.bounds[axis*2:axis*2+2], key=lambda position: abs(position - seam))
        available = _distance(surface, domain, axis, seam, outer, cross)
        if available + EPS < width:
            raise ValueError("要求的搭接宽度超出相邻区域。")
        if abs(available - width) <= EPS:
            offsets.append(outer)
            continue
        lower, upper = sorted((seam, outer))
        offsets.append(brentq(lambda value: _distance(surface, domain, axis, seam, value, cross) - width,
                              lower, upper, xtol=1e-10))
    a, b = sorted(offsets)
    bounds = (a, b, low, high) if axis == 0 else (low, high, a, b)
    measured = [[_distance(surface, domain, axis, seam, end, station) for end in offsets]
                for station in np.linspace(low, high, 13)]
    return bounds, measured


def build(feature, source, guide, dim):
    face = select_face(source, feature.point)
    surface = BRep_Tool.Surface_s(face.wrapped)
    domain = BRepTools.UVBounds_s(face.wrapped)
    perimeter = _rectangle(surface, domain)
    if face.inner_wires() or abs(perimeter.area - face.area) > max(EPS, face.area * 1e-7):
        raise ValueError("能量铺放须选择边界沿模面参数线的区域。可沿参数线分割受孔环影响的面。")
    for first, second in combinations(feature.zones, 2):
        if _overlap(first.bounds, second.bounds):
            raise ValueError("基础铺层区域须按边界排布。请用搭接带连接两个区域。")
    choices = feature.energy_drape
    rail = _guide_points(guide, surface, domain)
    sign = (-1 if feature.inward else 1) * (-1 if face.wrapped.Orientation() == TopAbs_REVERSED else 1)
    solids, zones, overlaps = [], [], []
    report_zones = {}

    def piece(ply, identifier, bounds, depth, role, index):
        here = _domain_slice(domain, bounds)
        a, b, c, d = here
        thickness = dim(ply.thickness)
        if thickness <= EPS:
            raise ValueError(f"裁片 {identifier} 厚度须大于零。")
        middle_surface = Geom_OffsetSurface(surface, sign * (depth + thickness / 2))
        samples = np.array([[_position(middle_surface.Value(u, v)) for v in np.linspace(c, d, choices.samples)]
                            for u in np.linspace(a, b, choices.samples)])
        center = samples[choices.samples//2, choices.samples//2]
        directions = np.diff(rail, axis=0)
        distances = np.linalg.norm((rail[1:] + rail[:-1]) / 2 - center, axis=1)
        usable = np.linalg.norm(directions, axis=1) > 1e-6
        vector = directions[int(np.argmin(np.where(usable, distances, np.inf)))]
        data = energy_drape.solve(samples, vector, radians(ply.angle), choices)
        start = Geom_OffsetSurface(surface, sign * depth) if depth > EPS else surface
        patch = _rectangle(start, here)
        solid = bd.Solid.thicken(patch, sign * thickness)
        if len(solid.solids()) != 1 or not solid.is_valid:
            raise ValueError(f"裁片 {identifier} 无法生成有效厚度，请检查曲率和板厚。")
        solid.label = identifier
        solid.color = bd.Color(*PLY_COLORS[index % len(PLY_COLORS)])
        solids.append(solid)
        outline = np.asarray(data["outline_mm"])
        corner = outline.min(axis=0)
        width, height = np.ptp(outline, axis=0)
        data.update(outline_mm=(outline - corner).tolist(), flat_center_mm=(-corner).tolist(),
                    within_limits=data["converged"] and data["maximum_shear"]["value"] <= choices.lock_angle_deg and
                    data["maximum_yarn_strain"]["value"] <= choices.maximum_strain_percent and
                    data["wrinkle_amplitude"]["value"] < 0.01)
        item = {"id": identifier.split("/", 1)[1], "source_ply": ply.id, "role": role, "material": ply.material, "angle_deg": ply.angle,
                "thickness_mm": thickness, "width_mm": float(width), "height_mm": float(height), "bounds": bounds,
                "mass_kg": solid.volume * ply.density_kg_m3 * 1e-9, "drape": data}
        if feature.placement:
            from .ply_delivery import contact_path
            center_warp = min(data["fiber_samples"],key=lambda item:np.linalg.norm(item["point_mm"]-center))["warp"]
            item["contact_path"] = contact_path(start, here, ply.angle, feature.placement.chord_mm, center_warp)
        return item

    for zone in feature.zones:
        cuts = [cut for cut in choices.cuts if cut.zone == zone.id]
        depth, parts = 0., []
        for index, ply in enumerate(zone.plies):
            limits = _domain_slice(zone.bounds, ply.coverage)
            pieces = _piece_bounds(limits, cuts)
            for ordinal, bounds in enumerate(pieces, 1):
                label = ply.id if len(pieces) == 1 else f"{ply.id}-cut-{ordinal}"
                parts.append(piece(ply, f"{zone.id}/{label}", bounds, depth, "cut" if len(pieces) > 1 else "ply", index))
            depth += dim(ply.thickness)
        report = {"id": zone.id, "bounds": zone.bounds, "plies": parts, "thickness_mm": depth, "cuts": [cut.id for cut in cuts]}
        report_zones[zone.id] = (zone, report)
        zones.append(report)

    for lap in choices.laps:
        first, left = report_zones[lap.source_zone]
        second, right = report_zones[lap.receiving_zone]
        joint = _shared_edge(first.bounds, second.bounds, False)
        if joint is None or abs(left["thickness_mm"] - right["thickness_mm"]) > EPS:
            raise ValueError(f"搭接 {lap.id} 需要共边且顶层齐平的两个区域。")
        lap_surface = Geom_OffsetSurface(surface, sign * (left["thickness_mm"] + dim(first.plies[-1].thickness) / 2))
        bounds, widths = _band(lap_surface, domain, first, second, joint, lap.width_mm)
        if any(zone.plies[-1].coverage != (0, 1, 0, 1) for zone in (first, second)):
            raise ValueError(f"搭接 {lap.id} 须在两个区域的连续顶层上。")
        if any(_overlap(bounds, entry["bounds"]) for entry in overlaps):
            raise ValueError(f"搭接 {lap.id} 与另一搭接带交叉。")
        part = piece(first.plies[-1], f"lap/{lap.id}", bounds, left["thickness_mm"], "lap", len(solids))
        zones.append({"id": lap.id, "bounds": bounds, "plies": [part], "thickness_mm": part["thickness_mm"]})
        flattened = [value for pair in widths for value in pair]
        overlaps.append({"id": lap.id, "zones": [first.id, second.id], "bounds": bounds, "width_samples_mm": widths,
                         "target_each_side_mm": lap.width_mm, "minimum_width_mm": float(min(flattened)),
                         "maximum_width_mm": float(max(flattened)), "continuous_solid": True})

    transitions = []
    def at_boundary(zone, u, v):
        active = {}
        for item in zone["plies"]:
            a, b, c, d = item["bounds"]
            if a - EPS <= u <= b + EPS and c - EPS <= v <= d + EPS:
                active.setdefault(item["source_ply"], item)
        return {**zone, "plies": list(active.values()), "thickness_mm": sum(item["thickness_mm"] for item in active.values())}

    for (_, first), (_, second) in combinations(report_zones.values(), 2):
        if joint := _shared_edge(first["bounds"], second["bounds"], False):
            axis, seam, low, high = joint
            uv = (seam, (low+high)/2) if axis == 0 else ((low+high)/2, seam)
            u, _, v, _ = _domain_slice(domain, (uv[0], uv[0], uv[1], uv[1]))
            transitions.append(_transition(at_boundary(first, *uv), at_boundary(second, *uv),
                                           _position(surface.Value(u, v)), feature))
    failed = [{"zone": zone["id"], "ply": item["id"]} for zone in zones for item in zone["plies"] if not item["drape"]["within_limits"]]
    report = {"support": feature.surface, "zones": zones, "transitions": transitions, "overlaps": overlaps,
              "ply_count": len(solids), "mass_kg": sum(item["mass_kg"] for zone in zones for item in zone["plies"]),
              "drape": {"method": "orthotropic_energy", "guide": choices.guide, "guide_on_mold_mm": rail.tolist(),
                        "status": "exceeds_limits" if failed else "within_limits", "failed": failed,
                        "maximum_shear_deg": choices.lock_angle_deg, "maximum_strain_percent": choices.maximum_strain_percent}}
    return bd.Compound(children=solids), report
