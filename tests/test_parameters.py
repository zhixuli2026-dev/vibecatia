"""Named formulas retain the authored units and drive exact CAD geometry."""

from math import pi

import pytest

from vibecatia.agent import Draft, Plan, apply_plan
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def block(parameters, *, angle=0):
    return Document.model_validate({
        "parameters": parameters,
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [
                {"kind": "rectangle", "width": {"parameter": "width"}, "height": 10},
            ]},
            {"kind": "extrude", "id": "body", "sketch": "outline", "distance": 5},
            {"kind": "transform", "id": "oriented", "source": "body", "angle": angle},
        ],
        "outputs": ["oriented"],
    })


def test_named_formula_uses_bracketed_parameter_and_converts_units():
    inputs = {"raw-width": {"value": 2, "unit": "inch"}, "width": {"expression": "[raw-width] + (2 * cm)"},
              "angle": {"value": pi / 2, "unit": "rad"}}
    document = block(inputs, angle={"parameter": "angle"})
    result = rebuild(document).measurements()
    assert result["size"] == pytest.approx((10, 70.8, 5))
    assert result["parameter_values"]["width"] == {"value": 70.8, "unit": "mm"}
    assert result["parameter_values"]["angle"]["value"] == pytest.approx(90)
    assert document.model_dump(mode="json")["parameters"] == inputs


@pytest.mark.parametrize(("parameters", "matches"), [
    ({"width": {"expression": "offset"}, "offset": {"expression": "width"}}, "形成循环"),
    ({"width": {"expression": "9 * mm + 5 * deg"}}, "相同量纲"),
    ({"width": {"expression": "12 * mm / 0"}}, "不能除以零"),
    ({"width": {"expression": "abs(30)"}}, "仅支持"),
    ({"width": {"expression": "missing * 2"}}, "未定义参数 missing"),
])
def test_invalid_formulas_diagnose_the_parameters(parameters, matches):
    with pytest.raises(GeometryError, match=matches) as caught:
        rebuild(block(parameters))
    assert caught.value.feature == "parameters"


def test_unit_mismatch_is_reported_on_the_consumer():
    with pytest.raises(GeometryError, match="量纲应为长度") as caught:
        rebuild(block({"width": {"value": 20, "unit": "deg"}}))
    assert caught.value.feature == "outline"


def test_agent_can_change_a_parameter_used_indirectly_by_a_formula():
    base = block({"width": {"expression": "stock + 2 * mm"}, "stock": {"value": 2, "unit": "cm"}})
    draft = Draft.model_validate(base.model_dump())
    plan = Plan.model_validate({"action": "change", "message": "增加坯料尺寸", "commands": [
        {"kind": "set_parameter", "name": "stock", "value": {"value": 3, "unit": "cm"}},
    ]})
    result = apply_plan(draft, plan)
    assert rebuild(result).measurements()["size"] == pytest.approx((32, 10, 5))
