import pytest

from test_geometry import plate
from vibecatia.agent import Draft, InvalidPlan, Plan, apply_plan, check_selected_hole_constraints
from vibecatia.geometry import rebuild
from vibecatia.model import Document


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
