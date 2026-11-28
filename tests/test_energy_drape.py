from io import StringIO
from itertools import combinations

import build123d as bd
import ezdxf
import numpy as np
import pytest

from vibecatia import energy_drape, laminate
from vibecatia.geometry import rebuild
from vibecatia.model import Document, EnergyDrape


def test_plane_woven_drape_has_zero_strain_in_rotated_guide_coordinates():
    x, y = np.meshgrid(np.linspace(-3, 3, 9), np.linspace(-4, 4, 9), indexing="ij")
    samples = np.stack((x, y, x*0), axis=-1)
    result = energy_drape.solve(samples, (1, 2, 0), 0.21, EnergyDrape(guide="rail"))
    assert result["converged"] and result["final_energy"] < 1e-22
    for metric in ("maximum_yarn_strain", "maximum_shear", "maximum_slip", "wrinkle_amplitude"):
        assert result[metric]["value"] == pytest.approx(0, abs=1e-9)
    nodes = np.array(result["outline_mm"])
    following = np.roll(nodes, -1, axis=0)
    signed_area = np.sum(nodes[:, 0] * following[:, 1] - nodes[:, 1] * following[:, 0]) / 2
    assert abs(signed_area) == pytest.approx(48, abs=1e-9)


def test_spline_drape_returns_independent_closed_cuts_and_continuous_lap(tmp_path):
    poles = [[(x, y, 0.021*(x*x - 32) - 0.025*(y*y - 32) + 0.009*x*y) for y in (-8., 0., 8.)]
             for x in (-8., 0., 8.)]
    document = Document.model_validate({"outputs": ["layup"], "features": [
        {"id": "mold", "kind": "surface_control_net", "degrees": [2, 2], "poles": poles},
        {"id": "rail", "kind": "curve", "curve_type": "polyline", "points": [[-7, 0, 0], [0, 0, 0], [7, 0, 0]]},
        {"id": "layup", "kind": "composite_laminate", "surface": "mold", "zones": [
            {"id": name, "bounds": bounds, "plies": [{"id": "ply", "material": "Woven carbon", "angle": 0,
                                                      "thickness": 0.25, "density_kg_m3": 1530}]}
            for name, bounds in [("left", [0, 0.5, 0, 1]), ("right", [0.5, 1, 0, 1])]
        ], "energy_drape": {"guide": "rail", "bending_stiffness": 1,
                            "cuts": [{"id": "cut", "zone": "left", "axis": "V", "station": 0.5}],
                            "laps": [{"id": "overlap", "source_zone": "left", "receiving_zone": "right", "width_mm": 1.2}]}},
    ]})
    built = rebuild(document)
    report = built.measurements()["laminates"]["layup"]
    assert report["drape"]["status"] == "within_limits"
    assert report["drape"]["method"] == "orthotropic_energy"
    assert [len(zone["plies"]) for zone in report["zones"]] == [2, 1, 1]
    band = report["overlaps"][0]
    assert band["continuous_solid"] and band["width_samples_mm"][6] == pytest.approx([1.2, 1.2], abs=1e-7)
    artifact = tmp_path / "draped.step"
    built.export(artifact, "step")
    actual = bd.import_step(artifact).solids()
    assert len(actual) == 4 and all(solid.is_valid for solid in actual)
    assert sum(solid.volume for solid in actual) * 1530e-9 == pytest.approx(report["mass_kg"], rel=1e-6)
    for first, second in combinations(actual, 2):
        common = first.intersect(second)
        assert not common or sum(shape.volume for shape in common.solids()) < 1e-5

    drawing = ezdxf.read(StringIO(laminate.flat_dxf(report).decode("utf-8")))
    cuts = list(drawing.modelspace().query('LWPOLYLINE[layer=="PLY_CUT"]'))
    assert len(cuts) == 4 and all(path.closed and len(path) == 32 for path in cuts)
    assert [[tag.value for tag in item.get_xdata("VIBECATIA")].count("ORTHOTROPIC_ENERGY") for item in cuts] == [1] * 4
