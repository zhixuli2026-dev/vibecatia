"""Verify shared reads, edit authorization, optimistic revisions and private drafts."""

from uuid import uuid4

import pytest

from test_api import client  # noqa: F401
from test_geometry import plate


OWNER = {"Authorization": "Bearer " + "a" * 40}
MEMBER = {"Authorization": "Bearer " + "b" * 40}


def project(client, name):
    created = client.post("/api/projects", headers=OWNER, json={"name": name})
    assert created.status_code == 201, created.text
    return "/api/projects/" + created.json()["id"]


def grant(client, path, role):
    changed = client.post(path + "/members", headers=OWNER, json={"member": "other", "role": role})
    assert changed.status_code == 200, changed.text
    return changed.json()


def save(client, path, revision, document, headers=OWNER):
    return client.post(path + "/revisions", headers=headers, json={
        "base_revision": revision, "command_id": str(uuid4()), "document": document,
    })


def test_team_members_read_edit_and_lose_access_when_revoked(client):
    path = project(client, "协作板件")
    assert save(client, path, 0, plate(6)).status_code == 201
    assert client.get(path, headers=MEMBER).status_code == 404
    assert grant(client, path, "viewer") == [{"member": "other", "role": "viewer"}]
    assert client.get(path, headers=MEMBER).json()["role"] == "viewer"
    assert client.get(path + "/revisions/1/export/step", headers=MEMBER).status_code == 200
    assert client.get(path + "/revisions/1", headers=MEMBER).json()["revision"] == 1
    assert save(client, path, 1, plate(7), MEMBER).status_code == 403
    assert client.post(path + "/agent/proposals", headers=MEMBER, json={"base_revision": 1, "prompt": "编辑板件"}).status_code == 403
    assert client.post(path + "/assemblies", headers=MEMBER, json={"name": "不应授权"}).status_code == 403
    assert client.post(path + "/members", headers=MEMBER, json={"member": "other", "role": "editor"}).status_code == 403
    assert grant(client, path, "editor") == [{"member": "other", "role": "editor"}]
    assert save(client, path, 1, plate(7), MEMBER).status_code == 201
    assert save(client, path, 1, plate(8)).status_code == 409
    assert client.post(path + "/drawings", headers=MEMBER, json={"name": "共享图纸"}).status_code == 201
    assert grant(client, path, None) == []
    assert client.get(path + "/revisions/2", headers=MEMBER).status_code == 404


def test_personal_drafts_survive_stale_base_and_detect_compare_and_swap(client):
    path = project(client, "恢复协作草稿")
    assert save(client, path, 0, plate()).status_code == 201
    grant(client, path, "editor")
    destination = path + "/draft"
    work = {"features": [], "parameters": {"width": 123}, "outputs": []}

    def write(url, version, base, definition, headers=OWNER):
        return client.post(url, headers=headers, json={"draft_version": version, "base_revision": base, "document": definition})

    assert client.get(destination, headers=OWNER).json() is None
    first = write(destination, None, 1, work)
    assert first.status_code == 200, first.text
    stamp = first.json()["draft_version"]
    assert client.get(destination, headers=MEMBER).json() is None
    assert write(destination, None, 1, {**work, "parameters": {"width": 82}}, MEMBER).status_code == 200
    assert save(client, path, 1, plate(8), MEMBER).status_code == 201
    stored = client.get(destination, headers=OWNER).json()
    assert stored["base_revision"] == 1 and stored["document"] == work
    changed = write(destination, stamp, 1, {**work, "parameters": {"width": 125}})
    assert changed.status_code == 200, changed.text
    conflict = write(destination, stamp, 2, work)
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "draft_conflict"
    later = changed.json()["draft_version"]
    assert client.post(destination + "/discard", headers=OWNER, json={"draft_version": stamp}).status_code == 409
    assert client.post(destination + "/discard", headers=OWNER, json={"draft_version": later}).status_code == 200
    assert write(destination, None, 2, work).json()["draft_version"] not in (stamp, later)
    assert write(destination, later, 2, work).status_code == 409
    assert client.get(destination, headers=MEMBER).json()["document"]["parameters"]["width"] == 82

    for collection, definition in [("assemblies", {"instances": []}),
        ("drawings", {"title": "", "source": None, "views": [], "notes": []})]:
        row = client.post(path + "/" + collection, headers=OWNER, json={"name": "未完成的工作"}).json()
        native = path + "/" + collection + "/" + row["id"] + "/draft"
        assert write(native, None, 0, definition).status_code == 200
        assert client.get(native, headers=MEMBER).json() is None
        assert client.get(native, headers=OWNER).json()["document"] == definition

    grant(client, path, "viewer")
    assert client.get(destination, headers=MEMBER).status_code == 403
    assert write(destination, None, 2, work, MEMBER).status_code == 403


@pytest.mark.parametrize("kind", ["assemblies", "drawings"])
def test_document_history_is_immutable_authorized_and_retryable(client, kind):
    path = project(client, "文档历史")
    assert save(client, path, 0, plate(6)).status_code == 201
    assert save(client, path, 1, plate(8)).status_code == 201
    row = client.post(path + "/" + kind, headers=OWNER, json={"name": "修订测试"}).json()
    native = path + "/" + kind + "/" + row["id"]

    def document(revision):
        source = {"kind": "part", "project_id": path.rsplit("/", 1)[1], "revision": revision}
        if kind == "assemblies":
            return {"instances": [{"id": "base", "name": "基座", "source": source, "fixed": True}]}
        return {"title": "装配底座", "source": source, "views": [{"id": "front", "kind": "front"}]}

    def move(action, base, command=None, *, headers=OWNER, expected=201):
        result = client.post(native + "/history/" + action, headers=headers, json={
            "base_revision": base, "command_id": command or str(uuid4()),
        })
        assert result.status_code == expected, result.text
        return result.json()

    first = save(client, native, 0, document(1)).json()
    second = save(client, native, 1, document(2)).json()
    grant(client, path, "viewer")
    move("undo", 2, headers=MEMBER, expected=403)
    grant(client, path, "editor")
    command = str(uuid4())
    undo = move("undo", 2, command, headers=MEMBER)
    assert undo["revision"] == 3 and undo["document"] == first["document"] and undo["measurements"] == first["measurements"]
    assert undo["undo_revision"] is None and undo["redo_revision"] == 2 and undo["navigation_action"] == "undo"
    assert move("undo", 2, command) == undo
    assert move("redo", 2, command, expected=409)["detail"]["code"] == "command_conflict"
    assert move("redo", 2, expected=409)["detail"]["code"] == "stale_revision"
    redo = move("redo", 3)
    assert redo["revision"] == 4 and redo["document"] == second["document"] and redo["measurements"] == second["measurements"]
    assert client.get(native + "/revisions/2", headers=OWNER).json() == second
    assert client.get(native + "/revisions", headers=OWNER).json()[0]["navigation_action"] == "redo"
    move("undo", 4)
    assert save(client, native, 5, document(2)).json()["redo_revision"] is None
    move("redo", 6, expected=409)
