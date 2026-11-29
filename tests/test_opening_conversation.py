"""Count measured shell openings in their original document, including later closed-solid revisions."""
from math import pi
from uuid import uuid4

import pytest

from vibecatia import agent, inspection_model, model, opening_conversation as history
from vibecatia.geometry import rebuild
from vibecatia.surface_quality import continuity


def document(features, outputs, suppressed=()):
    return model.Document.model_validate({"features": features, "outputs": outputs, "suppressed": suppressed})


def measure(doc, name):
    return {
        "first": name,
        "second": None,
        **continuity(rebuild(doc).features, inspection_model.SurfaceContinuity(first=name)),
    }


def duct():
    features = [
        {
            "kind": "curve",
            "id": "rim",
            "closed": True,
            "points": [[0, 0, 0], [20, 0, 0], [20, 15, 0], [0, 15, 0]],
        },
        {"kind": "surface_extrude", "id": "walls", "curve": "rim", "axis": "Z", "distance": 10},
    ]
    a = document(features, ["walls"])
    two = measure(a, "walls")
    features.append({"kind": "surface_cap", "id": "bottom", "edge": two["openings"][0]["edge"]})
    b = document(features, ["bottom"])
    one = measure(b, "bottom")
    features.extend(
        [
            {"kind": "surface_cap", "id": "top", "edge": one["openings"][0]["edge"]},
            {"kind": "surface_close", "id": "solid", "surface": "top"},
        ]
    )
    c = document(features, ["solid"])
    return {1: a, 2: b, 3: c}, two, one


PART = {"kind": "part", "id": "duct", "name": "矩形管"}


def inspected(n, report):
    return {
        "state": "ready",
        "action": "inspect",
        "destination": PART,
        "base_revision": n,
        "checks": [report],
        "confirmed_commands": None,
        "awaiting": False,
    }


def test_remeasure_lineage_and_compare_specific_immutable_revisions():
    docs, two, one = duct()
    log = history.previous_reports([inspected(2, one), inspected(1, two)], 3)

    def ask(prompt, current=3, selected=()):
        return history.answer(
            history.question(prompt),
            log,
            {**PART, "revision": current},
            set(selected),
            docs.__getitem__,
            measure,
        )

    latest = ask("那还剩几个？")
    assert latest["base_revision"] == 3 and history.facts(latest) == [
        {"source": "solid", "loops": 0, "free_edges": 0, "branches": 0}
    ]
    assert rebuild(docs[3]).shape.volume == pytest.approx(3000)
    historic = ask("修订 1 当时呢？")
    assert historic["base_revision"] == 1 and history.facts(historic)[0]["loops"] == 2
    compared = ask("对比修订 1 和修订 3 的开口数")
    (pair,) = compared["measurements"]["opening_comparison"]["items"]
    assert pair == {
        "before": {"source": "walls", "loops": 2, "free_edges": 8, "branches": 0},
        "after": {"source": "solid", "loops": 0, "free_edges": 0, "branches": 0},
        "delta": -2,
    }
    assert ask("和刚才比呢？")["measurements"]["opening_comparison"]["from_revision"] == 2
    assert ask("修订 9 呢？")["action"] == "clarify"
    assert ask("还剩几个？", 2, ["unrelated"])["action"] == "clarify"


def test_branch_requires_selection_and_suppression_restores_the_source_openings():
    docs, two, _ = duct()
    log = history.previous_reports([inspected(1, two)])
    base = docs[1].model_dump(mode="json")["features"]
    caps = [
        {"kind": "surface_cap", "id": name, "edge": opening["edge"]}
        for name, opening in zip(("a", "b"), two["openings"])
    ]
    branches = document(base + caps, ["a", "b"])

    def ask(doc, selected=()):
        return history.answer(
            history.question("还有几个？"),
            log,
            {**PART, "revision": 2},
            set(selected),
            lambda n: docs[1] if n == 1 else doc,
            measure,
        )

    assert ask(branches)["action"] == "clarify"
    assert history.facts(ask(branches, ["b"]))[0]["source"] == "b"
    assert history.facts(ask(document(base + caps[:1], ["a"], ["a"])))[0]["loops"] == 2
    other = document(
        [
            {"kind": "curve", "id": "newcurve", "points": [[0, 0, 0], [5, 0, 0]]},
            {"kind": "surface_extrude", "id": "newskin", "curve": "newcurve", "axis": "Z", "distance": 5},
        ],
        ["newskin"],
    )
    assert ask(other)["action"] == "clarify"
    result = history.answer(
        history.question("还有几个？"),
        log,
        {**PART, "id": "other", "revision": 1},
        set(),
        lambda _: pytest.fail("read unrelated part"),
        measure,
    )
    assert result["action"] == "clarify" and "矩形管" in result["message"]


def test_intervening_decisions_and_compound_requests_do_not_become_shell_counts():
    check = {"first": "skin", "openings": [], "open_boundaries": []}
    original = inspected(1, check)
    edit = {
        **original,
        "action": "change",
        "confirmed_commands": [{"kind": "add_feature", "feature": {"kind": "surface_cap", "id": "cap"}}],
        "checks": None,
    }
    assert history.previous_reports([edit] * 30 + [original])[0]["base_revision"] == 1
    for interruption in (
        {**edit, "confirmed_commands": [{"kind": "set_parameter", "name": "mount_diameter"}]},
        {**edit, "state": "cancelled"},
        {**original, "checks": []},
        {**edit, "destination": {**PART, "id": "different"}},
    ):
        assert history.previous_reports([interruption, original]) == []
    for prompt in (
        "还剩几个螺钉？",
        "还剩几个，补上一个。",
        "compare revisions 1 and 2 and export STEP",
        "不要检查开口",
        "第 2 版的孔径是多少？",
    ):
        assert history.question(prompt) is None
    for prompt in (
        "还剩几个？",
        "修订 1 呢？",
        "比较修补前后的开口数",
        "How many are left?",
        "compare openings in revisions 1 and 2",
    ):
        assert history.question(prompt) is not None


def test_free_boundary_count_of_a_drilled_watertight_solid():
    docs, _, one = duct()
    features = docs[3].model_dump(mode="json")["features"]
    hole = {"kind": "holes", "id": "drilled", "body": "solid", "diameter": 6, "centers": [[10, 7.5]]}
    docs[4] = document(features + [hole], ["drilled"])
    found = history.answer(
        history.question("那还剩几个？"),
        history.previous_reports([inspected(2, one)]),
        {**PART, "revision": 4},
        set(),
        docs.__getitem__,
        measure,
    )
    assert history.facts(found) == [{"source": "drilled", "loops": 0, "free_edges": 0, "branches": 0}]
    assert rebuild(docs[4]).shape.volume == pytest.approx(3000 - 90 * pi)


def test_replaced_imports_and_reused_feature_names_require_a_fresh_measurement():
    def imported(asset):
        return document(
            [{"id": "skin", "kind": "step_import", "name": "customer.step", "asset_id": str(asset)}], ["skin"]
        )

    a, b = imported(uuid4()), imported(uuid4())
    assert history.resolve_targets(a, b, ["skin"], set())[0] == []
    other = document(
        [
            {"id": "rim", "kind": "curve", "points": [[0, 0, 0], [1, 0, 0]]},
            {"id": "skin", "kind": "surface_extrude", "curve": "rim", "distance": 1},
        ],
        ["skin"],
    )
    assert history.resolve_targets(a, other, ["skin"], set())[0] == []


def test_multi_sheet_report_respects_an_explicit_pick_and_flags_mixed_quantities():
    docs, two, _ = duct()
    features = docs[1].model_dump(mode="json")["features"]
    material = document(features + [{**features[-1], "id": "other", "distance": 3}], ["walls", "other"])
    row = inspected(1, two)
    row["checks"].append(measure(material, "other"))

    def query(picks):
        return history.answer(
            history.question("还有几个？"),
            history.previous_reports([row]),
            {**PART, "revision": 1},
            set(picks),
            lambda n: material,
            measure,
        )

    assert [item["source"] for item in history.facts(query(["other"]))] == ["other"]
    assert len(history.facts(query([]))) == 2
    assert query(["other", "unknown"])["action"] == "clarify"
    row["other_checks"] = True
    assert query([])["action"] == "clarify"


def test_repair_of_another_sheet_or_an_unrelated_pick_does_not_retarget_history():
    docs, two, _ = duct()
    features = docs[1].model_dump(mode="json")["features"]
    other = {**features[-1], "id": "other", "distance": 3}
    base = document(features + [other], ["walls", "other"])
    rim = measure(base, "other")["openings"][0]["edge"]
    patch = {"id": "other_cap", "kind": "surface_cap", "edge": rim}
    saved = document(features + [other, patch], ["walls", "other_cap"])
    origin = inspected(1, two)
    changed = {
        **origin,
        "action": "change",
        "checks": None,
        "confirmed_commands": [{"kind": "add_feature", "feature": patch}],
    }

    def ask(prompt, rows, picks):
        return history.answer(
            history.question(prompt),
            history.previous_reports(rows),
            {**PART, "revision": 2},
            picks,
            {1: base, 2: saved}.__getitem__,
            lambda *_: pytest.fail("unrelated material was measured"),
        )

    assert ask("还有几个？", [changed, origin], set())["action"] == "clarify"
    assert ask("第一版呢？", [origin], {"other_cap"})["action"] == "clarify"


def test_show_only_the_repaired_shell_or_final_solid_removes_overlapping_source_outputs():
    docs, _, _ = duct()
    for number, expected, prompt in (
        (2, "bottom", "只显示补好的壳，先让我确认。"),
        (3, "solid", "补剩余开口。只显示最后的实体，确认后交付 STEP。"),
    ):
        original = docs[number - 1]
        changes = docs[number].features[len(original.features) :]
        loose = agent.Plan(
            action="change",
            message="修补",
            commands=[
                *(agent.AddFeature(kind="add_feature", feature=f) for f in changes),
                agent.SetOutputs(kind="set_outputs", outputs=[*original.outputs, expected]),
            ],
        )
        fixed = agent.bind_repaired_output(loose, prompt)
        assert fixed.commands[-1].outputs == [expected]
        assert agent.apply_plan(agent.Draft.model_validate(original.model_dump()), fixed).outputs == [
            expected
        ]
        for other in ("显示补好的壳和原壳。", "不要只显示补好的壳。", "只显示补好的壳和导轨。", "只显示补好的壳，但也保留导轨可见。"):
            assert agent.bind_repaired_output(loose, other) is loose
    assert agent.bind_repaired_output(loose, "Only show the final solid.").commands[-1].outputs == ["solid"]


def test_checked_opening_compiles_to_exact_cap_and_preserves_other_requested_geometry(monkeypatch):
    from vibecatia.opening_repair_intent import RepairIntent, selected_repair

    docs, two, one = duct()
    service = agent.ModelService("http://localhost", "test")
    base = agent.Draft.model_validate(docs[1].model_dump())
    base.outputs.append("rim")
    selected = model.EdgeReference.model_validate(two["openings"][0]["edge"])

    def interpret(**choices):
        def classified(self, instructions, schema, context):
            assert context["source"] == selected.source
            return RepairIntent(message="修补选中区域", **choices)

        monkeypatch.setattr(agent.ModelService, "complete", classified)

    interpret(action="cap", construction="support", cap_id="skin")
    details = {"focused_part": {"id": "duct"}, "selected_opening": True}
    plan = service.generate(
        base, "沿原来的支撑面补回并缝合，命名为 skin，保留其余窗口。", None, selected_edge=selected, conversation=details
    )
    assert plan.commands[0].feature.edge == selected
    assert plan.commands[0].feature.construction == "support"
    assert plan.commands[-1].outputs == ["skin", "rim"]
    interpret(action="cap", cap_id=selected.source)
    generated = selected_repair(service, base, "修补 walls 上选中的窗口。", selected, None)
    assert generated.commands[0].feature.id == "cap"
    with pytest.raises(agent.InvalidPlan, match="已存在"):
        selected_repair(service, base, "把补片命名为 walls。", selected, None)
    interpret(action="cap_and_close", visibility="only_result", delivery_formats=["step"])
    selected = model.EdgeReference.model_validate(one["openings"][0]["edge"])
    base = agent.Draft.model_validate(docs[2].model_dump())
    final = selected_repair(service, base, "补齐并封为实体。", selected, None)
    built = rebuild(agent.apply_plan(base, final))
    assert built.shape.volume == pytest.approx(3000)
    assert final.commands[-1].outputs == ["solid"] and final.delivery_formats == ["step"]
    with pytest.raises(agent.InvalidPlan, match="敞开"):
        selected_repair(service, base, "修补后保留其他窗口", selected, None)
    interpret(action="other")
    assert selected_repair(service, base, "补开口并做圆角。", selected, None) is None


def test_referential_wording_uses_only_user_named_revisions(monkeypatch):
    service = agent.ModelService("http://localhost", "test")
    records = [{"destination": PART, "counts": [{"source": "skin", "loops": 2}], "base_revision": 5}]

    def ask(prompt, action):
        def classify(self, instructions, schema, payload):
            assert payload == {"request": prompt, "previous_measurements": records}
            return schema(action=action)

        monkeypatch.setattr(agent.ModelService, "complete", classify)
        return service.opening_followup(prompt, records)

    assert ask("我想翻回第一版看看，当时这个数是多少来着？", "historical") == history.OpeningQuestion((1,), False)
    assert ask("对比第十二版和第二十一版的结果", "compare") == history.OpeningQuestion((12, 21), True)
    assert ask("How many did we find last time?", "historical").previous
    assert ask("比较第一版和第二版，然后导出", "other") is None
    assert ask("修订 1 和修订 2", "current") is None
