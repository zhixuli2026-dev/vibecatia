"""Recover editable native revisions, pinned documents and S3 sources from a package."""

from io import BytesIO
import json
from uuid import uuid4
from zipfile import ZipFile

import build123d as bd
import pytest
from fastapi.testclient import TestClient

from test_exports_live import settings
from test_geometry import plate
from vibecatia.api import create_app
from vibecatia.project_package import unpack


def test_older_project_archive_with_auxiliary_report_remains_openable(tmp_path):
    identifier = str(uuid4())
    archive = tmp_path / "legacy.vibecatia"
    manifest = {
        "format": "vibecatia-project-1", "root": identifier,
        "parts": {identifier: {"name": "工程归档", "revisions": {"1": plate(6)}}},
        "migration": {"entries": [{"target": identifier}]},
    }
    with ZipFile(archive, "w") as compressed:
        compressed.writestr("manifest.json", json.dumps(manifest))
    reopened = unpack(archive, tmp_path)
    assert reopened.parts[reopened.root].revisions[1].parameters["hole_diameter"] == 6
    assert "migration" not in reopened.model_dump()


def test_package_transfers_geometry_and_history_to_a_new_project(settings, tmp_path):
    owner = {"Authorization": "Bearer " + "a" * 40}
    recipient = {"Authorization": "Bearer " + "b" * 40}
    source = tmp_path / "plate.step"
    bd.export_step(bd.Box(80, 50, 6, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)), source)
    with TestClient(create_app(settings)) as client:
        def project(name, headers):
            row = client.post("/api/projects", headers=headers, json={"name": name}).json()
            return row["id"], "/api/projects/" + row["id"]

        def save(path, document, base_revision, headers=owner):
            response = client.post(path + "/revisions", headers=headers, json={
                "document": document, "base_revision": base_revision, "command_id": str(uuid4()),
            })
            assert response.status_code == 201, response.text
            return response.json()

        original, root = project("便携机械项目", owner)
        external, other = project("固定版本零件", owner)
        upload = client.post(other + "/assets/step?filename=plate.step", headers=owner, content=source.read_bytes())
        assert upload.status_code == 201, upload.text
        imported = {"id": "raw", "kind": "step_import", "asset_id": upload.json()["id"], "name": "plate.step"}
        save(other, {"features": [imported], "outputs": ["raw"]}, 0)
        hole = {"kind": "holes", "id": "finished", "body": "raw", "diameter": 8, "centers": [[0, 0]]}
        external_result = save(other, {"features": [imported, hole], "outputs": ["finished"]}, 1)
        save(root, plate(6), 0)
        save(root, plate(7), 1)

        assembly = client.post(root + "/assemblies", headers=owner, json={"name": "安装组件"}).json()
        serial = assembly["id"]
        before_assembly = save(root + "/assemblies/" + serial, {"instances": [
            {"id": "piece", "name": "已加工", "source": {"kind": "part", "project_id": external, "revision": 2}},
            {"id": "plate", "name": "安装板", "source": {"kind": "part", "project_id": original, "revision": 1},
             "translation": [100, 0, 0]},
        ]}, 0)
        drawing = client.post(root + "/drawings", headers=owner, json={"name": "安装工程图"}).json()
        drawing_path = root + "/drawings/" + drawing["id"]
        save(drawing_path, {"title": "安装工程图", "source": {"kind": "assembly", "assembly_id": serial, "revision": 1},
                            "views": [{"id": "top", "kind": "top"}],
                            "notes": [{"id": "note", "text": "去除锐边", "position": [18, 180]}]}, 0)

        assert client.get(root + "/package", headers=recipient).status_code == 404
        package = client.get(root + "/package", headers=owner)
        assert package.status_code == 200, package.text
        existing = client.get("/api/projects", headers=recipient).json()
        extra = BytesIO()
        with ZipFile(BytesIO(package.content)) as original_zip, ZipFile(extra, mode="w") as broken:
            for member in original_zip.namelist():
                broken.writestr(member, original_zip.read(member))
            broken.writestr("../unexpected", b"no")
        assert client.post("/api/projects/import-package", headers=recipient, content=extra.getvalue()).status_code == 422
        assert client.get("/api/projects", headers=recipient).json() == existing

        response = client.post("/api/projects/import-package", headers=recipient, content=package.content)
        assert response.status_code == 201, response.text
        restored = response.json()
        assert restored["id"] != original and restored["current_revision"] == 2
        restored_path = "/api/projects/" + restored["id"]
        assert client.get(restored_path, headers=owner).status_code == 404
        assert client.get(restored_path + "/revisions/1", headers=recipient).json()["document"]["parameters"]["hole_diameter"] == 6
        new_assembly = client.get(restored_path + "/assemblies", headers=recipient).json()[0]
        assert new_assembly["id"] != serial
        current = client.get(restored_path + "/assemblies/" + new_assembly["id"] + "/revisions/1", headers=recipient).json()
        assert current["measurements"]["volume"] == pytest.approx(before_assembly["measurements"]["volume"])
        transferred = current["document"]["instances"][0]["source"]
        assert transferred["project_id"] != external and transferred["revision"] == 1
        dependency = "/api/projects/" + transferred["project_id"]
        current_part = client.get(dependency + "/revisions/1", headers=recipient).json()
        assert current_part["measurements"]["volume"] == pytest.approx(external_result["measurements"]["volume"])
        new_source = current_part["document"]["features"][0]["asset_id"]
        assert new_source != imported["asset_id"]
        assert client.get(dependency + "/assets/" + new_source + "/file", headers=recipient).content == source.read_bytes()
        transferred_drawing = client.get(restored_path + "/drawings", headers=recipient).json()[0]
        state = client.get(restored_path + "/drawings/" + transferred_drawing["id"] + "/revisions/1", headers=recipient).json()
        assert state["document"]["source"]["assembly_id"] == new_assembly["id"]
        assert state["document"]["notes"][0]["text"] == "去除锐边"
        save(restored_path, plate(8), 2, recipient)
