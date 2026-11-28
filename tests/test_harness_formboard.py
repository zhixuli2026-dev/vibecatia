from io import StringIO
from math import atan2, hypot, pi, tan
from uuid import uuid4

import ezdxf
import pytest

from vibecatia import agent, assembly, assembly_model as spec, formboard, model


def test_single_assembly_delegated_in_list_preserves_single_document_save():
    target = {"kind": "assembly", "id": str(uuid4()), "instruction": "调整刚才的分支"}
    plan = agent.Plan.model_validate({"action": "delegate", "message": "调整钉板", "targets": [target]})
    assert plan.target.model_dump(mode="json", exclude_none=True)["id"] == target["id"]
    assert plan.targets == []


def fixture():
    source = spec.PartSource(kind="part", project_id=uuid4(), revision=1)
    part = model.Document.model_validate(
        {
            "features": [
                {"id": "s", "kind": "sketch", "profiles": [{"kind": "circle", "diameter": 2}]},
                {"id": "body", "kind": "extrude", "sketch": "s", "distance": 2},
            ],
            "outputs": ["body"],
            "publications": {
                "ax": {"kind": "axis", "origin": [0, 0, 1], "direction": "X"},
                "ay": {"kind": "axis", "origin": [0, 0, 1], "direction": "Y"},
            },
        }
    )
    positions = {"left": [0, 0, 0], "hub": [40, 0, 0], "right": [80, 0, 0], "top": [40, 50, 12]}
    instances = [
        {"id": key, "name": key, "translation": p, "source": source, "fixed": True}
        for key, p in positions.items()
    ]

    def route(key, start, end, axis, p, q):
        return {
            "kind": "harness",
            "id": key,
            "name": key,
            "first": {"instance": start, "publication": axis},
            "second": {"instance": end, "publication": axis, "reversed": True},
            "diameter_mm": 2,
            "lead_mm": 7,
            "bend_radius_mm": 4,
            "wires": [
                {"id": "core", "first_pin": p, "second_pin": q, "area_mm2": 0.25, "termination_extra_mm": 2}
            ],
        }

    routes = [
        route("incoming", "left", "hub", "ax", "P", "C"),
        route("main", "hub", "right", "ax", "C", "R"),
        route("top", "hub", "top", "ay", "C", "T"),
    ]
    circuit = {
        "id": "power",
        "name": "power",
        "segments": [{"route": r["id"], "wire": "core"} for r in routes],
        "formboard": {"root_instance": "hub", "root_pin": "C"},
    }
    return {"instances": instances, "routes": routes, "harness_circuits": [circuit]}, {source: ("plug", part)}


def test_branched_harness_board_reuses_measured_arcs_and_pinned_wiring():
    doc, parts = fixture()

    def solve():
        result = assembly.evaluate(spec.Assembly.model_validate(doc), parts, {})
        assert "error" not in result, result
        return result["measurements"]["harness_circuits"]["power"]["formboard"]

    initial = solve()
    assert initial["status"] == "clear"
    hub = next(t for t in initial["terminals"] if t["instance"] == "hub")
    assert hub["point_mm"] == [0, 0] and hub["degree"] == 3
    legs = {b["route"]: b for b in initial["branches"]}
    theta = atan2(12, 36)
    # Two seven-mm leads meet the diagonal after trimming each tangent by R*tan(theta/2).
    expected = 14 + hypot(36, 12) - 16 * tan(theta / 2) + 8 * theta
    assert legs["top"]["centerline_mm"] == pytest.approx(expected)
    assert legs["top"]["cut_length_mm"] == pytest.approx(expected + 4)
    ident = uuid4()
    dxf = ezdxf.read(StringIO(formboard.board_dxf(initial, ident, 4, "power").decode()))
    measured = {}
    for entity in dxf.modelspace().query('LINE ARC[layer=="BUNDLE"]'):
        metadata = [item.value for item in entity.get_xdata("VIBECATIA")]
        assert metadata[:3] == [str(ident), 4, "power"]
        rid = metadata[3]
        if entity.dxftype() == "ARC":
            assert entity.dxf.radius == pytest.approx(4)
            length = (entity.dxf.end_angle - entity.dxf.start_angle) % 360 * pi / 180 * entity.dxf.radius
        else:
            length = (entity.dxf.end - entity.dxf.start).magnitude
        measured[rid] = measured.get(rid, 0) + length
    assert measured == pytest.approx({"incoming": 40, "main": 40, "top": expected})
    assert len(dxf.modelspace().query('CIRCLE[layer=="JIG"]')) == 2
    assert {x.dxf.text for x in dxf.modelspace().query('TEXT[layer=="PIN"]')} == {
        "hub/C",
        "left/P",
        "right/R",
        "top/T",
    }
    board = doc["harness_circuits"][0]["formboard"]
    board["branches"] = [{"route": "incoming", "heading_deg": 0}, {"route": "main", "heading_deg": 0}]
    bad = solve()
    assert bad["status"] == "overlap"
    assert any(
        {i["first"], i["second"]} == {"incoming", "main"} and i["gap_mm"] <= -1.99 for i in bad["issues"]
    )
    board["branches"][1]["heading_deg"] = 120
    doc["instances"][3].update(translation=[46, 60, 14], rotation=[0, 0, 20])
    fixed = solve()
    assert fixed["status"] == "clear"
    latest = {b["route"]: b for b in fixed["branches"]}
    assert latest["top"]["centerline_mm"] > expected + 5
    assert latest["top"]["minimum_bend_radius_mm"] == pytest.approx(4)
    assert latest["incoming"]["curves"] == legs["incoming"]["curves"]
    assert latest["main"]["from"] == latest["top"]["from"] == ("hub", "C")
    assert latest["top"]["exit_direction_3d"] != legs["top"]["exit_direction_3d"]


def test_reversing_a_bent_board_leg_preserves_cut_length_and_flips_its_terminal_order():
    doc, parts = fixture()
    setting = doc["harness_circuits"][0]["formboard"]
    setting.update(
        root_instance="top", root_pin="T", branches=[{"route": "top", "heading_deg": 25, "mirrored": True}]
    )
    result = assembly.evaluate(spec.Assembly.model_validate(doc), parts, {})
    assert "error" not in result, result
    board = result["measurements"]["harness_circuits"]["power"]["formboard"]
    top = next(b for b in board["branches"] if b["route"] == "top")
    assert top["from"] == ("top", "T") and top["to"] == ("hub", "C")
    assert sum(e["length_mm"] for e in top["curves"]) == pytest.approx(top["cut_length_mm"] - 4)
    assert top["curves"][0]["first"] == [0, 0]
    hub = next(t for t in board["terminals"] if t["instance"] == "hub")
    assert hub["point_mm"] == pytest.approx(top["curves"][-1]["second"])
    setting["junction_mm"] = 500
    bad = assembly.evaluate(spec.Assembly.model_validate(doc), parts, {})
    assert "共束长度" in bad["error"]["message"]
