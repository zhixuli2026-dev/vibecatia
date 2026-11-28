"""Check native curve profiles and engineering constraints against analytical results."""

from math import pi

import pytest

from vibecatia.geometry import GeometryError, edit_sketch, rebuild, solve_sketch
from vibecatia.model import ConstrainedSketch, Document, SketchMirror, SketchOffset, SketchProject, SketchTrim


def profile(points, entities, constraints=(), outline=(), **configuration):
    return ConstrainedSketch.model_validate({
        "kind": "constrained_sketch", "id": "section", "points": points, "entities": entities,
        "constraints": constraints, "outline": outline, **configuration,
    })


def extrude(sketch, parameters=None):
    return rebuild(Document.model_validate({
        "features": [sketch, {"kind": "extrude", "id": "body", "sketch": "section", "distance": 5}],
        "outputs": ["body"], "parameters": parameters or {},
    })).measurements()


def test_dimensioned_circle_cuts_a_legacy_polygon_profile():
    points = {"a": [-20, -10], "b": [20, -10], "c": [20, 10], "d": [-20, 10], "center": [0, 0]}
    entities = [{"kind": "circle", "id": "hole", "center": "center", "radius": 3}]
    constraints = [
        {"kind": "diameter", "id": "drive", "entity": "hole", "value": {"parameter": "clearance"}},
        {"kind": "radius", "id": "measured", "entity": "hole", "value": 99, "reference": True},
    ]
    sketch = profile(points, entities, constraints, ["a", "b", "c", "d"])
    parameters = {"clearance": {"value": 1, "unit": "cm"}}
    report = solve_sketch(sketch, Document.model_validate({
        "features": [sketch], "outputs": ["section"], "parameters": parameters,
    }).parameters)
    assert report["profile"] == "closed"
    assert report["radii"]["hole"] == pytest.approx(5)
    assert report["reference_dimensions"]["measured"] == {"value": pytest.approx(5), "unit": "mm"}
    assert len(report["curves"]["hole"]) == 65
    assert extrude(sketch, parameters)["volume"] == pytest.approx(5 * (800 - 25 * pi))


def test_arc_polyline_profile_closes_on_an_offset_plane():
    points = {"start": [-10, 0], "end": [10, 0], "center": [0, 0]}
    entities = [{"kind": "arc", "id": "curve", "center": "center", "points": ["start", "end"], "clockwise": True},
                {"kind": "line", "id": "diameter", "points": ["start", "end"]}]
    sketch = profile(points, entities, plane="XZ", offset=3)
    measurement = extrude(sketch)
    assert measurement["size"] == pytest.approx((20, 5, 10))
    assert measurement["volume"] == pytest.approx(250 * pi)
    incomplete = profile(points, entities[:1])
    assert solve_sketch(incomplete, {})["profile"] == "open"


def test_single_unanchored_circle_keeps_free_center_and_solves_diameter():
    sketch = profile({"p1": [0, 0]}, [{"kind": "circle", "id": "circle1", "center": "p1", "radius": 10}], [
        {"kind": "diameter", "id": "c1", "entity": "circle1", "value": 30},
        {"kind": "radius", "id": "c2", "entity": "circle1", "value": 10, "reference": True},
    ])
    result = solve_sketch(sketch, {})
    assert result["profile"] == "closed"
    assert result["status"] == "underconstrained" and result["degrees_of_freedom"] == 2
    assert result["points"]["p1"] == pytest.approx([0, 0])
    assert result["reference_dimensions"]["c2"]["value"] == pytest.approx(15)


def test_tangent_concentric_and_angle_keep_dimensions_consistent():
    points = {"a": [0, 0], "b": [10, 0], "c": [3, 4], "d": [3, 6], "e": [7, 7]}
    entities = [
        {"kind": "line", "id": "baseline", "points": ["a", "b"], "construction": True},
        {"kind": "line", "id": "slope", "points": ["a", "e"], "construction": True},
        {"kind": "circle", "id": "outside", "center": "c", "radius": 3},
        {"kind": "circle", "id": "inside", "center": "d", "radius": 2},
    ]
    constraints = [
        {"kind": "fixed", "id": "fixeda", "point": "a", "position": [0, 0]},
        {"kind": "fixed", "id": "fixedb", "point": "b", "position": [10, 0]},
        {"kind": "diameter", "id": "wide", "entity": "outside", "value": 10},
        {"kind": "radius", "id": "small", "entity": "inside", "value": 2},
        {"kind": "concentric", "id": "centers", "entities": ["outside", "inside"]},
        {"kind": "tangent", "id": "base", "entities": ["outside", "baseline"]},
        {"kind": "angle", "id": "direction", "entities": ["baseline", "slope"], "value": 60},
        {"kind": "angle", "id": "measured", "entities": ["baseline", "slope"], "value": 99, "reference": True},
    ]
    sketch = profile(points, entities, constraints)
    report = solve_sketch(sketch, {})
    assert report["profile"] == "closed"
    assert report["points"]["c"] == pytest.approx(report["points"]["d"])
    assert report["points"]["c"][1] == pytest.approx(5)
    assert report["reference_dimensions"]["measured"]["value"] == pytest.approx(60)
    assert extrude(sketch)["volume"] == pytest.approx(105 * pi)
def test_sketch_edit_trims_and_preserves_driver_references():
    sketch = ConstrainedSketch(kind="constrained_sketch", id="sketch",
                               points={"a": [0, 0], "b": [10, 0], "c": [4, -5], "d": [4, 5]}, entities=[
        {"id": "base", "kind": "line", "points": ["a", "b"]},
        {"id": "cut", "kind": "line", "points": ["c", "d"], "construction": True},
    ])
    operation = SketchTrim(kind="trim", entity="base", tool="cut", keep="start")
    revised = edit_sketch(sketch, {}, operation)
    assert revised["solution"]["profile"] == "open"
    assert revised["solution"]["curves"]["base"][-1] == pytest.approx((4, 0))
    assert revised["feature"]["entities"][0]["id"] == "base"
    assert revised["feature"]["constraints"][0]["entity"] == "cut"
    assert sketch.entities[0].points == ("a", "b")


def test_sketch_edit_offsets_closed_outline_and_mirrors_native_circles():
    outline = ConstrainedSketch(kind="constrained_sketch", id="source",
                                points={"a": [0, 0], "b": [40, 0], "c": [40, 30], "d": [0, 30]}, outline=["a", "b", "c", "d"])
    shifted = edit_sketch(outline, {}, SketchOffset(kind="offset", distance=-2))
    assert shifted["solution"]["profile"] == "closed"
    body = rebuild(Document(features=[shifted["feature"], {"kind": "extrude", "id": "pad", "sketch": "source", "distance": 3}],
                            outputs=["pad"]))
    assert body.measurements()["volume"] == pytest.approx(3 * (1200 - 36 * 26))

    profile = ConstrainedSketch(kind="constrained_sketch", id="source", points={"a": [0, -15], "b": [0, 15], "p": [15, 3]},
                                entities=[{"id": "axis", "kind": "line", "construction": True, "points": ["a", "b"]},
                                          {"id": "circle", "kind": "circle", "center": "p", "radius": 4}])
    mirrored = edit_sketch(profile, {}, SketchMirror(kind="mirror", entities=["circle"], axis="axis"))
    new = mirrored["feature"]["entities"][-1]
    assert new["kind"] == "circle"
    assert mirrored["solution"]["points"][new["center"]] == pytest.approx((-15, 3))
    body = rebuild(Document(features=[mirrored["feature"], {"kind": "extrude", "id": "pad", "sketch": "source", "distance": 2}],
                            outputs=["pad"]))
    assert body.measurements()["volume"] == pytest.approx(64 * pi)


def test_projected_edge_tracks_source_dimensions_and_rebinds():
    def history(width):
        return Document(parameters={"width": width}, features=[
            {"id": "base", "kind": "sketch", "profiles": [
                {"kind": "rectangle", "width": {"parameter": "width"}, "height": 30},
            ]}, {"id": "pad", "kind": "extrude", "sketch": "base", "distance": 6},
        ], outputs=["pad"])

    def project(side, entity=None):
        return SketchProject(kind="project", entity=entity, reference={"source": "pad", "adjacent": [
            {"source": "pad", "side": side}, {"source": "pad", "side": "+Z"},
        ]})

    previous = history(50)
    sketch = profile({"a": [-10, -5], "b": [10, -5], "c": [10, 5], "d": [-10, 5]}, [], outline=["a", "b", "c", "d"], offset=8)
    edit = edit_sketch(sketch, previous.parameters, project("+X"), previous)
    linked = ConstrainedSketch.model_validate(edit["feature"])
    entity = linked.projections[0].entity
    identifiers = linked.entities[0].points
    assert {edit["solution"]["points"][name][0] for name in identifiers} == {25}
    assert edit["solution"]["degrees_of_freedom"] == 8
    wider = history(60)
    whole = Document(parameters=wider.parameters, features=[*wider.features, linked], outputs=[linked.id])
    rebuilt = rebuild(whole)
    assert {rebuilt.sketches[linked.id]["points"][name][0] for name in identifiers} == {30}
    assert rebuilt.shape.area == pytest.approx(200)
    rebound = edit_sketch(linked, wider.parameters, project("-X", entity), wider)
    assert rebound["feature"]["projections"][0]["entity"] == entity
    assert {rebound["solution"]["points"][name][0] for name in identifiers} == {-30}
    detached = ConstrainedSketch.model_validate({**rebound["feature"], "projections": []})
    assert {solve_sketch(detached, {})["points"][name][0] for name in identifiers} == {-30}

    invalid = linked.model_copy(update={"projections": [linked.projections[0].model_copy(update={
        "reference": linked.projections[0].reference.model_copy(update={"adjacent": None, "samples": [(999, 1, 1), (999, 2, 1), (999, 3, 1)]}),
    })]})
    with pytest.raises(GeometryError, match=f"投影 {entity}.*重新选边"):
        rebuild(whole.model_copy(update={"features": [*wider.features, invalid]}))
