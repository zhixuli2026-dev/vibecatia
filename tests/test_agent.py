import json

import httpx
import pytest

from test_geometry import plate
from vibecatia.agent import Draft, InvalidPlan, ModelService, ModelUnavailable, PickedPairIntent, Plan, apply_plan, check_selected_hole_constraints
from vibecatia.geometry import rebuild
from vibecatia.model import Document
from vibecatia.agent import bind_opening_inspection, describe_openings

def test_opening_request_is_backed_by_an_internal_check_of_the_intended_sheet():
    draft=Draft.model_validate({"features":[
        {"kind":"curve","id":"rim","points":[[0,0,0],[6,0,0]]},
        {"kind":"surface_extrude","id":"wall","curve":"rim","axis":"Y","distance":4},
        {"kind":"surface_extrude","id":"wall2","curve":"rim","axis":"Z","distance":4},
    ],"outputs":["wall2"]})
    loose=Plan(action="inspect",message="已经检查。")
    request="定位刚补好的壳的自由边"
    plan=bind_opening_inspection(draft,loose,request,"wall")
    assert [(c.first,c.second) for c in plan.surface_checks] == [("wall2",None)]
    measured={"surface_checks":[{"first":"wall2","second":None,"openings":[{"closed":True}],"open_boundaries":[{},{}]}]}
    assert describe_openings(plan,measured,request).message == "wall2 有 1 个闭环、2 条开边。"
    named=bind_opening_inspection(draft,loose,"检查wall的开口",None)
    assert named.surface_checks[0].first == "wall"
    both=draft.model_copy(update={"outputs":["wall","wall2"]})
    assert bind_opening_inspection(both,loose,"检查开口",None).action == "clarify"
    assert len(bind_opening_inspection(both,loose,"检查所有曲面的开口",None).surface_checks) == 2
    assert not bind_opening_inspection(draft,loose,"不要测量开口，查看表面积。").surface_checks
    clarify=Plan(action="clarify",message="要 G0 还是 G1？")
    assert bind_opening_inspection(draft,clarify,"先检查开口，再补上窗口。") == clarify



@pytest.mark.parametrize("responses,expected_calls", [
    (["disconnect", 200], 2), (["disconnect", "disconnect"], 2), (["read_timeout"], 1), ([401], 1),
])
def test_planner_retries_a_broken_connection_once_with_the_same_input(monkeypatch, responses, expected_calls):
    requests = []
    def respond(request):
        requests.append(request.content)
        event = responses[len(requests)-1]
        if event == "disconnect":
            raise httpx.RemoteProtocolError("connection reset", request=request)
        if event == "read_timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(event, json={"choices":[{"message":{"content":'{"action":"clarify","message":"选择哪个面？"}'}}]})
    client_factory = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: client_factory(transport=httpx.MockTransport(respond), **options))
    service = ModelService("https://model.test", "fixture")
    if responses[-1] == 200:
        assert service.complete("plan", Plan, {"revision":4}).action == "clarify"
    else:
        with pytest.raises(ModelUnavailable):
            service.complete("plan", Plan, {"revision":4})
    assert len(requests) == expected_calls and len(set(requests)) == 1
    payload = json.loads(requests[0])
    assert payload["response_format"] == {"type": "json_object"}
    assert "json" in payload["messages"][0]["content"].casefold()


@pytest.mark.parametrize("replacement_valid", [True, False])
def test_malformed_plan_is_replaced_once_before_use(monkeypatch, replacement_valid):
    valid = '{"action":"clarify","message":"选择哪个面？"}'
    ambiguous = valid + ' {"action":"inspect","message":"检查另一份图纸"}'
    sent = []
    def respond(request):
        sent.append(json.loads(request.content))
        body = valid if len(sent) == 2 and replacement_valid else ambiguous
        return httpx.Response(200, json={"choices": [{"message": {"content": body}}]})
    factory = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **opts: factory(transport=httpx.MockTransport(respond), **opts))
    service = ModelService("https://model.test", "fixture")
    if replacement_valid:
        assert service.complete("drawing plan", Plan, {"revision": 4}).action == "clarify"
    else:
        with pytest.raises(InvalidPlan, match="计划格式无效"):
            service.complete("drawing plan", Plan, {"revision": 4})
    assert len(sent) == 2
    assert sent[0]["messages"][1] == sent[1]["messages"][1]
    assert "previous reply was invalid JSON" in sent[1]["messages"][0]["content"]


def test_named_export_pins_the_requested_document_and_revision():
    from vibecatia.document_exports import named_export

    assembly = {"kind": "assembly", "id": "assembly", "revision": 3, "name": "检修总装"}
    part = {"kind": "part", "id": "base", "revision": 1, "name": "底座"}
    catalogue = [part, assembly]
    assert named_export("下载刚保存的检修总装修订 2 的 STEP 文件。", catalogue) == (assembly, "step", 2)
    assert named_export("导出检修总装的修订 1 的 STEP", catalogue) == (assembly, "step", 1)
    assert named_export("下载总装的 STEP。", catalogue) == (assembly, "step", 3)
    assert named_export("下载底座的 STEP。", catalogue) == (part, "step", 1)
    assert named_export("下载检修总装修订 9 的 STEP", catalogue) == (assembly, "step", 9)
    assert named_export("修改检修总装后导出 STEP。", catalogue) is None


def test_explicit_deliveries_survive_confirmation_wording():
    from vibecatia.document_exports import part_formats_after_save

    assert part_formats_after_save("先让我确认，然后交付 STEP。") == ["step"]
    assert part_formats_after_save("确认并保存之后，随后导出 IGES 和 STL。") == ["iges", "stl"]
    assert part_formats_after_save("确认后再下载 GLB。") == ["glb"]
    assert part_formats_after_save("先让我确认，然后不要交付 STEP。") == []
    assert part_formats_after_save("保存之前导出 STEP。") == []


@pytest.mark.parametrize("action", ["inspect_openings", "other"])
def test_opening_count_is_resolved_from_native_shells_before_generating_face_selectors(monkeypatch, action):
    from vibecatia.agent import OpeningIntent
    draft = Draft.model_validate({"features":[
        {"kind":"curve", "id":"rim", "points":[[0,0,0],[15,0,0]]},
        {"kind":"surface_extrude", "id":"shell", "curve":"rim","axis":"Z","distance":10}], "outputs":["shell"]})
    request = "刚补好的壳现在还剩几个开口？" if action == "inspect_openings" else "检查开口，再补上其中一个。"
    def complete(self, instructions, schema, data):
        if schema is OpeningIntent:
            assert data["request"] == request
            return schema(action=action)
        assert action == "other" and schema is Plan
        return Plan(action="clarify", message="要修补哪一个？")
    monkeypatch.setattr(ModelService, "complete", complete)
    plan = ModelService("http://model.test", "model").generate(draft, request, None, conversation={"focused_part":{"revision":2}})
    if action == "inspect_openings":
        assert [c.first for c in plan.surface_checks] == ["shell"] and not plan.inspections
    else:
        assert plan.action == "clarify"


def test_bridge_probe_error_explains_how_to_correct_the_plans_inspection(monkeypatch):
    face = {"kind":"face","reference":{"source":"leftsheet"}}
    invalid = {"action":"inspect", "message":"检查两个支撑", "inspections":[{"kind":"angle","first":face,"second":face}]}
    def respond(_request):
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(invalid)}}]})
    client = httpx.Client
    monkeypatch.setattr(httpx,"Client",lambda **options: client(transport=httpx.MockTransport(respond),**options))
    with pytest.raises(InvalidPlan, match="surface_checks"):
        ModelService("https://model.test","fixture").complete("plan", Plan, {})


@pytest.mark.parametrize("action", ["angle", "distance", "other"])
def test_measure_pair_uses_saved_references_and_leaves_compound_requests_to_full_planner(monkeypatch, action):
    picks = [{"kind": "face", "reference": {"source": "plate", "normal": [0.6, 0, 0.8],
                                             "plane_distance": 12.345678901, "region_point": [14, 0, 4.93209862625]}},
             {"kind": "face", "reference": {"source": "plate", "side": "+Y"}}]
    request = {"angle": "这两个面夹角多少？", "distance": "这两个面的距离呢？",
               "other": "先测夹角，再钻孔。"}[action]
    def complete(self, instructions, schema, payload):
        if schema is PickedPairIntent:
            assert payload["items"] == [{"kind": "face", "source": "plate"}] * 2
            return schema(action=action, message="检查选中几何")
        assert action == "other" and schema is Plan
        return Plan(action="clarify", message="钻孔的直径是多少？")
    monkeypatch.setattr(ModelService, "complete", complete)
    plan = ModelService("http://model.test", "model").generate(
        Draft.model_validate(plate()), request, None, conversation={"selected": picks, "focused_part": {"revision": 1}})
    if action == "other":
        assert plan.action == "clarify" and not plan.inspections
    else:
        check, = plan.inspections
        assert plan.action == "inspect" and not plan.commands and check.kind == action
        assert [p.model_dump(mode="json", exclude_none=True) for p in (check.first, check.second)] == picks


@pytest.mark.parametrize("wrapped", [False, True])
def test_parameter_edit_keeps_other_features(wrapped):
    draft = Draft.model_validate(plate())
    edit = {"kind": "set_parameter", "name": "hole_diameter", "value": 8}
    plan = Plan.model_validate({
        "action": "change", "message": "修改孔径",
        "commands": [{"kind": "add_feature", "feature": edit} if wrapped else edit],
    })
    result = apply_plan(draft, plan)
    assert result.features == draft.features
    assert result.parameters["hole_diameter"] == 8
    assert draft.parameters["hole_diameter"] == 6
    original = Document.model_validate(draft.model_dump())
    assert rebuild(result).measurements()["volume"] < rebuild(original).measurements()["volume"]


def test_read_only_plan_rejects_changes():
    plan = Plan.model_validate({
        "action": "inspect", "message": "检查体积",
        "commands": [{"kind": "set_parameter", "name": "width", "value": 90}],
    })
    with pytest.raises(InvalidPlan, match="omit commands"):
        apply_plan(Draft.model_validate(plate()), plan)


def test_selected_hole_edit_preserves_current_thickness_and_locations():
    document = plate()
    document["parameters"]["thickness"] = 8
    document["features"][1]["distance"] = {"parameter": "thickness"}
    draft = Draft.model_validate(document)
    prompt = "把选中的四个孔改为直径 8 mm，保持孔位和板厚。"
    document["parameters"]["hole_diameter"] = 8
    check_selected_hole_constraints(draft, Document.model_validate(document), "mounting_holes", prompt)
    document["parameters"]["thickness"] = 6
    with pytest.raises(InvalidPlan, match="保持板厚"):
        check_selected_hole_constraints(draft, Document.model_validate(document), "mounting_holes", prompt)
    document["parameters"]["thickness"] = 8
    document["features"][2]["centers"][0] = [-29, -15]
    with pytest.raises(InvalidPlan, match="保持孔位"):
        check_selected_hole_constraints(draft, Document.model_validate(document), "mounting_holes", prompt)


def test_edit_retains_requested_visible_curves_and_output_order_from_current_draft():
    from vibecatia.agent import check_requested_outputs

    source = plate()
    source["features"].extend({"id": name, "kind": "curve", "points": [[0,0,0],[0,y,0]]}
                              for y, name in enumerate(("straight", "bowed", "spare"), start=1))
    source["outputs"].extend(["straight", "bowed"])
    draft = Draft.model_validate(source)
    before = Document.model_validate(source)
    for prompt in ("只把脊线换成 bowed，保留每段边、连续性和已有输出。",
                   "保留并显示原有曲线和生成的曲面。", "Keep all existing outputs."):
        for outputs in (["mounting_holes", "bowed"], ["mounting_holes", "bowed", "straight"]):
            with pytest.raises(InvalidPlan, match="可见几何"):
                check_requested_outputs(draft, before.model_copy(update={"outputs": outputs}), prompt)
        check_requested_outputs(draft, before.model_copy(update={"outputs": [*draft.outputs,"spare"]}), prompt)
    hidden = before.model_copy(update={"outputs": ["mounting_holes", "bowed"]})
    for prompt in ("保留已有输出，但隐藏 straight。", "这次不用保留原有曲线。", "不保留已有输出。", "Only show bowed and mounting_holes."):
        check_requested_outputs(draft, hidden, prompt)
    check_requested_outputs(draft, before.model_copy(update={"outputs":["straight","bowed"]}), "保留原有曲线。")


def test_removed_output_rejects_the_candidate():
    plan = Plan.model_validate({
        "action": "change", "message": "删除一个特征",
        "commands": [{"kind": "remove_feature", "id": "mounting_holes"}],
    })
    with pytest.raises(InvalidPlan, match="Outputs"):
        apply_plan(Draft.model_validate(plate()), plan)

def test_new_holes_must_affect_the_final_output():
    source = plate()
    holes = source["features"].pop()
    source["outputs"] = ["plate"]
    draft = Draft.model_validate(source)

    inactive = Plan.model_validate({
        "action": "change", "message": "添加打孔特征",
        "commands": [{"kind": "add_feature", "feature": holes}],
    })
    with pytest.raises(InvalidPlan, match="must affect a final output"):
        apply_plan(draft, inactive)

    active = Plan.model_validate({
        "action": "change", "message": "添加打孔特征",
        "commands": [{"kind": "add_feature", "feature": holes},
                     {"kind": "set_outputs", "outputs": ["mounting_holes"]}],
    })
    assert apply_plan(draft, active).outputs == ["mounting_holes"]


def test_parameters_require_a_live_reference():
    plan = Plan.model_validate({
        "action": "change", "message": "修改孔径",
        "commands": [{"kind": "set_parameter", "name": "unreferenced_diameter", "value": 8}],
    })
    with pytest.raises(InvalidPlan, match="edited parameter"):
        apply_plan(Draft.model_validate(plate()), plan)


def test_explicit_construction_surface_can_be_saved_outside_visible_outputs():
    model = apply_plan(Draft.model_validate(plate()), Plan.model_validate({
        "action": "change", "message": "保留修剪用曲面", "construction_roots": ["cutter"],
        "commands": [
            {"kind": "add_feature", "feature": {"kind": "curve", "id": "blade", "points": [[0, 0, 0], [0, 20, 0]]}},
            {"kind": "add_feature", "feature": {"kind": "surface_extrude", "id": "cutter", "curve": "blade", "axis": "Z", "distance": 5}},
        ],
    }))
    assert model.features[-1].id == "cutter"
    assert "cutter" not in model.outputs


def test_delegated_part_cannot_add_an_unrequested_edge_finish_to_a_dimensioned_base():
    from vibecatia.agent import check_group_part_finishes

    plan = Plan.model_validate({"action": "change", "message": "加工底座", "commands": [
        {"kind": "add_feature", "feature": {"kind": "chamfer", "id": "deburr", "body": "mounting_holes",
         "size": 0.5, "parallel_to": "Z"}}]})
    context = {"group_part_request": "安装底座 160×100×10 mm，四个通孔。另建导轨和滑台。"}
    with pytest.raises(InvalidPlan, match="原始零件要求"):
        check_group_part_finishes(plan, context)
    check_group_part_finishes(plan, {**context, "group_part_request": context["group_part_request"] + "底座竖棱做 0.5 mm 倒角。"})
    history = [{"prompt": "底座外侧有 0.5 mm 倒角。"}]
    check_group_part_finishes(plan, {**context, "history": history})
    with pytest.raises(InvalidPlan, match="原始零件要求"):
        check_group_part_finishes(plan, {"group_part_request":"新底座不要倒角。", "history":history})


def test_drilling_on_the_picked_finished_face_keeps_its_exact_support_reference():
    from vibecatia.agent import bind_picked_hole_support
    from vibecatia.model import PlanarFaceReference

    picked = PlanarFaceReference(source="mounting_holes", side="+Z")
    blind = {"kind": "holes", "id": "blind", "body": picked.source, "diameter": 4, "depth": 2,
             "support": {"source": "plate", "side": "+Z"}, "centers": [[0, 0]]}
    plan = Plan.model_validate({"action": "change", "message": "加工盲孔", "commands": [
        {"kind": "add_feature", "feature": blind}, {"kind": "set_outputs", "outputs": ["blind"]}
    ]})
    request = "在选中的外侧基准面，从局部原点朝材料内侧加工一个盲孔。"
    fixed = bind_picked_hole_support(plan, picked, request)
    doc = apply_plan(Draft.model_validate(plate()), fixed)
    assert doc.features[-1].support == picked and doc.outputs == ["blind"]
    assert fixed.commands[0].feature == plan.commands[0].feature.model_copy(update={"support": picked})
    assert bind_picked_hole_support(plan, picked, "不要在选中的面打孔，使用 plate 基准面。") == plan
    assert bind_picked_hole_support(plan, None, request) == plan
    missing = plan.commands[0].model_copy(update={
        "feature": plan.commands[0].feature.model_copy(update={"support": None})
    })
    with pytest.raises(InvalidPlan, match="所选面的完整引用"):
        bind_picked_hole_support(plan.model_copy(update={"commands": [missing]}), picked, "这个面上加工孔。")
    wrong_side = picked.model_copy(update={"side": "-Z"})
    with pytest.raises(InvalidPlan, match="所选面的完整引用"):
        bind_picked_hole_support(plan, wrong_side, request)


def test_agent_cannot_include_an_earlier_body_along_with_later_machining():
    draft = Draft.model_validate(plate())
    blind = {"kind": "holes", "id": "blind", "body": "mounting_holes", "diameter": 4, "depth": 2,
             "offset": 6, "centers": [[0, 0]]}
    plan = {
        "action": "change", "message": "追加盲孔",
        "commands": [{"kind": "add_feature", "feature": blind},
                     {"kind": "set_outputs", "outputs": ["plate", "blind"]}],
    }
    with pytest.raises(InvalidPlan, match="Remove the ancestor plate"):
        apply_plan(draft, Plan.model_validate(plan))
    plan["commands"][-1]["outputs"] = ["blind"]
    assert apply_plan(draft, Plan.model_validate(plan)).outputs == ["blind"]
