"""Verify extended CAD geometry, drawing delivery, and semantic PMI independently of the UI."""

from io import StringIO
from math import asin, asinh, cos, degrees, dist, pi, radians, sin, sqrt, tan
import re
from uuid import uuid4

import build123d as bd
import ezdxf
import numpy as np
import pytest
from OCP.collections import Sequence_TDF_Label
from OCP.IFSelect import IFSelect_RetDone
from OCP.StepDimTol import (StepDimTol_DatumReferenceCompartment, StepDimTol_FlatnessTolerance,
                           StepDimTol_GeometricToleranceRelationship)
from OCP.StepRepr import StepRepr_CompositeGroupShapeAspect
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPControl import STEPControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDimTolObjects import (
    XCAFDimTolObjects_GeomToleranceMatReqModif_L, XCAFDimTolObjects_GeomToleranceMatReqModif_M,
    XCAFDimTolObjects_GeomToleranceType_Perpendicularity,
    XCAFDimTolObjects_GeomToleranceType_Position, XCAFDimTolObjects_GeomToleranceTypeValue_Diameter,
)
from OCP.XCAFDoc import XCAFDoc_Datum, XCAFDoc_DimTolTool, XCAFDoc_DocumentTool, XCAFDoc_GeomTolerance, XCAFDoc_ShapeTool

from vibecatia import assembly_agent, kinematics, laminate, machining, model, sheet_metal
from vibecatia.assembly import evaluate as evaluate_assembly, proximity
from vibecatia.assembly_model import Assembly, AssemblySource, ContactRun, PartSource
from vibecatia.drawing import evaluate
from vibecatia.drawing_model import Drawing
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.inspection_model import Mechanism
from vibecatia.mold_motion import continuous
from vibecatia.mold_tooling import _intersection


def block():
    return model.Document.model_validate({"features": [
        {"id": "profile", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 40, "height": 20}]},
        {"id": "solid", "kind": "extrude", "sketch": "profile", "distance": 6},
    ], "outputs": ["solid"]})


def test_oblique_mold_staged_interlock_sweeps_real_tooling_and_roundtrips_step(tmp_path):
    tilt = radians(12)
    c, s = cos(tilt), sin(tilt)
    features = block().model_dump()["features"]
    features[-1]["distance"] = 10
    features.extend([
        {"id": "bore", "kind": "sketch", "plane": "YZ", "offset": 20,
         "profiles": [{"kind": "circle", "diameter": 4, "center": [0, 6]}]},
        {"id": "part", "kind": "pocket", "body": "solid", "sketch": "bore", "depth": 8},
        {"id": "tilted", "kind": "transform", "source": "part", "axis": "Y", "angle": 12, "translation": [0, 0, 0]},
    ])
    feature = {"kind": "mold_tooling", "id": "tool", "body": "tilted", "opening_direction": [s, 0, c], "parting_offset": 3,
               "stock_margin": 4, "opening_mm": 8, "opening_samples": 5,
               "side_pulls": [{"id": "slide1", "side": "+X", "origin": [11, -4, 1.55], "size": [20, 8, 4.6],
                               "direction": [c, 0, -s], "stroke_mm": 20}],
               "opening_interlocks": [{"component": "halves", "requires": "slide1", "minimum_mm": 20}]}
    slide = {"component": "slide1", "target_mm": 20}
    opening = {"component": "halves", "target_mm": 8}

    def run(order):
        doc = model.Document.model_validate({"features": [*features, {**feature, "opening_sequence": order}], "outputs": ["tool"]})
        part = rebuild(doc)
        return part, part.measurements()["molds"]["tool"]

    _, interrupted = run([opening, slide])
    assert interrupted["opening_program"]["positions_mm"] == {"slide1": 0, "halves": 0}
    assert interrupted["opening_program"]["status"] == "blocked"
    part, report = run([slide, opening])
    assert report["opening_program"]["status"] == "sampled_clear"
    assert report["maximum_overlap_mm3"] == pytest.approx(0, abs=1e-6)
    assert report["parting_area_mm2"] == pytest.approx(800, abs=1e-6)
    assert report["parting_length_mm"] == pytest.approx(120, abs=1e-6)
    assert report["product_volume_mm3"] == pytest.approx(8000 - 32 * pi, abs=1e-6)
    expected_volume = (40*c + 10*s + 8) * 28 * (40*s + 10*c + 8)
    path = tmp_path / "angled-tooling.step"
    part.export(path, "step")
    tool = bd.import_step(path)
    assert tool.is_valid and len(tool.solids()) == 3
    assert sorted(shape.volume for shape in tool.solids()) == pytest.approx(sorted([
        report["core_volume_mm3"], report["cavity_volume_mm3"], report["side_pulls"][0]["volume_mm3"],
    ]), abs=1e-6)
    assert report["product_volume_mm3"] + sum(shape.volume for shape in tool.solids()) == pytest.approx(expected_volume, abs=1e-5)


def test_freeform_mold_parting_splits_native_closed_solids_and_checks_surface_range(tmp_path):
    document = block().model_dump()
    sheet = {"id": "parting", "kind": "surface_control_net", "degrees": [2, 1],
             "poles": [[[x, y, z] for y in (-15, 15)] for x, z in ((-25, 4.25), (0, 1.75), (25, 4.25))]}
    feature = {"id": "tool", "kind": "mold_tooling", "body": "solid", "parting_surface": "parting",
               "stock_margin": 4, "opening_mm": 8, "opening_samples": 3}
    document["features"].extend([sheet, feature])
    document["outputs"] = ["tool"]
    result = rebuild(model.Document.model_validate(document))
    report = result.measurements()["molds"]["tool"]
    arc = 20 * sqrt(1 + 0.08**2) + asinh(0.08) / 0.004
    assert report["parting_area_mm2"] == pytest.approx(20 * arc, abs=1e-6)
    assert report["parting_length_mm"] == pytest.approx(2 * arc + 40, abs=1e-6)
    assert report["parting_faces"] == report["parting_loops"] == 1
    expected_core = 28 * (48 * 7 + 0.004 * 24**3 / 3) - 20 * (40 * 3 + 0.004 * 20**3 / 3)
    assert report["core_volume_mm3"] == pytest.approx(expected_core, abs=1e-5)
    assert report["maximum_overlap_mm3"] == pytest.approx(0, abs=1e-6)
    step = tmp_path / "nonplanar-mold.step"
    result.export(step, "step")
    returned = bd.import_step(step)
    assert returned.is_valid and len(returned.solids()) == 2
    assert all(any(face.geom_type == bd.GeomType.BSPLINE for face in piece.faces()) for piece in returned.solids())
    assert sum(piece.volume for piece in returned.solids()) == pytest.approx(48*28*14 - 40*20*6, abs=1e-5)
    sheet["poles"] = [[[x, y, z] for y in (-11, 11)] for x, z in ((-25, 4.25), (0, 1.75), (25, 4.25))]
    with pytest.raises(GeometryError, match="未将毛坯切分"):
        rebuild(model.Document.model_validate(document))


def test_continuous_mold_motion_finds_narrow_relative_collision_and_certifies_separation():
    first = bd.Box(1, 1, 1, align=(bd.Align.MIN,) * 3)
    second = bd.Box(0.5, 0.5, 1, align=(bd.Align.MIN,) * 3).translate((2.2, -0.9, 0))
    first_motion, second_motion = bd.Vector(10, 0, 0), bd.Vector(0, 5, 0)
    for t in (0, 0.5, 1):
        assert not _intersection(first.translate(first_motion * t), second.translate(second_motion * t))
    report = continuous({"slide1": first, "slide2": second}, {"slide1": first_motion, "slide2": second_motion}, _intersection)
    assert report["status"] == "interference" and report["pairs_checked"] == 1
    interval = report["intervals"][0]
    assert interval["progress"][0] <= 0.12 <= interval["progress"][1]
    assert interval["progress"][1] - interval["progress"][0] < 0.002
    clear = continuous({"slide1": first, "slide2": second.translate((0, 3, 0))},
                       {"slide1": first_motion, "slide2": second_motion}, _intersection)
    assert clear == {"status": "continuous_clear", "pairs_checked": 1, "intervals": []}


def test_freeform_mold_detects_inter_sample_overlap_when_slide_and_halves_run_together():
    document = block().model_dump()
    sheet = {"id": "parting", "kind": "surface_control_net", "degrees": [2, 1],
             "poles": [[[x, y, z] for y in (-15, 15)] for x, z in ((-25, 4.25), (0, 1.75), (25, 4.25))]}
    slide = {"component": "slide1", "target_mm": 18}
    halves = {"component": "halves", "target_mm": 8}
    feature = {"id": "tool", "kind": "mold_tooling", "body": "solid", "parting_surface": "parting",
               "stock_margin": 4, "opening_mm": 8, "opening_samples": 3, "continuous_opening": True,
               "side_pulls": [{"id": "slide1", "side": "+X", "origin": [10, 10.5, 1.5], "size": [14, 3, 0.5], "stroke_mm": 18}],
               "opening_sequence": [{**slide, "co_moves": [halves]}]}
    document["features"].extend([sheet, feature])
    document["outputs"] = ["tool"]
    report = rebuild(model.Document.model_validate(document)).measurements()["molds"]["tool"]
    assert report["maximum_overlap_mm3"] == pytest.approx(0, abs=1e-6)
    program = report["opening_program"]
    assert program["status"] == "interference"
    collision = program["stages"][0]["continuous"]["intervals"]
    assert any({entry["moving"], entry["obstacle"]} == {"slide1", "core"} for entry in collision)
    feature["opening_sequence"] = [slide, halves]
    clear = rebuild(model.Document.model_validate(document)).measurements()["molds"]["tool"]
    assert clear["opening_program"]["status"] == "continuous_clear"


def test_spherical_laminate_native_sector_shear_and_cut_area(tmp_path):
    radius, latitude = 40, 0.2
    x, z = radius * cos(latitude), radius * sin(latitude)
    features = [
        {"id": "meridian", "kind": "constrained_sketch", "plane": "XZ",
         "points": {"center": [0, 0], "low": [x, -z], "high": [x, z]},
         "entities": [{"id": "arc", "kind": "arc", "center": "center", "points": ["low", "high"]},
                      {"id": "chord", "kind": "line", "points": ["high", "low"]}]},
        {"id": "shell", "kind": "surface_revolve", "curve": "meridian", "axis": "Z", "angle": 60},
        {"id": "dome", "kind": "surface_extract", "surface": "shell", "point": [radius*cos(pi/6), radius*sin(pi/6), 0]},
    ]

    def ply(identifier, angle, thickness):
        return {"id": identifier, "material": "CFRP", "thickness": thickness, "angle": angle, "density_kg_m3": 1550}

    skin = {"id": "skin", "kind": "composite_laminate", "surface": "dome",
            "spherical_drape": {"maximum_shear_deg": 3.5, "maximum_strain_percent": 4},
            "zones": [{"id": name, "bounds": bounds, "plies": [ply("base", 0, 0.25), ply("outer", 45, 0.4)]}
                      for name, bounds in (("first", [0, 0.5, 0, 1]), ("second", [0.5, 1, 0, 1]))]}

    def make():
        part = rebuild(model.Document.model_validate({"features": [*features, skin], "outputs": ["skin"]}))
        return part, part.measurements()["laminates"]["skin"]

    part, failed = make()
    stretch = cos(pi / 12)
    expected_shear = degrees(asin((stretch**-2 - stretch**2) / (stretch**-2 + stretch**2)))
    for zone in failed["zones"]:
        result = zone["plies"][1]["drape"]
        assert result["maximum_shear"]["value"] == pytest.approx(expected_shear, abs=1e-8)
        assert result["maximum_shear"]["uv"][1] == pytest.approx(0, abs=1e-8)
        assert not result["within_limits"]
    assert failed["drape"]["status"] == "exceeds_limits"

    for zone in skin["zones"]:
        zone["plies"][1]["angle"] = 0
    part, passed = make()
    assert passed["drape"]["status"] == "within_limits"
    expected_volumes = [(pi/6) * 2 * sin(latitude) * (outer**3 - inner**3) / 3
                        for inner, outer in [(40, 40.25), (40.25, 40.65)]] * 2
    assert passed["mass_kg"] == pytest.approx(sum(expected_volumes)*1550*1e-9, abs=1e-10)
    path = tmp_path / "ply-stack.step"
    part.export(path, "step")
    restored = bd.import_step(path)
    assert restored.is_valid and sorted(solid.volume for solid in restored.solids()) == pytest.approx(sorted(expected_volumes))

    file = ezdxf.read(StringIO(laminate.flat_dxf(passed).decode("utf8")))
    outlines = list(file.modelspace().query('LWPOLYLINE[layer=="PLY_CUT"]'))
    assert len(outlines) == 4
    for outline, mid_radius in zip(outlines, [40.125, 40.45, 40.125, 40.45]):
        points = np.array(list(outline.get_points("xy")))
        area = abs(np.sum(points[:, 0] * np.roll(points[:, 1], -1) - points[:, 1] * np.roll(points[:, 0], -1))) / 2
        assert outline.closed and len(points) >= 250
        assert area == pytest.approx((pi/6) * 2 * sin(latitude) * mid_radius**2, abs=0.02)
        assert "LAMBERT_EQUAL_AREA" in [tag.value for tag in outline.get_xdata("VIBECATIA")]


def test_multiple_drawing_pages_measure_native_edges_and_export_layouts(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    document = {"title": "Overview", "source": source, "views": [{"kind": "top", "id": "top"}],
                "additional_pages": [{"title": "Cut levels", "paper": "A3", "views": [
                    {"kind": "section", "id": "lower", "section_height": 2},
                    {"kind": "section", "id": "upper", "section_height": 4},
                ]}]}
    definitions = {source: ("Plate", block())}
    root = Assembly(instances=[{"id": "model", "name": "Plate", "source": source}])
    preview = evaluate(Drawing.model_validate(document), root, definitions, {})
    edges = preview["sheet"]["views"][0]["edge_anchors"]
    horizontal = next(edge for edge in edges if abs(edge[0][1] - edge[1][1]) < 1e-7)
    vertical = next(edge for edge in edges if abs(edge[0][0] - edge[1][0]) < 1e-7)
    document["annotations"] = [
        {"id": "length", "kind": "dimension", "view": "top", "measure": "edge_length", "edges": [horizontal]},
        {"id": "angle", "kind": "dimension", "view": "top", "measure": "edge_angle", "edges": [horizontal, vertical]},
    ]
    drawing = Drawing.model_validate(document)
    pdf, dxf = tmp_path / "pages.pdf", tmp_path / "pages.dxf"
    report = evaluate(drawing, root, definitions, {}, pdf, "pdf")
    assert report["measurements"]["annotations"][0]["value_mm"] == pytest.approx(40)
    assert report["measurements"]["annotations"][1]["value_deg"] == pytest.approx(90)
    assert b"/Count 2" in pdf.read_bytes()
    assert "error" not in evaluate(drawing, root, definitions, {}, dxf, "dxf")
    reread = ezdxf.readfile(dxf)
    assert any(item.dxf.text == "Cut levels" for item in reread.layout("Sheet 2").query("TEXT"))


def test_kinematics_between_existing_samples_and_planar_loop():
    cube = bd.Solid.make_box(2, 2, 2)
    shapes = {"carriage": cube.translate((0, 0, 10)), "tool": cube, "stop": cube.translate((14, 3.5, 0))}
    drives = [{"component": "carriage", "joint": "prismatic", "axis": "X", "stop": 40},
              {"component": "tool", "joint": "prismatic", "axis": "Y", "stop": 10, "parent": "carriage"}]
    request = Mechanism(drives=drives, first="tool", second="stop")
    report = kinematics.inspect(shapes, request, proximity)
    assert report["status"] == "interference" and report["collision"]["time"] == pytest.approx(0.3, abs=1e-3)
    shapes["stop"] = cube.translate((14, 25, 0))
    assert kinematics.inspect(shapes, request, proximity)["status"] == "clearance"

    loop_request = {"drives": [{"component": "crank", "joint": "revolute", "axis": "Z", "stop": 30}],
                    "first": "rod", "second": "stop", "four_bar": {"input": "crank", "coupler": "rod", "rocker": "rocker",
                    "input_pivot": [0, 0, 0], "input_end": [4, 0, 0], "output_end": [8, 3, 0], "output_pivot": [12, 0, 0]}}
    mechanism = Mechanism.model_validate(loop_request)
    loop = kinematics.PlanarLoop(mechanism)
    for time in np.linspace(0, 1, 21):
        states = kinematics._poses(mechanism.drives, time, loop)
        assert states["crank"].point(loop.a) == pytest.approx(states["rod"].point(loop.a))
        assert states["rod"].point(loop.b) == pytest.approx(states["rocker"].point(loop.b))
    loop_request["drives"][0]["stop"] = 180
    with pytest.raises(ValueError, match="死点"):
        kinematics.PlanarLoop(Mechanism.model_validate(loop_request))


def test_two_closed_slider_crank_loops_follow_independent_analytic_solutions():
    request = Mechanism.model_validate({
        "drives": [{"component": "crank", "joint": "revolute", "axis": "Z", "stop": 20}],
        "followers": [
            {"component": name, "parent": parent, "joint": joint, "axis": axis,
             "minimum": -60, "maximum": 60, "origin": (3, 4, 0) if parent else (0, 0, 0)}
            for name, parent, joint, axis in (("rodA", "crank", "revolute", "Z"), ("sliderA", None, "prismatic", "X"),
                                              ("rodB", "crank", "revolute", "Z"), ("sliderB", None, "prismatic", "X"))
        ],
        "closures": [{"first": "rodA", "second": "sliderA", "joint": "revolute", "anchor": (8, 0, 0)},
                     {"first": "rodB", "second": "sliderB", "joint": "spherical", "anchor": (-2, 0, 0)}],
        "first": "sliderA", "second": "stop", "travel_resolution": 0.1,
    })
    cube = bd.Solid.make_box(1, 1, 1)
    shapes = {item.component: cube for item in (*request.drives, *request.followers)}
    shapes["stop"] = cube.translate((-2, 0, 0))
    plan = assembly_agent.Plan(action="inspect", message="检查闭环行程", mechanism=request,
                               pair={"first": "stop", "second": "sliderA"})
    assert assembly_agent.apply(assembly_agent.Draft(), plan) is None
    with pytest.raises(ValueError, match="组件对不一致"):
        inconsistent = plan.pair.model_copy(update={"second": "sliderB"})
        assembly_agent.apply(assembly_agent.Draft(), plan.model_copy(update={"pair": inconsistent}))
    report = kinematics.inspect(shapes, request, proximity)
    assert report["status"] == "interference"
    assert report["method"] == "interval_closure"
    assert report["evaluated_poses"] == len(report["samples"])
    assert report["collision"]["overlap_mm3"] > 0
    for sample in report["samples"]:
        angle = radians(20 * sample["time"])
        x, y = 3 * cos(angle) - 4 * sin(angle), 3 * sin(angle) + 4 * cos(angle)
        distance = sqrt(41 - y**2)
        assert sample["follower_values"]["sliderA"] == pytest.approx(x + distance - 8, abs=1e-6)
        assert sample["follower_values"]["sliderB"] == pytest.approx(x - distance + 2, abs=1e-6)
    assert kinematics.positioned(shapes, request, 1)["sliderA"].bounding_box().min.X == pytest.approx(
        report["samples"][-1]["follower_values"]["sliderA"])
    with pytest.raises(ValueError, match="欠约束"):
        kinematics.inspect(shapes, request.model_copy(update={"closures": request.closures[:1]}), proximity)
    broken = request.followers[1].model_copy(update={"minimum": -0.5})
    limited = kinematics.inspect(shapes, request.model_copy(update={"followers": [
        request.followers[0], broken, *request.followers[2:]]}), proximity)
    assert limited["status"] == "indeterminate" and limited["unresolved"]
    assert any("超限" in issue["message"] and issue["time"] > 0 for issue in limited["solver_issues"])
    alternate = request.model_copy(update={"followers": [
        request.followers[0].model_copy(update={"minimum": -150, "reference": -100}),
        request.followers[1].model_copy(update={"reference": -10}),
        *request.followers[2:],
    ]})
    switched = kinematics.inspect(shapes, alternate, proximity)
    assert switched["samples"][0]["follower_values"]["sliderA"] == pytest.approx(-10)
    for sample in switched["samples"]:
        angle = radians(20 * sample["time"])
        x, y = 3 * cos(angle) - 4 * sin(angle), 3 * sin(angle) + 4 * cos(angle)
        assert sample["follower_values"]["sliderA"] == pytest.approx(x - sqrt(41 - y**2) - 8, abs=1e-6)
        assert sample["closure_error_mm"] < 1e-7


def test_nonlinear_interval_closure_certifies_both_spatial_branches_and_localizes_a_singularity():
    from math import cos, radians, sin
    import build123d as bd
    from vibecatia.assembly import proximity
    from vibecatia.kinematics import inspect
    from vibecatia.inspection_model import Mechanism

    def joint(component, axis, kind, **details):
        return {"component": component, "axis": axis, "joint": kind, **details}

    def motion(pitch=30, alternative=False):
        return Mechanism.model_validate({
            "drives": [joint("yaw", "Z", "revolute", stop=55),
                       joint("pitch", "Y", "revolute", parent="yaw", stop=8, knots=[{"time": 0.4, "value": pitch}])],
            "followers": [joint("azimuth", "Z", "revolute", minimum=-25, maximum=250, reference=180 if alternative else 0),
                          joint("radius", "X", "prismatic", parent="azimuth", minimum=-30, maximum=3, reference=-20 if alternative else 0),
                          joint("elevation", "Z", "prismatic", parent="radius", minimum=-16, maximum=6)],
            "closures": [{"first": "pitch", "second": "elevation", "joint": "spherical", "anchor": [10, 0, 0]}],
            "first": "azimuth", "second": "stop", "travel_resolution": 0.004, "gap_tolerance": 0.0001,
        })

    cube = bd.Box(0.015, 0.015, 0.015)
    moving = {name: cube for name in ("yaw", "pitch", "radius", "elevation")}
    moving["azimuth"] = cube.translate((2, 0, 0))
    phase = radians(55 * 0.327)
    stop = cube.translate((2 * cos(phase), 2 * sin(phase), 0))
    clear = moving | {"stop": cube.translate((10, 10, 0))}
    primary = inspect(clear, motion(), proximity)
    opposite = inspect(moving | {"stop": stop}, motion(alternative=True), proximity)
    for branch, sign in ((primary, 1), (opposite, -1)):
        assert branch["status"] == "clearance", branch["unresolved"]
        assert branch["method"] == "interval_closure" and not branch["solver_issues"]
        segments = sorted(entry["interval"] for entry in branch["branch_evidence"])
        assert (segments[0][0], segments[-1][1]) == (0, 1)
        assert [segment[1] for segment in segments[:-1]] == [segment[0] for segment in segments[1:]]
        assert all(entry["clearance_lower_bound_mm"] > 0.0001 for entry in branch["branch_evidence"])
        for sample in branch["samples"]:
            time = sample["time"]
            angle = radians(75 * time if time <= 0.4 else 30 - 22 * (time - 0.4) / 0.6)
            assert sample["follower_values"] == pytest.approx({"azimuth": 55 * time + (180 if sign < 0 else 0),
                "radius": sign * 10 * cos(angle) - 10, "elevation": -10 * sin(angle)}, abs=1e-7)
            assert sample["closure_error_mm"] < 1e-7
    hit = inspect(moving | {"stop": stop}, motion(), proximity)
    assert hit["status"] == "interference" and 0.31 < hit["collision"]["time"] < 0.34
    assert hit["collision"]["overlap_mm3"] > 1e-9
    singular = inspect(clear, motion(90), proximity)
    assert singular["status"] == "indeterminate"
    assert any(begin <= 0.4 <= end for begin, end in singular["unresolved"])
    assert any(issue["time"] == 0.4 and "奇异位形" in issue["message"] for issue in singular["solver_issues"])


def test_spatial_drive_reverse_knot_triggers_brief_interference_and_persists():
    request = Mechanism.model_validate({
        "drives": [
            {"component": "turn", "joint": "revolute", "axis": "Z", "axis_direction": [1, 1, 0], "stop": 20},
            {"component": "slide", "joint": "prismatic", "axis": "X", "axis_direction": [0, 1, 1], "stop": 0,
             "knots": [{"time": 0.35, "value": 3.25}]},
        ],
        "followers": [
            {"component": "turnFollow", "joint": "revolute", "axis": "Z", "axis_direction": [1, 1, 0], "minimum": -40, "maximum": 40},
            {"component": "slideFollow", "joint": "prismatic", "axis": "X", "axis_direction": [0, 1, 1], "minimum": -10, "maximum": 10},
        ],
        "closures": [
            {"first": "turnFollow", "second": "turn", "joint": "fixed", "anchor": [0, 0, 0]},
            {"first": "slideFollow", "second": "slide", "joint": "fixed", "anchor": [3, 2, 1]},
        ],
        "first": "slideFollow", "second": "stop", "travel_resolution": 0.1,
    })
    cube = bd.Solid.make_box(0.1, 0.1, 0.1)
    shapes = {name: cube for name in request.components()}
    dist = 3.25 / sqrt(2)
    shapes["stop"] = cube.translate((0, dist, dist))
    report = kinematics.inspect(shapes, request, proximity)
    assert report["status"] == "interference"
    assert report["collision"]["time"] == pytest.approx(0.35)
    for sample in report["samples"]:
        time = sample["time"]
        expected = 3.25 * (time / 0.35 if time <= 0.35 else (1 - time) / 0.65)
        assert sample["follower_values"] == pytest.approx({"slideFollow": expected, "turnFollow": 20 * time}, abs=1e-6)
        assert sample["closure_error_mm"] < 1e-7
        if time != 0.35:
            assert sample["overlap_mm3"] == 0
    assert report["unresolved"]
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    payload = {
        "instances": [{"id": name, "name": name, "source": source} for name in sorted(shapes)],
        "mechanisms": [{"id": "cycle", "name": "Reverse drive", "motion": request.model_dump()}],
    }
    saved = Assembly.model_validate(payload)
    assert Assembly.model_validate_json(saved.model_dump_json()) == saved
    conversation = assembly_agent.Plan.model_validate({
        "action": "change", "message": "保存机构", "commands": [{"kind": "set_mechanism", "mechanism": payload["mechanisms"][0]}],
    })
    assert assembly_agent.apply(assembly_agent.Draft(instances=saved.instances), conversation) == saved
    payload["instances"] = [item for item in payload["instances"] if item["id"] != "turnFollow"]
    with pytest.raises(ValueError, match="turnFollow"):
        Assembly.model_validate(payload)


def test_linear_tolerance_stack_uses_exact_published_planes_and_signed_bounds():
    fixture = block().model_dump()
    fixture["publications"] = {"seat": {"kind": "plane", "reference": {"source": "solid", "side": "+Z"}}}
    spacer = block().model_dump()
    spacer["features"][1]["distance"] = 4
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    insert = PartSource(kind="part", project_id=uuid4(), revision=1)
    lookup = {source: ("Fixture", model.Document.model_validate(fixture)), insert: ("Spacer", model.Document.model_validate(spacer))}
    document = {
        "instances": [{"id": "base", "name": "Base", "source": source},
                      {"id": "stop", "name": "Stop", "source": source, "translation": (0, 0, 12)},
                      {"id": "spacer", "name": "Spacer", "source": insert}],
        "tolerance_stacks": [{"id": "clearance", "name": "Close gap", "axis": "Z", "limits_mm": [1.5, 2.3], "terms": [
            {"first": {"instance": "base", "publication": "seat"}, "second": {"instance": "stop", "side": "-Z"},
             "lower_mm": -0.2, "upper_mm": 0.1},
            {"first": {"instance": "spacer", "side": "-Z"}, "second": {"instance": "spacer", "side": "+Z"},
             "lower_mm": -0.1, "upper_mm": 0.2, "sign": -1},
        ]}],
    }
    result = evaluate_assembly(Assembly.model_validate(document), lookup, {})
    report = result["measurements"]["tolerance_stacks"]["clearance"]
    assert report["within_limits"]
    assert [report[name] for name in ("nominal_mm", "lower_mm", "upper_mm")] == pytest.approx([2, 1.6, 2.2])
    assert [item["value_mm"] for item in report["terms"]] == pytest.approx([6, 4])
    document["instances"][1]["translation"] = (0, 0, 11.7)
    changed = evaluate_assembly(Assembly.model_validate(document), lookup, {})["measurements"]["tolerance_stacks"]["clearance"]
    assert not changed["within_limits"] and changed["lower_mm"] == pytest.approx(1.3)
    lookup[source] = ("New fixture", block())
    missing = evaluate_assembly(Assembly.model_validate(document), lookup, {})["error"]
    assert missing["feature"] == "clearance" and "seat" in missing["message"]
    document["tolerance_stacks"][0]["terms"][0]["first"] = {"instance": "base", "side": "+Z"}
    assert evaluate_assembly(Assembly.model_validate(document), lookup, {})["measurements"]["tolerance_stacks"]["clearance"] == changed


def test_axial_contact_geometry_rebound_energy_and_thermal_balance():
    doc = block().model_dump()
    doc["features"][0]["profiles"][0].update(width=10, height=10)
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Sample", model.Document.model_validate(doc))}
    assembly = Assembly.model_validate({"instances": [
        {"id": "slider", "name": "Slider", "source": source},
        {"id": "stop", "name": "Stop", "source": source, "translation": (0, 0, 8), "fixed": True},
    ]})
    material = {"modulus_mpa": 20, "depth_mm": 10, "heat_capacity_j_k": 1}
    request = ContactRun.model_validate({
        "moving": {"instance": "slider", "side": "+Z"}, "stop": {"instance": "stop", "side": "-Z"},
        "moving_material": material, "stop_material": {**material, "temperature_c": 30},
        "mass_kg": 1, "initial_speed_mm_s": 100, "duration_s": 0.05, "sample_step_s": 0.0001,
    })
    elastic = evaluate_assembly(assembly, definitions, {}, pair=request)
    assert [elastic[key] for key in ("area_mm2", "gap_mm", "stiffness_n_mm")] == pytest.approx([100, 2, 100])
    assert elastic["impact_times_s"] == pytest.approx([0.02], abs=1e-8)
    assert elastic["sampled_peak_reaction_n"] == pytest.approx(sqrt(1000), rel=5e-4)
    assert elastic["samples"][-1]["speed_mm_s"] == pytest.approx(-100, abs=1e-4)
    assert max(abs(s["energy_residual_j"]) for s in elastic["samples"]) < 1e-8
    assert max(abs(s["momentum_residual_ns"]) for s in elastic["samples"]) < 1e-10

    damped = request.model_copy(update={"damping_ns_mm2": 0.2, "conductance_w_k": 8, "guide_friction": 0.2, "guide_preload_n": 1})
    thermal = evaluate_assembly(assembly, definitions, {}, pair=damped)
    final = thermal["samples"][-1]
    assert final["moving_temperature_c"] > 20
    assert final["stop_temperature_c"] < 30
    assert final["contact_heat_j"] > 0 and final["guide_heat_j"] > 0
    assert max(abs(s["thermal_residual_j"]) for s in thermal["samples"]) < 1e-9
    assert max(abs(s["energy_residual_j"]) for s in thermal["samples"]) < 1e-8
    coarser = evaluate_assembly(assembly, definitions, {}, pair=damped.model_copy(update={"sample_step_s": 0.0002}))
    assert coarser["sampled_peak_reaction_n"] == pytest.approx(thermal["sampled_peak_reaction_n"], rel=0.002)

    moved_stop = assembly.instances[1].model_copy(update={"translation": (12, 0, 8)})
    shifted = assembly.model_copy(update={"instances": [assembly.instances[0], moved_stop]})
    assert "没有面域交叠" in evaluate_assembly(shifted, definitions, {}, pair=request)["error"]["message"]


def test_port_routes_detour_extract_wire_lengths_and_export_real_step_parts(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    obstruction = PartSource(kind="part", project_id=uuid4(), revision=1)
    ports = block().model_dump()
    ports["publications"] = {"fluid": {"kind": "axis", "origin": [0, 0, 4], "direction": "X"},
                             "signal": {"kind": "axis", "origin": [0, 0, 34], "direction": "X"}}
    wall = block().model_dump()
    wall["features"][0]["profiles"][0].update(width=20, height=20)
    wall["features"][1]["distance"] = 20
    definitions = {source: ("Connector", model.Document.model_validate(ports)),
                   obstruction: ("Obstruction", model.Document.model_validate(wall))}
    base = {
        "first": {"instance": "inlet", "publication": "fluid"},
        "second": {"instance": "outlet", "publication": "fluid", "reversed": True},
        "diameter_mm": 4, "bend_radius_mm": 10, "lead_mm": 20, "clearance_mm": 3, "obstacles": ["blocker"],
    }
    pipe = {**base, "id": "pipe", "name": "Pneumatic line", "kind": "pipe", "wall_mm": 0.5}
    cable = {**base, "id": "harness", "name": "Sensor harness", "kind": "harness",
             "first": {**base["first"], "publication": "signal"}, "second": {**base["second"], "publication": "signal"},
             "wires": [{"id": "wire1", "first_pin": "A1", "second_pin": "B3", "area_mm2": 0.5, "termination_extra_mm": 6}]}
    payload = {"instances": [
        {"id": "inlet", "name": "Inlet", "source": source, "translation": [0, 0, -4]},
        {"id": "outlet", "name": "Outlet", "source": source, "translation": [100, 0, -4]},
        {"id": "blocker", "name": "Obstruction", "source": obstruction, "translation": [50, 0, -10]},
    ], "routes": [pipe, cable]}
    assembly = Assembly.model_validate(payload)
    file = tmp_path / "routes.step"
    result = evaluate_assembly(assembly, definitions, {}, path=file)
    lines = result["measurements"]["routes"]
    expected_length = 150 - 4 * (20 - 5 * pi)
    assert lines["pipe"]["length_mm"] == pytest.approx(expected_length)
    assert lines["pipe"]["minimum_bend_radius_mm"] == 10 and lines["pipe"]["bend_count"] == 4
    assert lines["pipe"]["minimum_clearance_mm"] == pytest.approx(13)
    assert lines["pipe"]["bore_mm"] == 3
    assert lines["harness"]["length_mm"] == pytest.approx(100)
    assert lines["harness"]["wires"][0]["length_mm"] == pytest.approx(112)
    reread = bd.import_step(file)
    assert len(reread.solids()) == 5
    assert "Pneumatic line" in file.read_text(encoding="ascii")
    assert "Sensor harness" in file.read_text(encoding="ascii")

    payload["instances"][1]["translation"][0] += 15
    shifted = evaluate_assembly(Assembly.model_validate(payload), definitions, {})["measurements"]["routes"]
    assert shifted["pipe"]["length_mm"] == pytest.approx(expected_length + 15)
    assert shifted["harness"]["wires"][0]["length_mm"] == pytest.approx(127)
    payload["routes"][0]["via"] = [[50, 0, 0]]
    error = evaluate_assembly(Assembly.model_validate(payload), definitions, {})["error"]
    assert error["feature"] == "pipe" and "避让" in error["message"]


def test_branch_flange_and_round_forming_geometry_and_dxf(tmp_path):
    expected = 25 + pi / 2 * 3.8
    features = [{"id": "tray", "kind": "sheet_tray", "length": 60, "width": 40, "thickness": 2, "flanges": [
        {"id": "wall1", "side": "x_max", "length": 25, "bend": {"angle": 90, "radius": 3}},
        {"id": "wall2", "side": "y_max", "length": 25, "bend": {"angle": -90, "radius": 3}},
    ]}, {"id": "emboss", "kind": "sheet_emboss", "body": "tray", "center": [30, 20], "height": 2, "radius": 10}]
    result = rebuild(model.Document.model_validate({"features": features, "outputs": ["emboss"]}))
    assert len(result.shape.solids()) == 1
    assert result.shape.volume > result.features["tray"].volume
    for source in ("tray", "emboss"):
        profile = result.flat_profiles[source]
        assert (profile["length"], profile["width"]) == pytest.approx((60 + expected, 40 + expected))
    rounded = result.flat_profiles["emboss"]
    assert rounded["holes"] == [] and rounded["forming_marks"][0]["height"] == 2
    output = tmp_path / "blank.dxf"
    sheet_metal.export_flat(rounded, output)
    reread = ezdxf.readfile(output).modelspace()
    assert len(reread.query('LINE[layer=="BEND_UP"]')) == 1
    assert len(reread.query('LINE[layer=="BEND_DOWN"]')) == 1
    assert reread.query('CIRCLE[layer=="FORM_UP"]').first.dxf.radius == pytest.approx(10)


def test_elliptic_emboss_corner_clearance_and_rolling_process_export(tmp_path):
    tray = {"id": "tray", "kind": "sheet_tray", "length": 60, "width": 40, "thickness": 2, "flanges": [
        {"id": "east", "side": "x_max", "length": 20, "bend": {"angle": 90, "radius": 3}},
        {"id": "north", "side": "y_max", "length": 15, "bend": {"angle": -90, "radius": 3}},
    ], "corner_joints": [{"id": "corner", "corner": "x_max_y_max", "setback": 3, "minimum_clearance": 4}],
       "process": {"name": "Sample Steel", "modulus_mpa": 210000, "yield_mpa": 250, "rolling_direction": "X",
                   "parallel_strain_limit": 0.18, "transverse_strain_limit": 0.3}}
    emboss = {"id": "emboss", "kind": "sheet_emboss", "body": "tray", "center": [30, 20],
              "height": 2, "radius": 12, "radius_y": 9}
    result = rebuild(model.Document.model_validate({"features": [tray, emboss], "outputs": ["emboss"]}))
    profile = result.flat_profiles["emboss"]
    joint = profile["corner_joints"][0]
    assert joint["clearance_mm"] == pytest.approx(3 * sqrt(2))
    assert joint["within_limit"] is True
    assert dist(*joint["points_mm"]) == pytest.approx(joint["clearance_mm"])
    assert tuple(profile[key] for key in ("length", "width")) == pytest.approx((80 + pi / 2 * 3.8, 55 + pi / 2 * 3.8))
    east, north = [bend["forming"] for bend in profile["bends"]]
    assert east["outer_strain"] == pytest.approx(0.25) and east["crack_risk"]
    assert north["strain_direction"] == "Y" and not north["crack_risk"]
    assert north["springback_deg"] == pytest.approx(0.64285228)
    assert north["released_angle_deg"] == pytest.approx(-89.35714772)
    wall = profile["forming_marks"][0]["thickness_samples"]
    assert wall["count"] == 48
    assert wall["minimum_mm"] == pytest.approx(1.74255, abs=1e-5)
    assert wall["maximum_mm"] == pytest.approx(2)
    assert result.shape.is_valid and len(result.shape.solids()) == 1
    assert result.measurements()["volume"] > result.features["tray"].volume
    output = tmp_path / "formed.dxf"
    sheet_metal.export_flat(profile, output)
    reread = ezdxf.readfile(output).modelspace()
    ellipse = reread.query('ELLIPSE[layer=="FORM_UP"]').first
    assert tuple(ellipse.dxf.major_axis) == pytest.approx((12, 0, 0))
    assert ellipse.dxf.ratio == pytest.approx(0.75)
    assert len(reread.query('LINE[layer=="BEND_UP"]')) == len(reread.query('LINE[layer=="BEND_DOWN"]')) == 1
    assert len(reread.query('LINE[layer=="GRAIN"]')) == 3
    perimeter = reread.query('LWPOLYLINE[layer=="CUT"]').first
    assert list(perimeter.get_xdata("VIBECATIA"))[1:4] == [(1000, "Sample Steel"), (1000, "X"), (1040, 210000.0)]


def test_zoned_cylinder_laminate_matches_analytic_sector_mass_and_dxf():
    ply = {"id": "skin", "material": "CFRP", "thickness": 0.25, "angle": 0, "density_kg_m3": 1550}
    definition = {"id": "cover", "kind": "composite_laminate", "surface": "skin", "drop_limit_mm": 0.3, "zones": [
        {"id": "west", "bounds": [0, 0.5, 0, 1], "plies": [ply, {**ply, "id": "reinforce", "angle": 45}]},
        {"id": "east", "bounds": [0.5, 1, 0, 1], "plies": [{**ply, "angle": 12}]},
    ]}
    features = [
        {"id": "rail", "kind": "curve", "points": [(20, 0, 0), (20, 0, 30)]},
        {"id": "skin", "kind": "surface_revolve", "curve": "rail", "angle": 90},
        definition,
    ]
    result = rebuild(model.Document.model_validate({"features": features, "outputs": ["cover"]}))
    report = result.measurements()["laminates"]["cover"]
    expected = pi / 8 * 30 * ((20.5**2 - 20**2) + (20.25**2 - 20**2))
    assert result.shape.volume == pytest.approx(expected)
    assert report["mass_kg"] == pytest.approx(expected * 1550e-9)
    assert report["ply_count"] == len(result.shape.solids()) == 3
    first, second = report["zones"][0]["plies"]
    assert first["width_mm"] == pytest.approx(pi / 4 * 20.125)
    assert second["width_mm"] == pytest.approx(pi / 4 * 20.375)
    joint = report["transitions"][0]
    assert joint["angle_step_deg"] == 12 and joint["thickness_step_mm"] == pytest.approx(0.25)
    assert joint["point_mm"] == pytest.approx((10 * sqrt(2), 10 * sqrt(2), 15))
    assert joint["within_limits"] is False
    reread = ezdxf.read(StringIO(laminate.flat_dxf(report).decode("utf-8"))).modelspace()
    outlines = list(reread.query('LWPOLYLINE[layer=="PLY_CUT"]'))
    assert len(outlines) == len(reread.query('LINE[layer=="FIBER"]')) == 3
    assert list(outlines[1].get_xdata("VIBECATIA"))[:4] == [(1000, "west"), (1000, "reinforce"), (1000, "CFRP"), (1040, 45)]
    definition["zones"][1]["bounds"] = [0.45, 1, 0, 1]
    with pytest.raises(GeometryError, match="重叠"):
        rebuild(model.Document.model_validate({"features": features, "outputs": ["cover"]}))


def test_planar_mold_split_volume_and_opening_detect_reverse_draft(tmp_path):
    part = block().model_dump()
    part["features"][1].update(distance=8, taper=5)
    part["features"].append({"id": "tool", "kind": "mold_tooling", "body": "solid",
                             "axis": "Z", "parting_offset": 0, "stock_margin": 4, "opening_mm": 12, "opening_samples": 5})
    part["outputs"] = ["tool"]
    good = rebuild(model.Document.model_validate(part))
    report = good.measurements()["molds"]["tool"]
    slope = 2 * tan(radians(5))
    volume = 40 * 20 * 8 - 60 * slope * 8**2 / 2 + slope**2 * 8**3 / 3
    assert report["product_volume_mm3"] == pytest.approx(volume)
    assert report["stock_volume_mm3"] == pytest.approx(48 * 28 * 16)
    assert report["core_volume_mm3"] + report["cavity_volume_mm3"] == pytest.approx(report["stock_volume_mm3"] - volume)
    assert report["parting_length_mm"] == pytest.approx(120) and report["parting_area_mm2"] == pytest.approx(800)
    assert report["parting_loops"] == 1 and report["minimum_sampled_draft_deg"] == pytest.approx(5)
    assert report["maximum_overlap_mm3"] == 0 and not report["draft_risks"]
    step = tmp_path / "mold.step"
    good.export(step, "step")
    mesh = bd.import_step(step)
    assert len(mesh.solids()) == 2
    assert mesh.volume == pytest.approx(good.shape.volume)

    part["features"][1]["taper"] = -5
    bad = rebuild(model.Document.model_validate(part)).measurements()["molds"]["tool"]
    assert bad["minimum_sampled_draft_deg"] == pytest.approx(-5)
    assert len(bad["draft_risks"]) == 4 and bad["opening_samples"][1]["cavity_overlap_mm3"] > 100
    assert bad["opening_samples"][-1]["cavity_overlap_mm3"] == 0


def test_drilling_stock_reconstruction_fixture_rejection_and_nc_coordinates():
    design = block().model_dump()
    design["features"].append({"id": "finished", "kind": "holes", "body": "solid", "diameter": 4, "centers": [[-10, 0], [10, 0]]})
    design["outputs"] = ["finished"]
    plan = {"id": "drill", "target": "finished", "stock": {"origin": [-20, -10, 0], "size": [40, 20, 6]},
            "work_origin": [-20, -10, 6], "safe_z_mm": 12,
            "tools": [{"number": 1, "diameter_mm": 4, "gauge_mm": 12, "holder_diameter_mm": 12}],
            "operations": [{"id": "holes", "tool": 1, "centers": [[-10, 0], [10, 0]], "bottom_mm": -0.5,
                            "feed_mm_min": 180, "spindle_rpm": 2400}]}
    design["machining_plans"] = [plan]
    report = rebuild(model.Document.model_validate(design)).measurements()["machining"]["drill"]
    assert report["verified"] and report["residual_mm3"] == report["overcut_mm3"] == 0
    assert report["removed_mm3"] == pytest.approx(48 * pi)
    program = machining.nc(report, "fixture", 2, "drill")
    assert "revision 2 plan drill" in program
    assert "T1 M6\nG43 H1\nG0 Z6" in program
    assert "G0 X10 Y10\nG1 Z-6.5 F180\nG0 Z6\nG0 X30 Y10" in program
    plan["fixtures"] = [{"origin": [-12, -2, 0], "size": [4, 4, 4]}]
    blocked = rebuild(model.Document.model_validate(design)).measurements()["machining"]["drill"]
    assert not blocked["verified"] and blocked["issues"][0]["fixture"] == 1
    plan["fixtures"] = []
    plan["tools"][0]["diameter_mm"] = 5
    overcut = rebuild(model.Document.model_validate(design)).measurements()["machining"]["drill"]
    assert not overcut["verified"] and overcut["overcut_mm3"] == pytest.approx(27 * pi)
    plan["tools"][0]["diameter_mm"] = 3
    residual = rebuild(model.Document.model_validate(design)).measurements()["machining"]["drill"]
    assert not residual["verified"] and residual["residual_mm3"] == pytest.approx(21 * pi)


def pocket_plan(step_over):
    op = {"id": "pocket", "kind": "pocket_mill", "floor": {"source": "finished", "normal": [0, 0, 1], "plane_distance": 4},
          "tool": 1, "step_down_mm": 1, "step_over_mm": step_over, "wall_allowance_mm": 0.2,
          "feed_mm_min": 300, "finish_feed_mm_min": 180, "plunge_mm_min": 120, "spindle_rpm": 3600}
    return {"id": "cam", "target": "finished", "stock": {"origin": [-20, -10, 0], "size": [40, 20, 6]},
            "work_origin": [-20, -10, 6], "safe_z_mm": 12,
            "tools": [{"number": 1, "diameter_mm": 2, "gauge_mm": 12, "holder_diameter_mm": 12}], "operations": [op]}


@pytest.mark.parametrize("island_x", [0.0, 2.0])
def test_automatic_pocket_preserves_an_island_and_posts_real_arcs(island_x):
    design = block().model_dump()
    design["features"].extend([
        {"id": "ring", "kind": "sketch", "offset": 6, "profiles": [{"kind": "circle", "diameter": 16}],
         "openings": [{"kind": "circle", "diameter": 4, "center": [island_x, 0]}]},
        {"id": "finished", "kind": "pocket", "body": "solid", "sketch": "ring", "depth": 2},
    ])
    design["outputs"] = ["finished"]
    plan = pocket_plan(0.9)
    design["machining_plans"] = [plan]

    report = rebuild(model.Document.model_validate(design)).measurements()["machining"]["cam"]
    assert report["verified"], report["issues"]
    assert report["postprocessor"] == machining.POCKET_POST
    assert report["removed_mm3"] == pytest.approx(120 * pi)
    assert report["residual_mm3"] == pytest.approx(0, abs=1e-7)
    assert report["overcut_mm3"] == pytest.approx(0, abs=1e-7)
    finish = [item for item in report["operations"] if item["phase"] == "finish"]
    rough = [item for item in report["operations"] if item["phase"] == "rough"]
    assert len(rough) >= 4 and len(finish) == 2
    assert all(group["depths_mm"] == [-1, -2] for group in [*rough, *finish])
    if island_x == 0:
        for group, expected in ((rough, [3.2, 4.1, 5.9, 6.8]), (finish, [3, 7])):
            radii = sorted(dist((x, y), (20, 10)) for item in group for x, y in item["path_mm"][:1])
            assert radii == pytest.approx(expected)
    else:
        assert any(len(item["moves"]) != 4 for item in rough)
    program = machining.nc(report, "fixture", 3, "cam")
    assert "G91.1\nG61\n" in program and program.count("T1 M6") == 1
    assert "(Pocket rough)" in program and "(Pocket finish)" in program
    assert any(line.startswith(("G2 ", "G3 ")) and line.endswith("F180") for line in program.splitlines())

    plan["fixtures"] = [{"origin": [7.5, -0.5, 6], "size": [1, 1, 1]}]
    blocked = rebuild(model.Document.model_validate(design)).measurements()["machining"]["cam"]
    assert not blocked["verified"] and any(issue.get("fixture") == 1 for issue in blocked["issues"])


def test_automatic_pocket_preserves_straight_and_curved_walls_after_offsets_merge():
    blank = bd.Box(40, 20, 6, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    outer = bd.RectangleRounded(22, 15, 3).faces()[0].outer_wire()
    island = bd.Wire([bd.Edge.make_circle(2, bd.Plane(origin=(3, 0, 0)))])
    pocket = bd.Face(outer, [island]).translate((0, 0, 4))
    target = blank.cut(bd.extrude(pocket, amount=2))
    report = machining.verify(model.MachiningPlan.model_validate(pocket_plan(0.8)), target)
    assert report["verified"], report["issues"]
    assert report["removed_mm3"] == pytest.approx(2 * (22 * 15 - (4 - pi) * 3**2 - 4 * pi))
    assert report["residual_mm3"] == report["overcut_mm3"] == 0
    finish = [track for track in report["operations"] if track["phase"] == "finish"]
    assert len(finish) == 2
    assert any({"ij_mm" in move for move in track["moves"]} == {False, True} for track in finish)


def test_ap242_preserves_true_dimensional_and_geometric_tolerances(tmp_path):
    doc = block().model_dump()
    doc["features"].append({"id": "ring", "kind": "holes", "body": "solid", "diameter": 6, "centers": [[0, 0]]})
    doc["outputs"] = ["ring"]
    face = {"source": "ring", "side": "+Z"}
    doc["manufacturing_marks"] = [
        {"id": "control", "kind": "flatness", "reference": face, "value_mm": 0.025},
        {"id": "diameter", "kind": "diameter", "reference": {"source": "ring", "rim": {"plane": face, "center": [0, 0, 6]}}},
    ]
    documented = rebuild(model.Document.model_validate(doc))
    assert [item["value_mm"] for item in documented.measurements()["manufacturing_marks"]] == [0.025, 6]
    path = tmp_path / "piece.step"
    documented.export(path, "step")
    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    imported = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    assert reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(imported)
    tables = XCAFDoc_DocumentTool.DimTolTool_s(imported.Main())
    dimensions, tolerances = Sequence_TDF_Label(), Sequence_TDF_Label()
    tables.GetDimensionLabels(dimensions)
    tables.GetGeomToleranceLabels(tolerances)
    assert dimensions.Length() == tolerances.Length() == 1
    assert XCAFDoc_GeomTolerance.Set_s(tolerances.Value(1)).GetObject().GetValue() == pytest.approx(0.025)
    doc["manufacturing_marks"][1]["reference"]["rim"]["center"] = [10, 4, 6]
    with pytest.raises(GeometryError, match="重新选择"):
        rebuild(model.Document.model_validate(doc))


def test_assembly_ap242_keeps_one_pmi_definition_for_two_reused_occurrences(tmp_path):
    document = block().model_dump()
    document["features"].append({"id": "ring", "kind": "holes", "body": "solid", "diameter": 6, "centers": [[0, 0]]})
    document["outputs"] = ["ring"]
    top = {"source": "ring", "side": "+Z"}
    document["manufacturing_marks"] = [
        {"id": "first", "kind": "datum", "letter": "A", "reference": top},
        {"id": "second", "kind": "datum", "letter": "B", "reference": {"source": "ring", "side": "-Y"}},
        {"id": "position", "kind": "position", "reference": {"source": "ring", "rim": {"plane": top, "center": [0, 0, 6]}},
         "value_mm": 0.08, "datums": ["first", "second"], "material": "MMC"},
    ]
    source = PartSource(kind="part", project_id=uuid4(), revision=2)
    assembly = Assembly.model_validate({"instances": [
        {"id": "base", "name": "Base", "source": source, "fixed": True},
        {"id": "side", "name": "Side", "source": source, "translation": [40, 9, 0], "rotation": [0, 0, 90]},
    ]})
    target = tmp_path / "assembly.step"
    payload = evaluate_assembly(assembly, {source: ("Work plate", model.Document.model_validate(document))}, {}, target)
    assert "error" not in payload, payload
    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    imported = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    assert reader.ReadFile(str(target)) == IFSelect_RetDone and reader.Transfer(imported)
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(imported.Main())
    free, children = Sequence_TDF_Label(), Sequence_TDF_Label()
    shapes.GetFreeShapes(free)
    assert free.Length() == 1 and XCAFDoc_ShapeTool.GetComponents_s(free.Value(1), children)
    assert children.Length() == 2
    first, second = TDF_Label(), TDF_Label()
    assert XCAFDoc_ShapeTool.GetReferredShape_s(children.Value(1), first)
    assert XCAFDoc_ShapeTool.GetReferredShape_s(children.Value(2), second) and first.IsEqual(second)
    assert XCAFDoc_ShapeTool.GetLocation_s(children.Value(2)).Transformation().TranslationPart().X() == pytest.approx(40)
    table = XCAFDoc_DocumentTool.DimTolTool_s(imported.Main())
    labels, datums, references = Sequence_TDF_Label(), Sequence_TDF_Label(), Sequence_TDF_Label()
    table.GetGeomToleranceLabels(labels)
    assert labels.Length() == 1
    mark = labels.Value(1)
    definition = XCAFDoc_GeomTolerance.Set_s(mark).GetObject()
    assert definition.GetType() == XCAFDimTolObjects_GeomToleranceType_Position
    assert definition.GetTypeOfValue() == XCAFDimTolObjects_GeomToleranceTypeValue_Diameter
    assert definition.GetValue() == pytest.approx(0.08)
    assert definition.GetMaterialRequirementModifier() == XCAFDimTolObjects_GeomToleranceMatReqModif_M
    assert XCAFDoc_DimTolTool.GetRefShapeLabel_s(mark, references, Sequence_TDF_Label())
    assert XCAFDoc_DimTolTool.GetDatumWithObjectOfTolerLabels_s(mark, datums)
    assert references.Length() == 1 and datums.Length() == 2
    original_face = XCAFDoc_ShapeTool.GetShape_s(references.Value(1))
    assert bd.Face.cast(original_face).geom_type == bd.GeomType.CYLINDER
    assert any(face.wrapped.IsSame(original_face) for face in bd.Shape.cast(XCAFDoc_ShapeTool.GetShape_s(first)).faces())
    assert {item.GetPosition(): item.GetName().ToCString() for item in (
        XCAFDoc_Datum.Set_s(datums.Value(index)).GetObject() for index in (1, 2)
    )} == {1: "A", 2: "B"}


def test_occurrence_pmi_native_geometry_and_required_rebind(tmp_path):
    part = block().model_dump()
    part["features"].append({"id": "bore", "kind": "holes", "body": "solid", "diameter": 6, "centers": [[0, 0]]})
    part["outputs"] = ["bore"]
    part = model.Document.model_validate(part)
    original = PartSource(kind="part", project_id=uuid4(), revision=1)
    replacement = original.model_copy(update={"revision": 2})
    insert = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    alternate = insert.model_copy(update={"revision": 2})
    def carrier(source):
        return Assembly(instances=[{"id": "leaf", "name": "Seat", "fixed": True, "source": source, "translation": [0, 5, 0]}])
    definitions = {original: ("Old plate", part), replacement: ("New plate", part),
                   insert: ("Carrier old", carrier(original)), alternate: ("Carrier new", carrier(replacement))}
    top = {"source": "bore", "side": "+Z"}
    def reference(occurrence, geometry):
        return {"path": [occurrence, "leaf"], "part": original, "geometry": geometry}
    doc = {"instances": [
        {"id": "pattern", "name": "Hole pattern", "source": insert, "fixed": True},
        {"id": "locator", "name": "定位座", "source": insert, "fixed": True, "translation": [45, 0, 0]},
    ], "manufacturing_marks": [
        {"id": "datumA", "kind": "datum", "letter": "A", "reference": reference("locator", top)},
        {"id": "datumB", "kind": "datum", "letter": "B", "reference": reference("locator", {"source": "bore", "side": "+X"})},
        {"id": "interface", "kind": "position", "reference": reference("pattern", {
            "source": "bore", "rim": {"plane": top, "center": [0, 0, 6]}}),
         "value_mm": 0.075, "material": "MMC", "datums": ["datumA", "datumB"]},
    ]}
    target = tmp_path / "interfaces.step"
    saved = Assembly.model_validate(doc)
    payload = evaluate_assembly(saved, definitions, {}, target)
    assert "error" not in payload, payload
    marks = payload["measurements"]["manufacturing_marks"]
    assert [row["path"] for row in marks] == [("locator", "leaf"), ("locator", "leaf"), ("pattern", "leaf")]
    assert marks[2]["datums"] == [{"id": "datumA", "letter": "A"}, {"id": "datumB", "letter": "B"}]
    assert marks[1]["position_mm"] == pytest.approx((65, 5, 3))
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(target)) == IFSelect_RetDone and reader.TransferRoots() == 1
    shape = bd.Shape.cast(reader.OneShape())
    assert len(shape.solids()) == 2
    assert sorted(item.center().X for item in shape.solids()) == pytest.approx([0, 45])
    step = target.read_text(encoding="utf8")
    assert "VibeCATIA_OCC_" not in step
    assert "\\X2\\5B9A4F4D5EA7\\X0\\" in step or "定位座" in step
    declarations = re.findall(r"^#(\d+)\s*=", step, re.M)
    assert len(declarations) == len(set(declarations)) and set(re.findall(r"#(\d+)", step)) == set(declarations)
    assert len(re.findall(r"\bCOMPONENT_PATH_SHAPE_ASPECT\(", step)) == 3
    assert len(re.findall(r"\bMULTI_LEVEL_REFERENCE_DESIGNATOR\(", step)) == 2

    position = doc["manufacturing_marks"][-1]
    position["other_targets"] = [reference("locator", position["reference"]["geometry"])]
    position["refinements"] = [{"value_mm": 0.045, "datums": ["datumA"], "material": "LMC"}, {"value_mm": 0.015}]
    combined = tmp_path / "pattern.step"
    composite = evaluate_assembly(Assembly.model_validate(doc), definitions, {}, combined)
    assert "error" not in composite, composite
    report = composite["measurements"]["manufacturing_marks"][-1]
    assert report["other_targets"][0]["path"] == ("locator", "leaf")
    assert report["other_targets"][0]["position_mm"][0] - report["position_mm"][0] == pytest.approx(45)
    assert [row["value_mm"] for row in report["refinements"]] == [0.045, 0.015]
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(combined)) == IFSelect_RetDone
    native = reader.StepModel()
    entities = [native.Value(i) for i in range(1, native.NbEntities() + 1)]
    pattern = [entity for entity in entities if isinstance(entity, StepRepr_CompositeGroupShapeAspect)]
    assert len(pattern) == 1 and pattern[0].Description().ToCString() == "pattern of features"
    links = [entity for entity in entities if isinstance(entity, StepDimTol_GeometricToleranceRelationship)]
    assert [link.Name().ToCString() for link in links] == ["composite", "composite"]
    assert [(link.RelatingGeometricTolerance().Name().ToCString(), link.RelatedGeometricTolerance().Name().ToCString()) for link in links] == [
        ("interface", "interface frame 2"), ("interface frame 2", "interface frame 3")]
    step = combined.read_text(encoding="utf8")
    assert step.count("COMPONENT_PATH_SHAPE_ASPECT(") == 4
    assert "LENGTH_MEASURE(0.045)" in step and "LENGTH_MEASURE(0.015)" in step

    doc["instances"][1]["source"] = alternate
    refused = evaluate_assembly(Assembly.model_validate(doc), definitions, {})
    assert refused["error"]["feature"] == "datumA" and "重新拾取" in refused["error"]["message"]
    for item in doc["manufacturing_marks"][:2]:
        item["reference"]["part"] = replacement
    position["other_targets"][0]["part"] = replacement
    corrected = evaluate_assembly(Assembly.model_validate(doc), definitions, {})
    assert corrected["measurements"]["manufacturing_marks"][0]["part"]["revision"] == 2
    assert evaluate_assembly(saved, definitions, {})["measurements"]["manufacturing_marks"][0]["part"]["revision"] == 1


def test_assembly_ap242_reads_shared_planes_cylindrical_datum_modifiers_and_flatness(tmp_path):
    part = block().model_dump()
    part["features"].append({"id": "holes", "kind": "holes", "body": "solid", "diameter": 4, "centers": [[-6, 0], [6, 0]]})
    part["outputs"] = ["holes"]
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Two bores", model.Document.model_validate(part))}
    top = {"source": "holes", "side": "+Z"}
    right = {"source": "holes", "side": "+X"}
    def reference(path, shape):
        return {"path": [path], "part": source, "geometry": shape}
    def rim(x):
        return {"source": "holes", "rim": {"plane": top, "center": [x, 0, 6]}}
    document = {"instances": [
        {"id": "first", "name": "First", "fixed": True, "source": source},
        {"id": "second", "name": "Second", "fixed": True, "source": source, "translation": [45, 0, 0]},
    ], "manufacturing_marks": [
        {"id": "a", "kind": "datum", "letter": "A", "reference": reference("first", top), "other_targets": [reference("second", top)]},
        {"id": "b", "kind": "datum", "letter": "B", "reference": reference("first", rim(6))},
        {"id": "pos", "kind": "position", "value_mm": 0.08, "reference": reference("second", rim(-6)), "datums": ["a", "b"],
         "datum_boundaries": {"b": "MMB"}},
        {"id": "flat", "kind": "flatness", "value_mm": 0.02, "reference": reference("second", top)},
        {"id": "square", "kind": "perpendicularity", "value_mm": 0.03, "reference": reference("second", right), "datums": ["a"]},
    ]}
    path = tmp_path / "assembly-multiple-datums.step"
    output = evaluate_assembly(Assembly.model_validate(document), definitions, {}, path)
    assert "error" not in output, output
    marks = output["measurements"]["manufacturing_marks"]
    assert marks[0]["other_targets"][0]["position_mm"][0] - marks[0]["position_mm"][0] == pytest.approx(45)
    assert marks[1]["datum_geometry"] == "cylinder"
    assert marks[2]["datums"][-1]["boundary"] == "MMB"
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(path)) == IFSelect_RetDone
    native = reader.StepModel()
    entities = [native.Value(i) for i in range(1, native.NbEntities() + 1)]
    assert any(isinstance(entity, StepDimTol_FlatnessTolerance) and entity.Name().ToCString() == "flat" for entity in entities)
    modified = [entity for entity in entities if isinstance(entity, StepDimTol_DatumReferenceCompartment) and entity.HasModifiers()]
    assert len(modified) == 1 and modified[0].NbModifiers() == 1
    step = path.read_text(encoding="utf8")
    assert "SIMPLE_DATUM_REFERENCE_MODIFIER(.MAXIMUM_MATERIAL_REQUIREMENT.)" in step
    assert "PERPENDICULARITY_TOLERANCE()" in step
    assert "two parallel planes" in step
    document["instances"][1]["translation"][-1] = 1
    denied = evaluate_assembly(Assembly.model_validate(document), definitions, {})
    assert denied["error"]["feature"] == "a" and "共面" in denied["error"]["message"]


def test_surface_region_deformation_preserves_holes_shared_seams_and_overlapping_projections(tmp_path):
    import build123d as bd
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    from vibecatia.surface_quality import SurfaceError, sewn_shell
    from vibecatia.surface_region_deform import deform

    lower = bd.Face(bd.Wire.make_rect(10, 12), [bd.Wire.make_circle(2)]).translate((-10, 0, 0))
    siblings = [bd.Face(bd.Wire.make_rect(10, 12)).translate((x, 0, 0)) for x in (0, 10)]
    upper = lower.translate((0, 0, 4))
    original = bd.Compound(children=[sewn_shell([lower, *siblings], 1e-6), upper])
    feature = model.SurfaceRegionDeform(kind="surface_region_deform", id="warp", surface="sheets", amplitude=0.8,
                                        maximum_deviation=0.9, continuity="g3")
    changed, report = deform(original, feature)
    assert report == {"maximum_upper_bound_mm": 0.8, "maximum_at": pytest.approx((0, 0, 0.8)), "face_count": 4,
                      "inner_loops": 2, "shared_edges": 2, "continuity": "g3"}
    too_far = feature.model_copy(update={"maximum_deviation": 0.7})
    with pytest.raises(SurfaceError, match="0.8 mm 超过 0.7 mm") as rejected:
        deform(original, too_far)
    assert rejected.value.guide_lines[0][0][0] == pytest.approx(0)
    path = tmp_path / "warped-region.step"
    bd.export_step(changed, path)
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(path)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    physical = bd.Shape.cast(reader.OneShape())
    assert sorted(len(face.wires()) for face in physical.faces()) == [1, 1, 2, 2]
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(physical.wrapped, 1e-7)
    ray.Perform(gp_Lin(gp_Pnt(-10, 3, 0), gp_Dir(0, 0, 1)), -1, 10)
    assert ray.NbPnt() == 2
    shift = 0.8 * (1 - (-10 / 15)**2)
    assert sorted(ray.WParameter(i) for i in (1, 2)) == pytest.approx([shift, shift + 4], abs=1e-6)
    ray.Perform(gp_Lin(gp_Pnt(-10, 0, 0), gp_Dir(0, 0, 1)), -1, 10)
    assert ray.NbPnt() == 0
    central = min(physical.faces(), key=lambda face: abs(face.center().X))
    support = BRep_Tool.Surface_s(central.wrapped)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(central.wrapped)
    point = support.Value((u0 + u1) / 2, (v0 + v1) / 2)
    assert point.Z() == pytest.approx(0.8, abs=1e-7)


def test_surface_region_deformation_preserves_rational_support_at_internal_knots():
    from OCP.BRep import BRep_Tool
    from vibecatia.surface_parameters import control_surface
    from vibecatia.surface_region_deform import deform

    net = model.SurfaceControlNet(kind="surface_control_net", id="sheet", degrees=(2, 2),
                                  poles=[[(x, y, 0.02 * (x*x + y*y)) for y in (-4, 0, 5)] for x in (-8, -3, 3, 8)],
                                  weights=[[1, 1.5, 1], [1.1, 0.6, 1.2], [0.8, 2, 0.9], [1, 0.7, 1]])
    initial = control_surface(net, float)
    feature = model.SurfaceRegionDeform(kind="surface_region_deform", id="warp", surface="sheet", amplitude=0.45,
                                        maximum_deviation=0.5)
    changed, report = deform(initial, feature)
    assert report["maximum_upper_bound_mm"] == 0.45
    a, b = (BRep_Tool.Surface_s(face.wrapped) for face in (initial, changed))
    assert b.NbUKnots() == 3 and b.UKnot(2) == pytest.approx(0.5)
    for u in (0, 0.12, 0.499, 0.5, 0.501, 0.77, 1):
        for v in (0, 0.27, 0.55, 1):
            x, y, z = a.Value(u, v).Coord()
            assert b.Value(u, v).Coord() == pytest.approx((x, y, z + 0.45 * (1 - (x / 8)**2)), abs=1e-8)


def test_assembly_ap242_saved_views_restore_named_cameras_and_visible_pmi(tmp_path):
    from OCP.StepVisual import (StepVisual_AnnotationCurveOccurrence, StepVisual_CameraModelD3,
                                StepVisual_DraughtingCallout, StepVisual_DraughtingModel)

    part = block().model_dump()
    part["features"].append({"id": "holes", "kind": "holes", "body": "solid", "diameter": 4, "centers": [[0, 0]]})
    part["outputs"] = ["holes"]
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Workpiece", model.Document.model_validate(part))}
    top = {"source": "holes", "side": "+Z"}
    binding = {"path": ["seat"], "part": source, "geometry": top}
    bore = {**binding, "geometry": {"source": "holes", "rim": {"plane": top, "center": [0, 0, 6]}}}
    payload = {"instances": [{"id": "seat", "name": "Seat", "fixed": True, "source": source}], "manufacturing_marks": [
        {"id": "datum", "kind": "datum", "letter": "A", "reference": binding},
        {"id": "flat", "kind": "flatness", "value_mm": 0.02, "reference": binding},
        {"id": "position", "kind": "position", "reference": bore, "value_mm": 0.08, "datums": ["datum"],
         "refinements": [{"value_mm": 0.03, "datums": []}]},
    ], "annotation_views": [
        {"id": "setup", "name": "Setup top", "orientation": "top", "marks": ["datum", "position"]},
        {"id": "check", "name": "Flatness front", "orientation": "front", "marks": ["flat"]},
    ]}
    path = tmp_path / "saved-pmi.step"
    output = evaluate_assembly(Assembly.model_validate(payload), definitions, {}, path)
    assert "error" not in output, output
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(path)) == IFSelect_RetDone
    step = reader.StepModel()
    entities = [step.Value(i) for i in range(1, step.NbEntities() + 1)]
    saved = {entity.Name().ToCString(): entity for entity in entities if isinstance(entity, StepVisual_DraughtingModel)}
    assert {"", "Setup top", "Flatness front"} <= saved.keys()
    for title, expected_marks, expected_direction in [("Setup top", {"datum", "position"}, (0, 0, -1)),
                                                       ("Flatness front", {"flat"}, (0, 1, 0))]:
        view = saved[title]
        items = [view.ItemsValue(index) for index in range(1, view.NbItems() + 1)]
        assert {item.Name().ToCString() for item in items if isinstance(item, StepVisual_DraughtingCallout)} == expected_marks
        camera, = [item for item in items if isinstance(item, StepVisual_CameraModelD3)]
        assert camera.Name().ToCString() == title
        axis = camera.ViewReferenceSystem().Axis()
        assert tuple(axis.DirectionRatiosValue(i) for i in (1, 2, 3)) == pytest.approx(expected_direction)
        assert camera.PerspectiveOfVolume().ViewPlaneDistance() > 0
    assert sum(isinstance(entity, StepVisual_AnnotationCurveOccurrence) for entity in entities) == 3
    assert all(view.ContextOfItems() == saved[""].ContextOfItems() for view in saved.values())
    text = path.read_text(encoding="ascii")
    assert text.count("MECHANICAL_DESIGN_AND_DRAUGHTING_RELATIONSHIP(") == 2
    assert text.count("PMI representation to presentation link") == 4


@pytest.mark.parametrize(("modifier", "expected"), [
    ("MMC", XCAFDimTolObjects_GeomToleranceMatReqModif_M), ("LMC", XCAFDimTolObjects_GeomToleranceMatReqModif_L),
])
def test_ap242_preserves_ordered_datums_and_diametral_position(tmp_path, modifier, expected):
    doc = block().model_dump()
    doc["features"].append({"id": "ring", "kind": "holes", "body": "solid", "diameter": 6, "centers": [[0, 0]]})
    doc["outputs"] = ["ring"]
    top = {"source": "ring", "side": "+Z"}
    front = {"source": "ring", "side": "-Y"}
    right = {"source": "ring", "side": "+X"}
    doc["manufacturing_marks"] = [
        {"id": "da", "kind": "datum", "reference": top, "letter": "A"},
        {"id": "db", "kind": "datum", "reference": front, "letter": "B"},
        {"id": "dc", "kind": "datum", "reference": right, "letter": "C"},
        {"id": "pos", "kind": "position", "reference": {"source": "ring", "rim": {"plane": top, "center": [0, 0, 6]}},
         "value_mm": 0.08, "datums": ["da", "db", "dc"], "material": modifier},
        {"id": "perp", "kind": "perpendicularity", "reference": right, "value_mm": 0.04, "datums": ["db"]},
    ]
    part = rebuild(model.Document.model_validate(doc))
    assert part.manufacturing[3][0].geom_type == bd.GeomType.CYLINDER
    assert [item["letter"] for item in part.measurements()["manufacturing_marks"][3]["datums"]] == ["A", "B", "C"]
    path = tmp_path / "reference-frame.step"
    part.export(path, "step")
    assert b"RUNOUT_ZONE_DEFINITION" not in path.read_bytes()
    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    imported = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    assert reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(imported)
    tables = XCAFDoc_DocumentTool.DimTolTool_s(imported.Main())
    tolerances = Sequence_TDF_Label()
    tables.GetGeomToleranceLabels(tolerances)
    assert tolerances.Length() == 2
    for index in range(1, tolerances.Length() + 1):
        label = tolerances.Value(index)
        assert label.IsAttribute(XCAFDoc_GeomTolerance.GetID_s())
        tolerance = XCAFDoc_GeomTolerance.Set_s(label).GetObject()
        datums = Sequence_TDF_Label()
        targets = Sequence_TDF_Label()
        assert XCAFDoc_DimTolTool.GetRefShapeLabel_s(label, targets, Sequence_TDF_Label())
        assert targets.Length() == 1
        assert XCAFDoc_DimTolTool.GetDatumWithObjectOfTolerLabels_s(label, datums)
        references = {}
        for ordinal in range(1, datums.Length() + 1):
            datum = datums.Value(ordinal)
            assert datum.IsAttribute(XCAFDoc_Datum.GetID_s())
            item = XCAFDoc_Datum.Set_s(datum).GetObject()
            references[item.GetPosition()] = item.GetName().ToCString()
            assert XCAFDoc_DimTolTool.GetRefShapeLabel_s(datum, Sequence_TDF_Label(), Sequence_TDF_Label())
        if tolerance.GetType() == XCAFDimTolObjects_GeomToleranceType_Position:
            target = XCAFDoc_ShapeTool.GetShape_s(targets.Value(1))
            assert bd.Face.cast(target).geom_type == bd.GeomType.CYLINDER
            assert tolerance.GetValue() == pytest.approx(0.08)
            assert tolerance.GetMaterialRequirementModifier() == expected
            assert tolerance.GetTypeOfValue() == XCAFDimTolObjects_GeomToleranceTypeValue_Diameter
            assert references == {1: "A", 2: "B", 3: "C"}
        else:
            assert tolerance.GetType() == XCAFDimTolObjects_GeomToleranceType_Perpendicularity
            assert tolerance.GetValue() == pytest.approx(0.04)
            assert references == {1: "B"}
    doc["manufacturing_marks"].pop(1)
    with pytest.raises(ValueError, match="missing datum"):
        model.Document.model_validate(doc)
