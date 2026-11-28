from math import cos, pi, radians, sin, sqrt

import build123d as bd
import ezdxf
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document
from vibecatia.sheet_metal import export_flat


def sketch(inside=False, aux=False):
    profile = (
        {"kind": "rectangle", "width": 100, "height": 90}
        if inside
        else {"kind": "circle", "diameter": 60}
    )
    openings = [{"kind": "circle", "diameter": 60}] if inside else []
    if aux:
        openings.append(
            {"kind": "circle", "diameter": 4, "center": [40, 10] if inside else [8, 4]}
        )
    return {
        "kind": "sketch",
        "id": "outline",
        "profiles": [profile],
        "openings": openings,
    }


def built(
    inside=False,
    aux=False,
    picked=False,
    angle=90,
    leg=10,
    unfolded=False,
    sources=None,
):
    boundary = "inner" if inside else "outer"
    face = {"source": "plate", "side": "+Z"}
    if picked:
        edge = {
            "source": "plate",
            "samples": [
                [30 * cos(radians(a)), 30 * sin(radians(a)), 2] for a in [15, 70, 200]
            ],
        }
        ref = {"kind": "edge", "edge": edge}
    else:
        ref = {"kind": "face", "face": face, "boundary": boundary}
    base = [
        sketch(inside, aux),
        {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 2},
    ]
    feature = {
        "kind": "circular_flange",
        "id": "flange",
        "attachment": ref,
        "angle": angle,
        "inside_radius": 3,
        "straight_length": leg,
        "unfolded": unfolded,
    }
    return rebuild(
        Document.model_validate(
            {"features": [*(sources or base), feature], "outputs": ["flange"]}
        )
    )


@pytest.mark.parametrize(
    "inside,angle,leg",
    [
        (False, 90, 10),
        (False, 90, 15),
        (True, 90, 10),
        (True, -90, 10),
        (False, -45, 7),
        (True, 120, 5),
    ],
)
def test_real_circular_stock_pick_bend_and_volume_equivalent_cutting_file(
    inside, angle, leg, tmp_path
):
    s = -1 if inside else 1
    a = radians(abs(angle))
    added = (
        2
        * pi
        * (
            30 * (25 - 9) / 2 * a
            + s * (125 - 27) / 3 * (1 - cos(a))
            + 2 * leg * (30 + s * 4 * sin(a) + s * leg / 2 * cos(a))
        )
    )
    area = (100 * 90 - 900 * pi if inside else 900 * pi) - 4 * pi
    raw = sqrt(900 + s * added / (2 * pi))
    folded = built(inside, True, True, angle, leg)
    flat = folded.flat_profiles["flange"]
    info = flat["circular_flange"]
    assert info["side"] == ("inner" if inside else "outer")
    assert info["source_thickness_mm"] == pytest.approx(2)
    assert info["stock_radius_mm"] == pytest.approx(raw)
    assert info["blank_area_mm2"] == pytest.approx(area + added / 2)
    assert info["edge_circumference_change"] == pytest.approx(
        (30 + s * (4 * sin(a) + leg * cos(a))) / raw - 1
    )
    path = tmp_path / "formed.step"
    folded.export(path, "step")
    solid = bd.import_step(path)
    assert solid.is_valid and len(solid.solids()) == 1
    assert solid.volume == pytest.approx(2 * area + added, abs=1e-4)
    rings = [
        BRepAdaptor_Surface(f.wrapped).Torus()
        for f in solid.faces()
        if f.geom_type == bd.GeomType.TORUS
    ]
    assert sorted(r.MinorRadius() for r in rings) == pytest.approx([3, 5])
    assert [r.MajorRadius() for r in rings] == pytest.approx([30, 30])
    # Probe four points along the normal through the middle of the bent material.
    normal_dir = 1 if angle > 0 else -1
    for depth, is_metal in [(2.99, False), (3.01, True), (4.99, True), (5.01, False)]:
        radius = 30 + s * depth * sin(a / 2)
        z = (2 if angle > 0 else 0) + normal_dir * (3 - depth * cos(a / 2))
        assert bool(solid.solids()[0].is_inside((radius, 0, z))) == is_metal
    if abs(angle) == 90:
        cylinders = [
            BRepAdaptor_Surface(f.wrapped).Cylinder().Radius()
            for f in solid.faces()
            if f.geom_type == bd.GeomType.CYLINDER
        ]
        for rad in (30 + s * 3, 30 + s * 5):
            assert any(abs(r - rad) < 1e-5 for r in cylinders)
        bounds = solid.bounding_box()
        assert (bounds.max.Z if angle > 0 else bounds.min.Z) == pytest.approx(
            5 + leg if angle > 0 else -3 - leg, abs=1e-5
        )
    developed = built(inside, True, True, angle, leg, True)
    developed.export(path, "step")
    blank = bd.import_step(path)
    assert blank.is_valid and blank.volume == pytest.approx(solid.volume, abs=1e-4)
    assert blank.bounding_box().size.Z == pytest.approx(2, abs=1e-5)
    cut = tmp_path / "blank.dxf"
    export_flat(flat, cut)
    doc = ezdxf.readfile(cut)
    loops = list(doc.modelspace())
    assert doc.units == ezdxf.units.MM and len(loops) == (3 if inside else 2)
    assert all(loop.closed and loop.dxf.layer == "CUT" for loop in loops)
    arcs = [
        e for loop in loops for e in loop.virtual_entities() if e.dxftype() == "ARC"
    ]
    assert sorted(e.dxf.radius for e in arcs) == pytest.approx(sorted([raw, raw, 2, 2]))
    for e in arcs:
        assert (e.dxf.end_angle - e.dxf.start_angle) % 360 == pytest.approx(180)
    assert loops[0].get_xdata("VIBECATIA")[1].value == "constant_thickness_volume"


def test_failures_and_single_rim_face_shortcut():
    assert built().shape.is_valid and built(True).shape.is_valid
    with pytest.raises(GeometryError, match="不唯一"):
        built(True, True)
    with pytest.raises(GeometryError, match="角度"):
        built(angle=180)
    with pytest.raises(GeometryError, match="孔口材料不足"):
        built(True, leg=100)
