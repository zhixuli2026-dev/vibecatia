from uuid import uuid4

import pytest
from vibecatia import agent, model, project_package
from vibecatia import geometry_sets as sets
from vibecatia.geometry import rebuild
from vibecatia.topology import resolve_edge, resolve_face


def panel():
    return model.Document.model_validate(
        {
            "features": [
                {"id": "rail", "kind": "curve", "curve_type": "polyline", "points": [[0, 0, 0], [30, 0, 0]]},
                {"id": "main", "kind": "surface_extrude", "curve": "rail", "axis": "Y", "distance": 20},
                {"id": "wall", "kind": "surface_extrude", "curve": "rail", "axis": "Z", "distance": 7},
                {"id": "trim", "kind": "surface_trim", "surface": "main", "plane": "YZ", "offset": 15},
                {"id": "solid", "kind": "surface_thicken", "surface": "trim", "thickness": 3},
            ],
            "outputs": ["solid"],
            "publications": {"Mount": {"kind": "plane", "reference": {"source": "solid", "side": "+X"}}},
            "geometry_sets": [
                {"id": "skeleton", "name": "骨架", "members": ["rail"]},
                {"id": "master", "name": "主面", "kind": "ordered", "members": ["main", "wall"]},
                {
                    "id": "finish",
                    "name": "修边",
                    "kind": "ordered",
                    "parent": "master",
                    "members": ["trim", "solid"],
                },
            ],
        }
    )


def move(feature, destination, before=None):
    return sets.MoveMember(kind="move_geometry_member", feature=feature, destination=destination, before=before)


def test_nested_sets_preserve_native_geometry_references_and_round_trip(tmp_path):
    original = panel()
    first = sets.preview(original, move("main", "finish", "trim"))
    assert first["features"] == ["main", "trim", "solid"] and first["publications"] == ["Mount"]
    candidate = first["document"]
    assert candidate.geometry_sets[2].members == ["main", "trim", "solid"]
    # Change the evaluation order of two independent surfaces sharing a controlling rail.
    impact = sets.preview(candidate, move("wall", "finish", "main"))
    assert impact["features"] == ["wall", "main", "trim", "solid"]
    reordered = impact["document"]
    assert [f.id for f in reordered.features] == ["rail", "wall", "main", "trim", "solid"]
    assert sum(f.id == "rail" for f in reordered.features) == 1
    face = model.PlanarFaceReference(source="solid", side="+X")
    edge = model.EdgeReference(
        source="solid", adjacent=(face, model.PlanarFaceReference(source="solid", side="+Y"))
    )
    a, b = (rebuild(doc) for doc in [original, reordered])
    assert a.shape.volume == pytest.approx(900)
    assert b.shape.volume == pytest.approx(900)
    assert a.publications["Mount"] == b.publications["Mount"]
    for geom in [a, b]:
        assert resolve_face(geom.shape, face).area == pytest.approx(60)
        assert resolve_edge(geom.shape, edge).length == pytest.approx(3)
    key = uuid4()
    package = project_package.Package(
        root=key, parts={key: project_package.Part(name="外壳", revisions={1: original, 2: reordered})}
    )
    path = tmp_path / "panel.vibecatia"
    project_package.write(path, package, {}, None)
    restored = project_package.reidentify(project_package.unpack(path, tmp_path))
    assert restored.parts[restored.root].revisions == {1: original, 2: reordered}


def test_invalid_dependency_or_parent_loop_is_atomic_and_rejected_on_direct_save():
    original = panel()
    snapshot = original.model_dump()
    with pytest.raises(ValueError, match="循环"):
        sets.preview(original, move("main", "finish"))
    with pytest.raises(ValueError, match="层级出现循环"):
        sets.preview(
            original, sets.DefineSet(kind="define_geometry_set", id="master", name="主面", parent="finish")
        )
    with pytest.raises(ValueError, match="依赖形成循环"):
        model.Document.model_validate(
            {
                **snapshot,
                "geometry_sets": [{"id": "bad", "name": "bad", "kind": "ordered", "members": ["trim", "main"]}],
            }
        )
    assert original.model_dump() == snapshot
    plan = agent.Plan(action="change", message="移动主面", commands=[move("main", "finish", "trim")])
    changed = agent.apply_plan(agent.Draft.model_validate(snapshot), plan)
    assert changed.geometry_sets == sets.preview(original, plan.commands[0])["document"].geometry_sets


def test_followup_move_resolves_confirmed_member_in_the_focused_part(monkeypatch):
    draft = agent.Draft.model_validate(panel().model_dump())
    previous = {"feature": "main", "destination": "finish", "before": "trim"}
    unrelated = {"feature": "wrong", "destination": "wrong", "before": "wrong"}
    def choose(self, instructions, schema, context):
        assert context["last_confirmed_move"] == previous
        return schema(action="move", message="移动侧壁", feature="wall", before="@moved", destination="@destination")

    monkeypatch.setattr(agent.ModelService, "complete", choose)
    service = agent.ModelService("http://unused.invalid", "test")
    plan = service.generate(draft, "将侧壁移入刚才的有序集", None, conversation={
        "focused_part": {"id": "current", "revision": 4},
        "history": [
            {"document": {"id": "current"}, "confirmed_revision": 2, "geometry_moves": [previous]},
            {"document": {"id": "current"}, "confirmed_revision": None, "geometry_moves": [unrelated]},
            {"document": {"id": "other"}, "confirmed_revision": 3, "geometry_moves": [unrelated]},
        ],
    })
    assert plan.commands == [move("wall", "finish", "main")]
