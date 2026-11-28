"""Parametric family selection, dimensioned checks and material measurements."""

import pytest

from vibecatia import agent, model
from vibecatia.geometry import GeometryError, rebuild


def specimen(**options):
    return model.Document.model_validate({
        "parameters": {"width": {"value": 80, "unit": "mm"}, "depth": {"expression": "[width] / 20"}},
        "features": [{"kind": "sketch", "id": "outline", "profiles": [
            {"kind": "rectangle", "width": {"parameter": "width"}, "height": 10},
        ]}, {"kind": "extrude", "id": "pad", "sketch": "outline", "distance": {"parameter": "depth"}}],
        "outputs": ["pad"], "configurations": {"wide": {"width": {"value": 12, "unit": "cm"}}},
        "material": {"name": "测试钢材", "density_kg_m3": 7850, "young_modulus_mpa": 210000, "poisson_ratio": 0.3},
        "design_checks": [{"id": "width_limit", "left": "[width]", "relation": "le", "right": "100 * mm"},
                          {"id": "min_depth", "left": "depth", "relation": "ge", "right": "3 * mm", "severity": "error"}],
        **options,
    })


def test_configuration_preserves_base_formula_checks_and_mass_properties():
    base = rebuild(specimen()).measurements()
    assert base["size"] == pytest.approx([80, 10, 4])
    assert base["design_checks"][0]["passed"]
    wide = rebuild(specimen(active_configuration="wide")).measurements()
    assert wide["active_configuration"] == "wide" and wide["size"] == pytest.approx([120, 10, 6])
    assert wide["parameter_values"]["depth"] == {"value": 6, "unit": "mm"}
    assert wide["design_checks"][0] == {"id": "width_limit", "passed": False, "severity": "warning",
                                       "left": {"value": 120, "unit": "mm"}, "right": {"value": 100, "unit": "mm"}}
    assert wide["mass_properties"]["mass_kg"] == pytest.approx(0.05652)
    assert wide["mass_properties"]["center_mm"] == pytest.approx([0, 0, 3])


def test_invalid_configuration_and_design_rules_localize_errors():
    with pytest.raises(GeometryError, match="量纲") as result:
        rebuild(specimen(configurations={"bad": {"width": {"value": 24, "unit": "deg"}}}))
    assert result.value.feature == "configurations"
    with pytest.raises(GeometryError, match="循环"):
        rebuild(specimen(configurations={"bad": {"width": {"expression": "[depth] * 20"}}}))
    with pytest.raises(GeometryError, match="设计规则不通过") as failure:
        rebuild(specimen(design_checks=[{"id": "requires_thick", "left": "depth", "relation": "gt", "right": "5 * mm",
                                         "severity": "error"}]))
    assert failure.value.feature == "requires_thick"


def test_agent_edits_active_variant_and_preserves_base_material_and_checks():
    draft = agent.Draft.model_validate(specimen(active_configuration="wide").model_dump())
    edit = agent.Plan.model_validate({"action": "change", "message": "加宽当前配置", "commands": [
        {"kind": "set_parameter", "name": "width", "value": {"value": 130, "unit": "mm"}},
    ]})
    updated = agent.apply_plan(draft, edit)
    assert updated.parameters == draft.parameters
    assert updated.material == draft.material and updated.design_checks == draft.design_checks
    assert rebuild(updated).measurements()["size"] == pytest.approx([130, 10, 6.5])
    select = agent.Plan.model_validate({"action": "change", "message": "恢复基础参数", "commands": [
        {"kind": "set_configuration", "name": None},
    ]})
    reverted = agent.apply_plan(agent.Draft.model_validate(updated.model_dump()), select)
    assert reverted.configurations == updated.configurations
    assert rebuild(reverted).measurements()["size"] == pytest.approx([80, 10, 4])
