"""Apply one invertible spatial deformation while keeping each face's UV trim loops."""

from math import comb

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface, Geom_Plane
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FORWARD, TopAbs_SHELL
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Edge, TopoDS_Face, TopoDS_Iterator, TopoDS_Shell, TopoDS_Vertex, TopoDS_Wire
from OCP.TopExp import TopExp
from OCP.collections import Array1_double, Array1_int, Array2_double, Array2_gp_Pnt
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from scipy.signal import convolve

from .inspection_model import SurfaceContinuity
from .surface_quality import SurfaceError
from .surface_quality import continuity as measure_continuity
from .surface_parameters import _array


def _homogeneous(surface):
    coefficients = np.empty((surface.NbUPoles(), surface.NbVPoles(), 4))
    for i in range(surface.NbUPoles()):
        for j in range(surface.NbVPoles()):
            w = surface.Weight(i + 1, j + 1)
            coefficients[i, j] = (*[value * w for value in surface.Pole(i + 1, j + 1).Coord()], w)
    return coefficients


def _bezier_patches(face):
    surface = BRep_Tool.Surface_s(face)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    if isinstance(surface, Geom_Plane):
        xyz = np.array([[surface.Value(u, v).Coord() for v in (v0, v1)] for u in (u0, u1)])
        return [[np.dstack((xyz, np.ones((2, 2))))]], [u0, u1], [v0, v1]
    if isinstance(surface, Geom_BezierSurface):
        return [[_homogeneous(surface)]], [0., 1.], [0., 1.]
    if not isinstance(surface, Geom_BSplineSurface):
        raise ValueError("联动变形需要平面或 Bézier / B 样条支撑面。")
    if surface.IsUPeriodic() or surface.IsVPeriodic():
        surface = surface.Copy()
        surface.Segment(u0, u1, v0, v1)
        if surface.IsUPeriodic():
            surface.SetUNotPeriodic()
        if surface.IsVPeriodic():
            surface.SetVNotPeriodic()
    if max(surface.UDegree(), surface.VDegree()) > 12:
        raise ValueError("联动变形的原始样条次数须不高于 12，确保能精确构造变形后的样条。")
    patches = GeomConvert_BSplineSurfaceToBezierSurface(surface, u0, u1, v0, v1, 1e-10)
    nu, nv = patches.NbUPatches(), patches.NbVPatches()
    if nu * nv > 256:
        raise ValueError("该支撑面的裁剪域内最多支持 256 个 Bézier 区段。")
    uk, vk = Array1_double(1, nu + 1), Array1_double(1, nv + 1)
    patches.UKnots(uk)
    patches.VKnots(vk)
    nets = [[_homogeneous(patches.Patch(i + 1, j + 1)) for j in range(nv)] for i in range(nu)]
    return nets, [uk.Value(i) for i in range(1, nu + 2)], [vk.Value(i) for i in range(1, nv + 2)]


def _compose(patch, driver, motion, low, high, amplitude):
    pu, pv = np.array(patch.shape[:2]) - 1
    numerators = np.outer([comb(pu, i) for i in range(pu + 1)], [comb(pv, j) for j in range(pv + 1)])
    denominator = np.outer([comb(2 * pu, i) for i in range(2 * pu + 1)], [comb(2 * pv, j) for j in range(2 * pv + 1)])
    p = patch * numerators[..., None]
    w = p[..., 3]
    # Bernstein products in homogeneous coordinates give the exact image with denominator W².
    result = np.stack([convolve(p[..., axis], w, method="direct") for axis in range(4)], axis=-1)
    x = p[..., driver]
    result[..., motion] += (4 * amplitude / (high - low)**2) * convolve(x - low * w, high * w - x, method="direct")
    return result / denominator[..., None]


def _surface(patches, uk, vk, driver, motion, low, high, amplitude):
    degree_u, degree_v = (np.array(patches[0][0].shape[:2]) - 1) * 2
    nu, nv = len(patches) * degree_u + 1, len(patches[0]) * degree_v + 1
    points = Array2_gp_Pnt(1, nu, 1, nv)
    weights = Array2_double(1, nu, 1, nv)
    for i, row in enumerate(patches):
        for j, patch in enumerate(row):
            warped = _compose(patch, driver, motion, low, high, amplitude)
            for u, column in enumerate(warped):
                for v, item in enumerate(column):
                    iu, iv = i * degree_u + u + 1, j * degree_v + v + 1
                    weight = float(item[3])
                    points.SetValue(iu, iv, gp_Pnt(*(item[:3] / weight)))
                    weights.SetValue(iu, iv, weight)
    u_mults = [int(degree_u) + 1, *([int(degree_u)] * (len(uk) - 2)), int(degree_u) + 1]
    v_mults = [int(degree_v) + 1, *([int(degree_v)] * (len(vk) - 2)), int(degree_v) + 1]
    return Geom_BSplineSurface(points, weights, _array(Array1_double, uk), _array(Array1_double, vk),
                               _array(Array1_int, u_mults), _array(Array1_int, v_mults),
                               int(degree_u), int(degree_v))


def _rebuild(source, geometries, transform, tolerance):
    builder = BRep_Builder()
    vertices, edges, edge_uses = {}, {}, {}

    def forward(shape):
        return shape.Oriented(TopAbs_FORWARD)

    def vertex(old, original_face, geometry):
        identity = bd.Vertex(TopoDS.Vertex(forward(old)))
        if identity not in vertices:
            value = TopoDS_Vertex()
            position = (gp_Pnt(*transform(BRep_Tool.Pnt_s(old).Coord())) if transform is not None
                        else geometry.Value(*BRep_Tool.Parameters_s(old, original_face).Coord()))
            builder.MakeVertex(value, position, tolerance)
            vertices[identity] = value
        return vertices[identity]

    def face(old):
        identity = TopoDS.Face(forward(old))
        new, geometry = TopoDS_Face(), geometries[bd.Face(identity)]
        builder.MakeFace(new, geometry, tolerance)
        for native_wire in bd.Face(identity).wires():
            wire = TopoDS_Wire()
            builder.MakeWire(wire)
            explore = BRepTools_WireExplorer(native_wire.wrapped, identity)
            while explore.More():
                original = explore.Current()
                key = TopoDS.Edge(forward(original))
                indexed = bd.Edge(key)
                if BRep_Tool.Degenerated_s(key):
                    raise ValueError("联动变形的裁剪环含退化边。")
                seam = BRep_Tool.IsClosed_s(key, identity)
                first, last = BRep_Tool.Range_s(key, identity)
                if indexed not in edges:
                    result = TopoDS_Edge()
                    builder.MakeEdge(result)
                    start, end = (vertex(TopExp.FirstVertex_s(key), identity, geometry),
                                  vertex(TopExp.LastVertex_s(key), identity, geometry))
                    builder.Add(result, start.Oriented(TopAbs_FORWARD))
                    builder.Add(result, end.Reversed())
                    builder.Range(result, first, last)
                    edges[indexed] = result
                result = edges[indexed]
                uv = BRep_Tool.CurveOnSurface_s(key, identity, first, last)
                if uv is None:
                    raise ValueError("该裁剪边没有可保留的二维参数曲线。")
                if seam:
                    reverse = BRep_Tool.CurveOnSurface_s(TopoDS.Edge(key.Reversed()), identity, first, last)
                    builder.UpdateEdge(result, uv, reverse, new, tolerance)
                else:
                    builder.UpdateEdge(result, uv, new, tolerance)
                builder.Range(result, new, first, last)
                builder.Add(wire, result.Oriented(original.Orientation()))
                if not seam:
                    edge_uses[indexed] = edge_uses.get(indexed, 0) + 1
                explore.Next()
            wire.Closed(native_wire.wrapped.Closed())
            builder.Add(new, wire)
        return new.Oriented(old.Orientation())

    def assemble(old):
        if old.ShapeType() not in (TopAbs_COMPOUND, TopAbs_SHELL):
            return face(TopoDS.Face(old))
        if old.ShapeType() == TopAbs_COMPOUND:
            container = TopoDS_Compound()
            builder.MakeCompound(container)
        else:
            container = TopoDS_Shell()
            builder.MakeShell(container)
        children = TopoDS_Iterator(old)
        while children.More():
            builder.Add(container, assemble(children.Value()))
            children.Next()
        container.Closed(old.Closed())
        return container

    rebuilt = assemble(source.wrapped)
    if not BRepLib.BuildCurves3d_s(rebuilt, tolerance):
        raise ValueError("曲面变形后的边界无法重建为三维曲线。")
    BRepLib.SameParameter_s(rebuilt, tolerance, True)
    return bd.Shape.cast(rebuilt), [edge for edge, count in edge_uses.items() if count == 2]


def _periodic_seams(surface, order):
    u0, u1, v0, v1 = surface.Bounds()
    reports = {}
    for along_u, periodic in ((True, surface.IsUPeriodic()), (False, surface.IsVPeriodic())):
        if not periodic:
            continue
        gap = 0.
        derivatives = [0.] * order
        for fraction in np.linspace(0, 1, 17):
            u, v = u0 + (u1 - u0) * fraction, v0 + (v1 - v0) * fraction
            first, last = ((u0, v), (u1, v)) if along_u else ((u, v0), (u, v1))
            gap = max(gap, surface.Value(*first).Distance(surface.Value(*last)))
            for degree in range(1, order + 1):
                for du in range(degree + 1):
                    a = surface.DN(*first, du, degree - du)
                    b = surface.DN(*last, du, degree - du)
                    derivatives[degree - 1] = max(derivatives[degree - 1], (a - b).Magnitude())
        reports["U" if along_u else "V"] = {"position_gap_mm": gap, "derivative_gaps": derivatives}
    return reports


def _deform_periodic_pole(source, feature):
    faces = source.faces()
    if len(faces) != 1:
        raise ValueError("周期控制点改形需要选择一张周期样条面。")
    face = faces[0]
    original = BRep_Tool.Surface_s(face.wrapped)
    if not isinstance(original, Geom_BSplineSurface) or not (original.IsUPeriodic() or original.IsVPeriodic()):
        raise ValueError("所选支撑面在 U、V 两个方向均未定义周期样条。")
    if abs(feature.amplitude) > feature.maximum_deviation + 1e-12:
        raise SurfaceError(f"该控制点的位移上界 {abs(feature.amplitude):g} mm 超过 {feature.maximum_deviation:g} mm。", face.edges()[:6])
    u, v = feature.periodic_pole
    geometry = original.Copy()
    if u > geometry.NbUPoles() or v > geometry.NbVPoles():
        raise ValueError(f"控制网尺寸为 {geometry.NbUPoles()} × {geometry.NbVPoles()}，请重新选择控制点。")
    movement = [0., 0., 0.]
    movement["XYZ".index(feature.motion)] = feature.amplitude
    geometry.SetPole(u, v, geometry.Pole(u, v).Translated(gp_Vec(*movement)))
    identity = bd.Face(TopoDS.Face(face.wrapped.Oriented(TopAbs_FORWARD)))
    result, seams = _rebuild(source, {identity: geometry}, None, feature.tolerance)
    if not result.is_valid or len(face.wires()) != len(result.faces()[0].wires()) or len(face.edges()) != len(result.edges()):
        raise ValueError("改形后无法保留原修剪环。")
    order = {"preserve": 1, "g2": 2, "g3": 3}[feature.continuity]
    checked = _periodic_seams(geometry, order)
    before = _periodic_seams(original, order) if feature.continuity == "preserve" else {}
    for axis, seam in checked.items():
        tolerances = before.get(axis, {}).get("derivative_gaps", [0.] * order)
        if seam["position_gap_mm"] > feature.tolerance or any(
            error > tolerance + feature.tolerance for error, tolerance in zip(seam["derivative_gaps"], tolerances)
        ):
            raise SurfaceError(f"周期方向 {axis} 在改形后未满足接缝连续性。", face.edges()[:6])
    return result, {"maximum_upper_bound_mm": abs(feature.amplitude), "face_count": 1, "inner_loops": len(face.inner_wires()),
                    "shared_edges": len(seams), "periodic_seams": checked, "periodic_pole": [u, v], "continuity": feature.continuity}


def deform(source, feature):
    if feature.periodic_pole:
        return _deform_periodic_pole(source, feature)
    faces = source.faces()
    if not faces or source.solids() or len(faces) > 48:
        raise ValueError("请选择最多包含 48 张面的片体或曲面壳。")
    parts = {bd.Face(TopoDS.Face(face.wrapped.Oriented(TopAbs_FORWARD))): _bezier_patches(face.wrapped) for face in faces}
    driver, motion = ("XYZ".index(axis) for axis in (feature.driver, feature.motion))
    coordinate_bounds = [patch[..., driver] / patch[..., 3] for patches, _, _ in parts.values() for row in patches for patch in row]
    # All inherited rational weights are positive, so the driver lies in the pooled control hull.
    low = float(min(values.min() for values in coordinate_bounds))
    high = float(max(values.max() for values in coordinate_bounds))
    if high - low < 1e-6:
        raise ValueError("所选曲面在展开方向没有足够的坐标跨度。")
    midpoint = (low + high) / 2

    def transform(point):
        result = list(point)
        s = (point[driver] - low) / (high - low)
        result[motion] += feature.amplitude * 4 * s * (1 - s)
        return tuple(result)

    origin = [0.] * 3
    origin[driver] = float(midpoint)
    cut = BRepAlgoAPI_Section(source.wrapped, gp_Pln(gp_Pnt(*origin), gp_Dir(*(axis == driver for axis in range(3)))), True)
    section = bd.Shape.cast(cut.Shape()).edges() if cut.IsDone() and not cut.Shape().IsNull() else []
    witness = tuple(section[0].position_at(0.5)) if section else None
    upper = abs(feature.amplitude)
    if upper > feature.maximum_deviation + 1e-10:
        position = "，最大偏差位于 (" + ", ".join(f"{value:.6g}" for value in witness) + ") mm" if witness else ""
        guides = list(section[:8]) if section else list(source.edges()[:6])
        raise SurfaceError(f"联动变形的全域位移上界 {upper:.6g} mm 超过 {feature.maximum_deviation:.6g} mm{position}。", guides)

    geometries = {face: _surface(patches, uk, vk, driver, motion, low, high, feature.amplitude)
                  for face, (patches, uk, vk) in parts.items()}
    for face, geometry in geometries.items():
        previous = BRep_Tool.Surface_s(face.wrapped)
        if previous.IsUPeriodic() and geometry.IsUClosed():
            geometry.SetUPeriodic()
        if previous.IsVPeriodic() and geometry.IsVClosed():
            geometry.SetVPeriodic()
    result, seams = _rebuild(source, geometries, transform, feature.tolerance)
    input_topology = sorted((len(face.wires()), len(face.edges())) for face in faces)
    output_topology = sorted((len(face.wires()), len(face.edges())) for face in result.faces())
    if not result.is_valid or output_topology != input_topology or len(source.shells()) != len(result.shells()):
        raise ValueError("变形无法在给定精度下保留全部修剪拓扑。")
    report = {"maximum_upper_bound_mm": upper, "maximum_at": transform(witness) if witness else None,
              "face_count": len(faces), "inner_loops": sum(loops - 1 for loops, _ in input_topology), "shared_edges": len(seams)}
    if feature.continuity != "preserve":
        request = SurfaceContinuity(first=feature.id, position_tolerance=feature.tolerance, curvature_tolerance=0.001,
                                    curvature_gradient_tolerance=0.0001 if feature.continuity == "g3" else None)
        for geometry, context in ((source, "原曲面"), (result, "变形后曲面")):
            diagnostics = measure_continuity({feature.id: geometry}, request)
            if len(diagnostics["boundaries"]) != len(seams) or diagnostics["status"] != feature.continuity:
                raise SurfaceError(f"{context}的共享边未全部达到 {feature.continuity.upper()}。", seams[:12])
        report["continuity"] = diagnostics["status"]
    return result, report
