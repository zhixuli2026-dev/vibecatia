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


def test_reference_repair_tracks_moving_occurrence_and_drawing_anchor_and_preserves_old_turn(client):
    auth = {"Authorization": "Bearer " + "a" * 40}

    def post(path, value, status=200):
        response = client.post(path, headers=auth, json=value)
        assert response.status_code == status, response.text
        return response.json()

    def save(path, base, doc):
        post(path + "/revisions", {"base_revision": base, "command_id": str(uuid4()), "document": doc}, 201)

    host = post("/api/projects", {"name": "检具"}, 201)["id"]
    root = "/api/projects/" + host

    def plate_at(h):
        return {
            "features": [
                {
                    "kind": "sketch",
                    "id": "outline",
                    "profiles": [{"kind": "rectangle", "width": 40, "height": 24}],
                },
                {"kind": "extrude", "id": "solid", "sketch": "outline", "distance": h},
            ],
            "outputs": ["solid"],
        }

    save(root, 0, plate_at(8))
    assembly = post(root + "/assemblies", {"name": "检具总装"}, 201)["id"]
    assy_path = root + "/assemblies/" + assembly
    drawing = post(root + "/drawings", {"name": "检具投影"}, 201)["id"]
    drw_path = root + "/drawings/" + drawing

    def part(revision, identifier=host):
        return {"kind": "part", "project_id": identifier, "revision": revision}

    inst = {"id": "plate", "name": "测量板", "fixed": True, "source": part(1)}
    save(assy_path, 0, {"instances": [inst]})
    dimension = {"id": "extent", "kind": "dimension", "view": "front", "measure": "height"}
    sheet = {
        "title": "检具",
        "views": [{"id": "front", "kind": "front"}],
        "annotations": [dimension],
        "source": part(1),
    }
    save(drw_path, 0, sheet)
    legacy = {
        "project_id": host,
        "revision": 1,
        "selections": [{"kind": "face", "source": "solid", "point": [3, 4, 8], "normal": [0, 0, 1]}],
    }
    thread = post("/api/design/threads", {"id": str(uuid4()), "project_id": host}, 201)["id"]
    path = "/api/design/threads/" + thread + "/turns"
    sent = {"id": str(uuid4()), "prompt": "检查这个面", "part": legacy}
    first = post(path, sent, 202)
    save(root, 1, plate_at(14))
    assert post(path, sent, 202)["id"] == first["id"]
    assert post(path, {**sent, "id": str(uuid4())}, 409)["detail"]["current_revision"] == 2
    save(
        assy_path,
        1,
        {"instances": [{**inst, "source": part(2), "translation": [10, 2, 3], "rotation": [90, 0, 0]}]},
    )
    save(drw_path, 1, {**sheet, "source": part(2), "annotations": [{**dimension, "offset": 20}]})

    def repair(ref):
        return post("/api/design/threads/references/repair", {"project_id": host, "reference": ref})

    face = {"kind": "face", "source": "plate", "point": [3, 4, 8], "normal": [0, 0, 1]}
    component = {"kind": "component", "source": "plate", "path": ["plate"]}
    ref = {"kind": "assembly", "id": assembly, "revision": 1, "selections": [face, component]}
    result = repair(ref)
    assert (result["from_revision"], result["revision"]) == (1, 2)
    geometry, instance = [r["pick"] for r in result["items"]]
    assert geometry["point"] == pytest.approx([13, -12, 7])
    assert geometry["normal"] == pytest.approx([0, -1, 0])
    assert instance == component
    dim = {"kind": "dimension", "annotation": "extent", "page": 1}
    drawing_ref = {"kind": "drawing", "id": drawing, "revision": 1, "selections": [dim]}
    assert repair(drawing_ref)["items"][0]["pick"] == dim
    save(drw_path, 2, {**sheet, "annotations": [{**dimension, "measure": "width"}]})
    assert "reason" in repair(drawing_ref)["items"][0]
    other = post(root + "/parts", {"id": str(uuid4()), "name": "替换板"}, 201)["id"]
    save("/api/projects/" + other, 0, plate_at(14))
    save(assy_path, 2, {"instances": [{**inst, "source": part(1, other)}]})
    assert all("reason" in item for item in repair(ref)["items"])
    foreign = post("/api/projects", {"name": "独立工程"}, 201)["id"]
    post(
        "/api/design/threads/references/repair",
        {"project_id": foreign, "reference": {**legacy, "kind": "part"}},
        422,
    )
    history = client.get("/api/design/threads/" + thread, headers=auth).json()
    assert (
        len(history["turns"]) == 1 and history["turns"][0]["context"]["part"]["picks"] == legacy["selections"]
    )


def test_conversation_pins_a_diagnosed_opening_and_repairs_only_while_the_shell_is_still_visible(client):
    auth = {"Authorization": "Bearer " + "a" * 40}
    def post(path, body, status=200):
        response = client.post(path, headers=auth, json=body)
        assert response.status_code == status, response.text
        return response.json()
    project = post("/api/projects", {"name":"开口修补"}, 201)["id"]
    root = "/api/projects/" + project
    rim = {"id":"rim","kind":"curve","closed":True,"points":[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]}
    walls = {"id":"walls","kind":"surface_extrude","curve":"rim","axis":"Z","distance":10}
    def save_at(base, features, output):
        post(root + "/revisions", {"command_id":str(uuid4()),"base_revision":base,
                                   "document":{"features":features,"outputs":[output]}}, 201)
    save_at(0,[rim,walls],"walls")
    report=post(root+"/revisions/1/surface-continuity",{"first":"walls"})
    low,high=sorted(report["openings"],key=lambda o:o["center_mm"][2])
    point=report["open_boundaries"][low["seed_index"]]["points"][4]
    pick={"kind":"edge","source":"walls","point":point,"tolerance":.01,"opening_edge":low["edge"]}
    ref={"kind":"part","project_id":project,"revision":1,"selections":[pick]}
    api="/api/design/threads/references/"
    pin,=post(api+"preview",{"project_id":project,"references":[ref]})
    assert pin["selections"][0]["reference"] == low["edge"] and pin["picks"] == [pick]
    bad={**ref,"selections":[{**pick,"opening_edge":high["edge"]}]}
    post(api+"preview",{"project_id":project,"references":[bad]},422)
    save_at(1,[rim,{**walls,"distance":15}],"walls")
    match,=post(api+"repair",{"project_id":project,"reference":ref})["items"]
    assert match["pick"]["opening_edge"] == low["edge"]
    save_at(2,[rim,{**walls,"distance":15},{"id":"bottom","kind":"surface_cap","edge":low["edge"]}],"bottom")
    changed,=post(api+"repair",{"project_id":project,"reference":ref})["items"]
    assert "可见输出" in changed["reason"]
    old,=post(api+"preview",{"project_id":project,"references":[ref],"historical":True})
    assert old["picks"] == [pick] and old["current_revision"] == 3
