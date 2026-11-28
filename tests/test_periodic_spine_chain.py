import itertools
from math import atan2, cos, pi, radians, sin, sqrt

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import quad
from scipy.optimize import brentq
from test_closed_blend_chain import duct
from test_closed_spine import ring_spec, rings
from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_quality import sewn_shell


def rim(angle, upper):
    c, s = cos(angle), sin(angle)
    radius = c + sqrt(144 - s * s) if upper else 10
    return [radius * c, radius * s, 12 if upper else 4]


def segmented_collar(angle=90, source="path"):
    shapes, old = duct()
    shapes["path"] = bd.Edge.make_circle(11, bd.Plane(origin=(0, 0, 8)))
    data = old.model_dump()
    for b in [
        data["first"],
        data["second"],
        *data["first_chain"],
        *data["second_chain"],
    ]:
        b["continuity"] = "g0"
    data["closing_points"] = {
        "first": rim(radians(angle), False),
        "second": rim(radians(angle), True),
    }
    data["spine"] = (
        {"use": "curve", "source": source} if source == "path" else {"use": source}
    )
    return shapes, SurfaceBlend.model_validate(data)


@pytest.mark.parametrize("use", ["path", "first"])
def test_eccentric_closed_chains_follow_selected_ray_and_share_each_step_joint(
    tmp_path, use
):
    shapes, feature = segmented_collar(source=use)
    shell = blend(shapes, feature)
    report = coupling_report(shell, feature, shapes)
    assert report["periodic"] and len(report["patch_ranges"]) == 5
    top_joint = radians(145)
    top_angle = atan2(12 * sin(top_joint), 1 + 12 * cos(top_joint))
    expected = sorted(
        [
            0.0,
            1.0,
            *((a / 360 - 0.25) % 1 for a in (0, 110, 230)),
            (top_angle / (2 * pi) - 0.25) % 1,
        ]
    )
    np.testing.assert_allclose(
        report["patch_ranges"], list(itertools.pairwise(expected)), atol=1e-8
    )
    assert max(s["plane_error_mm"] for s in report["stations"]) <= 0.001
    path = tmp_path / "segmented-ruled-collar.step"
    bd.export_step(shell, path)
    saved = bd.import_step(path)
    assert saved.is_valid and len(saved.shells()) == 1
    faces = sorted(
        saved.faces(), key=lambda f: BRepAdaptor_Surface(f.wrapped).FirstVParameter()
    )
    assert len(faces) == 5
    for face, following in zip(faces, faces[1:] + faces[:1]):
        assert sum(a.is_same(b) for a in face.edges() for b in following.edges()) == 1
        geom = BRepAdaptor_Surface(face.wrapped)
        assert geom.UDegree() == 1
        for t in np.linspace(geom.FirstVParameter(), geom.LastVParameter(), 9):
            a, b = (
                np.asarray(rim(pi / 2 + 2 * pi * t, upper)) for upper in (False, True)
            )
            for u in (0, 0.32, 1):
                np.testing.assert_allclose(
                    geom.Value(u, t).Coord(), (1 - u) * a + u * b, atol=0.001, rtol=0
                )
    all_faces = [s for name, s in shapes.items() if name != "path"] + list(
        shell.faces()
    )
    assert len(sewn_shell(all_faces, 0.001).faces()) == 10


def test_start_on_joint_or_inside_a_reversed_single_rim_and_wrong_branch():
    shapes, feature = segmented_collar(0)
    shapes["upper"] = bd.Edge.make_circle(12, bd.Plane(origin=(1, 0, 12))).reversed()
    data = feature.model_dump()
    data.update(second={"source": "upper"}, second_chain=[], reverse_second=True)
    value = SurfaceBlend.model_validate(data)
    assert len(blend(shapes, value).faces()) == 3
    data["closing_points"] = {"first": rim(pi / 3, False), "second": rim(pi / 3, True)}
    moved = SurfaceBlend.model_validate(data)
    report = coupling_report(blend(shapes, moved), moved, shapes)
    assert len(report["patch_ranges"]) == 4
    assert report["stations"][0]["section_mm"][-1] == pytest.approx(rim(pi / 3, True))
    data["closing_points"]["second"] = rim(pi, True)
    with pytest.raises(ValueError, match="同一截面|同.*法平面"):
        blend(shapes, SurfaceBlend.model_validate(data))
    data["closing_points"]["second"] = rim(4 * pi / 3, True)
    with pytest.raises(ValueError, match="奇点|自交|重叠|无效|无法|交点顺序"):
        blend(shapes, SurfaceBlend.model_validate(data))


def test_split_matched_cylinders_keep_g2_and_no_seam_is_required():
    shapes, feature = duct()
    for i, (a, b) in enumerate([(0, 145), (145, 360)]):
        arc = bd.Edge.make_circle(10, bd.Plane(origin=(0, 0, 12)), a, b)
        shapes["upper" + str(i)] = bd.Face.extrude(arc, bd.Vector(0, 0, 4))
    data = feature.model_dump()
    data.update(spine={"use": "second"}, closing_points=None)
    value = SurfaceBlend.model_validate(data)
    bridge = blend(shapes, value)
    assert bridge.area == pytest.approx(2 * pi * 10 * 8, rel=3e-5)
    assert len(sewn_shell([*shapes.values(), *bridge.faces()], 0.001).shells()) == 1


def test_mixed_open_closed_rails_and_the_last_guide_corner_are_rejected():
    shapes, feature = segmented_collar()
    data = feature.model_dump()
    data["second_chain"] = []
    with pytest.raises(ValueError, match="开闭状态"):
        blend(shapes, SurfaceBlend.model_validate(data))
    shapes["path"] = bd.Edge.make_bezier((0, 0, 8), (3, 0, 8), (0, 3, 8), (0, 0, 8))
    with pytest.raises(ValueError, match="同一切向"):
        blend(shapes, feature)


@pytest.mark.parametrize("anchor", ["first", "second"])
def test_picked_seam_aligns_only_the_other_side(anchor):
    shapes, feature = segmented_collar()
    angles = [pi / 2, pi / 2 + 0.15]
    clicks = [rim(t, upper) for upper, t in enumerate(angles)]
    data = feature.model_dump()
    data["closing_points"] = {"first": clicks[0], "second": clicks[1]}
    with pytest.raises(ValueError, match="同一截面"):
        blend(shapes, SurfaceBlend.model_validate(data))
    data["closing_points"]["plane_anchor"] = anchor
    value = SurfaceBlend.model_validate(data)
    report = coupling_report(blend(shapes, value), value, shapes)
    t = angles[0 if anchor == "first" else 1]
    ends = [rim(t, False), rim(t, True)]
    section = report["stations"][0]["section_mm"]
    np.testing.assert_allclose([section[0], section[-1]], ends, atol=0.001)
    assert report["seam_offsets_mm"] == pytest.approx(
        np.linalg.norm(np.subtract(clicks, ends), axis=1), abs=0.001
    )
    other = "second" if anchor == "first" else "first"
    data["closing_points"][other][2] += 0.1
    with pytest.raises(ValueError, match="边链|支撑边|起缝点"):
        blend(shapes, SurfaceBlend.model_validate(data))


def test_single_ring_anchor_reports_click_distance_and_rejects_equal_branches():
    shapes = rings()
    points = {"first": [0, 8, 0], "second": [2, 15, 5], "plane_anchor": "first"}
    value = ring_spec(closing_points=points)
    report = coupling_report(blend(shapes, value), value, shapes)
    actual = [0, sqrt(221), 5]
    assert report["stations"][0]["section_mm"][-1] == pytest.approx(actual, abs=0.001)
    assert report["seam_offsets_mm"] == pytest.approx(
        [0, np.linalg.norm(np.subtract(points["second"], actual))], abs=0.001
    )
    with pytest.raises(ValueError, match="等距"):
        blend(shapes, ring_spec(closing_points={**points, "second": [17, 0, 5]}))


def test_wavy_spine_between_segmented_rims_matches_independent_circle_intersections(
    tmp_path,
):
    shapes, feature = segmented_collar()
    guide = bd.Edge.make_spline(
        [
            bd.Vector(11 * cos(t), 11 * sin(t), 8 + 0.6 * sin(2 * t))
            for t in np.linspace(0, 2 * pi, 12, endpoint=False)
        ],
        periodic=True,
    )
    shapes["path"] = guide
    feature = feature.model_copy(update={"closing_points": None})
    shell = blend(shapes, feature)
    path = tmp_path / "wavy-segmented.step"
    bd.export_step(shell, path)
    saved = bd.import_step(path)
    assert saved.is_valid and len(saved.shells()) == 1
    patches = [BRepAdaptor_Surface(f.wrapped) for f in saved.faces()]
    assert len(patches) >= 4
    curve = guide.geom_adaptor()
    lo, hi = curve.FirstParameter(), curve.LastParameter()

    def frame(u):
        point, derivative = gp_Pnt(), gp_Vec()
        curve.D1(u, point, derivative)
        return np.asarray(point.Coord()), np.asarray(derivative.Coord())

    def length(u):
        return quad(lambda x: np.linalg.norm(frame(x)[1]), lo, u, epsabs=1e-8)[0]

    total = length(hi)
    for t in (0.073, 0.264, 0.381, 0.537, 0.77, 0.943):
        point, normal = frame(
            brentq(lambda u, fraction=t: length(u) - total * fraction, lo, hi)
        )
        (patch,) = [p for p in patches if p.FirstVParameter() < t < p.LastVParameter()]
        phase = atan2(normal[1], normal[0])
        ends = []
        for cx, radius, z in [(0, 10, 4), (1, 12, 12)]:
            rhs = (point @ normal - cx * normal[0] - z * normal[2]) / (
                radius * np.linalg.norm(normal[:2])
            )
            roots = [phase + sign * np.arccos(rhs) for sign in (-1, 1)]
            solutions = [
                np.array([cx + radius * cos(v), radius * sin(v), z]) for v in roots
            ]
            ends.append(min(solutions, key=lambda p: np.linalg.norm(p - point)))
        for u in (0, 0.41, 1):
            assert patch.Value(u, t).Coord() == pytest.approx(
                (1 - u) * ends[0] + u * ends[1], abs=0.001
            )
