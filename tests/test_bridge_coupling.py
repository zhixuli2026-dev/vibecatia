import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import quad
from scipy.optimize import brentq
from vibecatia.inspection_model import SurfaceContinuity
from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend
from vibecatia.surface_operations import continuity
from vibecatia.surface_quality import sewn_shell


def bridge_spec():
    return {
        "kind": "surface_blend",
        "id": "transition",
        "first": {"source": "left", "side": "x_max", "continuity": "g2"},
        "second": {"source": "right", "side": "x_min", "continuity": "g2"},
        "tension_first": 0.65,
        "first_law": {"kind": "linear", "end": 1.2},
        "tension_second": 1.1,
        "second_law": {"kind": "smoothstep", "end": 0.75},
        "coupling_points": [
            {"first": 0.28, "second": 0.40},
            {"first": 0.70, "second": 0.62},
        ],
    }


def test_two_stations_and_variable_tensions_survive_step_and_sewing(tmp_path):
    supports = {
        "left": bd.Face.make_rect(10, 20, bd.Plane(origin=(-5, 10, 0))),
        "right": bd.Face.make_rect(10, 20, bd.Plane(origin=(15, 10, 3))),
    }
    spec = SurfaceBlend.model_validate(bridge_spec())
    patch = blend(supports, spec)
    joined = sewn_shell([*supports.values(), patch], 1e-5)
    assert len(joined.shells()) == 1 and len(joined.faces()) == 3
    for key in supports:
        report = continuity(
            {**supports, "transition": patch},
            SurfaceContinuity(
                first=key, second="transition", curvature_tolerance=0.001
            ),
        )
        assert report["status"] == "g2"
    path = tmp_path / "coupled.step"
    bd.export_step(joined, path)
    loaded = bd.import_step(path)
    assert len(loaded.shells()) == 1 and len(loaded.faces()) == 3
    (face,) = [f for f in loaded.faces() if f.geom_type == bd.GeomType.BSPLINE]
    surface = BRepAdaptor_Surface(face.wrapped)
    for u in (0.0, 1.0):
        endpoints = [surface.Value(u, v).Y() for v in (0.0, 1.0)]
        for source, target in ((0.0, 0.0), (0.28, 0.4), (0.7, 0.62), (1.0, 1.0)):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            surface.D1(u, source, p, du, dv)
            t = target if u else source
            assert p.Y() == pytest.approx(
                endpoints[0] * (1 - t) + endpoints[1] * t, abs=1e-7
            )
            tension = (
                1.1 - (1.1 - 0.75) * t**2 * (3 - 2 * t)
                if u
                else 0.65 + (1.2 - 0.65) * t
            )
            assert np.linalg.norm(du.Coord()) == pytest.approx(10 * tension, abs=1e-6)
            assert abs(du.Z()) < 1e-7


def test_rejects_ambiguous_or_crossing_correspondence():
    values = bridge_spec()
    values["coupling_points"] = [
        {"first": 0.2, "second": 0.7},
        {"first": 0.5, "second": 0.3},
    ]
    with pytest.raises(ValueError, match="不能重合或交叉"):
        SurfaceBlend.model_validate(values)


def test_reversing_the_second_input_preserves_its_oriented_station_and_tension():
    values = bridge_spec()
    values.update(
        first={"source": "left"}, second={"source": "right"}, reverse_second=True
    )
    wires = {
        "left": bd.Edge.make_line((0, 0, 0), (0, 20, 0)),
        "right": bd.Edge.make_line((10, 20, 3), (10, 0, 3)),
    }
    geometry = BRepAdaptor_Surface(
        blend(wires, SurfaceBlend.model_validate(values)).wrapped
    )
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    geometry.D1(1, 0.28, p, du, dv)
    assert p.Coord() == pytest.approx([10, 8, 3], abs=1e-8)
    tension = 1.1 + (0.75 - 1.1) * 0.4**2 * (3 - 2 * 0.4)
    assert du.Magnitude() == pytest.approx(
        np.linalg.norm([10, 8 - 5.6, 3]) * tension, abs=1e-7
    )


def cubic_arc_point(rail, ratio):
    differences = np.diff(rail, axis=0)

    def speed(t):
        return 3 * np.linalg.norm(
            (1 - t) ** 2 * differences[0]
            + 2 * t * (1 - t) * differences[1]
            + t**2 * differences[2]
        )

    length = quad(speed, 0, 1)[0]
    t = brentq(lambda s: quad(speed, 0, s)[0] - ratio * length, 0, 1)
    return (
        (1 - t) ** 3 * rail[0]
        + 3 * (1 - t) ** 2 * t * rail[1]
        + 3 * (1 - t) * t**2 * rail[2]
        + t**3 * rail[3]
    )


def test_nonuniform_bezier_rails_match_physical_arc_lengths_after_exchange(tmp_path):
    poles = np.asarray(
        [
            [(0, 0, 0), (0, 1, 2), (0, 14, 4), (0, 22, 0)],
            [(10, 0, 3), (10, 2, 5), (10, 17, 1), (10, 25, 3)],
        ],
        dtype=float,
    )
    edges = [bd.Edge.make_bezier(*map(tuple, row)) for row in poles]
    supports = {
        name: bd.Face.extrude(edge, bd.Vector(dx, 0, 0))
        for name, edge, dx in zip(("left", "right"), edges, (-8, 8), strict=True)
    }
    patch = blend(supports, SurfaceBlend.model_validate(bridge_spec()))
    for name in supports:
        report = continuity(
            {**supports, "transition": patch},
            SurfaceContinuity(
                first=name, second="transition", curvature_tolerance=0.001
            ),
        )
        assert report["status"] == "g2"
    path = tmp_path / "curved.step"
    bd.export_step(patch, path)
    (face,) = bd.import_step(path).faces()
    geometry = BRepAdaptor_Surface(face.wrapped)
    for u, rail in enumerate(poles):
        reversed_rail = (
            np.linalg.norm(np.asarray(geometry.Value(u, 0).Coord()) - rail[-1]) < 1e-5
        )
        for left, right in ((0.28, 0.4), (0.70, 0.62)):
            ratio = right if u else left
            if reversed_rail:
                ratio = 1 - ratio
            expected = cubic_arc_point(rail, ratio)
            assert geometry.Value(u, left).Coord() == pytest.approx(expected, abs=1e-6)
