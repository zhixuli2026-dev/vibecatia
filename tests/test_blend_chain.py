import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from vibecatia.model import SurfaceBlend, references
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_quality import sewn_shell
from vibecatia.inspection_model import SurfaceContinuity
from vibecatia.surface_operations import continuity


def panels():
    def panel(x, y0, y1, z):
        return bd.Face.make_rect(8, y1 - y0, bd.Plane(origin=(x, (y0 + y1) / 2, z)))

    return {
        "left1": panel(-4, 0, 7, 0),
        "left2": panel(-4, 7, 20, 0),
        "right1": panel(14, 0, 12, 3),
        "right2": panel(14, 12, 20, 3),
    }


def boundary(name):
    return {"source": name, "side": "x_max" if "left" in name else "x_min", "continuity": "g2"}


def strip(**changes):
    return SurfaceBlend.model_validate(
        {
            "kind": "surface_blend",
            "id": "strip",
            "first": boundary("left1"),
            "first_chain": [boundary("left2")],
            "second": boundary("right1"),
            "second_chain": [boundary("right2")],
            **changes,
        }
    )


def test_unaligned_panel_junctions_are_shared_and_reimport_as_exact_segments(tmp_path):
    shapes = panels()
    feature = strip()
    assert set(references(feature)) == set(shapes)
    patch = blend(shapes, feature)
    assert patch.is_valid and len(patch.faces()) == 3
    report = coupling_report(patch, feature, shapes)
    np.testing.assert_allclose(report["patch_ranges"], [[0, 0.35], [0.35, 0.6], [0.6, 1]], atol=1e-8)
    stitched = sewn_shell([*shapes.values(), *patch.faces()], 0.001)
    cadfile = tmp_path / "panelchain.step"
    bd.export_step(stitched, cadfile)
    obj = bd.import_step(cadfile)
    assert obj.is_valid and len(obj.shells()) == 1 and len(obj.faces()) == 7
    bridges = [f for f in obj.faces() if f.geom_type == bd.GeomType.BSPLINE]
    assert len(bridges) == 3
    for face in bridges:
        surface = BRepAdaptor_Surface(face.wrapped)
        for v in (surface.FirstVParameter(), surface.LastVParameter()):
            for u, x, z in ((0, 0, 0), (1, 10, 3)):
                assert surface.Value(u, v).Coord() == pytest.approx((x, 20 * v, z), abs=1e-6)
    ordered = sorted(bridges, key=lambda f: f.center().Y)
    for a, b in zip(ordered, ordered[1:]):
        assert sum(e.is_same(other) for e in a.edges() for other in b.edges()) == 1


def test_global_arc_pairing_handles_reversed_segment_order_without_reset_at_joints():
    value = strip(
        second=boundary("right2"),
        second_chain=[boundary("right1")],
        coupling_points=[{"first": 0.35, "second": 0.6}, {"first": 0.7, "second": 0.78}],
        first_law={"kind": "linear", "end": 1.3},
    )
    shapes = panels()
    patch = blend(shapes, value)
    report = coupling_report(patch, value, shapes)
    assert len(patch.faces()) == 2
    sample = next(s for s in report["stations"] if abs(s["first_ratio"] - 0.7) < 1e-8)
    assert sample["section_mm"][0] == pytest.approx([0, 14, 0], abs=1e-5)
    assert sample["section_mm"][-1] == pytest.approx([10, 15.6, 3], abs=1e-5)
    assert sample["end_derivatives_mm"][0] == pytest.approx(12.1, abs=1e-5)


def test_missing_duplicate_and_distant_segments_diagnose_the_side():
    with pytest.raises(ValueError, match="重复边"):
        blend(panels(), strip(first_chain=[boundary("left1")]))
    shapes = panels()
    shapes["left2"] = shapes["left2"].translate((0, 1, 0))
    with pytest.raises(ValueError, match="left1 与 left2"):
        blend(shapes, strip())


def test_one_composite_rail_sorts_reversed_geometry_and_rejects_return_to_an_earlier_joint():
    points = [(0, 0, 0), (0, 4, 0), (0, 11, 0), (0, 20, 0)]
    shapes = {
        name: bd.Edge.make_line(p, q)
        for name, p, q in (
            ("one", points[0], points[1]),
            ("two", points[2], points[1]),
            ("three", points[2], points[3]),
            ("other", (10, 20, 0), (10, 0, 0)),
        )
    }
    value = strip(
        first={"source": "one"},
        first_chain=[{"source": "two"}, {"source": "three"}],
        second={"source": "other"},
        second_chain=[],
    )
    shape = blend(shapes, value)
    report = coupling_report(shape, value, shapes)
    np.testing.assert_allclose(report["patch_ranges"], [[0, 0.2], [0.2, 0.55], [0.55, 1]], atol=1e-8)
    assert shape.area == pytest.approx(200, abs=1e-6)
    shapes["loop"] = bd.Edge.make_line(points[3], points[1])
    data = value.model_dump()
    data["first_chain"].append({"source": "loop"})
    with pytest.raises(ValueError, match="返回先前的接头"):
        blend(shapes, SurfaceBlend.model_validate(data))


def test_curved_cylindrical_panels_have_g2_at_all_four_trimmed_supports(tmp_path):
    shapes = {}
    for side, r, z, knots in (("left", 10, 0, (0, 35, 80)), ("right", 12, 12, (0, 60, 80))):
        for i, (start, end) in enumerate(zip(knots, knots[1:]), 1):
            arc = bd.Edge.make_circle(r, bd.Plane(origin=(0, 0, z)), start, end)
            shapes[side + str(i)] = bd.Face.extrude(arc, bd.Vector(0, 0, 4))

    def rim(name):
        return {"source": name, "side": "z_max" if name.startswith("left") else "z_min", "continuity": "g2"}

    value = strip(
        first=rim("left1"), first_chain=[rim("left2")], second=rim("right1"), second_chain=[rim("right2")]
    )
    patch = blend(shapes, value)
    for source in shapes:
        result = continuity(
            {**shapes, "strip": patch},
            SurfaceContinuity(first=source, second="strip", curvature_tolerance=0.001),
        )
        assert result["status"] == "g2"
    sewn = sewn_shell([*shapes.values(), *patch.faces()], 0.001)
    out = tmp_path / "bent-duct.step"
    bd.export_step(sewn, out)
    assembly = bd.import_step(out)
    assert assembly.is_valid and len(assembly.shells()) == 1 and len(assembly.faces()) == 7
    for face in assembly.faces():
        if face.geom_type != bd.GeomType.BSPLINE:
            continue
        surface = BRepAdaptor_Surface(face.wrapped)
        t = (surface.FirstVParameter() + surface.LastVParameter()) / 2
        angle = np.deg2rad(80 * t)
        for u, r, z in ((0, 10, 4), (1, 12, 12)):
            assert surface.Value(u, t).Coord() == pytest.approx(
                (r * np.cos(angle), r * np.sin(angle), z), abs=0.001
            )
