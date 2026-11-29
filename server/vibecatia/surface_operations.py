"""Native line and surface features backed by OpenCASCADE topology."""

import build123d as bd
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepFeat import BRepFeat_SplitShape
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import (GeomAbs_BezierSurface, GeomAbs_BSplineSurface, GeomAbs_Cone, GeomAbs_Cylinder,
                        GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus)
from OCP.gp import gp_Pnt, gp_Vec

from . import inspection_model, model, surface_corner_patch, surface_editing, surface_parameters, surface_spline
from .datum_geometry import axis as datum_axis
from .parameters import ANGLE, SCALAR
from .surface_quality import close_shell, continuity


OPERATIONS = (*model.CURVE_FEATURES, *model.SURFACE_FEATURES, model.SurfaceThicken, model.SurfaceClose)


def _shape(shapes, name):
    shape = shapes.get(name)
    if shape is None:
        raise ValueError(f"特征 {name} 必须出现在当前特征之前。")
    return shape


def _wire(shapes, name):
    item = _shape(shapes, name)
    wires = item.wires()
    if not wires and not item.faces():
        wires = bd.Wire.combine(item.edges(), tol=1e-6)
    if len(wires) != 1:
        raise ValueError(f"特征 {name} 需要提供一条连通曲线。")
    return wires[0]


def _surface(shapes, name):
    item = _shape(shapes, name)
    if not item.faces() or item.solids():
        raise ValueError(f"特征 {name} 需要提供曲面。")
    return item


def _merge_wires(edges):
    wires = bd.Wire.combine(edges, tol=1e-6)
    if not wires:
        raise ValueError("没有找到交线或投影曲线。")
    return wires[0] if len(wires) == 1 else bd.Compound(children=wires)


def _curve_extension(wire, end, distance):
    if wire.is_closed or distance <= 0:
        raise ValueError("延伸需要开放曲线和正的延伸长度。")
    position = 0 if end == "start" else 1
    point = wire.position_at(position)
    tangent = wire.tangent_at(position)
    terminal = point + tangent * (distance if position else -distance)
    edge = bd.Edge.make_line(point, terminal) if position else bd.Edge.make_line(terminal, point)
    return _merge_wires([*wire.edges(), edge])


def _parameter_face(surface, bounds):
    tool = BRepBuilderAPI_MakeFace(surface, *bounds, 1e-7)
    if not tool.IsDone():
        raise ValueError("无法构造延伸后的边界。")
    return bd.Face(tool.Face())


def _surface_extension(surface, side, length):
    faces = surface.faces()
    if len(faces) != 1 or length <= 0:
        raise ValueError("延伸需要单个曲面和正的延伸长度。")
    face = faces[0]
    adaptor = BRepAdaptor_Surface(face.wrapped)
    spline = adaptor.GetType() in (GeomAbs_BezierSurface, GeomAbs_BSplineSurface)
    if not spline and adaptor.GetType() not in {GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus}:
        raise ValueError("此曲面类型缺少可延伸的 U/V 边界。")
    geometry = BRep_Tool.Surface_s(face.wrapped)
    bounds = list(BRepTools.UVBounds_s(face.wrapped))
    if len(face.inner_wires()) or abs(_parameter_face(geometry, bounds).area - face.area) > max(1e-6, face.area * 1e-7):
        raise ValueError("延伸需要完整的矩形 U/V 曲面边界。")
    u, v = (bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2
    index = {"u_min": 0, "u_max": 1, "v_min": 2, "v_max": 3}[side]
    if index < 2:
        u = bounds[index]
    else:
        v = bounds[index]
    du, dv = gp_Vec(), gp_Vec()
    geometry.D1(u, v, gp_Pnt(), du, dv)
    speed = (du if index < 2 else dv).Magnitude()
    if speed <= 1e-9:
        raise ValueError("该边界位于曲面奇点，无法延伸。")
    interval = length / speed
    if spline:
        if (index < 2 and geometry.IsUPeriodic()) or (index >= 2 and geometry.IsVPeriodic()):
            raise ValueError("周期样条不能沿围合的参数方向延伸。")
        geometry = surface_spline.extend(geometry, bounds, index, interval)
    bounds[index] += interval * (1 if index % 2 else -1)
    if index < 2 and geometry.IsUPeriodic():
        if bounds[1] - bounds[0] > geometry.UPeriod() + 1e-8:
            raise ValueError("延伸会越过曲面的 U 方向周期。")
    elif index >= 2 and geometry.IsVPeriodic():
        if bounds[3] - bounds[2] > geometry.VPeriod() + 1e-8:
            raise ValueError("延伸会越过曲面的 V 方向周期。")
    elif (bounds[index] - geometry.Bounds()[index]) * (1 if index % 2 else -1) > 1e-8:
        raise ValueError("延伸超出曲面的参数极限。")
    extended = _parameter_face(geometry, bounds)
    extended.wrapped.Orientation(face.wrapped.Orientation())
    return extended


def _trim_by_surface(surface, cutter, witnesses):
    if cutter.faces():
        operation = BOPAlgo_Splitter()
        operation.AddArgument(surface.wrapped)
        operation.AddTool(cutter.wrapped)
        operation.Perform()
        if operation.HasErrors() or operation.Shape().IsNull():
            raise ValueError("曲面相互剪裁失败。")
        faces = bd.Shape.cast(operation.Shape()).faces()
    else:
        wires = bd.Wire.combine(cutter.edges(), tol=1e-6)
        faces = _split_wires(surface, wires)
    if len(faces) <= len(surface.faces()):
        raise ValueError("切割对象没有分出新的曲面区域。")
    if witnesses is None:
        return bd.Compound(children=faces)
    retained = []
    for witness in witnesses:
        distances = sorted(((item.distance_to(witness), index, item) for index, item in enumerate(faces)))
        if abs(distances[0][0] - distances[1][0]) <= 1e-6:
            raise ValueError("保留点位于多个候选区域附近，请移到某一区域内部。")
        chosen = distances[0][2]
        if any(chosen.is_same(previous) for previous in retained):
            raise ValueError("两个保留点指向同一区域。")
        retained.append(chosen)
    return retained[0] if len(retained) == 1 else bd.Compound(children=retained)


def _split_wires(surface, wires):
    if not wires:
        raise ValueError("切割对象须包含有效面或位于面上的线框。")
    operation = BRepFeat_SplitShape(surface.wrapped)
    for wire in wires:
        samples = [edge.position_at(fraction) for edge in wire.edges() for fraction in (0, 0.25, 0.5, 0.75, 1)]
        candidates = [face for face in surface.faces() if all(face.distance_to(point) <= 1e-6 for point in samples)]
        if len(candidates) != 1:
            raise ValueError("剪切线必须位于唯一的一张面上。请先投影或提取面。")
        operation.Add(wire.wrapped, candidates[0].wrapped)
    operation.Build()
    if not operation.IsDone():
        raise ValueError("曲线剪切失败，请检查线框是否闭合或连接面边界。")
    return bd.Shape.cast(operation.Shape()).faces()


def build(feature, shapes, dim, datums, sheet_members):
    if isinstance(feature, model.Curve):
        if feature.helix is not None:
            helix = feature.helix
            radius, pitch = dim(helix.radius), dim(helix.pitch)
            if radius <= 1e-6 or pitch <= 1e-6:
                raise ValueError("螺旋线半径和节距必须为正。")
            axis = datum_axis(datums, helix.axis, tuple(map(dim, helix.origin)))
            path = bd.Edge.make_helix(pitch, pitch * helix.turns, radius, center=axis.position,
                                      normal=axis.direction, lefthand=helix.left_hand)
            return bd.Wire(path.rotate(axis, dim(helix.phase, ANGLE)))
        points = [tuple(map(dim, entry)) for entry in feature.points]
        if feature.curve_type in {"bezier", "nurbs"}:
            return surface_parameters.control_curve(feature, points)
        if feature.closed and points[-1] == points[0]:
            points.pop()
        if feature.closed and len(points) < 3:
            raise ValueError("闭合曲线需要至少三个不同的点。")
        if any(first == second for first, second in zip(points, points[1:])):
            raise ValueError("曲线包含重合的连续点。")
        if feature.curve_type == "spline":
            tangents = [tuple(dim(value, SCALAR) for value in point) for point in feature.tangents] if feature.tangents else None
            return bd.Wire(bd.Edge.make_spline(points, tangents=tangents, periodic=feature.closed))
        return bd.Wire.make_polygon(points, close=feature.closed)

    if isinstance(feature, model.CurveExtend):
        return _curve_extension(_wire(shapes, feature.curve), feature.end, dim(feature.distance))

    if isinstance(feature, model.CurveProjection):
        target = _shape(shapes, feature.target)
        direction = bd.Vector(*(dim(value, SCALAR) for value in feature.direction))
        if not target.faces() or direction.length <= 1e-9:
            raise ValueError("投影需要带面的目标和非零方向。")
        curves = _wire(shapes, feature.curve).project_to_shape(target, direction=direction)
        return _merge_wires(edge for curve in curves for edge in curve.edges())

    if isinstance(feature, model.SurfaceIntersection):
        first, second = _shape(shapes, feature.first), _shape(shapes, feature.second)
        if not first.faces() or not second.faces():
            raise ValueError("求交线需要两个带面的几何对象。")
        operation = BRepAlgoAPI_Section(first.wrapped, second.wrapped, False)
        operation.Build()
        if not operation.IsDone():
            raise ValueError("曲面求交失败。")
        return _merge_wires(bd.Shape.cast(operation.Shape()).edges())

    if isinstance(feature, model.SurfaceExtrude):
        direction = datum_axis(datums, feature.axis, (0, 0, 0)).direction
        return bd.Shell.extrude(_wire(shapes, feature.curve), direction * dim(feature.distance))
    if isinstance(feature, model.SurfaceRevolve):
        axis = datum_axis(datums, feature.axis, tuple(map(dim, feature.origin)))
        return bd.Shell.revolve(_wire(shapes, feature.curve), dim(feature.angle, ANGLE), axis)
    if isinstance(feature, model.SurfaceLoft):
        sections = [_wire(shapes, name) for name in feature.sections]
        if feature.guides:
            guides = [_wire(shapes, name) for name in feature.guides]
            return surface_parameters.guided_loft(sections, guides, feature.tolerance)
        return bd.Shell.make_loft(sections, ruled=feature.ruled)
    if isinstance(feature, model.SurfaceSweep):
        return surface_parameters.sweep(_wire(shapes, feature.curve), _wire(shapes, feature.path), feature,
                                        lambda name: _wire(shapes, name), dim)
    if isinstance(feature, model.SurfaceCap):
        source = feature.edge.source
        base = _surface(shapes, source)
        result, patch = surface_editing.cap_with_patch(base, feature)
        sheet_members[feature.id] = {**sheet_members.get(source, {source: base.faces()}), feature.id: [patch]}
        return result
    if isinstance(feature, model.SurfaceFill):
        return surface_editing.fill(feature, shapes, lambda name: _wire(shapes, name), dim)
    if isinstance(feature, model.SurfaceMatch):
        return surface_editing.match(shapes, feature, dim)
    if isinstance(feature, model.SurfaceBlend):
        return surface_editing.blend(shapes, feature)
    if isinstance(feature, model.SurfaceCornerPatch):
        return surface_corner_patch.patch(shapes, feature)
    if isinstance(feature, model.SurfaceHeal):
        return surface_editing.heal(shapes, feature)
    if isinstance(feature, model.SurfaceFillet):
        return surface_editing.fillet(shapes, feature, dim)
    if isinstance(feature, model.SurfaceCorner):
        return surface_editing.corner(shapes[feature.surface], feature, dim)
    if isinstance(feature, model.SurfaceControlNet):
        return surface_parameters.control_surface(feature, dim)
    if isinstance(feature, model.SurfaceBoundaryCurve):
        edges = surface_editing.resolve_boundary(_shape(shapes, feature.boundary.source), feature.boundary)
        return _merge_wires([edge for edge, _ in edges])
    if isinstance(feature, model.SurfaceExtract):
        face = surface_editing.select_face(_shape(shapes, feature.surface), feature.point)
        if isinstance(feature, model.SurfaceReparameterize):
            return surface_parameters.reparameterize(face, feature)
        return surface_editing.untrim(face) if isinstance(feature, model.SurfaceUntrim) else face
    if isinstance(feature, model.SurfaceJoin):
        if len(set(feature.surfaces)) != len(feature.surfaces):
            raise ValueError("请为缝合选择不同的曲面。")
        from .surface_openings import join_material
        shell, members = join_material({name:_surface(shapes, name) for name in feature.surfaces},
                                       sheet_members, feature.tolerance)
        sheet_members[feature.id] = members
        if feature.angle_tolerance is not None:
            request = inspection_model.SurfaceContinuity(first=feature.id, position_tolerance=feature.tolerance,
                                                         angle_tolerance=feature.angle_tolerance)
            report = continuity({feature.id: shell}, request)
            angle = report["maximum_normal_angle_deg"]
            if angle is None or angle > feature.angle_tolerance:
                raise ValueError("缝合边的切向检查未通过，请检查接缝或放宽角度公差。")
        return shell

    surface = _surface(shapes, feature.surface)
    if isinstance(feature, model.SurfaceClose):
        return close_shell(surface)
    if isinstance(feature, model.SurfaceSimplify):
        return surface_editing.simplify(surface)
    if isinstance(feature, model.SurfaceRemoveFaces):
        removed = [surface_editing.select_face(surface, point) for point in feature.points]
        retained = [face for face in surface.faces() if not any(face.is_same(item) for item in removed)]
        if not retained or len(removed) + len(retained) != len(surface.faces()):
            raise ValueError("删面需保留至少一张面，且每个点必须选择不同的面。")
        return bd.Compound(children=[bd.Shell(region) for region in bd.Face.sew_faces(retained)])
    if isinstance(feature, model.SurfacePoleEdit):
        return surface_parameters.move_control_point(surface, feature, dim)
    if isinstance(feature, model.SurfaceExtend):
        return _surface_extension(surface, feature.side, dim(feature.distance))
    if isinstance(feature, model.SurfaceTrim):
        if feature.tool:
            witnesses = None if feature.keep_all else [bd.Vector(tuple(map(dim, point)))
                                                       for point in (feature.witnesses or [feature.witness])]
            return _trim_by_surface(surface, _shape(shapes, feature.tool), witnesses)
        plane = getattr(bd.Plane, feature.plane).offset(dim(feature.offset))
        side = bd.Keep.TOP if feature.keep == "top" else bd.Keep.BOTTOM
        retained = []
        for face in surface.faces():
            pieces = face.split(plane, keep=side)
            if isinstance(pieces, list):
                retained.extend(pieces)
            elif pieces:
                retained.append(pieces)
        if not retained:
            raise ValueError("分割平面的保留侧没有曲面。")
        if len(retained) == 1:
            return retained[0]
        return bd.Compound(children=[bd.Shell(region) for region in bd.Face.sew_faces(retained)])
    if isinstance(feature, model.SurfaceOffset):
        distance = dim(feature.distance)
        if abs(distance) <= 1e-6:
            raise ValueError("曲面偏置量须非零。")
        operation = BRepOffsetAPI_MakeOffsetShape()
        operation.PerformByJoin(surface.wrapped, distance, 1e-6)
        if not operation.IsDone():
            raise ValueError("曲面法向偏置失败。")
        return bd.Shape.cast(operation.Shape())
    shells = surface.shells()
    if len(shells) == 1:
        return bd.Solid.thicken(shells[0], dim(feature.thickness))
    faces = surface.faces()
    if len(faces) != 1:
        raise ValueError("加厚需要单个面或连通曲面壳。")
    return bd.Solid.thicken(faces[0], dim(feature.thickness))
