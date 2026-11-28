import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import quad
from scipy.optimize import brentq

from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_quality import sewn_shell
from vibecatia.surface_operations import continuity
from vibecatia.inspection_model import SurfaceContinuity


def rings():
    return {
        "lower": bd.Edge.make_circle(8),
        "upper": bd.Edge.make_circle(15, bd.Plane(origin=(2, 0, 5))).reversed(),
        "path": bd.Edge.make_circle(11, bd.Plane(origin=(0, 0, 2))),
    }


def ring_spec(**changes):
    return SurfaceBlend.model_validate(
        {
            "kind": "surface_blend",
            "id": "duct",
            "first": {"source": "lower"},
            "second": {"source": "upper"},
            "spine": {"use": "curve", "source": "path"},
            **changes,
        }
    )


def test_one_revolution_of_eccentric_rims_selects_positive_ray_and_survives_step(tmp_path):
    shapes = rings()
    top_y = np.sqrt(15**2 - 2**2)
    feature = ring_spec(closing_points={"first": [0, 8, 0], "second": [0, top_y, 5]})
    face = blend(shapes, feature)
    report = coupling_report(face, feature, shapes)
    assert report["periodic"] and [s["spine_ratio"] for s in report["stations"]] == [0, 0.25, 0.5, 0.75]
    assert report["stations"][0]["spine_point_mm"] == pytest.approx([0, 11, 2], abs=1e-8)
    path = tmp_path / "cyclic-ruled.step"
    bd.export_step(face, path)
    (saved,) = bd.import_step(path).faces()
    cad = BRepAdaptor_Surface(saved.wrapped)
    assert saved.is_valid and cad.IsVPeriodic() and cad.UDegree() == 1
    for t in (0, 0.063, 0.19, 0.41, 0.62, 0.81, 0.999):
        theta = np.pi / 2 + 2 * np.pi * t
        direction = np.array([np.cos(theta), np.sin(theta), 0.0])
        # Intersect a ray from the spine centre with the shifted upper circle.
        outer = 2 * np.cos(theta) + np.sqrt(15**2 - (2 * np.sin(theta)) ** 2)
        a = 8 * direction
        b = outer * direction + [0, 0, 5]
        for u in (0, 0.31, 1):
            assert cad.Value(u, t).Coord() == pytest.approx((1 - u) * a + u * b, abs=0.001)


def test_first_limit_spine_and_reverse_constraint():
    shapes = rings()
    feature = ring_spec(spine={"use": "first"}, reverse_second=True)
    assert coupling_report(blend(shapes, feature), feature, shapes)["stations"][0]["section_mm"][
        0
    ] == pytest.approx((8, 0, 0))
    with pytest.raises(ValueError, match="交点顺序冲突"):
        blend(shapes, feature.model_copy(update={"reverse_second": False}))


def test_nonplanar_spline_guide_matches_analytic_circle_plane_intersections(tmp_path):
    angles = np.linspace(0, 2 * np.pi, 12, endpoint=False)
    guide = bd.Edge.make_spline(
        [bd.Vector(11 * np.cos(t), 11 * np.sin(t), 2 + 0.8 * np.sin(2 * t)) for t in angles], periodic=True
    )
    shapes = {
        "lower": bd.Edge.make_circle(8),
        "upper": bd.Edge.make_circle(14).translate((0, 0, 5)),
        "path": guide,
    }
    face = blend(shapes, ring_spec())
    path = tmp_path / "wavy-guide.step"
    bd.export_step(face, path)
    (saved,) = bd.import_step(path).faces()
    surface = BRepAdaptor_Surface(saved.wrapped)
    curve = guide.geom_adaptor()
    lo, hi = curve.FirstParameter(), curve.LastParameter()

    def frame(u):
        point, derivative = gp_Pnt(), gp_Vec()
        curve.D1(u, point, derivative)
        return np.asarray(point.Coord()), np.asarray(derivative.Coord())

    def length(u):
        return quad(lambda x: np.linalg.norm(frame(x)[1]), lo, u, epsabs=1e-8)[0]

    total = length(hi)
    for fraction in (0.11, 0.29, 0.53, 0.78):
        point, normal = frame(brentq(lambda u: length(u) - fraction * total, lo, hi))
        phase = np.arctan2(normal[1], normal[0])
        for side, (radius, z) in enumerate(((8, 0), (14, 5))):
            offset = (point @ normal - z * normal[2]) / (radius * np.linalg.norm(normal[:2]))
            roots = [phase + sign * np.arccos(offset) for sign in (-1, 1)]
            solutions = [np.array([radius * np.cos(t), radius * np.sin(t), z]) for t in roots]
            near = min(solutions, key=lambda p: np.linalg.norm(p - point))
            assert surface.Value(side, fraction).Coord() == pytest.approx(near, abs=0.001)


def test_closing_points_on_different_planes_and_branch_with_no_hits():
    with pytest.raises(ValueError, match="共同确定唯一"):
        blend(rings(), ring_spec(closing_points={"first": [0, 8, 0], "second": [17, 0, 5]}))
    shapes = rings()
    shapes["upper"] = bd.Edge.make_circle(1, bd.Plane(origin=(10, 0, 5)))
    with pytest.raises(ValueError, match="未与每条边相交"):
        blend(shapes, ring_spec())


def test_cylindrical_supported_strip_keeps_g2_at_both_rims_and_rejects_fold(tmp_path):
    shapes = {
        "lower": bd.Face.extrude(bd.Edge.make_circle(8), bd.Vector(0, 0, 5)),
        "upper": bd.Face.extrude(bd.Edge.make_circle(8), bd.Vector(0, 0, 5)).translate((0, 0, 15)),
    }
    feature = ring_spec(
        first={"source": "lower", "side": "z_max", "continuity": "g2"},
        second={"source": "upper", "side": "z_min", "continuity": "g2"},
        spine={"use": "first"},
        closing_points={"first": [0, 8, 5], "second": [0, 8, 15]},
    )
    face = blend(shapes, feature)
    for side in shapes:
        assert (
            continuity(
                {**shapes, "strip": face},
                SurfaceContinuity(first=side, second="strip", curvature_tolerance=0.001),
            )["status"]
            == "g2"
        )
    shell = sewn_shell([*shapes.values(), face], 0.001)
    out = tmp_path / "duct.step"
    bd.export_step(shell, out)
    cad = bd.import_step(out)
    assert (
        len(cad.shells()) == 1
        and len(cad.faces()) == 3
        and cad.area == pytest.approx(2 * np.pi * 8 * 20, rel=1e-5)
    )
    circles = {"lower": bd.Edge.make_circle(8), "upper": bd.Edge.make_circle(8).translate((0, 0, 5))}
    with pytest.raises(ValueError, match="奇点|精度"):
        blend(
            circles,
            ring_spec(spine={"use": "first"}, closing_points={"first": [8, 0, 0], "second": [-8, 0, 5]}),
        )
