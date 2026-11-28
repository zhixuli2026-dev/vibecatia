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


def test_part_delivery_validates_actual_cutting_patterns_before_offering_dxf(client):
    class Planner:
        def generate(self, *args, **kwargs):
            return agent.Plan(action="deliver", message="交付成形 STEP 和下料 DXF", delivery_formats=["step","dxf"])

    client.app.state.settings = replace(client.app.state.settings, model_service=Planner())
    auth = {"Authorization":"Bearer "+"a"*40}
    project = client.post("/api/projects",headers=auth,json={"name":"卷壁交付"}).json()
    root = "/api/projects/"+project["id"]
    ready = {"features":[{"id":"roll","kind":"rolled_wall","width":30,"thickness":2,
                          "profile":{"kind":"dimensions","inner_radius":20,"sweep_angle":270}}],"outputs":["roll"]}
    for n,document in enumerate((plate(),ready),start=1):
        saved = client.post(root+"/revisions",headers=auth,json={
            "base_revision":n-1,"command_id":str(uuid4()),"document":document})
        assert saved.status_code == 201, saved.text
        proposed = client.post(root+"/agent/proposals",headers=auth,json={"base_revision":n,"prompt":"交付 STEP 和下料 DXF"})
        if n==1:
            assert proposed.status_code==422 and "没有可交付的下料轮廓" in proposed.text
        else:
            assert proposed.is_success, proposed.text
            assert proposed.json()["measurements"]["sheet_metal"]["roll"]["length"] == pytest.approx(98.017690792)
            assert client.get(root+"/revisions/2/sheet-metal/roll/flat.dxf",headers=auth).is_success


def test_flange_delivery_recovers_stock_without_unfolding_the_part(client):
    class Planner:
        def generate(self, *args, **kwargs):
            return agent.Plan(action="deliver",message="交付成形件和毛坯",delivery_formats=["step","dxf"])

    client.app.state.settings = replace(client.app.state.settings,model_service=Planner())
    auth = {"Authorization":"Bearer "+"a"*40}
    project=client.post("/api/projects",headers=auth,json={"name":"圆周翻边交付"}).json()
    root="/api/projects/"+project["id"]
    attachment={"kind":"face","face":{"source":"plate","side":"+Z"},"boundary":"outer"}
    base=[{"kind":"sketch","id":"disk","profiles":[{"kind":"circle","diameter":60}]},
          {"kind":"extrude","id":"plate","sketch":"disk","distance":2}]
    for n,skip in enumerate((True,False),1):
        flange={"kind":"circular_flange","id":"rim","attachment":attachment,"inside_radius":3,"straight_length":10,
                "unfolded":False,"omit_stock_estimate":skip}
        doc={"features":[*base,flange],"outputs":["rim"]}
        saved=client.post(root+"/revisions",headers=auth,json={"command_id":str(uuid4()),"base_revision":n-1,"document":doc})
        assert saved.status_code==201
        proposal=client.post(root+"/agent/proposals",headers=auth,json={"base_revision":n,"prompt":"交付成形 STEP 和下料 DXF"})
        if skip:
            assert proposal.status_code==422 and "omit_stock_estimate=false" in proposal.text
        else:
            assert proposal.is_success,proposal.text
            measured=proposal.json()["measurements"]
            assert measured["size"][2]==pytest.approx(15) and measured["sheet_metal"]["rim"]["circular_flange"]["blank_area_mm2"]>0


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
