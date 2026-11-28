"""Exercise natural-language assembly editing, measured clearance and delivery."""

import os
from uuid import uuid4

import build123d as bd
import pytest
from fastapi.testclient import TestClient

from vibecatia.agent import ModelService
from vibecatia.api import create_app
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


def test_live_agent_mates_components_inspects_and_delivers_saved_step(tmp_path):
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    service = ModelService.from_environment()
    if not database or not service:
        pytest.skip("Requires a dedicated PostgreSQL test database and an authorized real model")
    upgrade(database)
    owners = {"designer": "a" * 40, "other": "b" * 40}
    headers = {"Authorization": "Bearer " + owners["designer"]}
    other = {"Authorization": "Bearer " + owners["other"]}
    with TestClient(create_app(Settings(database, owners, model_service=service))) as client:
        project = client.post("/api/projects", headers=headers, json={"name": "装配 Agent 联调"}).json()
        root = "/api/projects/" + project["id"]
        source = client.post(root + "/revisions", headers=headers, json={
            "base_revision": 0, "command_id": str(uuid4()), "document": {"features": [
                {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 40, "height": 20}]},
                {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6},
            ], "outputs": ["plate"]},
        })
        assert source.status_code == 201, source.text
        created = client.post(root + "/assemblies", headers=headers, json={"name": "双板装配"}).json()
        endpoint = root + "/assemblies/" + created["id"]
        part = {"kind": "part", "project_id": project["id"], "revision": 1}
        saved = client.post(endpoint + "/revisions", headers=headers, json={
            "base_revision": 0, "command_id": str(uuid4()), "document": {"instances": [
                {"id": "base", "name": "基座", "source": part, "fixed": True},
                {"id": "moving", "name": "移动件", "source": part, "translation": [0, 0, 20]},
            ]},
        })
        assert saved.status_code == 201, saved.text

        def ask(text, base):
            response = client.post(endpoint + "/agent/proposals", headers=headers,
                                   json={"base_revision": base, "prompt": text})
            assert response.status_code == 201, response.text
            return response.json()

        plan = ask("新增一个平面配合。固定的 base 不动，第一面用 base 的 +Z，第二面用 moving 的 -Z，"
                   "保持反向法向，沿第一面法向的间距为 3 mm。保留实例和它们的源修订。", 1)
        assert plan["plan"]["action"] == "change", plan
        assert plan["document"]["mates"][0]["gap"] == 3
        assert plan["measurements"]["measurements"]["placements"]["moving"]["translation"] == pytest.approx([0, 0, 9])
        proposal = endpoint + "/agent/proposals/" + plan["id"]
        assert client.get(proposal, headers=other).status_code == 404
        applied = client.post(proposal + "/apply", headers=headers, json={"command_id": str(uuid4())})
        assert applied.status_code == 201, applied.text
        assert applied.json()["document_proposal_id"] == plan["id"]
        checked = ask("检查 base 与 moving 的最小间隙和干涉状态，保持装配不变。", 2)
        assert checked["plan"]["action"] == "inspect", checked
        assert checked["measurements"]["proximity"]["gap_mm"] == pytest.approx(3)
        assert checked["measurements"]["proximity"]["status"] == "clearance"
        delivery = ask("给我下载当前已保存的装配修订，STEP 格式。", 2)
        assert delivery["measurements"]["delivery"] == {"format": "step", "revision": 2}
        response = client.get(endpoint + "/revisions/2/export/step", headers=headers)
        assert response.status_code == 200, response.text
        path = tmp_path / "assembly.step"
        path.write_bytes(response.content)
        geometry = bd.import_step(path)
        assert len(geometry.solids()) == 2
        assert tuple(geometry.bounding_box().size) == pytest.approx((40, 20, 15))
