"""Opt-in integration with configured real CAD model service and isolated PostgreSQL."""

import os
from math import pi
from uuid import uuid4

import build123d as bd
import pytest
from fastapi.testclient import TestClient

from vibecatia.agent import ModelService
from vibecatia.api import create_app
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


@pytest.fixture
def client():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    service = ModelService.from_environment()
    if not database or not service:
        pytest.skip("Configure the real model service and a dedicated PostgreSQL test database")
    upgrade(database)
    with TestClient(create_app(Settings(database, {"designer": "a" * 40, "other": "b" * 40}, service))) as session:
        yield session


def test_live_natural_language_creates_and_edits_a_part(client, tmp_path):
    headers = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    created = client.post("/api/projects", json={"name": "Agent 自然语言验收"}, headers=headers)
    assert created.status_code == 201
    path = "/api/projects/" + created.json()["id"]
    proposals = path + "/agent/proposals"

    first = client.post(proposals, json={"base_revision": 0, "prompt": (
        "创建一块 80×50×6 毫米的安装板，矩形草图以 XY 原点为中心。"
        "用一个独立打孔特征加工四个直径 6 毫米的通孔，"
        "圆心坐标分别为 (-30,-15)、(-30,15)、(30,-15)、(30,15)。"
    )}, headers=headers)
    assert first.status_code == 201, first.text
    proposal = first.json()
    assert proposal["plan"]["action"] == "change"
    assert proposal["measurements"]["size"] == pytest.approx([80, 50, 6])
    assert proposal["measurements"]["volume"] == pytest.approx(24000 - 216 * pi)
    assert client.get(path, headers=headers).json()["current_revision"] == 0

    first_url = proposals + "/" + proposal["id"]
    confirm = {"command_id": str(uuid4())}
    assert client.post(first_url + "/apply", json=confirm, headers=other).status_code == 404
    response = client.post(first_url + "/apply", json=confirm, headers=headers)
    assert response.status_code == 201, response.text
    revision = response.json()
    assert revision["revision"] == 1
    assert revision["agent_proposal_id"] == proposal["id"]
    assert client.post(first_url + "/apply", json=confirm, headers=headers).json()["revision"] == 1
    holes = next(feature for feature in revision["document"]["features"] if feature["kind"] == "holes")

    second = client.post(proposals, json={"base_revision": 1, "selected_feature": holes["id"], "prompt": (
        "将选中打孔特征内的四个通孔直径改成 8 毫米，保留孔位与其他尺寸。"
    )}, headers=headers)
    assert second.status_code == 201, second.text
    proposal = second.json()
    assert proposal["plan"]["action"] == "change"
    assert (proposal["measurements"]["volume"] < revision["measurements"]["volume"])
    assert client.get(path, headers=headers).json()["current_revision"] == 1
    response = client.post(proposals + "/" + proposal["id"] + "/apply",
                           json={"command_id": str(uuid4())}, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["revision"] == 2
    assert client.get(proposals + "/" + proposal["id"], headers=headers).status_code == 200

    exported = client.get(path + "/revisions/2/export/step", headers=headers)
    assert exported.status_code == 200, exported.text
    step = tmp_path / "agent.step"
    step.write_bytes(exported.content)
    shape = bd.import_step(step)
    assert tuple(shape.bounding_box().size) == pytest.approx((80, 50, 6))
    cylinders = [face for face in shape.faces() if face.geom_type == bd.GeomType.CYLINDER]
    assert sorted(face.radius for face in cylinders) == pytest.approx([4] * 4)
    locations = sorted((face.axis_of_rotation.position.X, face.axis_of_rotation.position.Y)
                       for face in cylinders)
    assert locations == [(-30, -15), (-30, 15), (30, -15), (30, 15)]

    picked = client.post(path + "/revisions/2/selection/face", headers=headers,
                         json={"point": [0, 0, 6], "normal": [0, 0, 1]})
    assert picked.status_code == 200, picked.text
    face = picked.json()["reference"]
    third = client.post(proposals, headers=headers, json={
        "base_revision": 2, "selected_feature": face["source"], "selected_face": face,
        "prompt": "在选中的外侧基准面，从局部原点 (0,0) 朝材料内侧加工一个直径 4 毫米、深 2 毫米的盲孔。新增独立打孔特征，保留其他四个孔。",
    })
    assert third.status_code == 201, third.text
    candidate = third.json()
    assert candidate["plan"]["action"] == "change", candidate["plan"]
    assert candidate["plan"]["selected_face"] == face
    support_feature = candidate["document"]["features"][-1]
    assert support_feature["support"] == face
    assert candidate["measurements"]["volume"] == pytest.approx(24000 - 384 * pi - 8 * pi)
