from math import pi, sqrt

import build123d as bd
import pytest

from vibecatia.geometry import edit_sketch, rebuild, solve_sketch
from vibecatia.model import ConstrainedSketch, Document, SketchAutoDimension


def test_slot_keeps_tangencies_and_inclined_support_after_span_edit(tmp_path):
    normal = (0, -0.5, sqrt(3) / 2)
    support = {"kind": "fixed_plane", "frame": {"origin": [0, 0, 0], "direction": normal, "x_direction": [1, 0, 0]}}
    sketch = ConstrainedSketch(id="slot", kind="constrained_sketch", support=support, offset=4,
                               points={"a": [2, 3], "b": [32, 3]},
                               entities=[{"kind": "slot", "id": "s", "points": ["a", "b"], "radius": 5}],
                               constraints=[{"id": "spacing", "kind": "distance", "points": ["a", "b"], "value": {"parameter": "span"}},
                                            {"id": "endRadius", "kind": "radius", "entity": "s", "value": 5}])
    parameters = Document(features=[sketch], outputs=["slot"], parameters={"span": 30}).parameters
    command = SketchAutoDimension(kind="auto_dimension", entities=["s"])
    pinned = edit_sketch(sketch, parameters, command)
    assert pinned["solution"]["degrees_of_freedom"] == 0
    assert pinned["solution"]["status"] == "fully_constrained"
    assert len(pinned["feature"]["constraints"]) == 5
    rebuilt = ConstrainedSketch.model_validate(pinned["feature"])
    assert edit_sketch(rebuilt, parameters, command)["feature"] == pinned["feature"]
    for span in (30, 42):
        part = rebuild(Document(features=[rebuilt, {"kind": "extrude", "id": "rail", "sketch": "slot", "distance": 3}],
                                outputs=["rail"], parameters={"span": span}))
        path = tmp_path / f"slot-{span}.step"
        bd.export_step(part.shape, path)
        body = bd.import_step(path)
        area = 10 * span + 25 * pi
        assert body.volume == pytest.approx(3 * area, rel=1e-8)
        cap = next(f for f in body.faces() if f.geom_type == bd.GeomType.PLANE and abs(f.area - area) < 1e-5
                   and f.normal_at().dot(bd.Vector(normal)) < -.99)
        assert cap.center().dot(bd.Vector(normal)) == pytest.approx(4)
        assert sorted(e.radius for e in cap.edges() if e.geom_type == bd.GeomType.CIRCLE) == pytest.approx([5, 5])
        for vertex in cap.vertices():
            touching = [edge for edge in cap.edges() if edge.distance_to(vertex) < 1e-6]
            tangents = [edge.tangent_at(0 if (edge.position_at(0) - vertex.center()).length < 1e-6 else 1) for edge in touching]
            assert len(tangents) == 2 and abs(tangents[0].dot(tangents[1])) == pytest.approx(1)


def test_ellipse_axis_drivers_duplicate_recovery_and_selection_scope(tmp_path):
    sketch = ConstrainedSketch(kind="constrained_sketch", id="profile", points={"c": [2, 3], "tip": [10, 9], "free": [42, 0]},
                               entities=[{"kind": "ellipse", "id": "rim", "points": ["c", "tip"], "minor_radius": 4},
                                         {"kind": "circle", "id": "guide", "center": "free", "radius": 1, "construction": True}])
    auto = edit_sketch(sketch, {}, SketchAutoDimension(kind="auto_dimension", entities=["rim"]))
    assert auto["solution"]["degrees_of_freedom"] == 3
    assert {mark.get("entity") for mark in auto["feature"]["constraints"]} >= {None, "rim"}
    data = auto["feature"]
    major = next(item for item in data["constraints"] if item["kind"] == "semi_major")
    minor = next(item for item in data["constraints"] if item["kind"] == "semi_minor")
    major["value"], minor["value"] = 12, 5
    duplicate = {**minor, "id": "duplicate"}
    with_extra = ConstrainedSketch.model_validate({**data, "constraints": [*data["constraints"], duplicate]})
    assert solve_sketch(with_extra, {})["redundant"] == ["duplicate"]
    sketch = ConstrainedSketch.model_validate(data)
    assert solve_sketch(sketch, {})["redundant"] == []
    part = rebuild(Document(features=[sketch, {"kind": "extrude", "id": "body", "sketch": "profile", "distance": 2}], outputs=["body"]))
    path = tmp_path / "ellipse.step"
    bd.export_step(part.shape, path)
    solid = bd.import_step(path)
    assert solid.volume == pytest.approx(pi * 12 * 5 * 2, rel=1e-6)
    assert sum(edge.geom_type == bd.GeomType.ELLIPSE for edge in solid.edges()) == 2
