"""Measure exact face boundaries and construct checked, consistently oriented shells."""

from itertools import combinations, product
from math import acos, degrees, hypot, sqrt

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.gp import gp_Dir, gp_Pnt, gp_Vec
from scipy.optimize import minimize_scalar

from .surface_openings import boundary_groups, free_boundaries


class SurfaceError(ValueError):
    def __init__(self, message, edges):
        super().__init__(message)
        self.guide_lines = [_edge_points(edge) for edge in edges]


def _edge_points(edge):
    return [tuple(edge.position_at(index / 8)) for index in range(9)]


def _location(edge):
    return "(" + ", ".join(f"{item:.6g}" for item in edge.position_at(0.5)) + ") mm"


def sewn_shell(faces, tolerance):
    tool = BRepBuilderAPI_Sewing(tolerance, True, True, True, True)
    tool.SetMaxTolerance(tolerance)
    for face in faces:
        tool.Add(BRepBuilderAPI_Copy(face.wrapped, False, False).Shape())
    tool.Perform()
    if tool.NbMultipleEdges():
        edge = bd.Edge(tool.MultipleEdge(1))
        raise SurfaceError(f"缝合产生非流形边，位置 {_location(edge)}。请检查共边的面数量。", [edge])
    result = tool.SewedShape()
    if not result.IsNull():
        candidate = bd.Shape.cast(result)
        if isinstance(candidate, bd.Shell) and len(candidate.faces()) == len(faces) and candidate.is_valid:
            return candidate
    free = [edge for number in range(1, min(tool.NbFreeEdges(), 32) + 1)
            if (edge := bd.Edge(tool.FreeEdge(number))).length > 1e-8]
    nearest = None
    for first, second in combinations(free, 2):
        if first.length > second.length:
            first, second = second, first
        samples = _pair_samples(first, second, min(1, max(0.1, tolerance * 2)))
        if samples is not None:
            gap = max(entry[2] for entry in samples)
            if gap > tolerance and (nearest is None or gap < nearest[0]):
                nearest = gap, [first, second]
    if nearest:
        gap, edges = nearest
        raise SurfaceError(f"待缝合边的实测偏差 {gap:.6g} mm 超过缝合容差 {tolerance:.6g} mm，位置 {_location(edges[0])}。", edges)
    at = f"，开边位置 {_location(free[0])}" if free else ""
    raise SurfaceError(f"待缝合曲面的边界不连通或有重叠。缝合容差 {tolerance:.6g} mm{at}。", free[:12])


def close_shell(surface):
    shells, faces = surface.shells(), surface.faces()
    shell = shells[0] if len(shells) == 1 and len(shells[0].faces()) == len(faces) else None
    if shell is None and len(faces) == 1:
        shell = bd.Shell(faces[0])
    if shell is None or not BRep_Tool.IsClosed_s(shell.wrapped):
        free = _free_edges(_boundaries(surface))
        at = f"，开边位置 {_location(free[0])}" if free else ""
        raise SurfaceError(f"封闭曲面需要没有开边的连通壳{at}。", free[:12])
    solid = BRepBuilderAPI_MakeSolid(shell.wrapped).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError("封闭壳的面朝向不一致，无法生成实体。")
    result = bd.Solid(solid)
    if not result.is_valid or result.volume <= 1e-9:
        raise ValueError("封闭壳没有围出有效体积，请检查自交或重叠。")
    return result


def _boundaries(surface):
    return [(face, edge) for face in surface.faces() for edge in face.edges() if edge.length > 1e-8]


def _free_edges(boundaries):
    return [edge for _, edge in free_boundaries(boundaries)]


def _closest(edge, point):
    gap, _, partner = bd.Vertex(*tuple(point)).distance_to_with_closest_points(edge)
    return gap, partner


def boundary_length(edge):
    curve = edge.geom_adaptor()
    return GCPnts_AbscissaPoint.Length_s(curve, curve.FirstParameter(), curve.LastParameter(), 1e-10)


def _pair_samples(short, long, tolerance):
    # A short edge may cover only one interval of a longer edge. Verify the
    # complete shorter interval and retain its geometry for the overlay.
    ends = [short.position_at(portion) for portion in (0, 1)]
    if any(_closest(long, point)[0] > tolerance for point in ends):
        return None
    samples = []
    for index in range(17):
        fraction = index / 16
        point = short.position_at(fraction)
        gap, partner = _closest(long, point)
        if gap > tolerance:
            return None
        samples.append((point, partner, gap, fraction))
    if abs(boundary_length(short) - boundary_length(long)) <= tolerance * 2:
        if any(_closest(short, long.position_at(fraction))[0] > tolerance for fraction in (0, 0.25, 0.5, 0.75, 1)):
            return None
    return samples


def _curvature_form(geometry, point, tangent):
    projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*tuple(point)), geometry)
    if not projection.NbPoints():
        return None
    u, v = projection.LowerDistanceParameters()
    props = GeomLProp_SLProps(geometry, u, v, 2, 1e-9)
    if not props.IsNormalDefined() or not props.IsCurvatureDefined():
        return None
    normal = bd.Vector(props.Normal().XYZ())
    maximum, minimum = props.MaxCurvature(), props.MinCurvature()
    if props.IsUmbilic():
        return normal, (maximum, 0, minimum)
    direction = gp_Dir()
    props.CurvatureDirections(direction, gp_Dir())
    principal = bd.Vector(direction.XYZ())
    along = tangent - normal * tangent.dot(normal)
    if along.length <= 1e-9:
        return None
    along = along.normalized()
    across = normal.cross(along)
    u, v = along.dot(principal), across.dot(principal)
    return normal, (minimum + (maximum - minimum) * u * u, (maximum - minimum) * u * v,
                    minimum + (maximum - minimum) * v * v)


def _curvature_difference(first, second, point, partner, tangent):
    left = _curvature_form(first, point, tangent)
    right = _curvature_form(second, partner, tangent)
    if not left or not right:
        return None
    same_direction = left[0].dot(right[0]) >= 0
    # Reversing the normal also reverses the across-seam basis vector.
    signs = (1, 1, 1) if same_direction else (-1, 1, -1)
    a, b, c = (x - sign * y for x, y, sign in zip(left[1], right[1], signs))
    return abs(a + c) / 2 + hypot((a - c) / 2, b)


def _curvature_gradient(geometry, point, tangent):
    projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*tuple(point)), geometry)
    if not projection.NbPoints():
        return None
    u, v = projection.LowerDistanceParameters()
    derivatives = [gp_Vec() for _ in range(9)]
    try:
        geometry.D3(u, v, gp_Pnt(), *derivatives)
    except RuntimeError:
        return None
    du, dv, duu, dvv, duv, duuu, dvvv, duuv, duvv = (np.array((item.X(), item.Y(), item.Z())) for item in derivatives)
    normal = np.cross(du, dv)
    magnitude = np.linalg.norm(normal)
    if magnitude < 1e-14 * np.linalg.norm(du) * np.linalg.norm(dv) or not magnitude:
        return None
    normal /= magnitude
    along = np.array(tuple(tangent))
    along -= normal * (along @ normal)
    if np.linalg.norm(along) < 1e-9:
        return None
    along /= np.linalg.norm(along)
    frame = np.array((along, np.cross(normal, along)))
    local = np.linalg.inv(frame @ np.array((du, dv)).T)
    d2 = np.einsum("ai,bj,abd->ijd", local, local, ((duu, duv), (duv, dvv)))
    d3 = np.einsum("ai,bj,ck,abcd->ijkd", local, local, local,
                   (((duuu, duuv), (duuv, duvv)), ((duuv, duvv), (duvv, dvvv))))
    # Covariant derivative of the second fundamental form in an orthonormal tangent frame.
    curvature, connection = d2 @ normal, d2 @ frame.T
    adjustment = np.einsum("ijm,mk->ijk", connection, curvature)
    gradient = d3 @ normal - adjustment - adjustment.transpose(0, 2, 1) - adjustment.transpose(2, 0, 1)
    if not np.isfinite(gradient).all():
        return None
    return bd.Vector(tuple(normal)), (gradient[0, 0, 0], gradient[0, 0, 1], gradient[0, 1, 1], gradient[1, 1, 1])


def _gradient_difference(first, second, point, partner, tangent):
    left = _curvature_gradient(first, point, tangent)
    right = _curvature_gradient(second, partner, tangent)
    if left is None or right is None:
        return None
    signs = (1, 1, 1, 1) if left[0].dot(right[0]) >= 0 else (-1, 1, -1, 1)
    a, b, c, d = (x - sign * y for x, y, sign in zip(left[1], right[1], signs))
    return sqrt(a * a + 3 * (b * b + c * c) + d * d)


def _connection(first, second, request):
    left, short = first
    right, long = second
    if boundary_length(short) > boundary_length(long):
        left, short, right, long = right, long, left, short
    samples = _pair_samples(short, long, request.position_tolerance)
    if samples is None:
        return None
    if request.curvature_tolerance is not None:
        geometry = [BRep_Tool.Surface_s(face.wrapped) for face in (left, right)]
    matches = {fraction: (point, partner, gap) for point, partner, gap, fraction in samples}
    diagnostics = {}

    def check(fraction):
        if fraction in diagnostics:
            return diagnostics[fraction]
        if fraction in matches:
            point, partner, gap = matches[fraction]
        else:
            point = short.position_at(fraction)
            gap, partner = _closest(long, point)
        angle = curvature = gradient = None
        if 0 < fraction < 1:
            cosine = abs(left.normal_at(point).dot(right.normal_at(partner)))
            angle = degrees(acos(min(1.0, cosine)))
            if request.curvature_tolerance is not None:
                tangent = short.tangent_at(fraction)
                curvature = _curvature_difference(*geometry, point, partner, tangent)
            if request.curvature_gradient_tolerance is not None:
                gradient = _gradient_difference(*geometry, point, partner, tangent)
        diagnostics[fraction] = (tuple(point), gap, angle, curvature, gradient)
        return diagnostics[fraction]

    grid = [index / 32 for index in range(33)]
    measured = [check(fraction) for fraction in grid]
    tolerances = (request.position_tolerance, request.angle_tolerance, request.curvature_tolerance,
                  request.curvature_gradient_tolerance)
    peaks = []
    for metric, tolerance in enumerate(tolerances, 1):
        if tolerance is None:
            continue
        values = [item[metric] for item in measured]
        candidates = [index for index in range(1, len(grid) - 1) if all(
            value is not None for value in values[index - 1:index + 2]) and
            values[index] > max(values[index - 1], values[index + 1]) + tolerance * 1e-4]

        def objective(fraction):
            value = check(fraction)[metric]
            return -value if value is not None else 1.0

        for index in sorted(candidates, key=lambda candidate: values[candidate], reverse=True)[:3]:
            optimum = minimize_scalar(objective, bounds=(grid[index - 1], grid[index + 1]), method="bounded",
                                      options={"xatol": 1e-8, "maxiter": 24})
            peaks.append(check(optimum.x))

    def maximum(metric, *, open_edge=False):
        relevant = measured[1:-1] if open_edge else measured
        if any(row[metric] is None for row in relevant):
            return None, None
        return max((row[metric], row[0]) for row in [*relevant, *peaks] if row[metric] is not None)

    gap, gap_at = maximum(1)
    if gap > request.position_tolerance:
        return None
    angle, angle_at = maximum(2, open_edge=True)
    result = {"gap_mm": gap, "gap_at": gap_at, "angle_deg": angle, "angle_at": angle_at,
              "length_mm": boundary_length(short), "points": [row[0] for row in measured], "sample_count": len(diagnostics)}
    if request.curvature_tolerance is not None:
        curvature, at = maximum(3, open_edge=True)
        result.update(curvature_difference_per_mm=curvature, curvature_at=at)
    if request.curvature_gradient_tolerance is not None:
        gradient, at = maximum(4, open_edge=True)
        result.update(curvature_gradient_difference_per_mm2=gradient, curvature_gradient_at=at)
    return result


def continuity(shapes, request):
    first = shapes.get(request.first)
    second = shapes.get(request.second) if request.second else None
    if first is None or request.second and second is None:
        raise ValueError("连续性测量需要当前修订中存在的曲面特征。")
    surfaces = [first, second] if second is not None else [first]
    if any(not shape.faces() or second is not None and shape.solids() for shape in surfaces):
        raise ValueError("连续性测量需要曲面或曲面壳。")
    indexed = [_boundaries(shape) for shape in surfaces]
    limit = 64 if second is not None else 256
    if any(not items or len(items) > limit for items in indexed):
        raise ValueError(f"连续性测量每侧需要 1 到 {limit} 段有效边界。")
    if second is None:
        pairs = ((a, b) for a, b in combinations(indexed[0], 2) if not a[0].is_same(b[0]) and a[1].is_same(b[1]))
    else:
        pairs = product(*indexed)
    matched = []
    closest = None
    for a, b in pairs:
        separation = a[1].distance_to(b[1])
        closest = min(closest, separation) if closest is not None else separation
        if separation <= request.position_tolerance:
            result = _connection(a, b, request)
            if result is not None:
                matched.append(result)
    angle = max((item["angle_deg"] for item in matched), default=None)
    status = "disconnected" if angle is None else "g1" if angle <= request.angle_tolerance else "g0"
    report = {"status": status, "minimum_boundary_distance_mm": closest, "maximum_normal_angle_deg": angle,
              "boundaries": matched}
    if request.curvature_tolerance is not None:
        values = [item["curvature_difference_per_mm"] for item in matched]
        curvature = max(values) if values and all(value is not None for value in values) else None
        report["maximum_curvature_difference_per_mm"] = curvature
        if status == "g1" and curvature is not None and curvature <= request.curvature_tolerance:
            report["status"] = "g2"
    if request.curvature_gradient_tolerance is not None:
        values = [item["curvature_gradient_difference_per_mm2"] for item in matched]
        gradient = max(values) if values and all(value is not None for value in values) else None
        report["maximum_curvature_gradient_difference_per_mm2"] = gradient
        if report["status"] == "g2" and gradient is not None and gradient <= request.curvature_gradient_tolerance:
            report["status"] = "g3"
    if second is None:
        from .topology import edge_reference
        free = free_boundaries(indexed[0])
        report["open_boundaries"] = [
            {"length_mm": edge.length, "points": _edge_points(edge)} for _, edge in free
        ]
        report["openings"] = []
        for members, closed in boundary_groups(free):
            bounds = bd.Compound(children=[free[i][1] for i in members]).bounding_box()
            item = {"edges": members, "closed": closed, "length_mm": sum(free[i][1].length for i in members),
                    "center_mm": tuple((bounds.min + bounds.max) * 0.5)}
            if closed:
                for index in members:
                    try:
                        item["edge"] = edge_reference(request.first, first, free[index][1]).model_dump(mode="json")
                        item["seed_index"] = index
                        break
                    except ValueError:
                        continue
            report["openings"].append(item)
    return report
