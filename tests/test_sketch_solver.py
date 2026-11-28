"""Constraint diagnostics and OCCT rebuilds for parametric polygon profiles."""

import pytest

from vibecatia.geometry import GeometryError, edit_sketch, rebuild, solve_sketch
from vibecatia.model import ConstrainedSketch, Document, SketchDragPoint


def rectangle():
    return {
        "kind": "constrained_sketch", "id": "profile",
        "points": {"a": [0, 0], "b": [18, 1], "c": [20, 11], "d": [2, 9]},
        "outline": ["a", "b", "c", "d"],
        "constraints": [
            {"kind": "fixed", "id": "origin", "point": "a", "position": [0, 0]},
            {"kind": "horizontal", "id": "bottom", "points": ["a", "b"]},
            {"kind": "vertical", "id": "right", "points": ["b", "c"]},
            {"kind": "horizontal", "id": "top", "points": ["c", "d"]},
            {"kind": "vertical", "id": "left", "points": ["d", "a"]},
            {"kind": "delta_x", "id": "width", "points": ["a", "b"], "value": {"parameter": "width"}},
            {"kind": "delta_y", "id": "height", "points": ["b", "c"], "value": 10},
        ],
    }


def test_constraint_solution_drives_parametric_solid():
    sketch = rectangle()
    feature = ConstrainedSketch.model_validate(sketch)
    solved = solve_sketch(feature, {"width": 30})
    assert solved["status"] == "fully_constrained"
    assert solved["degrees_of_freedom"] == 0
    assert solved["profile"] == "closed"
    for name, expected in {"a": [0, 0], "b": [30, 0], "c": [30, 10], "d": [0, 10]}.items():
        assert solved["points"][name] == pytest.approx(expected, abs=1e-7)
    spec = {
        "parameters": {"width": 30},
        "features": [sketch, {"kind": "extrude", "id": "body", "sketch": "profile", "distance": 6}],
        "outputs": ["body"],
    }
    rebuilt = rebuild(Document.model_validate(spec))
    assert rebuilt.measurements()["size"] == pytest.approx((30, 10, 6))
    assert rebuilt.measurements()["volume"] == pytest.approx(1800)
    spec["parameters"]["width"] = 45
    assert rebuild(Document.model_validate(spec)).measurements()["size"] == pytest.approx((45, 10, 6))


def test_distinguishes_open_underconstrained_redundant_and_inconsistent_sketches():
    sketch = rectangle()
    sketch["outline"] = []
    sketch["constraints"] = sketch["constraints"][:1]
    open_sketch = solve_sketch(ConstrainedSketch.model_validate(sketch), {})
    assert (open_sketch["profile"], open_sketch["status"], open_sketch["degrees_of_freedom"]) == (
        "open", "underconstrained", 6,
    )
    assert open_sketch["open_points"] == ["a", "d"]
    sketch = rectangle()
    sketch["constraints"].append({"kind": "horizontal", "id": "duplicate", "points": ["a", "b"]})
    redundant = solve_sketch(ConstrainedSketch.model_validate(sketch), {"width": 20})
    assert redundant["status"] == "redundant"
    assert redundant["redundant"] == ["duplicate"]
    assert redundant["degrees_of_freedom"] == 0

    sketch["constraints"].append({"kind": "delta_x", "id": "alternate_width", "points": ["a", "b"], "value": 30})
    inconsistent = solve_sketch(ConstrainedSketch.model_validate(sketch), {"width": 20})
    assert inconsistent["profile"] == "unsolved"
    assert set(inconsistent["conflicts"]) == {"width", "alternate_width"}
    with pytest.raises(GeometryError, match="alternate_width"):
        rebuild(Document.model_validate({"parameters": {"width": 20}, "features": [sketch], "outputs": ["profile"]}))


def test_distance_and_coincidence_across_three_points():
    spec = {
        "kind": "constrained_sketch", "id": "diagonal",
        "points": {"a": [0, 0], "b": [3, 4], "c": [2, 2]},
        "constraints": [
            {"kind": "fixed", "id": "origin", "point": "a", "position": [0, 0]},
            {"kind": "distance", "id": "length", "points": ["a", "b"], "value": 10},
            {"kind": "coincident", "id": "join", "points": ["b", "c"]},
        ],
    }
    result = solve_sketch(ConstrainedSketch.model_validate(spec), {})
    assert result["degrees_of_freedom"] == 1
    assert result["status"] == "underconstrained"
    assert result["points"]["b"] == pytest.approx(result["points"]["c"], abs=1e-7)
    assert sum(x*x for x in result["points"]["b"]) == pytest.approx(100)


def test_drag_moves_free_dimensions_but_preserves_driving_constraints():
    document = rectangle()
    document["constraints"] = [rule for rule in document["constraints"] if rule["id"] != "width"]
    feature = ConstrainedSketch.model_validate(document)
    moved = edit_sketch(feature, {}, SketchDragPoint(kind="drag_point", point="b", position=(32, 8)))
    definition = ConstrainedSketch.model_validate(moved["feature"])
    assert definition.constraints == feature.constraints
    actual = moved["solution"]
    assert actual["status"] == "underconstrained"
    assert actual["degrees_of_freedom"] == 1
    assert actual["profile"] == "closed"
    assert actual["points"]["b"] == pytest.approx([32, 0], abs=0.001)
    assert actual["points"]["c"] == pytest.approx([32, 10], abs=0.001)
    assert actual["points"]["d"] == pytest.approx([0, 10], abs=0.001)
    resaved = solve_sketch(definition, {})
    assert resaved["points"]["c"] == pytest.approx(actual["points"]["c"], abs=1e-6)
