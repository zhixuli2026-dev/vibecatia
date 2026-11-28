"""Exercise real wireframe artifacts and associative surface construction."""

from math import comb, cos, pi, sin, sqrt

import build123d as bd
import numpy as np
import pytest
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from pygltflib import GLTF2

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.inspection_model import SurfaceContinuity
from vibecatia.model import Document, SurfaceBlend, SurfaceFill, SurfaceFillet
from vibecatia.surface_editing import blend, fill, fillet
from vibecatia.surface_operations import _surface_extension, continuity
from vibecatia.surface_quality import close_shell, sewn_shell
from vibecatia.topology import _reference_for_edge


def curve(name, points, *, closed=False, spline=False):
    return {"id": name, "kind": "curve", "points": points, "closed": closed,
            "curve_type": "spline" if spline else "polyline"}


def make(features, *outputs):
    return rebuild(Document.model_validate({"features": features, "outputs": outputs}))


def _panel_net(identifier, x_range, y_range, axis, at, order, factor):
    terms = [(0, 0, 0.7), (2, 0, 0.002), (0, 2, 0.004), (1, 1, 0.001), (3, 0, 0.0002), (1, 2, 0.0001)]
    for exponent in range(order + 1):
        px, py = (exponent, 0) if axis == "x" else (0, exponent)
        terms.append((px, py, factor * comb(order, exponent) * (-at)**(order - exponent)))

    def bernstein(index, exponent, interval):
        start, stop = interval
        return sum(comb(exponent, digit) * start**(exponent - digit) * (stop - start)**digit * comb(index, digit) / comb(4, digit)
                   for digit in range(1 + min(index, exponent)))

    start_x, stop_x = x_range
    start_y, stop_y = y_range
    poles = [[[start_x + (stop_x - start_x) * u / 4, start_y + (stop_y - start_y) * v / 4,
               sum(c * bernstein(u, px, x_range) * bernstein(v, py, y_range) for px, py, c in terms)]
              for v in range(5)] for u in range(5)]
    return {"id": identifier, "kind": "surface_control_net", "degrees": [4, 4], "poles": poles}


def test_four_boundary_corner_patch_matches_trimmed_supports_and_rejects_incompatible_jets(tmp_path):
    supports = [_panel_net("west", (-4, 1), (0, 8), "x", 0, 4, 0.0004),
                _panel_net("east", (10, 14), (0, 8), "x", 10, 4, 0.0002),
                _panel_net("south", (0, 10), (-4, 0), "y", 0, 4, -0.0003),
                _panel_net("north", (0, 10), (8, 13), "y", 8, 4, 0.00035),
                _panel_net("damaged", (-4, 1), (0, 8), "x", 0, 3, 0.004)]
    supports.extend({"kind": "surface_trim", "id": name, "surface": source, "plane": "YZ", "offset": 0, "keep": "bottom"}
                    for name, source in (("trimmed", "west"), ("damaged_trimmed", "damaged")))
    feature = {"id": "corner", "kind": "surface_corner_patch", "position_tolerance": 0.0001, "curvature_gradient_tolerance": 1e-5}
    for field, source, side in (("u_min", "trimmed", "x_max"), ("u_max", "east", "x_min"),
                                ("v_min", "south", "y_max"), ("v_max", "north", "y_min")):
        feature[field] = {"source": source, "side": side, "continuity": "g3"}
    part = make([*supports, feature], "corner")
    step = tmp_path / "corner.step"
    part.export(step, "step")
    restored = bd.import_step(step)
    assert restored.is_valid and len(restored.faces()) == 1
    geometry = BRep_Tool.Surface_s(restored.faces()[0].wrapped)
    for u, v in ((0.13, 0.64), (0.37, 0.76), (0.66, 0.43), (0.97, 0.91)):
        x, y = 10 * u, 8 * v
        z = 0.7 + 0.002*x*x + 0.004*y*y + 0.001*x*y + 0.0002*x**3 + 0.0001*x*y*y
        assert geometry.Value(u, v).Coord() == pytest.approx((x, y, z), abs=1e-8)
        assert geometry.DN(u, v, 1, 2).Coord() == pytest.approx((0, 0, 10*8**2*0.0002), abs=1e-7)
    feature["u_min"]["source"] = "damaged_trimmed"
    with pytest.raises(GeometryError, match="U 最小侧接缝.*未达到 G3") as failure:
        make([*supports, feature], "corner")
    assert len(failure.value.guide_lines) == 3
    feature["u_min"]["continuity"] = "g2"
    recovered = make([*supports, feature], "corner")
    assert recovered.measurements()["surface_area"] == pytest.approx(part.measurements()["surface_area"], abs=1e-8)


def test_curved_projected_corner_panels_share_native_third_order_seams(tmp_path):
    def point(u, v):
        x = u + 0.15 * v * (8 - v)
        return x, v, 0.7 + 0.002*x*x + 0.004*v*v + 0.001*x*v + 0.0001*x*v*v

    fractions = np.linspace(0, 1, 5)
    basis = np.array([[comb(4, i) * t**i * (1 - t)**(4 - i) for i in range(5)] for t in fractions])
    supports = []
    ranges = ((-4, 0, 0, 8), (10, 14, 0, 8), (0, 10, -4, 0), (0, 10, 8, 13))
    for name, bounds in zip(("west", "east", "south", "north"), ranges):
        a, b, c, d = bounds
        values = np.array([[point(u, v) for v in np.linspace(c, d, 5)] for u in np.linspace(a, b, 5)])
        coefficients = np.stack([np.linalg.solve(basis, np.linalg.solve(basis, values[..., i]).T).T for i in range(3)], axis=-1)
        supports.append({"id": name, "kind": "surface_control_net", "degrees": (4, 4), "poles": coefficients.tolist()})

    initial = make(supports, *(support["id"] for support in supports))
    feature = {"id": "patch", "kind": "surface_corner_patch", "projection_mode": "curved", "panels": [2, 2],
               "position_tolerance": 0.0001, "curvature_gradient_tolerance": 0.00001}
    for field, body, coordinate in zip(("u_min", "u_max", "v_min", "v_max"), initial.output_shapes,
                                      (point(0, 4), point(10, 4), point(5, 0), point(5, 8))):
        edge = min(body.edges(), key=lambda item: item.distance_to(bd.Vector(coordinate)))
        feature[field] = {"source": body.label, "edge": _reference_for_edge(body.label, body, edge), "continuity": "g3"}
    model = make([*supports, feature], "patch")
    step = tmp_path / "curved-panels.step"
    model.export(step, "step")
    restored = bd.import_step(step)
    assert restored.is_valid and len(restored.shells()) == 1 and len(restored.faces()) == 4
    for face in restored.faces():
        geometry = BRep_Tool.Surface_s(face.wrapped)
        a, b, c, d = BRepTools.UVBounds_s(face.wrapped)
        for u, v in ((a, c), ((a + b) / 2, (c + d) / 2), (b, d)):
            assert geometry.Value(u, v).Coord() == pytest.approx(point(10*u, 8*v), abs=1e-7)
            assert geometry.DN(u, v, 1, 2).Coord() == pytest.approx((0, 0, -0.64), abs=2e-5)


def test_joint_surface_edit_respects_reference_panel_displacement_limit(tmp_path):
    supports = (("west", (-4, 0, 0, 8), 0.62), ("east", (10, 14, 0, 8), 0.62),
                ("south", (0, 10, -4, 0), 0.62), ("north", (0, 10, 8, 13), 0.62),
                ("first", (0, 5, 0, 8), 0.6), ("second", (5, 10, 0, 8), 0.6))
    nets = [{"id": name, "kind": "surface_control_net", "degrees": [1, 1],
             "poles": [[[x, y, height] for y in (c, d)] for x in (a, b)]} for name, (a, b, c, d), height in supports]
    feature = {"id": "adjust", "kind": "surface_corner_patch", "panels": [2, 1],
               "retention": {"sources": ["first", "second"], "maximum_deviation": 0.01}}
    for field, (name, _, _), side in zip(("u_min", "u_max", "v_min", "v_max"), supports,
                                       ("x_max", "x_min", "y_max", "y_min")):
        feature[field] = {"source": name, "side": side, "continuity": "g3"}
    with pytest.raises(GeometryError, match="曲面偏差 .*超过") as rejected:
        make([*nets, feature], "adjust")
    assert rejected.value.guide_lines
    feature["retention"]["maximum_deviation"] = 0.025
    part = make([*nets, feature], "adjust")
    report = part.measurements()["panel_retention"]["adjust"]
    assert report["maximum_deviation_mm"] == pytest.approx(0.02, abs=1e-8)
    assert report["rms_deviation_mm"] < 0.015
    assert report["sample_count"] == 441
    step = tmp_path / "retained-panels.step"
    part.export(step, "step")
    restored = bd.import_step(step)
    assert len(restored.faces()) == 2
    for face in restored.faces():
        a, b, c, d = BRepTools.UVBounds_s(face.wrapped)
        geometry = BRep_Tool.Surface_s(face.wrapped)
        assert geometry.Value((a + b) / 2, c).Z() == pytest.approx(0.62, abs=1e-7)
        assert abs(geometry.Value((a + b) / 2, (c + d) / 2).Z() - 0.6) < 0.01


def test_wireframe_exports_line_strip_in_cad_coordinates(tmp_path):
    model = make([curve("guide", [[0, 0, 0], [10, 20, 0], [10, 20, 30]])], "guide")
    assert model.measurements()["curve_length"] == pytest.approx(500**0.5 + 30)
    path = tmp_path / "guide.glb"
    model.export(path, "glb")
    glb = GLTF2().load_binary(path)
    assert len(glb.meshes[0].primitives) == 2
    assert all(primitive.mode == 3 for primitive in glb.meshes[0].primitives)
    assert min(accessor.min[2] for accessor in glb.accessors) == pytest.approx(-0.02)
    with pytest.raises(GeometryError, match="线框没有"):
        model.export(tmp_path / "bad.stl", "stl")


def test_extrude_trim_offset_and_thicken(tmp_path):
    base = [curve("line", [[0, 0, 0], [30, 0, 0]]),
            {"id": "panel", "kind": "surface_extrude", "curve": "line", "axis": "Y", "distance": 20}]
    assert make(base, "panel").measurements()["surface_area"] == pytest.approx(600)
    trimmed = {"id": "trimmed", "kind": "surface_trim", "surface": "panel", "plane": "YZ", "offset": 15}
    assert make([*base, trimmed], "trimmed").measurements()["surface_area"] == pytest.approx(300)
    shifted = {"id": "offset", "kind": "surface_offset", "surface": "panel", "distance": 2}
    result = make([*base, shifted], "offset")
    assert result.measurements()["surface_area"] == pytest.approx(600)
    assert abs(result.measurements()["maximum"][2]) == pytest.approx(2)
    thick = {"id": "solid", "kind": "surface_thicken", "surface": "panel", "thickness": 3}
    assert make([*base, thick], "solid").measurements()["volume"] == pytest.approx(1800)

    result = make(base, "line", "panel")
    mixed = tmp_path / "mixed.glb"
    result.export(mixed, "glb")
    glb = GLTF2().load_binary(mixed)
    assert {primitive.mode for mesh in glb.meshes for primitive in mesh.primitives} >= {3, 4}
    path = tmp_path / "surface.step"
    result.export(path, "step")
    assert not bd.import_step(path).solids()
    assert bd.import_step(path).faces()


def test_fill_projection_intersection_and_sewing_share_exact_edges():
    a = curve("border", [[0, 0, 0], [30, 0, 0], [30, 20, 0], [0, 20, 0]], closed=True)
    surface = {"id": "ground", "kind": "surface_fill", "curve": "border"}
    guide = curve("guide", [[5, 10, 5], [25, 10, 5]])
    projected = {"id": "projection", "kind": "curve_projection", "curve": "guide", "target": "ground"}
    assert make([a, surface, guide, projected], "projection").measurements()["curve_length"] == pytest.approx(20)

    upright = curve("upright", [[15, 0, -5], [15, 0, 5]])
    other = {"id": "wall", "kind": "surface_extrude", "curve": "upright", "axis": "Y", "distance": 20}
    line = {"id": "intersection", "kind": "surface_intersection", "first": "ground", "second": "wall"}
    assert make([a, surface, upright, other, line], "intersection").measurements()["curve_length"] == pytest.approx(20)

    edge = curve("other_edge", [[30, 0, 0], [50, 0, 0]])
    second = {"id": "right", "kind": "surface_extrude", "curve": "other_edge", "axis": "Y", "distance": 20}
    join = {"id": "sewn", "kind": "surface_join", "surfaces": ["ground", "right"]}
    assert make([a, surface, edge, second, join], "sewn").measurements()["surface_area"] == pytest.approx(1000)


def test_surface_revolution_loft_and_sweep():
    vertical = curve("profile", [[10, 0, 0], [10, 0, 20]])
    revolve = {"id": "cylinder", "kind": "surface_revolve", "curve": "profile"}
    tube = make([vertical, revolve], "cylinder")
    assert tube.measurements()["surface_area"] == pytest.approx(400 * pi)

    base = curve("bottom", [[0, 0, 0], [20, 0, 0]])
    upper = curve("top", [[0, 0, 15], [20, 0, 15]])
    loft = {"id": "lofted", "kind": "surface_loft", "sections": ["bottom", "top"]}
    assert make([base, upper, loft], "lofted").measurements()["surface_area"] == pytest.approx(300)

    guide = curve("path", [[0, 0, 0], [0, 0, 15]])
    sweep = {"id": "swept", "kind": "surface_sweep", "curve": "bottom", "path": "path"}
    assert make([base, guide, sweep], "swept").measurements()["surface_area"] == pytest.approx(300)


def test_tangent_extension_and_analytic_surface_extension():
    guide = curve("lead", [[0, 0, 0], [30, 0, 0]])
    extended = {"id": "longer", "kind": "curve_extend", "curve": "lead", "distance": 5, "end": "start"}
    line = make([guide, extended], "longer").measurements()
    assert line["curve_length"] == pytest.approx(35) and line["minimum"][0] == pytest.approx(-5)

    vertical = curve("profile", [[10, 0, 0], [10, 0, 20]])
    revolve = {"id": "tube", "kind": "surface_revolve", "curve": "profile"}
    extension = {"id": "grow", "kind": "surface_extend", "surface": "tube", "side": "v_max", "distance": 5}
    measured = make([vertical, revolve, extension], "grow").measurements()
    assert measured["size"] == pytest.approx([20, 20, 25])
    assert measured["surface_area"] == pytest.approx(500 * pi)
    with pytest.raises(GeometryError, match="周期"):
        make([vertical, revolve, {**extension, "side": "u_max"}], "grow")


def test_surface_cutter_and_boundary_continuity_measurements():
    support = curve("left_border", [[0, 0, 0], [30, 0, 0], [30, 20, 0], [0, 20, 0]], closed=True)
    left = {"id": "floor", "kind": "surface_fill", "curve": "left_border"}
    blade = curve("cutting_line", [[15, -5, -5], [15, 25, -5]])
    cutter = {"id": "blade", "kind": "surface_extrude", "curve": "cutting_line", "axis": "Z", "distance": 10}
    split = {"id": "half", "kind": "surface_trim", "surface": "floor", "tool": "blade", "witness": [3, 10, 0]}
    assert make([support, left, blade, cutter, split], "half").measurements()["surface_area"] == pytest.approx(300)
    with pytest.raises(GeometryError, match="多个候选"):
        make([support, left, blade, cutter, {**split, "witness": [15, 10, 0]}], "half")

    description = SurfaceContinuity(first="floor", second="second")
    for offset, height, state, angle in ((0, 0, "g1", 0), (0, 10 / sqrt(3), "g0", 30), (2, 0, "disconnected", None)):
        x = 30 + offset
        second_border = curve("right_border", [[x, 0, 0], [x + 10, 0, height],
            [x + 10, 20, height], [x, 20, 0]], closed=True)
        second = {"id": "second", "kind": "surface_fill", "curve": "right_border"}
        operations = make([support, left, second_border, second], "floor", "second")
        report = continuity(operations.features, description)
        assert report["status"] == state
        assert report["minimum_boundary_distance_mm"] == pytest.approx(offset)
        if angle is not None:
            assert report["maximum_normal_angle_deg"] == pytest.approx(angle, abs=1e-6)
            assert len(report["boundaries"]) == 1


def test_b_spline_extension_preserves_the_original_shape_and_derivative():
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.collections import Array1_double, Array1_int, Array2_gp_Pnt
    from OCP.Geom import Geom_BSplineSurface
    from OCP.gp import gp_Pnt, gp_Vec

    def values(kind, *items):
        values = kind(1, len(items))
        for index, item in enumerate(items, 1):
            values.SetValue(index, item)
        return values

    poles = Array2_gp_Pnt(1, 4, 1, 2)
    for u, (x, z) in enumerate(((0, 0), (5, 1), (15, 6), (20, 10)), 1):
        for v in (1, 2):
            poles.SetValue(u, v, gp_Pnt(x, (v - 1) * 10, z))
    base = Geom_BSplineSurface(poles, values(Array1_double, 0, 0.5, 1), values(Array1_double, 0, 1),
                               values(Array1_int, 3, 1, 3), values(Array1_int, 2, 2), 2, 1)
    face = bd.Face(BRepBuilderAPI_MakeFace(base, 0, 1, 0, 1, 1e-7).Face())
    extended = _surface_extension(face, "u_max", 4)
    surface = BRep_Tool.Surface_s(extended.wrapped)
    assert isinstance(surface, Geom_BSplineSurface)
    assert extended.is_valid and extended.area > face.area
    assert surface.Bounds()[1] > 1
    for u in (0, 0.25, 0.56, 0.9, 1):
        assert surface.Value(u, 0.5).Coord() == pytest.approx(base.Value(u, 0.5).Coord(), abs=1e-8)
    before, after = gp_Vec(), gp_Vec()
    base.D1(1, 0.5, gp_Pnt(), before, gp_Vec())
    surface.D1(1, 0.5, gp_Pnt(), after, gp_Vec())
    assert after.Coord() == pytest.approx(before.Coord(), abs=1e-8)
    final = _surface_extension(extended, "v_min", 2)
    assert final.bounding_box().min.Y == pytest.approx(-2)


def test_sewing_tolerance_segmented_seams_and_curvature():
    def panel(x, y=10, length=20):
        return bd.Face.make_rect(10, length, bd.Plane(origin=(x, y, 0)))

    left, right = panel(-5), panel(5.0001)
    with pytest.raises(ValueError, match="缝合容差"):
        sewn_shell([left, right], 1e-6)
    sewn = sewn_shell([left, right], 0.001)
    assert len(sewn.faces()) == 2
    assert right.bounding_box().min.X == pytest.approx(0.0001)
    check = SurfaceContinuity(first="left", second="right", curvature_tolerance=0.001)
    segmented = bd.Compound(children=[panel(5, 5, 10), panel(5, 15, 10)])
    report = continuity({"left": left, "right": segmented}, check)
    assert report["status"] == "g2"
    assert [item["length_mm"] for item in report["boundaries"]] == pytest.approx([10, 10])

    arc = bd.Edge.make_three_point_arc((0, 0, 0), (10*sin(pi/8), 0, 10*(1-cos(pi/8))), (10*sin(pi/4), 0, 10*(1-cos(pi/4))))
    cylinder = bd.Face.extrude(arc, bd.Vector(0, 20, 0))
    curved = continuity({"left": left, "right": cylinder}, check)
    assert curved["status"] == "g1"
    assert curved["maximum_curvature_difference_per_mm"] == pytest.approx(0.1)
    joined = sewn_shell([left, cylinder], 1e-6)
    internal = continuity({"shell": joined}, SurfaceContinuity(first="shell", curvature_tolerance=0.001))
    assert internal["status"] == "g1"
    assert len(internal["boundaries"]) == 1 and len(internal["open_boundaries"]) == 6
    with pytest.raises(ValueError, match="开边"):
        close_shell(joined)
    solid = close_shell(sewn_shell(bd.Solid.make_box(10, 20, 30).faces(), 0.001))
    assert solid.volume == pytest.approx(6000)


def test_blend_matches_both_supports_and_rebuilds():
    first = [curve("baseline", [[-10, 0, 0], [0, 0, 0]]),
             {"id": "left", "kind": "surface_extrude", "curve": "baseline", "axis": "Y", "distance": 20}]
    bridge = {"id": "bridge", "kind": "surface_blend",
              "first": {"source": "left", "side": "x_max", "continuity": "g1"},
              "second": {"source": "right", "side": "x_min", "continuity": "g2"}}
    for x in (10, 16):
        second = [curve("rising", [[x, 0, 3], [x + 10, 0, 3]]),
                  {"id": "right", "kind": "surface_extrude", "curve": "rising", "axis": "Y", "distance": 20}]
        result = make([*first, *second, bridge], "bridge")
        assert result.measurements()["size"] == pytest.approx([x, 20, 3], abs=1e-5)
        for name in ("left", "right"):
            report = continuity(result.features, SurfaceContinuity(first=name, second="bridge", curvature_tolerance=0.001))
            assert report["status"] == "g2"


def test_g3_reports_exact_curvature_gradient_and_matches_curved_supports():
    left = bd.Face.make_rect(10, 20, bd.Plane(origin=(-5, 10, 0)))
    cubic = bd.Edge.make_bezier((0, 0, 0), (10 / 3, 0, 0), (20 / 3, 0, 0), (10, 0, 1))
    witness = bd.Face.extrude(cubic, bd.Vector(0, 20, 0))
    right = witness.translate((10, 0, 3))
    tolerance = {"curvature_tolerance": 0.000001, "curvature_gradient_tolerance": 0.000001}
    report = continuity({"left": left, "witness": witness}, SurfaceContinuity(first="left", second="witness", **tolerance))
    assert report["status"] == "g2"
    assert report["maximum_curvature_gradient_difference_per_mm2"] == pytest.approx(0.006)
    assert report["boundaries"][0]["curvature_gradient_at"][0] == pytest.approx(0)
    shapes = {"left": left, "right": right}
    built = blend(shapes, SurfaceBlend(kind="surface_blend", id="bridge", **tolerance,
        first={"source": "left", "side": "x_max", "continuity": "g3"},
        second={"source": "right", "side": "x_min", "continuity": "g3"}))
    for support in shapes:
        report = continuity({**shapes, "bridge": built}, SurfaceContinuity(first=support, second="bridge", **tolerance))
        assert report["status"] == "g3"
        assert report["maximum_curvature_gradient_difference_per_mm2"] < 1e-9


def test_curved_support_continuity_and_variable_radius_fillet():
    left = bd.Face.make_rect(10, 20, bd.Plane(origin=(-5, 10, 0)))
    arc = bd.Edge.make_three_point_arc((10, 0, 3), (10 + 15*sin(pi/8), 0, 3 + 15*(1-cos(pi/8))),
                                     (10 + 15*sin(pi/4), 0, 3 + 15*(1-cos(pi/4))))
    cylinder = bd.Face.extrude(arc, bd.Vector(0, 20, 0))
    first = {"source": "left", "side": "x_max", "continuity": "g1"}
    second = {"source": "cylinder", "side": "x_min", "continuity": "g2"}
    shapes = {"left": left, "cylinder": cylinder}
    bridge = blend(shapes, SurfaceBlend(kind="surface_blend", id="bridge", first=first, second=second))
    incident = []
    for edge in bridge.edges():
        if abs(edge.position_at(0).Y - edge.position_at(1).Y) < 1e-6:
            name = "side" + str(len(incident))
            shapes[name] = bd.Wire(edge)
            incident.append({"source": name})
    feature = SurfaceFill(kind="surface_fill", id="fill", boundaries=[first, second, *incident], tolerance=0.001)
    patch = fill(feature, shapes, shapes.__getitem__, float)
    report = continuity({**shapes, "patch": patch}, SurfaceContinuity(first="cylinder", second="patch", curvature_tolerance=0.001))
    assert report["status"] == "g2"
    assert report["maximum_curvature_difference_per_mm"] < 1e-5
    assert patch.area == pytest.approx(bridge.area, rel=1e-5)

    wall = bd.Face.make_rect(10, 20, bd.Plane(origin=(0, 10, 5), x_dir=(0, 0, 1), z_dir=(1, 0, 0)))
    shell = sewn_shell([left, wall], 0.001)
    edge = next(item for item in shell.edges() if sum(any(other.is_same(item) for other in face.edges())
                                                     for face in shell.faces()) == 2)
    feature = SurfaceFillet(kind="surface_fillet", id="fillet", boundary={"source": "shell",
                            "edge": _reference_for_edge("shell", shell, edge)}, radius=1, end_radius=2)
    outcome = fillet({"shell": shell}, feature, float)
    assert outcome.is_valid and len(outcome.faces()) == 3


def test_rigid_healing_uses_two_edges_and_limits_whole_face_motion(tmp_path):
    angle = 2 * pi / 180
    rectangles = {
        "left": [(-5, 0, 0), (0, 0, 0), (0, 10, 0), (-5, 10, 0)],
        "front": [(0, -5, 0), (10, -5, 0), (10, 0, 0), (0, 0, 0)],
        "tilted": [(x + .04, y * cos(angle) + .02, y * sin(angle) + .01)
                   for x, y in ((0, 0), (10, 0), (10, 10), (0, 10))],
    }
    features = [feature for name, points in rectangles.items() for feature in (
        curve(name + "Loop", points, closed=True), {"id": name, "kind": "surface_fill", "curve": name + "Loop"},
    )]
    repair = {"id": "healed", "kind": "surface_heal", "maximum_displacement": 0.45,
              "fixed": {"source": "left", "side": "x_max"}, "moving": {"source": "tilted", "side": "x_min"},
              "rigid_reference": {"fixed": {"source": "front", "side": "y_max"},
                                  "moving": {"source": "tilted", "side": "y_min"}}}
    joined = {"id": "sewn", "kind": "surface_join", "surfaces": ["left", "front", "healed"]}
    with pytest.raises(GeometryError, match="修复位移上界"):
        make([*features, {**repair, "maximum_displacement": 0.15}], "healed")
    with pytest.raises(GeometryError, match="两条不同"):
        make([*features, {**repair, "rigid_reference": {"fixed": repair["fixed"], "moving": repair["moving"]}}], "healed")
    model = make([*features, repair, joined], "sewn")
    original, healed = [model.features[name] for name in ("tilted", "healed")]
    assert original.bounding_box().max.Z == pytest.approx(.01 + 10 * sin(angle))
    assert healed.bounding_box().max.Z == pytest.approx(0, abs=1e-7)
    assert healed.area == pytest.approx(original.area)
    assert model.measurements()["surface_area"] == pytest.approx(200)
    report = continuity(model.features, SurfaceContinuity(first="sewn", curvature_tolerance=1e-6))
    assert report["status"] == "g2" and len(report["boundaries"]) == 2
    assert report["minimum_boundary_distance_mm"] == pytest.approx(0, abs=1e-7)
    step = tmp_path / "repaired.step"
    model.export(step, "step")
    read = bd.import_step(step)
    assert len(read.shells()) == 1 and len(read.faces()) == 3
    assert read.area == pytest.approx(200)


def test_local_healing_and_boundary_trim_and_untrim():
    left = [curve("lower", [[-10, 0, 0], [0, 0, 0]]),
            {"id": "left", "kind": "surface_extrude", "curve": "lower", "axis": "Y", "distance": 20}]
    right = [curve("upper", [[0.02, 0, 0], [10, 0, 0]]),
             {"id": "right", "kind": "surface_extrude", "curve": "upper", "axis": "Y", "distance": 20}]
    repair = {"id": "healed", "kind": "surface_heal", "maximum_displacement": 0.05,
              "fixed": {"source": "left", "side": "x_max"}, "moving": {"source": "right", "side": "x_min"}}
    boundary = {"id": "edge", "kind": "surface_boundary", "boundary": {"source": "healed", "side": "x_min"}}
    joined = {"id": "sewn", "kind": "surface_join", "surfaces": ["left", "healed"]}
    result = make([*left, *right, repair, boundary, joined], "sewn", "edge")
    assert result.features["right"].bounding_box().min.X == pytest.approx(0.02)
    assert result.features["edge"].length == pytest.approx(20)
    assert result.measurements()["surface_area"] == pytest.approx(399.6)
    with pytest.raises(GeometryError, match="超过"):
        make([*left, *right, {**repair, "maximum_displacement": 0.01}], "healed")

    cutter = curve("knife", [[-5, 0, 0], [-5, 20, 0]])
    trim = {"id": "clipped", "kind": "surface_trim", "surface": "left", "tool": "knife", "witness": [-2, 10, 0]}
    assert make([*left, cutter, trim], "clipped").measurements()["surface_area"] == pytest.approx(100)
    hole = curve("hole", [[-4, 1, 0], [-2, 1, 0], [-2, 3, 0], [-4, 3, 0]], closed=True)
    outer = curve("outer", [[-10, 0, 0], [0, 0, 0], [0, 20, 0], [-10, 20, 0]], closed=True)
    fill = {"id": "filled", "kind": "surface_fill", "curve": "outer", "inner_curves": ["hole"]}
    untrim = {"id": "cleared", "kind": "surface_untrim", "surface": "filled"}
    result = make([outer, hole, fill, untrim], "cleared")
    assert result.features["filled"].area == pytest.approx(196)
    assert result.measurements()["surface_area"] == pytest.approx(200)


def test_gated_loft_passes_guides_and_failed_edit_is_rejected():
    guides = [curve("guide_a", [[0, 0, 0], [0, 10, 2], [0, 20, 0]], spline=True),
              curve("guide_b", [[20, 0, 0], [20, 10, 2], [20, 20, 0]], spline=True)]
    sections = [curve(f"section{i}", [[0, y, z], [10, y, z + 3], [20, y, z]], spline=True)
                for i, (y, z) in enumerate(((0, 0), (10, 2), (20, 0)))]
    loft = {"kind": "surface_loft", "id": "roof", "sections": [item["id"] for item in sections], "guides": ["guide_a", "guide_b"]}
    sample = make([*guides, *sections, loft], "roof")
    assert sample.measurements()["size"] == pytest.approx([20, 20, 5], abs=1e-5)
    for part in [*guides, *sections]:
        wire = sample.features[part["id"]]
        assert all(sample.shape.distance_to(wire.position_at(fraction)) < 1e-4 for fraction in (0.1, 0.21, 0.7, 0.9))
    sections[1]["points"][0][0] = 0.25
    with pytest.raises(GeometryError, match="交点"):
        make([*guides, *sections, loft], "roof")


def test_law_sweep_control_net_and_rational_curve():
    profile = curve("profile", [[0, 0, 0], [10, 0, 0]])
    path = curve("path", [[0, 0, 0], [0, 0, 20]])
    rail = curve("rail", [[10, 0, 0], [20, 0, 20]])
    sweep = {"kind": "surface_sweep", "id": "swept", "curve": "profile", "path": "path"}
    for law in ({"scale": [1, 2]}, {"guide": "rail"}):
        result = make([profile, path, rail, {**sweep, **law}], "swept")
        assert result.measurements()["surface_area"] == pytest.approx(300)
        assert result.measurements()["size"] == pytest.approx([20, 0, 20], abs=1e-5)
    poles = {"kind": "surface_control_net", "id": "net", "degrees": [2, 2],
             "poles": [[[x, y, 2 if x == 5 else 0] for y in (0, 5, 10)] for x in (0, 5, 10)]}
    edit = {"kind": "surface_pole_edit", "id": "edited", "surface": "net", "u": 2, "v": 2, "displacement": [0, 0, 4]}
    result = make([poles, edit], "edited")
    assert result.features["net"].position_at(0.5, 0.5).Z == pytest.approx(1)
    assert result.features["edited"].position_at(0.5, 0.5).Z == pytest.approx(2)
    for kind in ("bezier", "nurbs"):
        rational = {"kind": "curve", "id": "arc", "curve_type": kind,
                    "points": [[10, 0, 0], [10, 10, 0], [0, 10, 0]], "weights": [1, 1 / sqrt(2), 1]}
        assert make([rational], "arc").measurements()["curve_length"] == pytest.approx(5 * pi)
def test_exact_refinement_preserves_rational_trim_and_uv_derivatives(tmp_path):
    poles = [[(x, y, 0.005 * (x*x + y*y)) for y in (0, 10, 20, 30)] for x in (0, 10, 20, 30)]
    base = [
        {"id": "patch", "kind": "surface_control_net", "poles": poles, "weights": [[1, 1.2, 1, 1]] * 4},
        {"id": "trim", "kind": "surface_trim", "surface": "patch", "plane": "YZ", "offset": 11, "keep": "top"},
    ]
    feature = {"id": "refined", "kind": "surface_reparameterize", "surface": "trim",
               "u_degree": 5, "v_degree": 4, "u_knots": [0.25, 0.74], "v_knots": [0.3], "bounds": [-2, 3, 4, 8]}
    result = make([*base, feature], "refined")
    original, refined = result.features["trim"], result.shape
    reference, new_surface = [BRep_Tool.Surface_s(shape.wrapped) for shape in (original, refined)]
    assert refined.is_valid and len(refined.edges()) == len(original.edges()) == 4
    assert refined.area == pytest.approx(original.area, abs=1e-6)
    assert (reference.UDegree(), reference.VDegree()) == (3, 3)
    assert (new_surface.UDegree(), new_surface.VDegree()) == (5, 4)
    assert new_surface.Bounds() == pytest.approx((-2, 3, 4, 8))
    assert [new_surface.UKnot(i) for i in range(1, 5)] == pytest.approx([-2, -0.75, 1.7, 3])
    assert BRepTools.UVBounds_s(refined.wrapped) == pytest.approx((-2 + 5 * 11 / 30, 3, 4, 8))
    for u, v in [(0.42, 0.28), (0.58, 0.51), (0.83, 0.71)]:
        remapped = (5 * u - 2, 4 * v + 4)
        assert reference.Value(u, v).Distance(new_surface.Value(*remapped)) < 1e-10
        for i, j in [(1, 0), (0, 1), (2, 0), (1, 1), (0, 3), (2, 1)]:
            recovered = new_surface.DN(*remapped, i, j).Multiplied(5**i * 4**j)
            assert reference.DN(u, v, i, j).Subtracted(recovered).Magnitude() < 1e-8
    path = tmp_path / "refined.step"
    result.export(path, "step")
    imported = bd.import_step(path).faces()[0]
    assert imported.is_valid and len(imported.edges()) == 4
    assert BRep_Tool.Surface_s(imported.wrapped).UDegree() == 5
    assert imported.area == pytest.approx(original.area, abs=1e-5)
    with pytest.raises(GeometryError, match="降低次数"):
        make([*base, {**feature, "u_degree": 2}], "refined")


def test_bounded_g3_match_replaces_a_trimmed_band_and_preserves_the_rest():
    base = [
        curve("edge", [(-20, 0, 0), (0, 0, 0)]),
        {"id": "fixed", "kind": "surface_extrude", "curve": "edge", "axis": "Y", "distance": 25},
        {"id": "net", "kind": "surface_control_net",
         "poles": [[(x, y, 0.2) for y in (0, 8, 17, 25)] for x in (-1, 9, 19, 29)]},
        {"id": "trim", "kind": "surface_trim", "surface": "net", "plane": "YZ", "offset": 0},
    ]
    match = {"id": "matched", "kind": "surface_match", "offset": 7, "maximum_deviation": 0.3,
             "first": {"source": "fixed", "side": "x_max", "continuity": "g3"},
             "second": {"source": "trim", "side": "x_min", "continuity": "g3"}}
    result = make([*base, match], "matched")
    assert result.shape.is_valid and len(result.shape.faces()) == 2
    kept = next(face for face in result.shape.faces() if face.bounding_box().max.X > 28)
    assert kept.area == pytest.approx(22 * 25)
    for x in (8, 16, 28):
        assert kept.distance_to(bd.Vector(x, 12, 0.2)) < 1e-9
    for second in (None, "fixed"):
        report = continuity(result.features, SurfaceContinuity(
            first="matched", second=second, position_tolerance=1e-5, angle_tolerance=0.01,
            curvature_tolerance=1e-4, curvature_gradient_tolerance=1e-6,
        ))
        assert report["status"] == "g3"
        assert report["maximum_curvature_gradient_difference_per_mm2"] < 1e-6
    with pytest.raises(GeometryError, match="最大采样偏差"):
        make([*base, {**match, "maximum_deviation": 0.19}], "matched")
    with pytest.raises(GeometryError, match="替换一侧"):
        make([*base, {**match, "keep": "bottom"}], "matched")


def test_orthogonal_three_face_corner_has_one_spherical_patch_and_tangent_connections():
    features = []
    for name, points, axis, distance in (
        ("right", [(20, 0, 0), (20, 25, 0)], "Z", 30),
        ("rear", [(20, 25, 0), (0, 25, 0)], "Z", 30),
        ("top", [(0, 0, 30), (20, 0, 30)], "Y", 25),
    ):
        features.extend([curve(name + "line", points),
                         {"id": name, "kind": "surface_extrude", "curve": name + "line", "axis": axis, "distance": distance}])
    features.append({"id": "shell", "kind": "surface_join", "surfaces": ["right", "rear", "top"]})
    transition = {"id": "corner", "kind": "surface_corner", "surface": "shell", "point": [20, 25, 30], "radius": 2}
    result = make([*features, transition], "corner")
    assert result.shape.is_valid
    types = [face.geom_type for face in result.shape.faces()]
    assert types.count(bd.GeomType.PLANE) == types.count(bd.GeomType.CYLINDER) == 3
    [sphere] = [face for face in result.shape.faces() if face.geom_type == bd.GeomType.SPHERE]
    assert sphere.area == pytest.approx(2 * pi)
    assert BRepAdaptor_Surface(sphere.wrapped).Sphere().Radius() == pytest.approx(2)
    checks = continuity(result.features, SurfaceContinuity(first="corner", position_tolerance=1e-5, angle_tolerance=0.01))
    assert checks["status"] == "g1" and checks["maximum_normal_angle_deg"] < 1e-5
    with pytest.raises(GeometryError, match="三条边"):
        make([*features, {**transition, "point": [0, 0, 30]}], "corner")


