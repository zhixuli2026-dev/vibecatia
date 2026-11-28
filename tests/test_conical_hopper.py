from math import cos, degrees, hypot, radians, sin

import build123d as bd
import ezdxf
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document
from vibecatia.sheet_metal import export_flat


def hopper(profile=None, **changes):
    return dict(
        kind="conical_hopper",
        id="hopper",
        profile=profile
        or {"kind": "dimensions", "start_radius": 20, "end_radius": 50, "height": 40},
        thickness=2,
        k_factor=0.4,
        **changes,
    )


def build(feature, *sources, parameters=None):
    return rebuild(
        Document.model_validate(
            {
                "features": [*sources, feature],
                "outputs": ["hopper"],
                "parameters": parameters or {},
            }
        )
    )


def near_vertex(shape, point):
    return (
        min(np.linalg.norm(np.asarray(tuple(v)) - point) for v in shape.vertices())
        < 2e-5
    )


@pytest.mark.parametrize(
    "start,end,height,sweep,seam,k",
    [
        (20, 50, 40, 360, 0, 0.4),
        (20, 50, 40, 360, 83, 0.5),
        (50, 20, 40, -270, None, 0.4),
        (50, 20, 40, -360, -135, 0.25),
        (30, 33, 100, 180, None, 1),
        (12, 52, 12, 285, None, 0),
    ],
)
def test_hopper_checked_in_three_exchange_files(
    start, end, height, sweep, seam, k, tmp_path
):
    settings = {"sweep_angle": sweep, "k_factor": k}
    if seam is not None:
        settings["seam_angle"] = seam
    feature = hopper(
        {
            "kind": "dimensions",
            "start_radius": start,
            "end_radius": end,
            "height": height,
        }
    )
    formed = build({**feature, **settings})
    profile = formed.flat_profiles["hopper"]
    report = profile["hopper"]
    slant = hypot(end - start, height)
    cn = height / slant
    sn = abs(end - start) / slant
    theta = radians(abs(sweep)) * sn
    small, large = (
        (min(start, end) + k * 2 * cn) / sn,
        (max(start, end) + k * 2 * cn) / sn,
    )
    area = (large + small) / 2 * slant * theta
    assert report["sector_angle_deg"] == pytest.approx(degrees(theta))
    assert report["blank_area_mm2"] == pytest.approx(area)
    path = tmp_path / "formed.step"
    formed.export(path, "step")
    body = bd.import_step(path)
    assert body.is_valid and len(body.solids()) == 1
    assert body.volume == pytest.approx(
        radians(abs(sweep)) * slant * 2 * ((start + end) / 2 + cn), abs=2e-5
    )
    cones = [
        BRepAdaptor_Surface(f.wrapped).Cone()
        for f in body.faces()
        if f.geom_type == bd.GeomType.CONE
    ]
    assert sum(abs(abs(sin(c.SemiAngle())) - sn) < 1e-6 for c in cones) >= 2
    for r, z in [(start, 0), (end, height)]:
        assert near_vertex(body, (r, 0, z))
        assert near_vertex(body, (r + 2 * cn, 0, z - 2 * (end - start) / slant))
    mid = radians(sweep * 0.37)
    normal = np.array([cn * cos(mid), cn * sin(mid), -(end - start) / slant])
    inner = np.array(
        [(start + end) / 2 * cos(mid), (start + end) / 2 * sin(mid), height / 2]
    )
    for t, inside in [(-0.01, False), (0.01, True), (1.99, True), (2.01, False)]:
        assert bool(body.solids()[0].is_inside(tuple(inner + t * normal))) == inside
    dxf = tmp_path / "pattern.dxf"
    export_flat(profile, dxf)
    doc = ezdxf.readfile(dxf)
    assert doc.units == ezdxf.units.MM
    (poly,) = doc.modelspace()
    assert poly.dxf.layer == "CUT" and poly.closed
    elems = list(poly.virtual_entities())
    assert [e.dxftype() for e in elems] == ["LINE", "ARC", "LINE", "ARC"]
    arcs = [e for e in elems if e.dxftype() == "ARC"]
    assert sorted(e.dxf.radius for e in arcs) == pytest.approx([small, large])
    for e in arcs:
        assert (e.dxf.end_angle - e.dxf.start_angle) % 360 == pytest.approx(
            degrees(theta)
        )
    for line in [elems[0], elems[2]]:
        assert line.dxf.start.distance(line.dxf.end) == pytest.approx(slant)
    for arc, r in zip(arcs, [max(start, end), min(start, end)]):
        assert radians(
            (arc.dxf.end_angle - arc.dxf.start_angle) % 360
        ) * arc.dxf.radius == pytest.approx(radians(abs(sweep)) * (r + k * 2 * cn))
    assert poly.get_xdata("VIBECATIA")[0].value == "conical_hopper"
    flat = build({**feature, **settings, "unfolded": True})
    flat.export(path, "step")
    blank = bd.import_step(path)
    assert (
        blank.is_valid
        and len(blank.solids()) == 1
        and blank.volume == pytest.approx(2 * area, abs=2e-5)
    )
    cylinders = [
        BRepAdaptor_Surface(f.wrapped).Cylinder().Radius()
        for f in blank.faces()
        if f.geom_type == bd.GeomType.CYLINDER
    ]
    assert sorted(cylinders) == pytest.approx([small, large])
    phase = radians((seam or 0) * (1 if sweep > 0 else -1))
    for r, z in [(start, 0), (end, height)]:
        assert near_vertex(blank, (r * cos(phase), r * sin(phase), z))
        assert near_vertex(
            blank,
            (
                (r + 2 * cn) * cos(phase),
                (r + 2 * cn) * sin(phase),
                z - 2 * (end - start) / slant,
            ),
        )


def rim(name, z, r, x=0):
    return {
        "kind": "sketch",
        "id": name,
        "plane": "YZ",
        "offset": z,
        "profiles": [{"kind": "circle", "diameter": r, "center": [x, 5]}],
    }


def test_two_associative_rims_and_misalignment():
    a, b = rim("inlet", 7, 40), rim("outlet", 47, {"parameter": "diameter"})
    feature = hopper({"kind": "rims", "start": "inlet", "end": "outlet"}, seam_angle=90)
    for diameter in [100, 120]:
        result = build(feature, a, b, parameters={"diameter": diameter})
        info = result.flat_profiles["hopper"]["hopper"]
        assert info["height_mm"] == pytest.approx(40)
        assert info["end_radius_mm"] == pytest.approx(diameter / 2)
        assert info["slant_mm"] == pytest.approx(hypot(40, diameter / 2 - 20))
    with pytest.raises(GeometryError, match="共轴"):
        build(feature, a, rim("outlet", 47, 100, 2))


@pytest.mark.parametrize(
    "profile,settings,msg",
    [
        (None, {}, "指定展开起缝"),
        (None, {"sweep_angle": 180, "seam_angle": 0}, "开放"),
        (None, {"sweep_angle": 370}, "360"),
        (None, {"seam_angle": 20, "k_factor": 1.1}, "K 因子"),
        (
            {"kind": "dimensions", "start_radius": 20, "end_radius": 20, "height": 40},
            {"seam_angle": 20},
            "半径相同",
        ),
        (
            {"kind": "dimensions", "start_radius": 0, "end_radius": 50, "height": 40},
            {"seam_angle": 20},
            "半径",
        ),
    ],
)
def test_invalid_hopper_has_actionable_geometry_error(profile, settings, msg):
    with pytest.raises(GeometryError, match=msg):
        build({**hopper(profile), **settings})
