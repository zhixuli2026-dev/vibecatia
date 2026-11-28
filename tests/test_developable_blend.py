from math import comb, cos, radians, sin, sqrt

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec
from vibecatia.developable_quality import gaussian_bound
from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_parameters import tensor_face


def feature(**options):
    return SurfaceBlend.model_validate(
        {
            "kind": "surface_blend",
            "id": "sheet",
            "first": {"source": "low"},
            "second": {"source": "high"},
            "developable": options,
        }
    )


def bezier(power):
    degree = len(power) - 1
    poles = [
        sum(np.array(power[k]) * comb(i, k) / comb(degree, k) for k in range(i + 1))
        for i in range(degree + 1)
    ]
    return bd.Edge.make_bezier(*(bd.Vector(*p) for p in poles))


def test_nonuniform_parabolic_cylinder_pairs_equal_xy_and_preserves_straight_generators(
    tmp_path,
):
    # The upper rail advances as f(t)=10t+10t² and has a variable height.
    a = bezier([[0, 0, 0], [20, 0, 0], [0, 12, 0]])
    b = bezier([[0, 0, 6], [10, 0, 2], [10, 3, 0], [0, 6, 0], [0, 3, 0]])
    shapes = {"low": a, "high": b}
    value = feature(max_gaussian_per_mm2=1e-9)
    result = blend(shapes, value)
    report = coupling_report(result, value, shapes)
    assert report["gaussian_bound_per_mm2"] <= 1e-9
    path = tmp_path / "rolling-template.step"
    assert bd.export_step(result, path)
    (face,) = bd.import_step(path).faces()
    surf = BRepAdaptor_Surface(face.wrapped)
    assert surf.UDegree() == 1
    for v in np.linspace(0, 1, 23):
        t = (sqrt(1 + 8 * v) - 1) / 2
        for u in (0.13, 0.47, 0.82):
            p = gp_Pnt()
            du, dv, duu, dvv, duv = (gp_Vec() for _ in range(5))
            surf.D2(u, v, p, du, dv, duu, dvv, duv)
            assert p.Coord() == pytest.approx(
                (20 * v, 12 * v * v, u * (6 + 2 * t)), abs=0.001
            )
            normal = du.Crossed(dv).Normalized()
            K = (duu.Dot(normal) * dvv.Dot(normal) - duv.Dot(normal) ** 2) / du.Crossed(
                dv
            ).SquareMagnitude()
            assert abs(K) <= report["gaussian_bound_per_mm2"] + 1e-17
    assert report["stations"][2]["first_ratio"] != pytest.approx(
        report["stations"][2]["second_ratio"], abs=0.001
    )


def test_free_ends_trim_different_arcs_to_the_same_frustum_sector(tmp_path):
    def arc(r, z, low, high):
        return bd.Edge.make_circle(r, bd.Plane(origin=(0, 0, z)), low, high)

    shapes = {"low": arc(8, 0, 0, 80), "high": arc(15, 12, 20, 105)}
    with pytest.raises(ValueError, match="固定端部"):
        blend(shapes, feature())
    value = feature(start="free_first", end="free_second", max_gaussian_per_mm2=1e-10)
    result = blend(shapes, value)
    stations = coupling_report(result, value, shapes)["stations"]
    assert stations[0]["first_ratio"] == pytest.approx(0.25, abs=1e-7)
    assert stations[-1]["second_ratio"] == pytest.approx(60 / 85, abs=1e-7)
    file = tmp_path / "trimmed-sector.step"
    assert bd.export_step(result, file)
    (face,) = bd.import_step(file).faces()
    assert face.is_valid and face.area == pytest.approx(
        radians(60) * (8 + 15) * sqrt(7**2 + 12**2) / 2, rel=1e-5
    )
    surface = BRepAdaptor_Surface(face.wrapped)
    for v in np.linspace(0.0, 1.0, 13):
        angle = radians(20 + 60 * v)
        for u in (0, 0.3, 1):
            r = 8 + 7 * u
            assert surface.Value(u, v).Coord() == pytest.approx(
                (r * cos(angle), r * sin(angle), 12 * u), abs=0.0001
            )


def test_curvature_bound_detects_a_warped_ruled_face_and_a_collapsed_generator():
    knots = ((0.0, 1.0), (2, 2), 1)
    twist = tensor_face(
        np.array([[[0, 0, 0], [0, 1, 0]], [[1, 0, 0], [1, 1, 1]]]), knots, knots
    )
    # z = xy has maximum |K| = 1 at (0,0).
    assert gaussian_bound(twist, 2) >= 1
    with pytest.raises(ValueError, match="高斯曲率"):
        gaussian_bound(twist, 0.99)
    folded = tensor_face(
        np.array([[[0, 0, 0], [0, 1, 0]], [[1, 1, 0], [1, 0, 0]]]), knots, knots
    )
    with pytest.raises(ValueError, match="退化"):
        gaussian_bound(folded, 1e-7)


def test_broad_open_cone_excludes_the_antipodal_singular_branch():
    shapes = {
        "low": bd.Edge.make_circle(8, bd.Plane.XY, 0, 300),
        "high": bd.Edge.make_circle(15, bd.Plane(origin=(0, 0, 12)), 0, 300),
    }
    value = feature(max_gaussian_per_mm2=1e-10)
    face = blend(shapes, value)
    assert face.is_valid and face.area == pytest.approx(
        radians(300) * 23 * sqrt(193) / 2, rel=1e-5
    )
    for sample in coupling_report(face, value, shapes)["stations"]:
        assert sample["first_ratio"] == pytest.approx(sample["second_ratio"], abs=1e-6)
    shapes["low"] = bd.Edge.make_circle(8)
    with pytest.raises(ValueError, match="开放边界"):
        blend(shapes, value)


def test_developable_plane_with_g2_supports_sews_without_a_gap(tmp_path):
    from vibecatia.surface_quality import sewn_shell

    supports = {
        "low": bd.Face.make_rect(4, 20, bd.Plane(origin=(-2, 0, 0))),
        "high": bd.Face.make_rect(6, 20, bd.Plane(origin=(13, 0, 0))),
    }
    value = SurfaceBlend.model_validate(
        {
            "kind": "surface_blend",
            "id": "skin",
            "first": {"source": "low", "side": "x_max", "continuity": "g2"},
            "second": {"source": "high", "side": "x_min", "continuity": "g2"},
            "developable": {},
        }
    )
    sheet = blend(supports, value)
    file = tmp_path / "flat-g2.step"
    assert bd.export_step(sewn_shell([*supports.values(), sheet], 0.001), file)
    read = bd.import_step(file)
    assert (
        read.is_valid
        and len(read.shells()) == 1
        and len(read.faces()) == 3
        and read.area == pytest.approx(400)
    )
