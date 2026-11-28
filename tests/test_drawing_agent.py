"""Exercise typed sheet changes and a real model against a dedicated project."""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_geometry import plate

from vibecatia import drawing_agent, drawing_model
from vibecatia.agent import InvalidPlan, ModelService
from vibecatia.api import create_app
from vibecatia.migrate import upgrade
from vibecatia.settings import Settings


def test_settings_and_view_edits_preserve_unspecified_drawing_content():
    draft = drawing_model.Draft(title="示例", source={"kind": "assembly", "assembly_id": str(uuid4()), "revision": 2},
                                scale=2, include_bom=True, notes=[{"id": "n1", "text": "去毛刺", "position": [10, 20]}])
    plan = drawing_agent.Plan.model_validate({
        "action": "change", "message": "调整俯视图和比例", "changes": {
            "settings": {"scale": None, "hidden_lines": False, "include_bom": False},
            "set_views": [{"id": "top", "kind": "top", "center_marks": True, "hole_callouts": True}],
        },
    })
    result = drawing_agent.apply(draft, plan)
    assert result.source == draft.source and result.notes == draft.notes
    assert result.scale is None and not result.hidden_lines and not result.include_bom
    assert [item.id for item in result.views] == ["front", "top", "right", "isometric"]
    assert result.views[1].hole_callouts and result.views[1].center_marks
    assert not draft.views[1].hole_callouts
    with pytest.raises(InvalidPlan, match="unchanged"):
        drawing_agent.apply(result, plan)
    with pytest.raises(InvalidPlan, match="does not exist"):
        drawing_agent.apply(draft, drawing_agent.Plan.model_validate(
            {"action": "change", "message": "删除不存在的视图", "changes": {"remove_views": ["missing"]}},
        ))


def test_page_edits_preserve_the_first_page_and_original_page_numbers():
    source = {"kind": "part", "project_id": str(uuid4()), "revision": 2}
    draft = drawing_model.Draft(title="总览", source=source, additional_pages=[
        {"title": "旧剖切"}, {"title": "原第三页", "notes": [{"id": "note", "text": "基准", "position": [20, 20]}]},
    ])
    plan = drawing_agent.Plan.model_validate({"action": "change", "message": "补充剖面", "changes": {
        "remove_pages": [2],
        "edit_pages": [{"page": 3, "settings": {"paper": "A3"}, "set_views": [
            {"id": "cut", "kind": "section", "section_height": 24},
        ]}],
        "append_pages": [{"title": "剖切对照", "views": [{"id": "new_cut", "kind": "section", "section_height": 21}]}],
    }})
    result = drawing_agent.apply(draft, plan)
    assert result.title == draft.title and result.views == draft.views and result.source == draft.source
    edited, added = result.additional_pages
    assert edited.title == "原第三页" and edited.paper == "A3" and edited.notes == draft.additional_pages[1].notes
    assert edited.views[-1].section_height == 24 and added.views[0].section_height == 21
    with pytest.raises(InvalidPlan, match="each additional page"):
        drawing_agent.apply(draft, plan.model_copy(update={"changes": plan.changes.model_copy(update={"remove_pages": [3]})}))


def test_explicit_first_page_bill_of_materials_is_preserved_in_the_saved_plan():
    source = {"kind": "assembly", "assembly_id": str(uuid4()), "revision": 2}
    draft = drawing_model.Draft(title="滑台总装图", source=source)
    plan = drawing_agent.Plan.model_validate({"action": "change", "message": "生成两页图纸", "changes": {
        "settings": {"paper": "A3"},
        "append_pages": [{"title": "剖切对照", "views": [{"id": "cut", "kind": "section", "section_height": 24}]}],
    }})
    prompt = "第一页用水平全剖替代等轴，包括带件号的物料明细。第二页只放两张水平全剖。"
    updated = drawing_agent.first_page_bom(plan, prompt)
    assert updated.model_dump(exclude_unset=True)["changes"]["settings"]["include_bom"] is True
    sheet = drawing_agent.apply(draft, updated)
    assert sheet.include_bom and not sheet.additional_pages[0].include_bom
    assert drawing_agent.first_page_bom(plan, "第二页添加明细表。") == plan
    assert drawing_agent.first_page_bom(plan, "第一页加注「添加明细表」。") == plan
    assert drawing_agent.first_page_bom(plan, "第一页不要显示明细表。").changes.settings.include_bom is False
    assert drawing_agent.first_page_bom(plan, "On the first page, include a bill of materials.").changes.settings.include_bom is True


def test_explicit_read_only_measurement_uses_the_pinned_sheet():
    for prompt in ("测量当前图纸俯视图实际外形尺寸和孔径，保持图纸原样。", "Measure the hole diameters, leave the drawing unchanged."):
        plan = drawing_agent.unchanged_measurement(prompt)
        assert plan.action == "inspect" and plan.changes is None
    for prompt in ("测量孔径然后添加标注，保持图纸原样。", "添加文字「测量孔径，保持图纸原样」。",
                   "修改图纸标题，其余保持原样。", "Check the diameter and add a note, leave the drawing unchanged."):
        assert drawing_agent.unchanged_measurement(prompt) is None


def test_requested_after_save_file_is_retained_in_the_persisted_drawing_change():
    plan = drawing_agent.Plan(action="change", message="绘制图纸", changes=drawing_agent.Changes())
    for text, expected in (
        ("加文字说明「去除锐边」。确认图纸修订后我要导出 PDF。", "pdf"),
        ("After saving the drawing, export a DXF file.", "dxf"),
        ("保存当前图纸后，再下载 DXF。", "dxf"),
    ):
        changed = drawing_agent.after_save_delivery(plan, text)
        assert changed.model_dump(exclude_unset=True)["format"] == expected
        assert changed.changes == plan.changes
    for text in ("添加文字说明「确认图纸修订后我要导出 PDF」。","保存后不要导出 PDF。",
                 "如果批准，确认图纸修订后我要导出 PDF。","保存图纸后导出 PDF 和 DXF。",
                 "保存后导出 PDF？","保存后导出 PDF。算了，暂不导出。","打开参考文件 PDF。"):
        assert drawing_agent.after_save_delivery(plan, text) == plan
    read_only = drawing_agent.Plan(action="inspect",message="查询图纸")
    assert drawing_agent.after_save_delivery(read_only, "保存图纸后导出 PDF。") == read_only


def test_live_drawing_agent_creates_inspects_and_delivers_a_pinned_sheet():
    database = os.environ.get("VIBECATIA_TEST_DATABASE_URL")
    service = ModelService.from_environment()
    if not database or not service:
        pytest.skip("Requires a dedicated PostgreSQL test database and an authorized real model")
    upgrade(database)
    tokens = {"designer": "a" * 40, "other": "b" * 40}
    headers = {"Authorization": "Bearer " + tokens["designer"]}
    other = {"Authorization": "Bearer " + tokens["other"]}
    with TestClient(create_app(Settings(database, tokens, model_service=service))) as client:
        def post(path, data, status=201):
            response = client.post(path, headers=headers, json=data)
            assert response.status_code == status, response.text
            return response.json()

        project_name = "联调安装板 " + uuid4().hex[:8]
        project = post("/api/projects", {"name": project_name})
        root = "/api/projects/" + project["id"]
        post(root + "/revisions", {"base_revision": 0, "command_id": str(uuid4()), "document": plate(6)})
        created = post(root + "/drawings", {"name": "安装板工程图"})
        endpoint = root + "/drawings/" + created["id"]
        proposals = endpoint + "/agent/proposals"
        candidate = post(proposals, {"base_revision": 0, "prompt":
            f"用零件「{project_name}」的第一版创建 A3 图纸。保留默认视图，在俯视图显示孔中心线和孔径，"
            "加文字说明「去除锐边」，位置纸上 X 12、Y 22 毫米。确认图纸修订后我要导出 PDF。"})
        candidate_path = proposals + "/" + candidate["id"]
        assert candidate["plan"]["action"] == "change" and candidate["plan"]["format"] == "pdf", candidate
        assert candidate["document"]["source"]["revision"] == 1
        assert candidate["document"]["paper"] == "A3"
        top = next(view for view in candidate["measurements"]["sheet_summary"]["views"] if view["kind"] == "top")
        assert top["size"] == pytest.approx([80, 50])
        assert top["holes"] == [{"diameter_mm": 6, "count": 4}]
        assert client.get(endpoint, headers=headers).json()["current_revision"] == 0
        assert client.get(candidate_path, headers=other).status_code == 404
        command = {"command_id": str(uuid4())}
        confirmed = post(candidate_path + "/apply", command)
        assert confirmed["revision"] == 1 and confirmed["document_proposal_id"] == candidate["id"]
        assert post(candidate_path + "/apply", command)["revision"] == 1
        post(candidate_path + "/apply", {"command_id": str(uuid4())}, status=409)
        checked = post(proposals, {"base_revision": 1, "prompt": "测量当前图纸俯视图实际外形尺寸和孔径，保持图纸原样。"})
        assert checked["plan"]["action"] == "inspect" and checked["document"] is None, checked
        assert next(view for view in checked["measurements"]["sheet_summary"]["views"] if view["kind"] == "top") == top
        delivery = post(proposals, {"base_revision": 1, "prompt": "下载当前已保存的图纸，PDF 格式。"})
        assert delivery["measurements"]["delivery"] == {"revision": 1, "format": "pdf"}, delivery
        exported = client.get(endpoint + "/revisions/1/export/pdf", headers=headers)
        assert exported.status_code == 200 and exported.content.startswith(b"%PDF-")
