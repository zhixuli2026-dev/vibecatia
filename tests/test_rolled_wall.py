from math import cos, pi, radians, sin

import build123d as bd
import ezdxf
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document, RolledWall
from vibecatia.rolled_wall import build_rolled_wall
from vibecatia.sheet_metal import export_flat


def wall(profile=None, **settings):
    return {
        "kind": "rolled_wall",
        "id": "wall",
        "width": 30,
        "thickness": 2,
        "k_factor": 0.4,
        "profile": profile
        or {"kind": "dimensions", "inner_radius": 20, "sweep_angle": 270},
        **settings,
    }


def built(feature, *sources, parameters=None):
    return rebuild(
        Document.model_validate(
            {
                "features": [*sources, feature],
                "outputs": ["wall"],
                "parameters": parameters or {},
            }
        )
    )


def check_dxf(profile, path):
    export_flat(profile, path)
    doc = ezdxf.readfile(path)
    assert doc.units == ezdxf.units.MM
    (outline,) = doc.modelspace()
    assert outline.closed and outline.dxf.layer == "CUT"
    np.testing.assert_allclose(
        list(outline.get_points("xy")),
        [
            (0, 0),
            (profile["length"], 0),
            (profile["length"], profile["width"]),
            (0, profile["width"]),
        ],
    )
    tags = outline.get_xdata("VIBECATIA")
    assert tags[0].value == "rolled_wall" and tags[2].value == pytest.approx(
        profile["roll"]["neutral_radius_mm"]
    )
    assert tuple(tags[5].value) == pytest.approx(profile["roll"]["seam_line_mm"][0])
    assert tuple(tags[6].value) == pytest.approx(profile["roll"]["seam_line_mm"][1])


@pytest.mark.parametrize("sign,reverse", [(1, False), (-1, True)])
def test_open_arc_exports_true_cylinder_sections_and_neutral_blank(
    sign, reverse, tmp_path
):
    start = radians(32)
    origin = np.array([4.0, -7.0, 3.0])
    profile = {
        "kind": "dimensions",
        "inner_radius": 20,
        "sweep_angle": sign * 270,
        "start_angle": 32,
        "center": origin.tolist(),
    }
    feature = wall(profile, reverse_width=reverse)
    folded = built(feature)
    path = tmp_path / "rolled.step"
    folded.export(path, "step")
    saved = bd.import_step(path)
    assert len(saved.solids()) == 1 and saved.is_valid
    assert saved.volume == pytest.approx(1.5 * pi * (22**2 - 20**2) * 30 / 2, abs=1e-5)
    cylinders = [f for f in saved.faces() if f.geom_type == bd.GeomType.CYLINDER]
    assert sorted(
        BRepAdaptor_Surface(f.wrapped).Cylinder().Radius() for f in cylinders
    ) == pytest.approx([20, 22])
    assert len(saved.faces()) == 6
    for angle in [start, start + sign * 1.5 * pi]:
        for rad in (20, 22):
            for z in (0, -30 if reverse else 30):
                expected = origin + [cos(angle) * rad, sin(angle) * rad, z]
                assert (
                    min(
                        np.linalg.norm(np.asarray(tuple(v)) - expected)
                        for v in saved.vertices()
                    )
                    < 1e-5
                )
    for factor in (0.4, 0.5):
        flat = built({**feature, "k_factor": factor, "unfolded": True})
        path = tmp_path / f"unrolled-{factor}.step"
        flat.export(path, "step")
        blank = bd.import_step(path)
        length = 1.5 * pi * (20 + 2 * factor)
        assert blank.volume == pytest.approx(length * 30 * 2, abs=1e-5)
        assert all(f.geom_type == bd.GeomType.PLANE for f in blank.faces())
        # Measure actual 3-D vertices projected onto the neutral tangent and the first generator.
        tangent = sign * np.array([-sin(start), cos(start), 0])
        assert np.ptp(
            [np.dot(tuple(v), tangent) for v in blank.vertices()]
        ) == pytest.approx(length, abs=1e-6)
        flat_profile = flat.flat_profiles["wall"]
        assert flat_profile["length"] == pytest.approx(length)
        check_dxf(flat_profile, tmp_path / f"roll-{factor}.dxf")
        assert built({**feature, "k_factor": factor}).shape.volume == pytest.approx(
            saved.volume, abs=1e-5
        )


@pytest.mark.parametrize("seam", [0, 90, 430])
def test_full_circle_is_one_tube_and_seam_selects_the_flat_origin(seam, tmp_path):
    circle = {
        "id": "ring",
        "kind": "sketch",
        "plane": "YZ",
        "offset": 7,
        "profiles": [
            {"kind": "circle", "diameter": {"parameter": "od"}, "center": [2, 3]}
        ],
    }
    feature = wall(
        {"kind": "edge", "source": "ring", "position": "outer"}, seam_angle=seam
    )
    normal = np.array([1.0, 0.0, 0.0])
    center = np.array([7.0, 2.0, 3.0])
    for diameter in (44, 50):
        tube = built(feature, circle, parameters={"od": diameter})
        prof = tube.flat_profiles["wall"]
        radius = diameter / 2
        assert prof["length"] == pytest.approx(2 * pi * (radius - 2 + 0.8))
        assert tube.shape.volume == pytest.approx(
            pi * (radius**2 - (radius - 2) ** 2) * 30
        )
        assert len(tube.shape.faces()) == 4
        row = prof["roll"]
        assert row["center_mm"] == pytest.approx(center) and row[
            "axis"
        ] == pytest.approx(normal)
        phase = radians(seam) * np.sign(row["sweep_deg"])
        expected = center + radius * np.array([0, cos(phase), sin(phase)])
        assert row["seam_line_mm"][0] == pytest.approx(expected, abs=1e-8)
        assert row["seam_line_mm"][1] == pytest.approx(expected + 30 * normal)
        # Original uncut rolls expose a seam edge here for downstream topology references.
        assert (
            min(
                np.linalg.norm(np.asarray(tuple(v)) - expected)
                for v in tube.shape.vertices()
            )
            < 1e-6
        )
        check_dxf(prof, tmp_path / f"sleeve-{diameter}.dxf")
        blank = built(
            {**feature, "unfolded": True}, circle, parameters={"od": diameter}
        )
        assert any(
            np.linalg.norm(np.asarray(tuple(v)) - expected) < 1e-7
            for v in blank.shape.vertices()
        )


def test_oblique_reversed_arc_keeps_its_exact_edge_and_thickness_position():
    plane = bd.Plane(origin=(3, 4, 5), x_dir=(1, 1, 0), z_dir=(1, -1, 1))
    arc = bd.Edge.make_circle(15, plane, 25, 225).reversed()
    other = bd.Edge.make_circle(9, plane, 25, 225)
    shapes = {"rim": bd.Compound([arc, other])}
    samples = [arc.geom_adaptor().Value(radians(a)).Coord() for a in (40, 70, 170)]
    feature = wall(
        {
            "kind": "edge",
            "source": {"source": "rim", "samples": samples},
            "position": "middle",
        }
    )
    solid, profile = build_rolled_wall(
        RolledWall.model_validate(feature), shapes, lambda v, *_: v
    )
    assert profile["roll"]["sweep_deg"] == pytest.approx(-200)
    assert profile["length"] == pytest.approx(radians(200) * 14.8)
    assert solid.volume == pytest.approx(radians(200) * (16**2 - 14**2) / 2 * 30)
    with pytest.raises(ValueError, match="唯一"):
        build_rolled_wall(
            RolledWall.model_validate(wall({"kind": "edge", "source": "rim"})),
            shapes,
            lambda v, *_: v,
        )


@pytest.mark.parametrize(
    "profile,settings,reason",
    [
        ({"kind": "dimensions", "inner_radius": 20, "sweep_angle": 360}, {}, "起缝"),
        (
            {"kind": "dimensions", "inner_radius": 20, "sweep_angle": 270},
            {"seam_angle": 90},
            "开放",
        ),
        ({"kind": "dimensions", "inner_radius": 20, "sweep_angle": 361}, {}, "360"),
        (
            {"kind": "dimensions", "inner_radius": 20, "sweep_angle": -270},
            {"k_factor": 1.1},
            "K 因子",
        ),
        ({"kind": "dimensions", "inner_radius": 0, "sweep_angle": 90}, {}, "内半径"),
    ],
)
def test_invalid_roll_is_rejected_before_export(profile, settings, reason):
    with pytest.raises(GeometryError, match=reason):
        built(wall(profile, **settings))


WINDOW = {
    "id": "service",
    "start_angle": -10,
    "sweep_angle": 20,
    "axial_start": 6,
    "axial_end": 14,
}


def loop_area(points):
    return (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(points, points[1:] + points[:1])
            )
        )
        / 2
    )


@pytest.mark.parametrize(
    "seam,loop_sizes", [(0, [12]), (90, [4, 4]), (-10, [8]), (10, [8])]
)
@pytest.mark.parametrize("sign,reverse", [(1, False), (-1, True)])
def test_window_material_location_survives_reseam_and_flat_step(
    seam, loop_sizes, sign, reverse, tmp_path
):
    feature = wall(
        {"kind": "dimensions", "inner_radius": 20, "sweep_angle": sign * 360},
        reverse_width=reverse,
        seam_angle=seam,
        windows=[WINDOW],
    )
    length = 2 * pi * 20.8
    area = length * 30 - radians(20) * 20.8 * 8
    formed = built(feature)
    profile = formed.flat_profiles["wall"]
    assert profile["roll"]["blank_area_mm2"] == pytest.approx(area)
    step = tmp_path / "folded.step"
    formed.export(step, "step")
    body = bd.import_step(step)
    assert body.is_valid and len(body.solids()) == 1
    assert body.volume == pytest.approx(
        (2 * pi * 30 - radians(20) * 8) * (22**2 - 20**2) / 2, abs=1e-5
    )
    # Sample both sides of each angular/axial face and measure its four through-thickness corners.
    axial_sign = -1 if reverse else 1
    for angle, z, material in [
        (0, 10, False),
        (-9.99, 10, False),
        (9.99, 10, False),
        (-10.01, 10, True),
        (10.01, 10, True),
        (0, 5.99, True),
        (0, 14.01, True),
        (180, 10, True),
    ]:
        a = radians(sign * angle)
        assert (
            bool(body.solids()[0].is_inside((21 * cos(a), 21 * sin(a), z * axial_sign)))
            == material
        )
    for angle in (-10, 10):
        a = radians(sign * angle)
        for r in (20, 22):
            for z in (6, 14):
                pt = (r * cos(a), r * sin(a), axial_sign * z)
                assert (
                    min(
                        np.linalg.norm(np.asarray(tuple(v)) - pt)
                        for v in body.vertices()
                    )
                    < 1e-5
                )
    dxf = tmp_path / "cut.dxf"
    export_flat(profile, dxf)
    polylines = list(ezdxf.readfile(dxf).modelspace())
    assert all(p.closed and p.dxf.layer == "CUT" for p in polylines)
    loops = [list(p.get_points("xy")) for p in polylines]
    assert [len(loop) for loop in loops] == loop_sizes
    assert loop_area(loops[0]) - sum(
        loop_area(loop) for loop in loops[1:]
    ) == pytest.approx(area)
    for angle in (-10, 10):
        x = radians((angle - seam) % 360) * 20.8
        if (
            min(x, length - x) < 1e-5
        ):  # exactly at a seam, the notch starts on one physical end
            continue
        for y in (6, 14):
            assert any(
                np.linalg.norm(np.asarray(v) - (x, y)) < 1e-5
                for loop in loops
                for v in loop
            )
    flat = built({**feature, "unfolded": True})
    flat.export(step, "step")
    blank = bd.import_step(step)
    assert blank.is_valid and len(blank.solids()) == 1
    assert blank.volume == pytest.approx(area * 2, abs=1e-5)
    assert all(f.geom_type == bd.GeomType.PLANE for f in blank.faces())
    phase = radians(sign * seam)
    normal, tangent = (
        np.array([cos(phase), sin(phase), 0]),
        sign * np.array([-sin(phase), cos(phase), 0]),
    )
    for loop in loops:
        for x, y in loop:
            for r in (20, 22):
                point = normal * r + tangent * x + np.array([0, 0, axial_sign * y])
                assert (
                    min(
                        np.linalg.norm(np.asarray(tuple(v)) - point)
                        for v in blank.vertices()
                    )
                    < 1e-5
                )


def test_open_arc_window_follows_profile_rotation_width_and_parameters():
    section = {
        "kind": "dimensions",
        "inner_radius": 20,
        "sweep_angle": -100,
        "start_angle": 42,
        "plane": "YZ",
        "center": [3, 4, 5],
    }
    feature = wall(
        section,
        windows=[
            dict(WINDOW, start_angle=30, sweep_angle={"parameter": "aperture"}),
            dict(WINDOW, id="second", start_angle=76, axial_start=0),
        ],
    )
    for span in (20, 30):
        part = built(feature, parameters={"aperture": {"value": span, "unit": "deg"}})
        flat = part.flat_profiles["wall"]
        assert len(flat["inner_contours"]) == 1
        assert len(flat["outline"]) == 8
        assert flat["roll"]["blank_area_mm2"] == pytest.approx(
            radians(100 * 30 - span * 8 - 20 * 14) * 20.8
        )
        # Mid-window generator lies on local +Y (42 degrees minus 42 along the arc).
        assert not part.shape.solids()[0].is_inside((13, 25, 5))


@pytest.mark.parametrize(
    "windows,reason",
    [
        ([dict(WINDOW, axial_end=32)], "板宽"),
        ([dict(WINDOW, sweep_angle=360)], "角宽"),
        ([WINDOW, dict(WINDOW, id="other", start_angle=5)], "重叠或接触"),
        ([WINDOW, dict(WINDOW, id="other", start_angle=10)], "重叠或接触"),
        ([dict(WINDOW, axial_start=0, axial_end=30, start_angle=60)], "毛坯分离"),
    ],
)
def test_invalid_window_does_not_generate_a_cutting_file(windows, reason):
    with pytest.raises(GeometryError, match=reason):
        built(
            wall(
                {"kind": "dimensions", "inner_radius": 20, "sweep_angle": 360},
                seam_angle=0,
                windows=windows,
            )
        )


def test_open_window_cannot_wrap_past_the_arc_and_identifiers_are_unique():
    with pytest.raises(GeometryError, match="开放卷壁"):
        built(wall(windows=[WINDOW]))
    with pytest.raises(ValueError, match="标识"):
        RolledWall.model_validate(wall(windows=[WINDOW, WINDOW]))
