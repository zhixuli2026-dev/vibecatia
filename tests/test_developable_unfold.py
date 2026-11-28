from math import acos, cos, pi, radians, sin, sqrt
from uuid import uuid4

import build123d as bd
import ezdxf
import numpy as np
import pytest
from scipy.integrate import quad

from test_developable_blend import bezier, feature
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.drawing import evaluate
from vibecatia.drawing_model import Drawing
from vibecatia.model import Document
from vibecatia.sheet_metal import export_flat
from vibecatia.surface_editing import blend, coupling_report


def test_cut_frustum_blank_has_concentric_arcs_true_generator_lengths_and_one_cut_layer(
    tmp_path,
):
    lower = bd.Edge.make_circle(8, bd.Plane.XY, 0, 80)
    upper = bd.Edge.make_circle(15, bd.Plane(origin=(0, 0, 12)), 20, 105)
    curves = {"low": lower, "high": upper}
    spec = feature(start="free_first", end="free_second", flat_tolerance_mm=0.01)
    sheet = blend(curves, spec)
    flat = coupling_report(sheet, spec, curves)["flat_pattern"]
    base, outer = np.split(np.array(flat["outline"]), 2)
    outer = outer[::-1]
    generator = sqrt(193)
    center = base[0] - (outer[0] - base[0]) * 8 / 7
    for rail, radius in ((base, 8), (outer, 15)):
        vectors = rail - center
        radii = np.linalg.norm(vectors, axis=1)
        np.testing.assert_allclose(radii, radius * generator / 7, atol=0.0001, rtol=0)
        swept = acos(np.dot(vectors[0], vectors[-1]) / (radii[0] * radii[-1]))
        assert swept == pytest.approx(pi / 3 * 7 / generator, abs=1e-6)
    np.testing.assert_allclose(
        np.linalg.norm(outer - base, axis=1), generator, atol=0.0001
    )
    assert flat["rail_lengths_mm"] == pytest.approx([8 * pi / 3, 5 * pi], abs=0.0001)
    assert (
        flat["max_rail_error_mm"] <= 0.01 and flat["max_chord_sample_error_mm"] <= 0.01
    )
    assert flat["max_chord_sample_error_mm"] <= flat["max_chord_bound_mm"] <= 0.01
    half_angles = (
        np.arccos(
            np.clip(
                np.sum((outer[:-1] - center) * (outer[1:] - center), axis=1)
                / ((15 * generator / 7) ** 2),
                -1,
                1,
            )
        )
        / 2
    )
    assert (
        max((15 * generator / 7) * (1 - np.cos(half_angles)))
        <= flat["max_chord_bound_mm"] + 1e-5
    )
    area = pi / 3 * (8 + 15) / 2 * generator
    assert flat["surface_area_mm2"] == pytest.approx(area, abs=0.001)
    assert flat["cut_area_mm2"] == pytest.approx(area, abs=0.1)

    file = tmp_path / "blank.dxf"
    export_flat(flat, file)
    doc = ezdxf.readfile(file)
    assert doc.units == ezdxf.units.MM
    (boundary,) = doc.modelspace().query('*[layer=="CUT"]')
    assert boundary.dxftype() == "LWPOLYLINE" and boundary.closed
    np.testing.assert_allclose(boundary.get_points("xy"), flat["outline"], atol=1e-7)
    marks = doc.modelspace().query('LINE[layer=="RULINGS"]')
    assert len(marks) == 3
    for mark, pair in zip(marks, flat["rulings"]):
        np.testing.assert_allclose(
            [tuple(mark.dxf.start)[:2], tuple(mark.dxf.end)[:2]], pair
        )
    old = feature(start="free_first", end="free_second")
    assert "flat_pattern" not in coupling_report(sheet, old, curves)


def test_variable_width_parabolic_sheet_matches_independent_developed_coordinates():
    curves = {
        "low": bezier([[0, 0, 0], [20, 0, 0], [0, 12, 0]]),
        "high": bezier([[0, 0, 6], [10, 0, 2], [10, 3, 0], [0, 6, 0], [0, 3, 0]]),
    }
    spec = feature(max_gaussian_per_mm2=1e-9, flat_tolerance_mm=0.001)
    flat = coupling_report(blend(curves, spec), spec, curves)["flat_pattern"]
    for v, (p, q) in zip((0.25, 0.5, 0.75), flat["rulings"]):
        arc_length = quad(lambda t: sqrt(400 + (24 * t) ** 2), 0, v)[0]
        width = 5 + sqrt(1 + 8 * v)
        assert p == pytest.approx([0, arc_length], abs=0.0001)
        assert q == pytest.approx([width, arc_length], abs=0.0001)
    area = quad(lambda t: sqrt(400 + (24 * t) ** 2) * (5 + sqrt(1 + 8 * t)), 0, 1)[0]
    assert flat["cut_area_mm2"] == pytest.approx(area, abs=0.02)


def test_developed_drawing_projects_pinned_cut_contour_and_ruling_lines(tmp_path):
    def arc(name, r, z, start, end):
        def point(angle, radius):
            return [radius * cos(radians(angle)), radius * sin(radians(angle)), z]

        weight = cos(radians(end - start) / 2)
        return {
            "id": name,
            "kind": "curve",
            "curve_type": "nurbs",
            "degree": 2,
            "weights": [1, weight, 1],
            "points": [
                point(start, r),
                point((start + end) / 2, r / weight),
                point(end, r),
            ],
        }

    source = PartSource(kind="part", project_id=uuid4(), revision=2)
    wrapper = Assembly(instances=[{"id": "panel", "name": "可展板", "source": source}])
    rails = [arc("low", 8, 0, 0, 80), arc("high", 15, 12, 20, 105)]
    sheet = feature(start="free_first", end="free_second", flat_tolerance_mm=0.01)
    doc = Document.model_validate({"features": [*rails, sheet], "outputs": ["sheet"]})
    drawing = Drawing(
        title="锥形板下料",
        source=source,
        views=[{"id": "layout", "kind": "flat_pattern", "flat_feature": "sheet"}],
    )
    filename = tmp_path / "cut-sheet.dxf"
    data = evaluate(drawing, wrapper, {source: ("锥形板", doc)}, {}, filename, "dxf")
    assert "error" not in data, data
    page = data["sheet"]
    assert page["views"][0]["flat_feature"] == "sheet"
    assert any(text["text"].startswith("可展板展开") for text in page["texts"])
    assert len([line for line in page["lines"] if line["layer"] == "RULINGS"]) == 3
    assert len(ezdxf.readfile(filename).modelspace().query('*[layer=="RULINGS"]')) == 3
    pdf = tmp_path / "cut-sheet.pdf"
    result = evaluate(drawing, wrapper, {source: ("锥形板", doc)}, {}, pdf, "pdf")
    assert "error" not in result and pdf.read_bytes().startswith(b"%PDF")
    assert result["sheet"]["views"] == page["views"]


def test_a_planar_strip_winding_past_one_turn_cannot_be_issued_as_a_simple_cut():
    from scipy.interpolate import make_interp_spline
    from vibecatia.developable_unfold import unfold
    from vibecatia.surface_parameters import tensor_face, _spline_description

    grid = np.linspace(0, 1, 43)
    theta = grid * radians(420)
    radial = np.column_stack((np.cos(theta), np.sin(theta), np.zeros_like(theta)))
    paths = make_interp_spline(grid, np.stack((10 * radial, 12 * radial), axis=1), k=3)
    sheet = tensor_face(
        np.moveaxis(paths.c, 0, 1), ((0, 1), (2, 2), 1), _spline_description(paths)
    )
    with pytest.raises(ValueError, match="重叠或自交"):
        unfold(sheet, 0.01)


def test_general_planner_keeps_a_native_flat_pattern_on_its_existing_rails():
    from vibecatia.agent import AddFeature, Draft, Plan, apply_plan
    from vibecatia.developable_intent import cutting_output_plan
    from vibecatia.model import SurfaceDevelop

    plate = feature(start="free_first", end="free_second", max_gaussian_per_mm2=1e-9)
    rails = [{"id": item.source, "kind": "curve", "points": [[0, y, 0], [2, y, 0]]}
             for y, item in enumerate((plate.first, plate.second))]
    draft = Draft(features=[*rails, plate], outputs=[plate.id])
    derived = SurfaceDevelop(kind="surface_develop", id="blank_flat", surface=plate.id, flat_tolerance_mm=.005)
    plan = Plan(action="change", message="展开", commands=[AddFeature(kind="add_feature", feature=derived)],
                construction_roots=[derived.id])
    request = "给选中的面生成二维下料展开图，保留释放端和边界。"
    result = apply_plan(draft, cutting_output_plan(draft, request, plan))
    assert result.features[:-1] == draft.features[:-1] and result.outputs == draft.outputs
    assert result.features[-1] == plate.model_copy(update={
        "developable": plate.developable.model_copy(update={"flat_tolerance_mm": .005})
    })
    assert cutting_output_plan(result, request, plan).action == "inspect"
    for independent in ("生成独立下料图", "生成下料图，命名 blank_flat"):
        assert cutting_output_plan(draft, independent, plan) == plan


def test_cutting_a_step_face_keeps_a_standalone_dxf_out_of_the_solid_output():
    from vibecatia.agent import AddFeature, Draft, Plan, SetOutputs, apply_plan
    from vibecatia.developable_intent import cutting_output_plan
    from vibecatia.model import SurfaceDevelop

    face = {"id": "panel", "kind": "surface_control_net", "degrees": [1, 1],
            "poles": [[[0, 0, 0], [0, 1, 0]], [[1, 0, 0], [1, 1, 0]]]}
    draft = Draft(features=[face], outputs=["panel"])
    feature = SurfaceDevelop(kind="surface_develop", id="flat_panel", surface="panel")
    added = AddFeature(kind="add_feature", feature=feature)
    outputs = SetOutputs(kind="set_outputs", outputs=["panel", "flat_panel"])
    plan = Plan(action="change", message="展开", commands=[added, outputs])
    request = "按实际修剪边出展开下料 DXF，保留导入零件。"
    result = apply_plan(draft, cutting_output_plan(draft, request, plan))
    assert result.features[-1] == feature and result.outputs == ["panel"]
    assert cutting_output_plan(draft, request + "也把展开面加入三维输出。", plan) == plan


def test_cut_pattern_planner_preserves_unrequested_inputs_and_reads_saved_patterns():
    from types import SimpleNamespace
    from vibecatia.agent import Draft, InvalidPlan
    from vibecatia.developable_intent import PatternRequest, pattern_plan

    rails = [
        {"id": name, "kind": "curve", "points": [[0, i, 0], [2, i, 0]]}
        for i, name in enumerate(("low", "high", "shorter"))
    ]
    plate = feature(start="free_first", end="free_second", max_gaussian_per_mm2=1e-9)
    draft = Draft(features=[*rails, plate], outputs=["low", "sheet"])
    ctx = {"focused_part": {"id": "part", "name": "板"}, "history": []}

    calls = []
    ctx.update(
        selected_part_id="part",
        selected=[
            {
                "kind": "face",
                "source": "sheet",
                "point_mm": [1, 2, 3],
                "surface": {"type": "bspline"},
            }
        ],
    )

    def ask(action, prompt="展开", **fields):
        answer = PatternRequest(action=action, sheet="sheet", message="展开", **fields)
        return pattern_plan(
            SimpleNamespace(
                complete=lambda instructions, schema, payload: (
                    calls.append(payload) or answer
                )
            ),
            draft,
            prompt,
            "sheet",
            ctx,
            None,
        )

    assert (
        ask(
            "download",
            prompt="给我选中的这个面生成二维下料展开图，导出 DXF。轮廓公差 5 微米。",
        )
        .commands[0]
        .feature.developable.flat_tolerance_mm
        == 0.005
    )
    assert ask("download", prompt="只下载原来的，不要生成下料图。").action == "clarify"
    assert ask("download").action == "clarify"
    assert calls[-1]["picked_geometry"] == [
        {
            "kind": "face",
            "source": "sheet",
            "point_mm": [1, 2, 3],
            "surface_type": "bspline",
        }
    ]
    ctx["focused_part"]["revision"] = 3
    witness = {"project_id": "part", "revision": 3, "selections": ctx["selected"]}
    seen = {
        "prompt": "这个面的面积是多少",
        "action": "inspect",
        "state": "ready",
        "selection": {"part": witness},
    }
    ctx["history"] = [
        seen,
        {**seen, "action": "change"},
        {**seen, "state": "cancelled"},
        {**seen, "selection": {"part": {**witness, "revision": 2}}},
    ]
    assert ask("download").action == "clarify"
    assert calls[-1]["history"] == [
        {
            "request": seen["prompt"],
            "revision": 3,
            "picked_geometry": calls[-1]["picked_geometry"],
        }
    ]
    ctx["selected_part_id"] = "other-part"
    assert ask("download").action == "clarify" and calls[-1]["picked_geometry"] == []
    new = (
        ask("edit", flat_tolerance_mm=0.005, second_source="shorter")
        .commands[0]
        .feature
    )
    assert new.first == plate.first and new.second.source == "shorter"
    assert new.developable.model_dump(
        exclude={"flat_tolerance_mm"}
    ) == plate.developable.model_dump(exclude={"flat_tolerance_mm"})
    assert (
        new.developable.flat_tolerance_mm == 0.005
        and plate.developable.flat_tolerance_mm is None
    )
    draft.features[-1] = new
    assert ask("download").action == "inspect"
    assert ask("edit", flat_tolerance_mm=0.005).action == "inspect"
    assert ask("other") is None
    with pytest.raises(InvalidPlan):
        ask("edit", first_source="missing")
