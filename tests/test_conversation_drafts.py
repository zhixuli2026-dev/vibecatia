"""Private conversation drafts across revisions, browser windows and uncertain submissions."""

from uuid import uuid4

from test_api import client  # noqa: F401
from test_geometry import plate
from test_team_drafts import MEMBER, OWNER, grant, project, save


def draft(prompt, **fields):
    return {"schema": 1, "prompt": prompt, "pins": [], **fields}


def thread(client, root=None, owner=OWNER):
    identifier = str(uuid4())
    response = client.post("/api/design/threads", headers=owner, json={
        "id": identifier, "project_id": root.rsplit("/", 1)[-1] if root else None,
    })
    assert response.status_code == 201, response.text
    return "/api/design/threads/" + identifier


def write(client, path, base, content, owner=OWNER, version=None):
    return client.post(path + "/draft", headers=owner, json={
        "base_version": base, "version": version or str(uuid4()), "content": content,
    })


def test_draft_compare_and_swap_and_uncertain_submission(client):
    path = thread(client)
    assert client.get(path + "/draft", headers=OWNER).json() == {"version": None, "content": None}
    first = write(client, path, None, draft("初始设计")).json()["version"]
    assert write(client, path, None, draft("初始设计"), version=first).status_code == 200
    assert write(client, path, None, draft("改写同一次提交"), version=first).status_code == 409
    conflict = write(client, path, None, draft("另一个窗口"))
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "composer_conflict"
    second = write(client, path, first, draft("先检查工作尺寸")).json()["version"]
    turn = {"id": str(uuid4()), "prompt": "先检查工作尺寸", "draft_version": first}
    assert client.post(path + "/turns", headers=OWNER, json=turn).status_code == 409
    assert client.get(path, headers=OWNER).json()["turns"] == []
    turn["draft_version"] = second
    response = client.post(path + "/turns", headers=OWNER, json=turn)
    assert response.status_code == 202, response.text
    assert client.get(path + "/draft", headers=OWNER).json() == {"version": turn["id"], "content": None}
    newer = write(client, path, turn["id"], draft("下一道工序")).json()
    assert client.post(path + "/turns", headers=OWNER, json=turn).status_code == 202
    assert len(client.get(path, headers=OWNER).json()["turns"]) == 1
    assert client.get(path + "/draft", headers=OWNER).json() == newer
    assert write(client, path, second, None).status_code == 409
    cleared = write(client, path, newer["version"], None).json()
    assert cleared["version"] != newer["version"] and cleared["content"] is None


def test_draft_owner_scope_and_revoked_project(client):
    root = project(client, "设计草稿可见性")
    grant(client, root, "editor")
    path = thread(client, root, MEMBER)
    result = write(client, path, None, draft("成员私有要求"), MEMBER)
    assert result.status_code == 200, result.text
    assert client.get(path + "/draft", headers=OWNER).status_code == 404
    assert write(client, path, None, draft("所有者"), OWNER).status_code == 404
    assert "composer_content" not in client.get(path, headers=MEMBER).json()
    listing = client.get("/api/design/threads", headers=MEMBER).json()
    assert next(t for t in listing if path.endswith(t["id"]))["draft_excerpt"] == "成员私有要求"
    grant(client, root, "viewer")
    assert write(client, path, result.json()["version"], None, MEMBER).status_code == 403
    grant(client, root, None)
    assert client.get(path + "/draft", headers=MEMBER).status_code == 404
    assert all(not path.endswith(t["id"]) for t in client.get("/api/design/threads", headers=MEMBER).json())


def test_validate_draft_references_and_preserve_rejected_stale_submission(client):
    root = project(client, "草稿固定选区")
    other = project(client, "另一项目的几何")
    for p in (root, other):
        assert save(client, p, 0, plate(8)).status_code == 201
    path = thread(client, root)
    pin = {"kind": "part", "id": root.rsplit("/", 1)[-1], "name": "板", "revision": 1,
           "picks": [{"kind": "feature", "source": "profile"}]}
    stored = write(client, path, None, draft("原始面", loose=pin))
    assert stored.status_code == 200, stored.text
    version = stored.json()["version"]
    for invalid in (
        draft("越界页", page=17), draft("错误目标", editTarget="part/" + pin["id"]),
        draft("过多引用", pins=[pin] * 13), draft("非法拾取", loose={**pin, "picks": [{"kind": "unknown"}]}),
        draft("跨工程引用", focus={k: v for k, v in {**pin, "id": other.rsplit("/", 1)[-1]}.items() if k != "picks"}),
        draft("未来修订", loose={**pin, "revision": 3}), draft("x" * 12001),
    ):
        assert write(client, path, version, invalid).status_code == 422
    assert write(client, path, version, draft("x" * (256 * 1024))).status_code == 413
    assert save(client, root, 1, plate(10)).status_code == 201
    ref = {"kind": "part", "project_id": pin["id"], "revision": 1, "selections": pin["picks"]}
    response = client.post(path + "/turns", headers=OWNER, json={
        "id": str(uuid4()), "prompt": "检查选中的面", "references": [ref], "draft_version": version,
    })
    assert response.status_code == 409
    assert client.get(path + "/draft", headers=OWNER).json() == stored.json()
    assert client.get(path, headers=OWNER).json()["turns"] == []
    historical = client.post("/api/design/threads/references/preview", headers=OWNER, json={
        "project_id": pin["id"], "references": [ref], "historical": True,
    })
    assert historical.status_code == 200, historical.text
    assert historical.json()[0]["current_revision"] == 2 and historical.json()[0]["revision"] == 1
