import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from vibecatia.inspection_model import SurfaceContinuity
from vibecatia.model import SurfaceBlend, references
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_operations import continuity
from vibecatia.surface_quality import sewn_shell


def spec(**changes):
    return SurfaceBlend.model_validate(
        {
            "kind": "surface_blend",
            "id": "strip",
            "first": {"source": "a"},
            "second": {"source": "b"},
            "spine": {"use": "curve", "source": "path"},
            **changes,
        }
    )


def rails():
    return {
        "a": bd.Edge.make_bezier((0, 0, 0), (0, 10, 0), (0, 20, 8)),
        "b": bd.Edge.make_bezier((10, 0, 3), (10, 20 / 3, 3), (10, 40 / 3, 3), (10, 20, 9)),
        "path": bd.Edge.make_line((4, 0, 2), (4, 20, 2)),
    }


def test_spine_normals_cut_at_physical_positions_and_read_back_as_straight_generators(tmp_path):
    shapes = rails()
    value = spec()
    assert references(value) == ("a", "b", "path")
    patch = blend(shapes, value)
    result = coupling_report(patch, value, shapes)
    assert result["mode"] == "spine" and max(s["plane_error_mm"] for s in result["stations"]) < 1e-7
    path = tmp_path / "ruled.step"
    bd.export_step(patch, path)
    (face,) = bd.import_step(path).faces()
    s = BRepAdaptor_Surface(face.wrapped)
    assert s.UDegree() == 1 and face.is_valid
    for t in (0, 0.17, 0.42, 0.87, 1):
        p, q = np.array([0, 20 * t, 8 * t * t]), np.array([10, 20 * t, 3 + 6 * t**3])
        for u in (0, 0.37, 0.63, 1):
            assert s.Value(u, t).Coord() == pytest.approx((1 - u) * p + u * q, abs=1e-6)


def test_curved_spine_and_first_limit_as_spine_have_radial_sections(tmp_path):
    shapes = {
        key: bd.Edge.make_circle(r, bd.Plane(origin=(0, 0, z)), 0, 80)
        for key, r, z in (("a", 9, 0), ("b", 14, 3), ("path", 11, 1))
    }
    for choice in ({"use": "curve", "source": "path"}, {"use": "first"}, {"use": "second"}):
        value = spec(spine=choice)
        patch = blend(shapes, value)
        path = tmp_path / (choice["use"] + ".step")
        bd.export_step(patch, path)
        (face,) = bd.import_step(path).faces()
        s = BRepAdaptor_Surface(face.wrapped)
        for t in (0.17, 0.42, 0.87):
            angle = np.deg2rad(80 * t)
            for u in (0, 0.3, 1):
                r = 9 + 5 * u
                assert s.Value(u, t).Coord() == pytest.approx(
                    [r * np.cos(angle), r * np.sin(angle), 3 * u], abs=1e-5
                )


def test_ambiguous_incomplete_and_conflicting_laws_are_diagnosed():
    with pytest.raises(ValueError, match="单一配对"):
        spec(coupling_points=[{"first": 0.4, "second": 0.5}])
    with pytest.raises(ValueError, match="未覆盖整条"):
        blend({**rails(), "path": bd.Edge.make_line((4, 1, 2), (4, 18, 2))}, spec())
    fold = bd.Edge.make_bezier((10, 0, 3), (10, 40, 4), (10, 20, 9))
    with pytest.raises(ValueError, match="2 个交点"):
        blend({**rails(), "b": fold}, spec())


def test_ruled_skin_sews_coplanar_g2_supports_and_rejects_incompatible_step(tmp_path):
    shapes = {
        "a": bd.Face.make_rect(6, 20, bd.Plane(origin=(-3, 10, 0))),
        "b": bd.Face.make_rect(6, 20, bd.Plane(origin=(13, 10, 0))),
        "path": bd.Edge.make_line((4, 0, 0), (4, 20, 0)),
    }
    value = spec(
        first={"source": "a", "side": "x_max", "continuity": "g2"},
        second={"source": "b", "side": "x_min", "continuity": "g2"},
    )
    patch = blend(shapes, value)
    for side in ("a", "b"):
        assert (
            continuity(
                {**shapes, "strip": patch},
                SurfaceContinuity(first=side, second="strip", curvature_tolerance=0.001),
            )["status"]
            == "g2"
        )
    joined = sewn_shell([shapes["a"], patch, shapes["b"]], 0.001)
    path = tmp_path / "sewn.step"
    bd.export_step(joined, path)
    loaded = bd.import_step(path)
    assert len(loaded.shells()) == 1 and len(loaded.faces()) == 3 and loaded.area == pytest.approx(440)
    with pytest.raises(ValueError, match="边界连续性"):
        blend({**shapes, "b": shapes["b"].translate((0, 0, 3))}, value)
