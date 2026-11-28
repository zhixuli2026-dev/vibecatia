import build123d as bd
import pytest

from vibecatia import agent, knowledge, model, worker
from vibecatia.design_experiment import cantilever


def bracket():
    return {
        "parameters": {"breadth": {"value": 12, "unit": "mm"}, "wall": {"value": 2, "unit": "mm"}},
        "configurations": {"narrow": {}, "wide": {"breadth": {"value": 24, "unit": "mm"}}},
        "features": [{"kind": "sketch", "id": "section", "profiles": [
            {"kind": "rectangle", "width": {"parameter": "breadth"}, "height": {"parameter": "wall"}}]},
            {"kind": "extrude", "id": "bracket", "sketch": "section", "distance": 60}],
        "outputs": ["bracket"], "material": {"name": "钢", "density_kg_m3": 7850,
                                              "young_modulus_mpa": 210000, "poisson_ratio": .3},
        "experiments": [{"id": "light", "name": "支架选型", "rule_version": "R1",
                         "configurations": ["narrow", "wide"], "factors": [
                             {"parameter": "wall", "levels": [{"value": x, "unit": "mm"} for x in (2, 4, 6)]}],
                         "cantilever": {"span_axis": "Z", "load_axis": "Y", "end_force_n": 30, "allowable_mpa": 40}}]}


def test_cartesian_trials_with_independent_mass_bending_enumeration_and_rerun(tmp_path):
    source = bracket()
    results = worker.evaluate(model.Document.model_validate(source))["measurements"]["experiments"]["light"]
    expected = []
    for config, width in [("narrow", 12), ("wide", 24)]:
        for height in [2, 4, 6]:
            inertia = width * height**3 / 12
            stress = 30 * 60 * height / (2 * inertia)
            mass = 60 * width * height * 7850 / 1e9
            expected.append((config, height, inertia, stress, mass))
    for row, (config, height, inertia, stress, mass) in zip(results["trials"], expected, strict=True):
        assert (row["configuration"], row["levels"]["wall"]["value"]) == (config, height)
        assert row["inertia_mm4"] == pytest.approx(inertia)
        assert row["bending_stress_mpa"] == pytest.approx(stress)
        assert row["tip_deflection_mm"] == pytest.approx(30 * 60**3 / (3 * 210000 * inertia))
        assert row["mass_kg"] == pytest.approx(mass)
        assert row["status"] == ("feasible" if stress <= 40 else "infeasible")
    assert sum(r["status"] == "feasible" for r in results["trials"]) == 3
    assert results["winner"] == 3
    winner = results["trials"][results["winner"] - 1]
    assert winner["mass_kg"] == min(mass for _, _, _, stress, mass in expected if stress <= 40)
    shape = {**source, "parameters": {**source["parameters"], **winner["levels"]}, "active_configuration": winner["configuration"]}
    path = tmp_path / "winner.step"
    worker.evaluate(model.Document.model_validate(shape), path)
    assert bd.import_step(path).volume * 7850e-9 == pytest.approx(winner["mass_kg"])
    source["experiments"][0]["rule_version"] = "R2"
    source["experiments"][0]["cantilever"]["allowable_mpa"] = 20
    rerun = worker.evaluate(model.Document.model_validate(source))["measurements"]["experiments"]["light"]
    assert rerun["winner"] == 6 and rerun["rule_sha256"] != results["rule_sha256"]
    assert results["rule_version"] == "R1" and rerun["rule_version"] == "R2"


def test_failures_remain_in_table_and_no_feasible_trial_is_selected():
    source = bracket()
    study = source["experiments"][0]
    study["factors"][0]["levels"] = [{"value": 0, "unit": "mm"}, {"value": 4, "unit": "deg"}, {"value": 2, "unit": "mm"}]
    study["cantilever"]["allowable_mpa"] = 1
    report = worker.evaluate(model.Document.model_validate(source))["measurements"]["experiments"]["light"]
    assert report["winner"] is None and len(report["trials"]) == 6
    assert [row["status"] for row in report["trials"]] == ["invalid", "invalid", "infeasible"] * 2
    assert "量纲" in report["trials"][1]["reasons"][0]


def test_hollow_section_is_measured_and_local_reductions_are_rejected():
    source = model.Document.model_validate(bracket())
    rule = source.experiments[0].cantilever
    outer = bd.Box(20, 10, 60)
    tube = outer - bd.Box(16, 6, 62)
    measured, _ = cantilever(tube, rule, source.material)
    assert measured["section_area_mm2"] == pytest.approx(200 - 96)
    assert measured["inertia_mm4"] == pytest.approx((20*10**3 - 16*6**3)/12)
    localized_notch = bd.Box(5, 5, 6).translate((9,4,17))
    with pytest.raises(ValueError, match="等截面直梁"):
        cantilever(tube - localized_notch, rule, source.material)


def test_adoption_preserves_other_configurations_and_uses_current_report():
    source = bracket()
    source["configurations"]["light-best"] = {"breadth": {"value": 19, "unit": "mm"}}
    doc = model.Document.model_validate(source)
    reports = worker.evaluate(doc)["measurements"]["experiments"]
    candidate = knowledge.adopt_winner(doc, "light", reports)
    assert candidate.active_configuration == "light-best-2"
    assert candidate.configurations["light-best"] == doc.configurations["light-best"]
    plan = agent.Plan(action="change", message="采用最优组合",
                      commands=[agent.AdoptExperimentWinner(kind="adopt_experiment_winner", experiment="light")])
    assert agent.apply_plan(agent.Draft.model_validate(source), plan, reports) == candidate
    with pytest.raises(agent.InvalidPlan, match="可行组合"):
        agent.apply_plan(agent.Draft.model_validate(source), plan, {})
