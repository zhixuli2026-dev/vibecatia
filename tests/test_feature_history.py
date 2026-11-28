"""Verify non-destructive feature changes and revision navigation."""

import os
from math import pi
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from test_geometry import plate
from vibecatia import agent, model
from vibecatia.api import create_app
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


def test_machining_suppression_retains_body_and_restore_rebuilds():
    original = plate(8)
    raw = {**original, "suppressed": ["mounting_holes"]}
    suppressed = rebuild(model.Document.model_validate(raw))
    assert suppressed.measurements()["volume"] == pytest.approx(80 * 50 * 6)
    raw["outputs"] = ["plate", "mounting_holes"]
    assert rebuild(model.Document.model_validate(raw)).measurements()["solid_count"] == 1
    solid = rebuild(model.Document.model_validate(original))
    assert solid.measurements()["volume"] == pytest.approx(80 * 50 * 6 - 4 * pi * 4**2 * 6)
    with pytest.raises(GeometryError, match="依赖的特征已抑制"):
        rebuild(model.Document.model_validate({**original, "suppressed": [original["features"][0]["id"]]}))
    unordered = {**original, "features": list(reversed(original["features"]))}
    with pytest.raises(GeometryError, match="must exist earlier"):
        rebuild(model.Document.model_validate(unordered))


def test_agent_uses_same_suppression_command():
    original = agent.Draft.model_validate(plate(8))
    plan = agent.Plan.model_validate({"action": "change", "message": "暂时抑制加工孔", "commands": [
        {"kind": "set_suppression", "id": "mounting_holes", "suppressed": True},
    ]})
    model = agent.apply_plan(original, plan)
    assert model.suppressed == ["mounting_holes"]
    assert rebuild(model).measurements()["volume"] == pytest.approx(24000)


def test_navigation_is_replayed_and_discards_redo_after_a_new_commit():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    if not database:
        pytest.skip("Requires a dedicated PostgreSQL test database")
    upgrade(database)
    settings = Settings(database, {"nav": "a" * 40})
    headers = {"Authorization": "Bearer " + "a" * 40}
    with TestClient(create_app(settings)) as client:
        project = client.post("/api/projects", json={"name": "History navigation"}, headers=headers).json()
        path = "/api/projects/" + project["id"]

        def save(base, diameter):
            response = client.post(path + "/revisions", headers=headers, json={
                "base_revision": base, "document": plate(diameter), "command_id": str(uuid4()),
            })
            assert response.status_code == 201, response.text
            return response.json()

        def move(action, base, command=None, expect=201):
            response = client.post(path + "/history/" + action, headers=headers, json={
                "base_revision": base, "command_id": command or str(uuid4()),
            })
            assert response.status_code == expect, response.text
            return response.json()

        def diameter(state):
            return state["document"]["parameters"]["hole_diameter"]

        for index, value in enumerate((6, 8, 10)):
            save(index, value)
        command = str(uuid4())
        undo = move("undo", 3, command)
        assert diameter(undo) == 8 and undo["revision"] == 4 and undo["undo_revision"] == 1
        assert move("undo", 3, command) == undo
        move("redo", 3, command, expect=409)
        assert diameter(move("undo", 4)) == 6
        assert diameter(move("redo", 5)) == 8
        assert diameter(move("redo", 6)) == 10
        with TestClient(create_app(settings)) as restarted:
            state = restarted.get(path + "/revisions/7", headers=headers).json()
            assert state["undo_revision"] == 6
        assert diameter(move("undo", 7)) == 8
        new = save(8, 9)
        assert new["redo_revision"] is None and new["undo_revision"] == 8
        move("redo", 9, expect=409)
        assert diameter(client.get(path + "/revisions/3", headers=headers).json()) == 10
