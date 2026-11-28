import os
from dataclasses import replace
from uuid import uuid4

import build123d as bd
import pytest
from fastapi.testclient import TestClient

from test_geometry import plate
from vibecatia import agent
from vibecatia.api import create_app
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


@pytest.fixture
def client():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    if not database:
        pytest.skip("Set VIBECATIA_TEST_DATABASE_URL to a dedicated PostgreSQL test database")
    upgrade(database)
    with TestClient(create_app(Settings(database, {"designer": "a" * 40, "other": "b" * 40}))) as session:
        yield session


def test_agent_comparison_measures_and_saves_only_the_chosen_alternative(client):
    class Model:
        def generate(self, *args, **kwargs):
            return agent.Plan(action="compare", message="两种孔径", alternatives=[
                {"label": f"孔径 Ø{diameter}", "commands": [{"kind": "set_parameter", "name": "hole_diameter", "value": diameter}]}
                for diameter in (8, 10)
            ])

    client.app.state.settings = replace(client.app.state.settings, model_service=Model())
    auth = {"Authorization": "Bearer " + "a" * 40}
    p = client.post("/api/projects", headers=auth, json={"name": "备选样件"}).json()
    root = "/api/projects/" + p["id"]
    saved = client.post(root + "/revisions", headers=auth, json={
        "base_revision": 0, "command_id": str(uuid4()), "document": plate(6),
    })
    assert saved.status_code == 201, saved.text
    result = client.post(root + "/agent/proposals", headers=auth, json={"base_revision": 1, "prompt": "比较 Ø8 与 Ø10 孔径"})
    assert result.status_code == 201, result.text
    group = result.json()
    small, large = group["plan"]["alternatives"]
    assert small["measurements"]["volume"] > large["measurements"]["volume"]
    assert group["document"] is None
    assert client.get(root, headers=auth).json()["current_revision"] == 1
    for option in (small, large):
        stored = client.get(root + "/agent/proposals/" + option["id"], headers=auth).json()
        assert stored["plan"]["variant_of"] == group["id"]

    def apply(identifier):
        return client.post(root + "/agent/proposals/" + identifier + "/apply", headers=auth, json={"command_id": str(uuid4())})

    assert apply(group["id"]).status_code == 422
    committed = apply(small["id"])
    assert committed.status_code == 201, committed.text
    assert committed.json()["agent_proposal_id"] == small["id"]
    assert committed.json()["document"]["parameters"]["hole_diameter"] == 8
    assert apply(large["id"]).status_code == 409


def test_project_revisions_exchange_and_ownership(client, tmp_path):
    headers = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/projects").status_code == 401
    created = client.post("/api/projects", json={"name": "安装板"}, headers=headers)
    assert created.status_code == 201
    path = "/api/projects/" + created.json()["id"]
    assert client.get(path, headers=other).status_code == 404
    unavailable = client.post(path + "/agent/proposals", json={
        "base_revision": 0, "prompt": "创建零件",
    }, headers=headers)
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"]["code"] == "model_unavailable"

    preview = client.post(path + "/preview", json={"base_revision": 0, "document": plate()}, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["measurements"]["size"] == pytest.approx([80, 50, 6])
    mesh = client.post(path + "/preview/mesh", json={"base_revision": 0, "document": plate()}, headers=headers)
    assert mesh.status_code == 200
    assert mesh.content[:4] == b"glTF"
    assert client.get(path, headers=headers).json()["current_revision"] == 0

    first = {"base_revision": 0, "document": plate(), "command_id": str(uuid4())}
    response = client.post(path + "/revisions", json=first, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["revision"] == 1
    assert client.post(path + "/revisions", json=first, headers=headers).json()["revision"] == 1
    changed_id = dict(first, document=plate(8))
    assert client.post(path + "/revisions", json=changed_id, headers=headers).status_code == 409
    stale = dict(first, command_id=str(uuid4()))
    response = client.post(path + "/revisions", json=stale, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["current_revision"] == 1

    invalid = plate(8)
    invalid["features"][2]["centers"] = [[200, 200]]
    response = client.post(path + "/revisions", json={
        "base_revision": 1, "document": invalid, "command_id": str(uuid4()),
    }, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"]["feature"] == "mounting_holes"
    assert client.get(path, headers=headers).json()["current_revision"] == 1

    second = {"base_revision": 1, "document": plate(8), "command_id": str(uuid4())}
    response = client.post(path + "/revisions", json=second, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["revision"] == 2
    assert client.get(path + "/revisions/2", headers=headers).json()["document"]["parameters"]["hole_diameter"] == 8

    exported = client.get(path + "/revisions/2/export/step", headers=headers)
    assert exported.status_code == 200, exported.text
    path_on_disk = tmp_path / "api.step"
    path_on_disk.write_bytes(exported.content)
    shape = bd.import_step(path_on_disk)
    assert sorted(f.radius for f in shape.faces() if f.geom_type == bd.GeomType.CYLINDER) == pytest.approx([4] * 4)
    assert client.get(path + "/revisions/2/export/step", headers=other).status_code == 404

    response = client.post(path + "/revisions/1/restore", json={
        "base_revision": 2, "command_id": str(uuid4()),
    }, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["revision"] == 3
    assert response.json()["document"]["parameters"]["hole_diameter"] == 6
    history = client.get(path + "/revisions", headers=headers).json()
    assert [row["revision"] for row in history] == [3, 2, 1]
