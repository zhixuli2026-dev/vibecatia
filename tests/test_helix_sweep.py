from math import hypot, pi

import build123d as bd
import pytest

from vibecatia.geometry import rebuild
from vibecatia.model import Document


@pytest.mark.parametrize("pitch,middle", [(5, 1.6), (7.5, .8)])
def test_helix_drives_variable_width_ribbon_and_three_step_sections(tmp_path, pitch, middle):
    features = [
        {"kind": "curve", "id": "path", "curve_type": "helix", "helix": {"radius": 10, "pitch": {"parameter": "pitch"}, "turns": 4}},
        {"kind": "curve", "id": "profile", "points": [[8, 0, 0], [12, 0, 0]]},
        {"kind": "surface_sweep", "id": "ribbon", "curve": "profile", "path": "path", "frame": "frenet",
         "scale_stations": [{"fraction": 0, "scale": 1}, {"fraction": .5, "scale": middle}, {"fraction": 1, "scale": .75}]},
    ]
    item = rebuild(Document(features=features, outputs=["ribbon"], parameters={"pitch": pitch}))
    path = item.features["path"]
    assert path.length == pytest.approx(4 * hypot(20 * pi, pitch), rel=2e-7)
    assert tuple(path.position_at(0)) == pytest.approx((10, 0, 0), abs=1e-6)
    assert tuple(path.position_at(1)) == pytest.approx((10, 0, pitch * 4), abs=1e-6)
    filename = tmp_path / "ribbon.step"
    bd.export_step(item.shape, filename)
    ribbon = bd.import_step(filename)
    for fraction, width in [(0, 4.), (.5, 4 * middle), (1., 3.)]:
        plane = bd.Plane.XY.offset(4 * pitch * fraction)
        cross = bd.section(ribbon, section_by=plane)
        edges = [edge for edge in cross.edges() if edge.length > 1e-5]
        assert sum(edge.length for edge in edges) == pytest.approx(width, abs=.004)
        samples = [edge.position_at(t) for edge in edges for t in (0, 1)]
        assert min(p.X for p in samples) == pytest.approx(10 - width / 2, abs=.004)
        assert max(p.X for p in samples) == pytest.approx(10 + width / 2, abs=.004)
