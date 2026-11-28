"""Check reference scope, atomic confirmation and replay through the public design API."""

import os
from dataclasses import replace
from time import monotonic, sleep
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from test_geometry import plate
from vibecatia import agent
from vibecatia.api import create_app
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


@pytest.fixture
def client():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    if not database:
        pytest.skip("Requires the dedicated PostgreSQL test database")
    # Other API processes polling the test database must not claim this fixture's model requests.
    schema = "design_test_" + uuid4().hex
    url = urlsplit(database)
    options = dict(parse_qsl(url.query))
    options["options"] = (options.get("options", "") + " -csearch_path=" + schema).strip()
    isolated = urlunsplit(url._replace(query=urlencode(options)))
    with psycopg.connect(database, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            upgrade(isolated)
            with TestClient(create_app(Settings(isolated, {"designer": "a" * 40}))) as session:
                yield session
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_referenced_candidates_guard_the_other_part_and_replay_committed_commands(client):
    class Model:
        def generate(self, draft, prompt, selected_feature, feedback, clarification, **kwargs):
            references = kwargs["conversation"]["references"]
            assert selected_feature == "mounting_holes"
            assert [r["selections"][0]["source"] for r in references] == ["profile", "mounting_holes"]
            return agent.Plan(action="change", message="调整本轮编辑目标的宽度", commands=[
                {"kind": "set_parameter", "name": "width", "value": 86}])

    client.app.state.settings = replace(client.app.state.settings, model_service=Model())
    auth = {"Authorization": "Bearer " + "a" * 40}

    def post(path, body, status):
        response = client.post(path, json=body, headers=auth)
        assert response.status_code == status, response.text
        return response.json()

    def save(path, revision, document):
        post(path + "/revisions", {"command_id": str(uuid4()), "base_revision": revision, "document": document}, 201)

    host = post("/api/projects", {"name": "几何参考"}, 201)["id"]
    root = "/api/projects/" + host
    target = post(root + "/parts", {"id": str(uuid4()), "name": "被修改零件"}, 201)["id"]
    destination = "/api/projects/" + target
    save(root, 0, plate(6))
    save(destination, 0, plate(8))
    thread = post("/api/design/threads", {"id": str(uuid4()), "project_id": host}, 201)
    path = "/api/design/threads/" + thread["id"]
    references = [{"kind": "part", "project_id": host, "revision": 1, "selections": [{"kind": "feature", "source": "profile"}]},
                  {"kind": "part", "project_id": target, "revision": 1, "selections": [{"kind": "feature", "source": "mounting_holes"}]}]
    request = {"id": str(uuid4()), "prompt": "把所选零件改为 86 mm 宽", "references": references,
               "edit_target": {"kind": "part", "id": target}}

    def ready():
        end = monotonic() + 30
        while monotonic() < end:
            row = client.get(path, headers=auth).json()["turns"][-1]
            if row["state"] not in ("queued", "running"):
                assert row["state"] == "ready", row["result"]
                return row["result"]["candidates"][0]["id"]
            sleep(.15)
        raise AssertionError("design turn did not finish")

    post(path + "/turns", request, 202)
    candidate = ready()
    save(root, 1, plate(7))
    result = post(path + "/turns/" + request["id"] + "/confirm", {"candidate": candidate}, 409)
    assert result["detail"]["document_name"] == "几何参考"
    assert client.get(destination, headers=auth).json()["current_revision"] == 1
    other = post("/api/projects", {"name": "另一工程"}, 201)["id"]
    foreign = [{**references[0], "project_id": other}]
    post("/api/design/threads/references/preview", {"project_id": host, "references": foreign}, 422)
    references[0]["revision"] = 2
    request.update(id=str(uuid4()), save_when_valid=True)
    post(path + "/turns", request, 202)
    ready()
    saved = client.get(destination + "/revisions/2", headers=auth).json()
    assert saved["document"]["parameters"]["width"] == 86
    assert client.get(root + "/revisions/2", headers=auth).json()["document"]["parameters"]["width"] == 80
    retry = post(path + "/turns", request, 202)
    assert retry["result"]["commit"]["revision"] == 2
    post(path + "/turns", {**request, "prompt": "另一项要求"}, 409)
    assert len(client.get(path, headers=auth).json()["turns"]) == 2
