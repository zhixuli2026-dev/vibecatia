from hashlib import sha256
from math import pi, sqrt
from shutil import which

import pytest

from vibecatia.analysis_model import ShellDynamics
from vibecatia.model import Document
from vibecatia.shell_dynamics import evaluate


def beam(length, angle=0, thickness=2):
    features = [
        {"id": "section", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": length, "height": 16}]},
        {"id": "beam", "kind": "extrude", "sketch": "section", "distance": thickness},
    ]
    if angle:
        features.append({"id": "rotated", "kind": "transform", "source": "beam", "angle": angle})
    return Document.model_validate({"features": features, "outputs": [features[-1]["id"]]})


def study(**changes):
    return ShellDynamics.model_validate(
        {
            "kind": "shell_frequency",
            "body": "beam",
            "part_revision": 1,
            "root": "-X",
            "skin": "+Z",
            "mesh_size_mm": 7,
            "start_hz": 2,
            "end_hz": 850,
            "damping_ratio": 0.02,
            "material": {"young_modulus_mpa": 70000, "poisson_ratio": 0.3, "density_kg_m3": 2700},
            **changes,
        }
    )


@pytest.mark.skipif(not which("ccx"), reason="Requires Linux CalculiX")
def test_shell_flexure_convergence_modal_mass_complex_response_and_input_archive():
    def solve(spec, doc):
        result = evaluate(spec, doc)
        assert "error" not in result, result
        return result

    coarse = solve(study(mesh_size_mm=14), beam(120))
    fine = solve(study(), beam(120))
    m = fine["measurements"]
    assert m["elements"] > coarse["measurements"]["elements"]
    frequencies = [m["modes"][i - 1]["frequency_hz"] for i in m["flexural_modes"]]
    theoretical = [
        beta**2 / (2 * pi * 0.12**2) * sqrt(70e9 * (0.002**2 / 12) / 2700) for beta in (1.8751041, 4.6940911)
    ]
    for j, f in enumerate(frequencies):
        assert f == pytest.approx(theoretical[j], rel=0.025)
        prev = coarse["measurements"]["modes"][j]["frequency_hz"]
        assert abs(f - theoretical[j]) < abs(prev - theoretical[j])
        assert abs(f - prev) / f < 0.012
        assert m["resonances"][j]["hz"] == pytest.approx(f, rel=0.003)
        assert m["resonances"][j]["phase_deg"] == pytest.approx(-90, abs=3)
    tip_static = 120**3 / (3 * 70000 * (16 * 2**3 / 12))
    assert fine["sweep"][0]["real_mm"] == pytest.approx(tip_static, rel=0.035)
    assert m["mass_kg"] == pytest.approx(0.010368)
    assert sum(fine["mesh"]["tip_weights"]) == pytest.approx(1)
    assert len(fine["mode_displacements"][0]) == m["nodes"]
    assert m["deck_sha256"] == sha256(fine["deck"].encode()).hexdigest()
    assert "*ELEMENT,TYPE=S8R" in fine["deck"]
    softer = solve(study(damping_ratio=0.04), beam(120))
    assert softer["measurements"]["resonances"][0]["amplitude_mm"] == pytest.approx(
        m["resonances"][0]["amplitude_mm"] / 2, rel=0.02
    )
    rotated = solve(
        study(body="rotated", root={"source": "rotated", "normal": [-sqrt(3) / 2, -0.5, 0]}, skin="+Z"),
        beam(120, angle=30),
    )
    assert rotated["measurements"]["modes"][0]["frequency_hz"] == pytest.approx(frequencies[0], rel=0.001)
    longer = solve(study(part_revision=2), beam(150))
    assert longer["measurements"]["modes"][0]["frequency_hz"] / frequencies[0] == pytest.approx(
        (120 / 150) ** 2, rel=0.02
    )
    assert longer["measurements"]["deck_sha256"] != m["deck_sha256"]


def test_solid_requires_two_perpendicular_faces_and_slender_section():
    assert "垂直" in evaluate(study(skin="+X"), beam(120))["error"]["message"]
    assert "矩形" in evaluate(study(), beam(120, thickness=9))["error"]["message"]
    with pytest.raises(ValueError):
        study(material={"density_kg_m3": None})
