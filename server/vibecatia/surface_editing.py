"""Associative boundary selection, constrained patches, and surface repair."""

from itertools import product
from math import radians

import build123d as bd
import numpy as np
from OCP.Adaptor3d import Adaptor3d_CurveOnSurface
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepLib import BRepLib
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_C2, GeomAbs_G1
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.GeomAdaptor import GeomAdaptor_Curve, GeomAdaptor_Surface
from OCP.GeomPlate import GeomPlate_BuildPlateSurface, GeomPlate_CurveConstraint, GeomPlate_MakeApprox, GeomPlate_PointConstraint
from OCP.GeomProjLib import GeomProjLib
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
from scipy.interpolate import PchipInterpolator, make_interp_spline
from scipy.optimize import minimize_scalar
from scipy.spatial.transform import Rotation

from . import inspection_model, model, topology
from .surface_parameters import _spline_description, tensor_face
from .surface_openings import affected_faces, opening_for_edge, verify_cap, verify_remaining
from .surface_quality import _connection, _curvature_form, _curvature_gradient, boundary_length, sewn_shell


def select_face(shape, point):
    faces = shape.faces()
    if point is None:
        if len(faces) == 1:
            return faces[0]
        raise ValueError("该特征含多张面，请在目标面内部选一点。")
    candidates = [face for face in faces if face.distance_to(bd.Vector(point)) <= 0.025]
    if len(candidates) != 1:
        raise ValueError("选点未能唯一定位曲面，请在目标面内部重选。")
    return candidates[0]


def resolve_boundary(shape, boundary):
    if boundary.edge is not None:
        edges = [topology.resolve_edge(shape, boundary.edge)]
    elif boundary.side is not None:
        axis = "xyz".index(boundary.side[0])
        end = 1 if boundary.side.endswith("max") else 0
        box = shape.bounding_box()
        coordinate = tuple((box.min, box.max)[end])[axis]
        edges = [edge for edge in shape.edges() if edge.length > 1e-7 and all(
            abs(tuple(edge.position_at(i / 4))[axis] - coordinate) < 1e-5 for i in range(5)
        )]
        if len(edges) != 1:
            raise ValueError(f"{boundary.source} 的极值侧没有唯一整边，请直接拾取目标边。")
    elif shape.faces():
        face = select_face(shape, boundary.support_point)
        return [(edge, face) for edge in face.outer_wire().edges()]
    else:
        edges = shape.edges()
        if not edges:
            raise ValueError(f"{boundary.source} 没有可用的曲线边界。")
    pairs = []
    for edge in edges:
        candidates = [face for face in shape.faces() if any(edge.is_same(other) for other in face.edges())]
        support = select_face(bd.Compound(children=candidates), boundary.support_point) if candidates else None
        if boundary.continuity != "g0" and support is None:
            raise ValueError(f"{boundary.source} 的 {boundary.continuity.upper()} 条件需要支撑面。")
        pairs.append((edge, support))
    return pairs


def one_edge(shapes, boundary):
    pairs = resolve_boundary(shapes[boundary.source], boundary)
    if len(pairs) != 1:
        raise ValueError(f"{boundary.source} 需要指定一条可唯一定位的边。")
    return pairs[0]


def untrim(face):
    geometry = BRep_Tool.Surface_s(face.wrapped)
    bounds = geometry.Bounds()
    if any(abs(value) > 1e8 for value in bounds):
        bounds = BRepTools.UVBounds_s(face.wrapped)
    result = BRepBuilderAPI_MakeFace(geometry, *bounds, 1e-7)
    if not result.IsDone():
        raise ValueError("无法用底层曲面的参数范围恢复面。")
    restored = result.Face()
    restored.Orientation(face.wrapped.Orientation())
    return bd.Face(restored)


def simplify(surface):
    operation = ShapeUpgrade_UnifySameDomain(surface.wrapped, True, True, False)
    operation.SetSafeInputMode(True)
    operation.Build()
    result = bd.Shape.cast(operation.Shape())
    if abs(surface.area - result.area) > max(1e-6, surface.area * 1e-8):
        raise ValueError("合并同底层曲面时改变了实际面积。")
    return result


def short_edge_candidates(surface, limit):
    if not surface.faces() or surface.solids():
        raise ValueError("短边处理需要一张面或片体。")
    if limit <= 0:
        raise ValueError("短边长度必须大于零。")
    return [edge for edge in surface.edges() if 1e-8 < edge.length <= limit + 1e-9]


def inspect_short_edges(surface, request):
    candidates = sorted(short_edge_candidates(surface, request.maximum_length_mm),
                        key=lambda e: (e.length, tuple(e.position_at(.5))))
    page = []
    for edge in candidates[request.offset:request.offset + 25]:
        item = {"length_mm": edge.length, "point_mm": tuple(edge.position_at(.5))}
        try:
            item["reference"] = topology.edge_reference(request.surface, surface, edge).model_dump(mode="json")
        except ValueError:
            pass
        page.append(item)
    return {"total": len(candidates), "items": page}


def simplify_short_edges(surface, feature, limit):
    source_edges = list(surface.edges())
    candidates = short_edge_candidates(surface, limit)
    frozen = {topology.resolve_edge(surface, ref) for ref in feature.protected_edges}
    eligible = {v for edge in candidates for v in edge.vertices()}
    protected_vertices = {v for edge in frozen for v in edge.vertices()}
    operation = ShapeUpgrade_UnifySameDomain(surface.wrapped, True, False, False)
    operation.SetSafeInputMode(True)
    for vertex in surface.vertices():
        if vertex not in eligible or vertex in protected_vertices:
            operation.KeepShape(vertex.wrapped)
    operation.Build()
    result = bd.Shape.cast(operation.Shape())
    if (not result.is_valid or len(surface.faces()) != len(result.faces())
            or abs(surface.area - result.area) > max(1e-6, surface.area * 1e-8)):
        raise ValueError("短边处理改变了支撑面或面积。")
    edges = list(result.edges())
    if any(edge not in edges for edge in frozen):
        raise ValueError("冻结边未完整保留，请重新选择短边。")
    report = {"threshold_mm": limit, "original_edges": len(source_edges), "result_edges": len(edges),
              "protected_edges": len(frozen), "original_short_edges": len(candidates),
              "remaining_short_edges": sum(1e-8 < e.length <= limit + 1e-9 for e in edges)}
    return result, report


def fillet(shapes, feature, dim):
    surface = shapes[feature.boundary.source]
    if not isinstance(surface, bd.Shell):
        raise ValueError("曲面圆角需要已缝合的曲面壳。")
    if feature.boundary.edge is None and feature.boundary.side is None:
        raise ValueError("请拾取两张支撑面之间的公共边。")
    if feature.boundary.edge is not None:
        edge = topology.resolve_edge(surface, feature.boundary.edge)
    else:
        edge, _ = one_edge(shapes, feature.boundary)
    count = sum(any(edge.is_same(item) for item in face.edges()) for face in surface.faces())
    if count != 2:
        raise ValueError("曲面圆角必须同时连接两张相邻面。")
    start, end = dim(feature.radius), dim(feature.end_radius) if feature.end_radius is not None else None
    if start <= 0 or end is not None and end <= 0:
        raise ValueError("曲面圆角半径须大于零。")
    tool = BRepFilletAPI_MakeFillet(surface.wrapped)
    if end is None:
        tool.Add(start, edge.wrapped)
    else:
        tool.Add(start, end, edge.wrapped)
    tool.Build()
    if not tool.IsDone():
        raise ValueError("曲面圆角无法完成，请减小半径或检查相邻边。")
    return bd.Shape.cast(tool.Shape())


def corner(shell, feature, dim):
    if not isinstance(shell, bd.Shell):
        raise ValueError("三面角过渡需要已缝合的曲面壳。")
    point = bd.Vector(tuple(map(dim, feature.point)))
    vertices = [vertex for vertex in shell.vertices() if (vertex.center() - point).length <= 1e-5]
    if len(vertices) != 1:
        raise ValueError("请选择一个实际的共用角点。")
    edges = [edge for edge in shell.edges() if any(vertex.is_same(vertices[0]) for vertex in edge.vertices())]
    if len(edges) != 3:
        raise ValueError("所选角点必须恰好相接三条边。")
    faces = shell.faces()
    support = [{i for i, face in enumerate(faces) if any(edge.is_same(item) for item in face.edges())} for edge in edges]
    if any(len(pair) != 2 for pair in support) or len(set().union(*support)) != 3 or len(set(map(frozenset, support))) != 3:
        raise ValueError("三条接边必须分别连接三张支撑面。")
    radius = dim(feature.radius)
    if radius <= 0:
        raise ValueError("三面角过渡半径须大于零。")
    tool = BRepFilletAPI_MakeFillet(shell.wrapped)
    for edge in edges:
        tool.Add(radius, edge.wrapped)
    tool.Build()
    if not tool.IsDone():
        raise ValueError("三面角过渡无法完成，请减小半径或检查角点附近的几何。")
    return bd.Shape.cast(tool.Shape())


def _rigid_heal(face, fixed, moving, maximum_displacement):
    fractions = np.linspace(0, 1, 65)
    def samples(edge):
        return np.array([tuple(point) for point in edge.positions(fractions * edge.length, bd.PositionMode.LENGTH)])

    targets = list(map(samples, fixed))
    sources = list(map(samples, moving))
    original = np.concatenate(sources)
    origin = original.mean(axis=0)
    centered = original - origin
    dimensions = np.linalg.svd(centered, compute_uv=False)
    if dimensions[1] < max(dimensions[0] * 1e-10, 1e-9):
        raise ValueError("两组修复边需要确定唯一转动。请选择两条不同且不共线的边。")
    box = face.bounding_box()
    corners = np.array(list(product(*zip(box.min, box.max))))
    solutions = []
    for reverse_first, reverse_second in product((False, True), repeat=2):
        desired = np.concatenate((targets[0][::-1] if reverse_first else targets[0],
                                  targets[1][::-1] if reverse_second else targets[1]))
        center = desired.mean(axis=0)
        rotation, _ = Rotation.align_vectors(desired - center, centered)
        gap = np.linalg.norm(rotation.apply(centered) + center - desired, axis=1).max()
        if gap > 1e-6:
            continue
        # Displacement is a convex norm of an affine map. Its maximum over the
        # enclosing box occurs at a vertex and bounds the entire trimmed face.
        bound = float(np.linalg.norm(rotation.apply(corners - origin) + center - corners, axis=1).max())
        solutions.append((bound, rotation, center))
    if not solutions:
        raise ValueError("两组边无法用同一个刚性变换贴合。请检查对应关系或使用曲面匹配。")
    bound, rotation, center = min(solutions, key=lambda item: item[0])
    if bound > maximum_displacement + 1e-9:
        raise ValueError(f"整张面的修复位移上界为 {bound:.6g} mm，超过允许的几何修复量。")
    vector = rotation.as_rotvec(degrees=True)
    angle = np.linalg.norm(vector)
    if angle > 1e-10:
        face = face.rotate(bd.Axis(tuple(origin), tuple(vector / angle)), float(angle))
    return face.translate(tuple(center - origin))


def heal(shapes, feature, reports=None):
    if feature.frozen_boundary:
        from .surface_constrained_heal import repair
        def rail(boundary):
            if boundary.edge:
                return topology.resolve_edge(shapes[boundary.source], boundary.edge)
            return one_edge(shapes, boundary)[0]
        shape, report = repair(shapes[feature.moving.source], rail(feature.fixed), rail(feature.moving),
                               rail(feature.frozen_boundary), feature.maximum_displacement)
        if reports is not None:
            reports[feature.id] = report
        return shape
    fixed, _ = one_edge(shapes, feature.fixed)
    movable, face = one_edge(shapes, feature.moving)
    if face is None or len(shapes[feature.moving.source].faces()) != 1:
        raise ValueError("几何修复需要单张可移动面，请先提取目标面。")
    if reference := feature.rigid_reference:
        fixed_other, _ = one_edge(shapes, reference.fixed)
        moving_other, _ = one_edge(shapes, reference.moving)
        if movable.is_same(moving_other) or fixed.is_same(fixed_other):
            raise ValueError("请在固定侧和移动侧分别指定两条不同的修复边。")
        return _rigid_heal(face, (fixed, fixed_other), (movable, moving_other), feature.maximum_displacement)
    start, end = fixed.position_at(0), fixed.position_at(1)
    first, last = movable.position_at(0), movable.position_at(1)
    reverse = (start - last).length + (end - first).length < (start - first).length + (end - last).length
    if reverse:
        start, end = end, start
    displacements = [fixed.position_at(1 - i / 16 if reverse else i / 16) - movable.position_at(i / 16) for i in range(17)]
    maximum = max(item.length for item in displacements)
    if maximum > feature.maximum_displacement + 1e-9:
        raise ValueError(f"目标边需要移动 {maximum:.6g} mm，超过允许的几何修复量。")
    if all((delta - displacements[0]).length <= 1e-7 for delta in displacements):
        return face.translate(displacements[0])
    if fixed.geom_type != bd.GeomType.LINE or movable.geom_type != bd.GeomType.LINE:
        raise ValueError("两条曲边无法通过有界平移贴合。请选择控制点变更或创建桥接面。")
    if face.geom_type != bd.GeomType.PLANE or face.inner_wires() or any(
        edge.geom_type != bd.GeomType.LINE for edge in face.edges()
    ):
        raise ValueError("局部移动端点需要无孔的多边形平面。")
    normal = face.normal_at()
    if any(abs(normal.dot(delta)) > 1e-7 for delta in displacements):
        raise ValueError("两条边不在同一支撑平面，无法局部移动端点。")
    vertices = [edge.position_at(0) for edge in face.outer_wire().order_edges()]
    points = [start if (point - first).length <= 1e-7 else end if (point - last).length <= 1e-7 else point
              for point in vertices]
    result = bd.Face(bd.Wire.make_polygon(points, close=True))
    if not any(abs(edge.length - fixed.length) <= 1e-7 and edge.distance_to(start) <= 1e-7
               and edge.distance_to(end) <= 1e-7 for edge in result.edges()):
        raise ValueError("修复后的面没有达到指定接缝。")
    return result


def _profile_report(edge, support, patch, request):
    length = boundary_length(edge)
    matches = [result for candidate in patch.edges()
               if abs(boundary_length(candidate) - length) <= request.position_tolerance * 2
               and (result := _connection((support, edge), (patch, candidate), request)) is not None]
    if len(matches) != 1:
        return None
    return matches[0]


def _meets(report, level, request):
    if report is None:
        return False
    if level == "g0":
        return True
    if report["angle_deg"] > request.angle_tolerance:
        return False
    if level == "g1":
        return True
    value = report.get("curvature_difference_per_mm")
    if value is None or value > request.curvature_tolerance:
        return False
    if level == "g2":
        return True
    gradient = report.get("curvature_gradient_difference_per_mm2")
    return gradient is not None and gradient <= request.curvature_gradient_tolerance


def _project_loop(loop, surface, tolerance):
    projected = []
    for edge in loop.edges():
        bounds = BRep_Tool.Range_s(edge.wrapped)
        curve = BRep_Tool.Curve_s(edge.wrapped, *bounds)
        projected_curve = GeomProjLib.Curve2d_s(curve, *bounds, surface, tolerance / 10)
        if projected_curve is None:
            raise ValueError("无法把填充边界投影到求得的曲面。")
        result = BRepBuilderAPI_MakeEdge(projected_curve, surface, *bounds).Edge()
        BRepLib.BuildCurve3d_s(result, tolerance / 10)
        projected.append(bd.Edge(result))
    wires = bd.Wire.combine(projected, tol=tolerance)
    if len(wires) != 1 or not wires[0].is_closed:
        raise ValueError("拟合后的曲面边界在容差内未闭合。")
    return wires[0]


def _plate_patch(edges, outer, holes, points, passing, tolerance):
    plate = GeomPlate_BuildPlateSurface(4, 16, 3, 1e-5, tolerance / 5, radians(0.1), 0.001)
    internal = [*passing, *(edge for hole in holes for edge in hole.edges())]
    for edge, support, level in (*edges, *((edge, None, "g0") for edge in internal)):
        if level == "g0":
            bounds = BRep_Tool.Range_s(edge.wrapped)
            curve = GeomAdaptor_Curve(BRep_Tool.Curve_s(edge.wrapped, *bounds), *bounds)
        else:
            bounds = BRep_Tool.Range_s(edge.wrapped, support.wrapped)
            geometry = BRep_Tool.CurveOnSurface_s(edge.wrapped, support.wrapped, *bounds)
            if geometry is None:
                raise ValueError("选边缺少在支撑面上的参数曲线。")
            curve = Adaptor3d_CurveOnSurface(Geom2dAdaptor_Curve(geometry, *bounds),
                                              GeomAdaptor_Surface(BRep_Tool.Surface_s(support.wrapped)))
        plate.Add(GeomPlate_CurveConstraint(curve, int(level[-1]), 16, tolerance / 5, radians(0.1), 0.001))
    for point in points:
        plate.Add(GeomPlate_PointConstraint(gp_Pnt(*tuple(point)), 0, tolerance / 5))
    plate.Perform()
    if not plate.IsDone() or plate.G0Error() > tolerance:
        raise ValueError("不能在允许偏差内满足填面的边界条件。")
    surface = GeomPlate_MakeApprox(plate.Surface(), tolerance / 10, 12, 10, tolerance, -1, GeomAbs_C2).Surface()
    boundary = _project_loop(outer, surface, tolerance)
    builder = BRepBuilderAPI_MakeFace(surface, boundary.wrapped, True)
    for hole in holes:
        projected = _project_loop(hole, surface, tolerance).wrapped
        projected.Reverse()
        builder.Add(projected)
    if not builder.IsDone():
        raise ValueError("曲面拟合成功，边界修剪未闭合。")
    return bd.Face(builder.Face())


def fill(feature, shapes, wire, dim):
    if feature.curve is not None:
        original = wire(feature.curve)
        if not original.is_closed:
            raise ValueError("填充曲面需要闭合边界。")
        if not feature.passing_points and not feature.inner_curves and not feature.passing_curves:
            try:
                planar = bd.Face(original)
                if planar.is_valid:
                    return planar
            except (RuntimeError, ValueError):
                pass
            return bd.Face.make_surface(original)
        edges = [(edge, None, "g0") for edge in original.edges()]
    else:
        edges = [(edge, face, boundary.continuity) for boundary in feature.boundaries
                 for edge, face in resolve_boundary(shapes[boundary.source], boundary)]
    holes = [wire(name) for name in feature.inner_curves]
    points = [bd.Vector(tuple(map(dim, item))) for item in feature.passing_points]
    passing = [edge for name in feature.passing_curves for edge in wire(name).edges()]
    return _fill_edges(feature.id, feature.tolerance, edges, holes, points, passing, feature.boundaries)


def _fill_edges(identifier, tolerance, edges, holes, points, passing, supports):
    loops = bd.Wire.combine([edge for edge, _, _ in edges], tol=tolerance)
    if len(loops) != 1 or not loops[0].is_closed:
        raise ValueError("外边界须按容差形成一条闭合线框。")
    witnesses = [*points, *(edge.position_at(i / 8) for edge in passing for i in range(9))]
    if any(not loop.is_closed for loop in holes):
        raise ValueError("填充的内环必须闭合。")
    request = inspection_model.SurfaceContinuity(first=identifier, position_tolerance=tolerance,
                                                 curvature_tolerance=0.001)

    def meets_constraints(patch):
        return (patch.is_valid and all(patch.distance_to(point) <= tolerance for point in witnesses)
                and all(_meets(_profile_report(edge, support or patch, patch, request), level, request)
                        for edge, support, level in edges))

    try:
        patch = bd.Face(loops[0], holes)
        if meets_constraints(patch):
            return patch
    except (RuntimeError, ValueError):
        pass
    if not holes and len(edges) == 4 and supports is not None:
        for first in range(len(edges)):
            for second in range(first + 1, len(edges)):
                if edges[first][2] == edges[second][2] == "g0" or edges[first][0].distance_to(edges[second][0]) <= tolerance:
                    continue
                options = model.SurfaceBlend(kind="surface_blend", id=identifier, first=supports[0].model_dump(),
                                             second=supports[-1].model_dump(), position_tolerance=tolerance)
                options = options.model_copy(update={"first": options.first.model_copy(update={"continuity": edges[first][2]}),
                                                     "second": options.second.model_copy(update={"continuity": edges[second][2]})})
                try:
                    fractions = np.linspace(0,1,33)
                    patch = _patch_from_rows(_bridge_poles(edges[first][:2], edges[second][:2], options, fractions), fractions)
                    if meets_constraints(patch):
                        return patch
                except (RuntimeError, ValueError):
                    continue
    if holes or any(level == "g2" for _, _, level in edges):
        patch = _plate_patch(edges, loops[0], holes, points, passing, tolerance)
    else:
        tool = BRepOffsetAPI_MakeFilling(Tol3d=tolerance / 5, TolAng=radians(0.1))
        for edge, support, level in edges:
            if level == "g0":
                tool.Add(edge.wrapped, GeomAbs_C0)
            else:
                tool.Add(edge.wrapped, support.wrapped, GeomAbs_G1)
        for point in points:
            tool.Add(gp_Pnt(*tuple(point)))
        for edge in passing:
            tool.Add(edge.wrapped, GeomAbs_C0, False)
        tool.Build()
        if not tool.IsDone() or tool.G0Error() > tolerance:
            raise ValueError("无法在允许偏差内通过填面边界和约束点。")
        patch = bd.Face(tool.Shape())
    if not meets_constraints(patch):
        raise ValueError("填面结果未达到边界连续性或通过点允许偏差，请检查支撑面和边界。")
    return patch


def cap_opening(surface, feature):
    return cap_with_patch(surface, feature)[0]


def cap_with_patch(surface, feature):
    seed = topology.resolve_edge(surface, feature.edge)
    selected, remaining = opening_for_edge(surface, seed)
    edges = [(edge, face, feature.continuity) for face, edge in selected]
    if feature.construction == "support":
        face = selected[0][0]
        holes = [loop for loop in face.inner_wires() if len(loop.edges()) == len(edges)
                 and all(any(e.is_same(edge) for e in loop.edges()) for edge, _, _ in edges)]
        if len(holes) != 1 or not all(other.is_same(face) for other, _ in selected):
            raise ValueError("沿原支撑面恢复要求开口完整对应同一张面的一条内裁剪环。")
        builder = BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(face.wrapped), holes[0].wrapped, True)
        if not builder.IsDone():
            raise ValueError("无法在原支撑面上恢复选中的内裁剪环。")
        patch = bd.Face(builder.Face())
        if not patch.is_valid:
            raise ValueError("原支撑面上的修补区域无效，请检查裁剪环。")
    else:
        support = model.SurfaceBoundary(source=feature.edge.source, continuity=feature.continuity)
        patch = _fill_edges(feature.id, feature.tolerance, edges, [], [], [], [support, support])
    verify_cap(surface, patch, [edge for _, edge in selected], feature.tolerance)
    affected, others = affected_faces(surface, selected[0][0])
    repaired = sewn_shell([*affected, patch], feature.tolerance)
    result = bd.Compound(children=[repaired, *others]) if others else repaired
    verify_remaining(result, remaining, feature.tolerance)
    return result, patch


def _rail_sampler(edge, level, precise):
    if not precise:
        return lambda t: (edge.position_at(t), edge.tangent_at(t) if level != "g0" else None)
    curve = edge.geom_adaptor()
    start, end = curve.FirstParameter(), curve.LastParameter()
    length = GCPnts_AbscissaPoint.Length_s(curve, start, end, 1e-10)
    forward = edge.is_forward

    def sample(t):
        ratio = t if forward else 1 - t
        if ratio in (0.,1.):
            u = start if ratio == 0 else end
        else:
            solution = GCPnts_AbscissaPoint(1e-10, curve, float(ratio * length), start)
            if not solution.IsDone():
                raise ValueError("无法按弧长定位桥接对应点。")
            u = solution.Parameter()
        point, tangent = gp_Pnt(), gp_Vec()
        curve.D1(u,point,tangent)
        direction = bd.Vector(tangent)
        return bd.Vector(point), direction if forward else -direction
    return sample


def _endpoint(support, geometry, point, tangent, displacement, level, tension):
    direction, acceleration, third = displacement, bd.Vector(), bd.Vector()
    if level != "g0":
        tangent = tangent.normalized()
        normal = support.normal_at(point)
        perpendicular = normal.cross(tangent).normalized()
        along = displacement.dot(perpendicular)
        if abs(along) < 1e-8:
            raise ValueError("桥接跨度没有可用的切向方向，请修改配对边或连续性。")
        direction = perpendicular * along
        if level in ("g2", "g3"):
            form = _curvature_form(geometry, point, tangent)
            if form is None:
                raise ValueError("支撑面在所选边上没有可用的曲率。")
            acceleration = form[0] * form[1][2] * direction.length ** 2
        if level == "g3":
            gradient = _curvature_gradient(geometry, point, tangent)
            if gradient is None:
                raise ValueError("支撑面在所选边上没有可用的三阶导数，请检查节点连续性和曲面奇点。")
            unit_normal, cubic = gradient
            across = unit_normal.cross(tangent).normalized()
            third = unit_normal * cubic[-1] * direction.dot(across) ** 3
    return point, direction * tension, acceleration * tension ** 2, third * tension ** 3


def _end_poles(jet, degree, direction):
    point, tangent, curvature, gradient = jet
    step = tangent * direction / degree
    bend = curvature / (degree * (degree - 1))
    poles = [point, point + step, point + step * 2 + bend]
    if degree == 7:
        poles.append(point + step * 3 + bend * 3 + gradient * direction / 210)
    return poles


def _edge_fraction(edge, witness, tolerance):
    curve = edge.geom_adaptor()
    start, end = curve.FirstParameter(), curve.LastParameter()
    projection = GeomAPI_ProjectPointOnCurve(gp_Pnt(*witness), BRep_Tool.Curve_s(edge.wrapped, 0., 0.), start, end)
    target = gp_Pnt(*witness)
    candidates = [(curve.Value(u).Distance(target), u) for u in (start, end)]
    if projection.NbPoints():
        candidates.append((projection.LowerDistance(), projection.LowerDistanceParameter()))
    error, parameter = min(candidates)
    if error > tolerance:
        return None
    length = GCPnts_AbscissaPoint.Length_s(curve, start, end, 1e-10)
    distance = GCPnts_AbscissaPoint.Length_s(curve, start, parameter, 1e-10)
    return distance / length if edge.is_forward else 1 - distance / length


def _closing_fraction(edge, witness, tolerance):
    if witness is None:
        return 0.
    fraction = _edge_fraction(edge, witness, tolerance)
    if fraction is None:
        raise ValueError("起缝点不在所选闭合边上，请在该边重新拾取。")
    return fraction % 1.


def _loop_direction(starts, point_functions, requested):
    rings = [np.array([tuple(point((s+t) % 1)) for t in np.arange(24)/24])
             for s, point in zip(starts, point_functions)]
    a, b = (r - r.mean(axis=0) for r in rings)
    normals = [np.cross(r, np.roll(r,-1,axis=0)).sum(axis=0) for r in (a,b)]
    if all(np.linalg.norm(n) > 1e-9 for n in normals):
        n, m = (v / np.linalg.norm(v) for v in normals)
        if abs(n @ m) > .999999 and max(abs(a @ n)) < 1e-6 and max(abs(b @ m)) < 1e-6:
            reverse = bool(n @ m < 0)
            if requested is not None and requested != reverse:
                raise ValueError("闭合轮廓的行进方向相反，会使环带翻转；请切换第二边方向。")
            return reverse
    if requested is not None:
        return requested
    return np.linalg.norm(a - b[(-np.arange(len(b))) % len(b)]) < np.linalg.norm(a-b)


def _coupling_map(feature, closed=False):
    if not feature.coupling_points:
        return lambda t: t
    x = [0, *(p.first for p in feature.coupling_points), 1]
    y = [0, *(p.second for p in feature.coupling_points), 1]
    if closed:
        x, y = [x[-2]-1, *x, 1+x[1]], [y[-2]-1, *y, 1+y[1]]
    return PchipInterpolator(x,y)


def _section_poles(left, right, degree, delta):
    poles = [*_end_poles(left, degree, 1), *reversed(_end_poles(right, degree, -1))]
    if any((q-p).dot(delta) < -delta.length**2 * 0.05 for p,q in zip(poles,poles[1:])):
        raise ValueError("桥接对应点可能扭转，请调整第二条边方向或降低张力。")
    return [tuple(point) for point in poles]


def _bridge_poles(first, second, feature, fractions, closed=False):
    edges = first[0], second[0]
    supports = first[1], second[1]
    degree = 7 if "g3" in (feature.first.continuity, feature.second.continuity) else 5
    geometry = [BRep_Tool.Surface_s(face.wrapped) if face else None for face in supports]
    reverse = feature.reverse_second
    precise = bool(closed or feature.coupling_points or feature.first_law or feature.second_law)
    sample_first = _rail_sampler(edges[0],feature.first.continuity,precise)
    sample_second = _rail_sampler(edges[1],feature.second.continuity,precise)
    if closed:
        points = feature.closing_points
        starts = [_closing_fraction(e,p,feature.position_tolerance) for e,p in
                  zip(edges, (points.first,points.second) if points else (None,None))]
        reverse = _loop_direction(starts, (lambda t: sample_first(t)[0], lambda t: sample_second(t)[0]), reverse)
    elif reverse is None:
        start, end = edges[0].position_at(0), edges[0].position_at(1)
        same = (start - edges[1].position_at(0)).length + (end - edges[1].position_at(1)).length
        opposite = (start - edges[1].position_at(1)).length + (end - edges[1].position_at(0)).length
        reverse = opposite < same
    rows = []
    map_fraction = _coupling_map(feature,closed)
    for fraction in fractions:
        coupled = float(map_fraction(fraction))
        coupled = min(1.0,max(0.0,coupled))
        other = 1 - coupled if reverse else coupled
        left_point, left_tangent = sample_first((starts[0] + fraction) % 1 if closed else fraction)
        right_point, right_tangent = sample_second((starts[1] + (-coupled if reverse else coupled)) % 1 if closed else other)
        delta = right_point - left_point
        if delta.length <= feature.position_tolerance:
            raise ValueError("桥接边有重合或跨度小于允许位置偏差。")
        left_tension = feature.first_law.at(fraction,feature.tension_first) if feature.first_law else feature.tension_first
        right_tension = feature.second_law.at(coupled,feature.tension_second) if feature.second_law else feature.tension_second
        left = _endpoint(supports[0], geometry[0], left_point,left_tangent,delta,feature.first.continuity,left_tension)
        right = _endpoint(supports[1], geometry[1], right_point,right_tangent,delta,feature.second.continuity,right_tension)
        rows.append(_section_poles(left,right,degree,delta))
    return rows


def _patch_from_rows(rows, fractions, closed=False):
    count = len(rows[0])
    if closed:
        # SciPy repeats the first k periodic coefficients, while OCCT stores them once.
        rows[-1] = rows[0]
        curve = make_interp_spline(fractions, np.asarray(rows), k=5, bc_type="periodic")
        poles = np.moveaxis(curve.c[:-curve.k], 0, 1)
        return tensor_face(poles, ((0, 1), (count, count), count - 1),
                           (fractions, [1]*len(fractions), curve.k), periodic=(False, True))
    curve = make_interp_spline(fractions, np.asarray(rows), k=5 if count == 8 else 3)
    return tensor_face(np.moveaxis(curve.c, 0, 1), ((0, 1), (count, count), count - 1), _spline_description(curve))


def blend(shapes, feature):
    if feature.first_chain or feature.second_chain:
        if feature.spine:
            from . import spine_chain
            return spine_chain.build(shapes, feature)
        from . import blend_chain
        return blend_chain.build(shapes,feature)
    first, second = (one_edge(shapes, boundary) for boundary in (feature.first, feature.second))
    if feature.developable:
        from . import developable_blend
        return developable_blend.build(feature,(first,second))
    if feature.spine:
        from . import spine_blend
        return spine_blend.build(shapes,feature,(first,second))
    return _bridge(first, second, feature)


def coupling_report(face, feature, shapes=None):
    if feature.developable:
        from . import developable_blend
        return developable_blend.report(shapes,feature,face)
    if feature.first_chain or feature.second_chain:
        if feature.spine:
            from . import spine_chain
            return spine_chain.report(shapes, feature, face)
        from . import blend_chain
        return blend_chain.report(face,feature)
    if feature.spine:
        from . import spine_blend
        return spine_blend.report(shapes,feature,face)
    geometry = BRep_Tool.Surface_s(face.wrapped)
    periodic = geometry.IsVPeriodic()
    if not (periodic or feature.coupling_points or feature.first_law or feature.second_law):
        return None
    stations = [(0.,0.), *((p.first,p.second) for p in feature.coupling_points), (1.,1.)]
    if periodic:
        stations = stations[:-1]
    result = []
    for first_ratio,second_ratio in stations:
        points = [geometry.Value(float(u),first_ratio).Coord() for u in np.linspace(0,1,17)]
        magnitudes = []
        for u in (0.,1.):
            p,du,dv = gp_Pnt(),gp_Vec(),gp_Vec()
            geometry.D1(u, first_ratio, p, du, dv)
            magnitudes.append(du.Magnitude())
        result.append({"first_ratio":first_ratio, "second_ratio":second_ratio, "section_mm":points,
                       "end_derivatives_mm":magnitudes})
    return {"stations":result, **({"periodic":True} if periodic else {})}


def _validate_seam(feature, closed):
    if feature.closing_points and not closed:
        raise ValueError("起缝点仅适用于两条闭合边。")
    if closed and any(law and law.kind != "cosine_cycle" and law.end != start for law, start in
                      ((feature.first_law,feature.tension_first),(feature.second_law,feature.tension_second))):
        raise ValueError("闭合桥接的张力须在起缝处连续，请选择恒定或周期张力。")


def _bridge(first, second, feature):
    closed = first[0].is_closed
    if closed != second[0].is_closed:
        raise ValueError("桥接两侧须同时为闭合边或同时为开放边。")
    _validate_seam(feature, closed)
    request = inspection_model.SurfaceContinuity(first=feature.id, position_tolerance=feature.position_tolerance,
                                                 angle_tolerance=feature.angle_tolerance, curvature_tolerance=feature.curvature_tolerance,
                                                 curvature_gradient_tolerance=feature.curvature_gradient_tolerance
                                                 if "g3" in (feature.first.continuity, feature.second.continuity) else None)
    varying = bool(feature.coupling_points or feature.first_law or feature.second_law)
    counts = (17, 33, 65, 129) if varying or closed else (17, 33, 65)
    for count in counts:
        # Include each explicit station in the interpolation grid so its section survives fitting.
        stations = np.asarray([0, *(p.first for p in feature.coupling_points), 1],dtype=float)
        samples = (1 - np.cos(np.linspace(0,np.pi,count)))/2 if varying and not closed else np.linspace(0,1,count)
        fractions = sorted([*stations, *(t for t in samples if min(abs(stations-t)) > 1e-8)])
        patch = _patch_from_rows(_bridge_poles(first, second, feature, fractions,closed),fractions,closed)
        if not patch.is_valid:
            continue
        checks = (_profile_report(edge, support or patch, patch, request) for edge, support in (first, second))
        if all(_meets(report, boundary.continuity, request) for report, boundary in zip(checks, (feature.first, feature.second))):
            if closed:
                _check_periodic_span(patch, feature.position_tolerance)
            return patch
    raise ValueError("桥接结果未达到指定的边界偏差或连续性，请调整配对或容差。")


def _check_periodic_span(patch, tolerance):
    geometry = BRep_Tool.Surface_s(patch.wrapped)
    low, high = geometry.Bounds()[2:]
    for v in low + (high - low) * np.arange(16)/16:
        def speed(u):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            geometry.D1(u,v,p,du,dv)
            return du.Crossed(dv).Magnitude() / max(du.Magnitude(),1e-12)
        us = np.linspace(0,1,17)
        speeds = [speed(u) for u in us]
        limit = max(tolerance,min(speeds[0],speeds[-1])*1e-6)
        for i in range(1,len(us)-1):
            if speeds[i] < speeds[i-1] and speeds[i] <= speeds[i+1] and speeds[i] < .25*min(speeds[0],speeds[-1]):
                minimum = minimize_scalar(speed,bounds=(us[i-1],us[i+1]),method="bounded",options={"xatol":1e-11})
                if minimum.fun <= limit:
                    raise ValueError("起缝配对使环带中途收缩到奇点，请移动一侧起缝点。")


def _face_samples(face):
    for edge in face.edges():
        yield from (edge.position_at(t) for t in np.linspace(0, 1, 17))
    geometry = BRep_Tool.Surface_s(face.wrapped)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
    for u in np.linspace(u0, u1, 15):
        for v in np.linspace(v0, v1, 15):
            if BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), 1e-8).State() in (TopAbs_IN, TopAbs_ON):
                p = geometry.Value(u, v)
                yield bd.Vector(p.X(), p.Y(), p.Z())


def match(shapes, feature, dim):
    fixed = one_edge(shapes, feature.first)
    picked, face = one_edge(shapes, feature.second)
    if fixed[1] is None or face is None or not any(edge.is_same(picked) for edge in face.outer_wire().edges()):
        raise ValueError("曲面匹配需要固定支撑面和待调整面的外边。")
    plane = getattr(bd.Plane, feature.plane).offset(dim(feature.offset))
    preferred = 1 if feature.keep == "top" else -1

    def signed(point):
        return preferred * (point - plane.origin).dot(plane.z_dir)

    tolerance = feature.position_tolerance
    if any(signed(picked.position_at(t)) >= -tolerance for t in np.linspace(0, 1, 17)):
        raise ValueError("待匹配的边应位于切割平面的替换一侧。请修改保留侧或切割位置。")
    kept = face.split(plane, keep=bd.Keep.TOP if preferred == 1 else bd.Keep.BOTTOM)
    removed = face.split(plane, keep=bd.Keep.BOTTOM if preferred == 1 else bd.Keep.TOP)
    if not isinstance(kept, bd.Face) or not isinstance(removed, bd.Face) or removed.inner_wires():
        raise ValueError("切割需形成一块保留面与一条无内环的替换带。")
    joints = [edge for edge in kept.outer_wire().edges()
              if all(abs(signed(edge.position_at(t))) <= tolerance for t in np.linspace(0, 1, 9))]
    if len(joints) != 1:
        raise ValueError("保留面与切割平面须形成一条可唯一定位的外边。")
    patch = _bridge(fixed, (joints[0], kept), feature)
    deviation = max(target.distance_to(point) for source, target in ((removed, patch), (patch, removed))
                    for point in _face_samples(source))
    if deviation > feature.maximum_deviation:
        raise ValueError(f"匹配带的最大采样偏差为 {deviation:.6g} mm，超过设置的几何偏差。")
    return sewn_shell([kept, patch], tolerance)
