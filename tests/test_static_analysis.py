"""Compare the Linux solver against closed-form, small-load beam calculations."""

from math import sqrt
from shutil import which

import pytest

from vibecatia.analysis_model import StaticAnalysis
from vibecatia.model import Document
from vibecatia.static_analysis import evaluate


def beam(height=10):
    return Document.model_validate({
        "features": [
            {"id": "section", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 100, "height": 10}]},
            {"id": "beam", "kind": "extrude", "sketch": "section", "distance": height},
        ],
        "outputs": ["beam"],
    })


@pytest.mark.skipif(not which("gmsh") or not which("ccx"), reason="Requires Linux Gmsh and CalculiX")
def test_static_cantilever_has_correct_displacement_and_force():
    analysis = {
        "part_revision": 1, "body": "beam", "fixed": ["-X"],
        "loads": [{"kind": "force", "side": "+X", "newtons": [0, 0, -20]}],
    }
    coarse = evaluate(StaticAnalysis.model_validate({**analysis, "mesh_size_mm": 8}), beam())
    assert "error" not in coarse, coarse
    fine = evaluate(StaticAnalysis.model_validate({**analysis, "mesh_size_mm": 5}), beam())
    assert "error" not in fine, fine
    coarse, fine = coarse["measurements"], fine["measurements"]
    reference = 20 * 100**3 / (3 * 210000 * (10 * 10**3 / 12))
    assert fine["max_displacement_mm"] == pytest.approx(reference, rel=0.035)
    assert abs(fine["max_displacement_mm"] - coarse["max_displacement_mm"]) < 0.01 * reference
    assert fine["elements"] > coarse["elements"]
    assert fine["max_von_mises_mpa"] > 0
    assert fine["applied_force_n"] == pytest.approx([0, 0, -20])
    assert fine["mass_kg"] == pytest.approx(0.0785)
    assert fine["center_mm"] == pytest.approx([0, 0, 5])
    assert fine["field"]["triangles"]
    assert fine["field"]["stress_mpa"]

    thicker = evaluate(StaticAnalysis.model_validate({**analysis, "part_revision": 2, "mesh_size_mm": 5}), beam(12))
    assert "error" not in thicker, thicker
    assert thicker["measurements"]["max_displacement_mm"] == pytest.approx(reference * (10 / 12)**3, rel=0.04)


@pytest.mark.skipif(not which("gmsh") or not which("ccx"), reason="Requires Linux Gmsh and CalculiX")
def test_static_pressure_is_applied_normal_to_exact_face():
    analysis = StaticAnalysis.model_validate({
        "part_revision": 1, "body": "beam", "fixed": ["-X"], "mesh_size_mm": 8,
        "loads": [{"kind": "pressure", "side": "+X", "mpa": 3}],
    })
    result = evaluate(analysis, beam())
    assert "error" not in result, result
    measurements = result["measurements"]
    assert measurements["applied_force_n"] == pytest.approx([-300, 0, 0])
    assert measurements["peak_displacement_vector_mm"][0] == pytest.approx(-3 * 100 / 210000, rel=0.04)


@pytest.mark.skipif(not which("gmsh") or not which("ccx"), reason="Requires Linux Gmsh and CalculiX")
def test_static_pressure_resolves_oblique_surface_references():
    document = beam().model_dump()
    document["features"].append({"id": "angled", "kind": "transform", "source": "beam", "angle": 30})
    document["outputs"] = ["angled"]
    normal = (sqrt(3) / 2, 0.5, 0)
    definition = StaticAnalysis.model_validate({
        "part_revision": 1, "body": "angled", "mesh_size_mm": 8,
        "fixed": [{"source": "angled", "normal": [-value for value in normal]}],
        "loads": [{"kind": "pressure", "side": {"source": "angled", "normal": normal}, "mpa": 0.2}],
    })
    result = evaluate(definition, Document.model_validate(document))
    assert "error" not in result, result
    measurements = result["measurements"]
    assert measurements["applied_force_n"] == pytest.approx([-20 * value for value in normal], abs=1e-8)
    assert measurements["max_displacement_mm"] == pytest.approx(0.2 * 100 / 210000, rel=0.04)


@pytest.mark.skipif(not which("gmsh") or not which("ccx"), reason="Requires Linux Gmsh and CalculiX")
def test_static_solve_with_displacement_and_no_applied_loads():
    specification = {"part_revision": 1, "body": "beam", "mesh_size_mm": 8,
                     "material": {"poisson_ratio": 0}, "fixed": ["-X"], "loads": [],
                     "restraints": [{"face": "+X", "displacement_mm": [0.01, None, None]}]}
    result = evaluate(StaticAnalysis.model_validate(specification), beam())
    assert "error" not in result, result
    measurements = result["measurements"]
    assert measurements["applied_force_n"] == [0, 0, 0]
    assert measurements["max_displacement_mm"] == pytest.approx(0.01)
    assert measurements["max_von_mises_mpa"] == pytest.approx(21, rel=1e-4)
    assert measurements["constrained_dofs"] > measurements["fixed_nodes"] * 3

    specification["fixed"] = []
    insufficient = evaluate(StaticAnalysis.model_validate(specification), beam())
    assert "无法消除六个刚体自由度" in insufficient["error"]["message"]
