"""Exercise the API, ARQ, PostgreSQL and S3 against dedicated integration resources."""

import os
import sys
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from subprocess import Popen, TimeoutExpired
from time import monotonic, sleep
from uuid import uuid4

import build123d as bd
import pytest
from fastapi.testclient import TestClient
from redis import Redis

from test_geometry import plate
from vibecatia.api import create_app
from vibecatia.artifacts import ArtifactStore
from vibecatia.export_settings import ExportSettings
from vibecatia.migrate import upgrade
from vibecatia.repository import Repository
from vibecatia.settings import Settings


@contextmanager
def running_worker(settings):
    environment = dict(os.environ, VIBECATIA_DATABASE_URL=settings.database_url)
    server = Path(__file__).resolve().parents[1] / "server"
    with Popen([sys.executable, "-m", "vibecatia.export_worker"], cwd=server, env=environment) as worker:
        try:
            yield worker
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=25)
            except TimeoutExpired:
                worker.kill()
                worker.wait()


@pytest.fixture
def settings():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    exports = ExportSettings.from_environment()
    if not database or not exports:
        pytest.skip("Configure a dedicated PostgreSQL test database, Redis queue and S3 bucket")
    upgrade(database)
    return Settings(database, {"designer": "a" * 40, "other": "b" * 40}, exports=exports)


def complete_job(client, url, headers, worker):
    deadline = monotonic() + 55
    while monotonic() < deadline:
        assert worker.poll() is None, f"Export worker exited with code {worker.returncode}"
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        job = response.json()
        if job["status"] not in {"queued", "running"}:
            assert job["status"] == "succeeded", response.text
            return job
        sleep(0.15)
    pytest.fail("Export job remained incomplete")


def test_fixed_document_exports_are_persisted_and_streamed(settings):
    owner = {"Authorization": "Bearer " + "a" * 40}
    viewer = {"Authorization": "Bearer " + "b" * 40}
    with TestClient(create_app(settings)) as client:
        def send(path, body, expected=201, headers=owner):
            result = client.post(path, json=body, headers=headers)
            assert result.status_code == expected, result.text
            return result.json()

        part = send("/api/projects", {"name": "Export document source"})
        source = "/api/projects/" + part["id"]
        send(source + "/revisions", {"base_revision": 0, "command_id": str(uuid4()), "document": plate()})
        group = send("/api/projects", {"name": "Export project"})
        root = "/api/projects/" + group["id"]
        part_ref = {"kind": "part", "project_id": part["id"], "revision": 1}
        specs = [
            ("assembly", "assemblies", {"instances": [{"id": "base", "name": "Base", "source": part_ref}]}, "step", b"ISO-10303-21"),
            ("drawing", "drawings", {"title": "支架", "source": part_ref, "views": [{"id": "front", "kind": "front"}]}, "pdf", b"%PDF"),
        ]
        jobs = []
        for kind, collection, document, format, signature in specs:
            record = send(root + "/" + collection, {"name": kind})
            send(root + f"/{collection}/{record['id']}/revisions", {
                "base_revision": 0, "command_id": str(uuid4()), "document": document,
            })
            payload = {"command_id": str(uuid4()), "delivery": {"kind": kind, "document_id": record["id"],
                                                              "revision": 1, "format": format}}
            endpoint = root + "/document-export-jobs"
            started = send(endpoint, payload, 202)
            assert send(endpoint, payload, 202)["id"] == started["id"]
            assert started["document_id"] == record["id"] and started["document_kind"] == kind and started["revision"] == 1
            url = root + "/export-jobs/" + started["id"]
            assert client.get(url + "/file", headers=owner).status_code == 409
            jobs.append((url, format, signature))

        send(root + "/members", {"member": "other", "role": "viewer"}, 200)
        with running_worker(settings) as worker:
            for url, format, signature in jobs:
                assert complete_job(client, url, owner, worker)["format"] == format
                result = client.get(url + "/file", headers=owner)
                assert result.content.startswith(signature)
                assert result.headers["X-Content-SHA256"] == sha256(result.content).hexdigest()
                assert client.get(url + "/file", headers=viewer).status_code == 404

        send(source + "/members", {"member": "other", "role": "viewer"}, 200)
        for url, _, signature in jobs:
            assert client.get(url + "/file", headers=viewer).content.startswith(signature)


def test_export_survives_queue_and_api_restart(settings, tmp_path):
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    repository = Repository(settings.database_url)
    store = ArtifactStore(settings.exports.artifacts)
    with TestClient(create_app(settings)) as client:
        health = client.get("/api/health")
        assert health.json()["queued_exports"]
        project = client.post("/api/projects", json={"name": "Queued export"}, headers=owner).json()
        project_id = project["id"]
        path = "/api/projects/" + project_id
        saved = client.post(path + "/revisions", headers=owner, json={
            "base_revision": 0, "command_id": str(uuid4()), "document": plate(8),
        })
        assert saved.status_code == 201, saved.text
        create = path + "/revisions/1/export-jobs"

        def start(command, format="step"):
            return client.post(create, headers=owner, json={"command_id": str(command), "format": format})

        cancelled = start(uuid4()).json()
        cancelled_url = path + "/export-jobs/" + cancelled["id"]
        assert client.post(cancelled_url + "/cancel", headers=owner).json()["status"] == "cancelled"
        assert client.get(cancelled_url + "/file", headers=owner).status_code == 409

        command = uuid4()
        requested = start(command)
        assert requested.status_code == 202, requested.text
        job = requested.json()
        assert start(command).json()["id"] == job["id"]
        assert start(command, "stl").status_code == 409
        with Redis.from_url(settings.exports.redis_url) as redis:
            assert redis.zscore(settings.exports.queue, settings.exports.queue + ":" + job["id"]) is not None

        recovered = uuid4()
        repository.create_export("designer", project_id, 1, uuid4(), "stl", recovered)
        previous_attempt = uuid4()
        assert repository.claim_export(recovered, previous_attempt, -1)["status"] == "running"

        url = path + "/export-jobs/" + job["id"]
        recovered_url = path + "/export-jobs/" + str(recovered)
        with running_worker(settings) as worker:
            complete_job(client, url, owner, worker)
            complete_job(client, recovered_url, owner, worker)
            assert not repository.finish_export(recovered, previous_attempt, "failed", error="stale worker")
            assert client.get(url + "/file", headers=other).status_code == 404
            assert client.get(cancelled_url, headers=owner).json()["status"] == "cancelled"

    with TestClient(create_app(settings)) as restarted:
        response = restarted.get(url + "/file", headers=owner)
        assert response.status_code == 200, response.text
        assert response.headers["X-Content-SHA256"] == sha256(response.content).hexdigest()
        artifact = repository.export_job("designer", project_id, job["id"])["artifact"]
        with store.get(artifact) as result:
            assert result.read() == response.content
        step = tmp_path / "plate.step"
        step.write_bytes(response.content)
        shape = bd.import_step(step)
        assert tuple(shape.bounding_box().size) == pytest.approx((80, 50, 6))
        assert [face.radius for face in shape.faces() if face.geom_type == bd.GeomType.CYLINDER] == pytest.approx([4] * 4)
        restored = restarted.get(recovered_url + "/file", headers=owner)
        assert restored.status_code == 200
        assert sha256(restored.content).hexdigest() == restored.headers["X-Content-SHA256"]
        assert repository.export_job("designer", project_id, cancelled["id"])["artifact"] is None


def test_step_source_is_versioned_and_can_be_machined(settings, tmp_path):
    source_path = tmp_path / "source.step"
    solid = bd.Box(80, 50, 6, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    assert bd.export_step(solid, source_path)
    original = source_path.read_bytes()
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    upload_headers = {**owner, "Content-Type": "application/step"}
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").json()["step_import"]
        project = client.post("/api/projects", json={"name": "STEP inspection"}, headers=owner).json()
        path = "/api/projects/" + project["id"]
        upload = path + "/assets/step?filename=%E5%AE%89%E8%A3%85%E6%9D%BF.stp"
        assert client.post(upload, content=original, headers=other).status_code == 404
        assert client.post(upload, content=b"ISO-10303-21;\nINVALID", headers=upload_headers).status_code == 422
        oversized = {**upload_headers, "Content-Length": str(26 * 1024 * 1024)}
        assert client.post(upload, content=b"", headers=oversized).status_code == 413
        response = client.post(upload, content=original, headers=upload_headers)
        assert response.status_code == 201, response.text
        source = response.json()
        assert source["name"] == "安装板.stp"
        assert source["measurements"]["size"] == pytest.approx((80, 50, 6))
        assert client.post(upload, content=original, headers=upload_headers).json()["id"] == source["id"]
        imported = {"kind": "step_import", "id": "base", "asset_id": source["id"], "name": source["name"]}
        document = {"features": [imported], "outputs": ["base"]}
        candidate = {"base_revision": 0, "document": document}

        second = client.post("/api/projects", json={"name": "Other source scope"}, headers=owner).json()
        shared_preview = client.post(f"/api/projects/{second['id']}/preview", headers=owner, json=candidate)
        assert shared_preview.status_code == 404
        preview = client.post(path + "/preview/mesh", headers=owner, json=candidate)
        assert preview.status_code == 200 and preview.content.startswith(b"glTF")

        def save(base, contents):
            response = client.post(path + "/revisions", headers=owner, json={
                "base_revision": base, "document": contents, "command_id": str(uuid4()),
            })
            assert response.status_code == 201, response.text
            return response.json()

        first = save(0, document)
        hole = {"kind": "holes", "id": "holes", "body": "base", "diameter": 8,
                "centers": [[-30, -15], [-30, 15], [30, -15], [30, 15]]}
        machined = save(1, {"features": [imported, hole], "outputs": ["holes"]})
        assert machined["measurements"]["volume"] < first["measurements"]["volume"]
        request = client.post(path + "/revisions/2/export-jobs", headers=owner, json={
            "command_id": str(uuid4()), "format": "step",
        })
        assert request.status_code == 202, request.text
        job_url = path + "/export-jobs/" + request.json()["id"]
        with running_worker(settings) as worker:
            complete_job(client, job_url, owner, worker)

    with TestClient(create_app(settings)) as restarted:
        source_url = path + "/assets/" + source["id"] + "/file"
        assert restarted.get(source_url, headers=other).status_code == 404
        download = restarted.get(source_url, headers=owner)
        assert download.status_code == 200 and download.content == original
        assert download.headers["X-Content-SHA256"] == sha256(original).hexdigest()
        assert "filename*=UTF-8''%E5%AE%89%E8%A3%85%E6%9D%BF.stp" in download.headers["Content-Disposition"]
        restored = restarted.post(path + "/revisions/1/restore", json={
            "base_revision": 2, "command_id": str(uuid4()),
        }, headers=owner)
        assert restored.status_code == 201, restored.text
        assert restored.json()["measurements"]["volume"] == pytest.approx(first["measurements"]["volume"])
        exported = restarted.get(job_url + "/file", headers=owner)
        assert exported.status_code == 200, exported.text
        output = tmp_path / "machined.step"
        output.write_bytes(exported.content)
        readback = bd.import_step(output)
        assert tuple(readback.bounding_box().size) == pytest.approx((80, 50, 6))
        assert [face.radius for face in readback.faces() if face.geom_type == bd.GeomType.CYLINDER] == pytest.approx([4] * 4)
