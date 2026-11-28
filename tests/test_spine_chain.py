import itertools
from math import cos, radians, sin

import build123d as bd
import numpy as np
import pytest
from test_blend_chain import panels, strip
from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report


def plate(spine="guide", **changes):
    data = {
        "kind": "surface_blend",
        "id": "skin",
        "first": {"source": "a"},
        "first_chain": [{"source": "b"}],
        "second": {"source": "c"},
        "second_chain": [{"source": "d"}],
        "spine": {"use": "curve", "source": spine}
        if spine == "guide"
        else {"use": spine},
    }
    return SurfaceBlend.model_validate({**data, **changes})


def test_segmented_rails_use_physical_cut_planes_and_roundtrip_their_three_patches(
    tmp_path,
):
    def line(p, q):
        return bd.Edge.make_line(p, q)

    shapes = {
        "a": line((0, 0, 0), (0, 7, 5)),
        "b": line((0, 20, 5), (0, 7, 5)),
        "c": line((10, 12, 3), (10, 0, 3)),
        "d": line((10, 12, 3), (10, 20, 9)),
        "guide": line((4, 0, 2), (4, 20, 2)),
    }
    spec = plate()
    shape = blend(shapes, spec)
    report = coupling_report(shape, spec, shapes)
    np.testing.assert_allclose(
        report["patch_ranges"], [[0, 0.35], [0.35, 0.6], [0.6, 1]], atol=1e-8
    )
    for s in report["stations"]:
        y = 20 * s["spine_ratio"]
        assert s["plane_error_mm"] < 1e-7
        np.testing.assert_allclose(
            s["section_mm"][0], [0, y, min(y * 5 / 7, 5)], atol=1e-6
        )
        np.testing.assert_allclose(
            s["section_mm"][-1], [10, y, 3 + max(0, y - 12) * 0.75], atol=1e-6
        )
    path = tmp_path / "skin.step"
    bd.export_step(shape, path)
    saved = bd.import_step(path)
    assert saved.is_valid and len(saved.faces()) == 3 and len(saved.shells()) == 1
    faces = sorted(saved.faces(), key=lambda f: f.center().Y)
    for left, right in itertools.pairwise(faces):
        assert sum(a.is_same(b) for a in left.edges() for b in right.edges()) == 1
    with pytest.raises(ValueError, match="同一切向"):
        blend(shapes, plate("first"))


def test_coplanar_supports_keep_g2_while_a_displaced_support_fails_its_normal_test():
    supports = panels()
    supports["guide"] = bd.Edge.make_line((5, 0, 1), (5, 20, 1))
    feature = strip(spine={"use": "curve", "source": "guide"})
    with pytest.raises(ValueError, match="连续性"):
        blend(supports, feature)
    for name in ("right1", "right2"):
        supports[name] = supports[name].translate((0, 0, -3))
    shell = blend(supports, feature)
    assert len(shell.faces()) == 3 and shell.area == pytest.approx(200, abs=1e-5)


@pytest.mark.parametrize("guide", ["guide", "first"])
def test_radial_sections_of_two_split_arcs_follow_the_angular_joints(guide):
    def arc(radius, z, start, end):
        return bd.Edge.make_circle(radius, bd.Plane(origin=(0, 0, z)), start, end)

    shapes = {
        "a": arc(10, 0, 0, 35),
        "b": arc(10, 0, 35, 80),
        "c": arc(20, 5, 0, 60),
        "d": arc(20, 5, 60, 80),
        "guide": arc(15, 2.5, 0, 80),
    }
    feature = plate(guide)
    shape = blend(shapes, feature)
    report = coupling_report(shape, feature, shapes)
    np.testing.assert_allclose(
        report["patch_ranges"], [[0, 35 / 80], [35 / 80, 0.75], [0.75, 1]], atol=1e-8
    )
    for s in report["stations"]:
        t = radians(80 * s["spine_ratio"])
        np.testing.assert_allclose(
            s["section_mm"][0], [10 * cos(t), 10 * sin(t), 0], atol=5e-6
        )
        np.testing.assert_allclose(
            s["section_mm"][-1], [20 * cos(t), 20 * sin(t), 5], atol=5e-6
        )
    assert shape.area == pytest.approx(15 * radians(80) * (125**0.5), rel=1e-5)
