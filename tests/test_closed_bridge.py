import build123d as bd
import numpy as np
import pytest
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import quad
from scipy.optimize import brentq

from vibecatia.inspection_model import SurfaceContinuity
from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_operations import continuity
from vibecatia.surface_quality import sewn_shell


def collars():
    lower = bd.Face.extrude(bd.Edge.make_circle(10), bd.Vector(0, 0, 5))
    upper = bd.Face.extrude(bd.Edge.make_circle(8), bd.Vector(0, 0, 5)).translate((2, 0, 15))
    return {"lower": lower, "upper": upper}


def collar_spec(**changes):
    return SurfaceBlend.model_validate({
        "kind": "surface_blend", "id": "neck",
        "first": {"source": "lower", "side": "z_max", "continuity": "g2"},
        "second": {"source": "upper", "side": "z_min", "continuity": "g2"},
        "closing_points": {"first": (0, 10, 5), "second": (2, 8, 15)},
        **changes,
    })


def test_eccentric_collar_step_keeps_seam_periodic_and_sews_three_faces(tmp_path):
    supports = collars()
    feature = collar_spec(coupling_points=[{"first": .25, "second": .375}],
                          first_law={"kind": "cosine_cycle", "end": .65})
    patch = blend(supports, feature)
    report = coupling_report(patch, feature)
    assert report["periodic"] and len(report["stations"]) == 2
    for name in supports:
        assert continuity({**supports, "neck": patch}, SurfaceContinuity(
            first=name, second="neck", curvature_tolerance=.001))["status"] == "g2"
    sewn = sewn_shell([*supports.values(), patch], .001)
    path = tmp_path / "collar.step"
    bd.export_step(sewn, path)
    loaded = bd.import_step(path)
    assert loaded.is_valid and len(loaded.shells()) == 1 and len(loaded.faces()) == 3
    middle, = [face for face in loaded.faces() if face.geom_type == bd.GeomType.BSPLINE]
    geometry = BRepAdaptor_Surface(middle.wrapped)
    assert geometry.IsVPeriodic() and geometry.VPeriod() == pytest.approx(1)
    assert geometry.Value(0, 0).Coord() == pytest.approx([0, 10, 5], abs=1e-6)
    assert geometry.Value(1, 0).Coord() == pytest.approx([2, 8, 15], abs=1e-6)
    # Both exact circular rims start at +Y. Either topological orientation is legal.
    sense = np.sign(geometry.Value(0,.25).X())
    for u, fraction, center, radius, z in [(0,.25,0,10,5), (1,.375,2,8,15)]:
        theta = 2*np.pi*fraction
        expected = [center+sense*radius*np.sin(theta), radius*np.cos(theta), z]
        assert geometry.Value(u,.25).Coord() == pytest.approx(expected, abs=1e-6)
    for u in (0,.33,.67,1):
        derivatives = []
        for v in (1e-9,1-1e-9):
            p, du, dv, duu, dvv, duv = gp_Pnt(), *(gp_Vec() for _ in range(5))
            geometry.D2(u,v,p,du,dv,duu,dvv,duv)
            derivatives.append([p.Coord(),dv.Coord(),dvv.Coord()])
        np.testing.assert_allclose(*derivatives,atol=.0001)


def test_moving_only_upper_seam_and_rejecting_stale_points():
    supports = collars()
    moved = collar_spec(closing_points={"first": (0,10,5), "second": (10,0,15)})
    geometry = BRep_Tool.Surface_s(blend(supports,moved).wrapped)
    assert geometry.Value(1,0).Coord() == pytest.approx((10,0,15),abs=1e-7)
    assert geometry.Value(0,0).Coord() == pytest.approx((0,10,5),abs=1e-7)
    with pytest.raises(ValueError,match="不在所选闭合边"):
        blend(supports,collar_spec(closing_points={"first": (0,10,5), "second": (2,0,15)}))
    with pytest.raises(ValueError,match="周期张力"):
        blend(supports,collar_spec(second_law={"kind": "linear", "end": .8}))


def test_reversed_rim_direction_and_collapsed_half_turn():
    original = bd.Edge.make_circle(10)
    partner = bd.Edge.make_circle(10).translate((0,0,10)).reversed()
    supports = {"lower":original,"upper":partner}
    bounds = {"first":{"source":"lower"}, "second":{"source":"upper"}}
    points = {"first":(10,0,0), "second":(10,0,10)}
    good = collar_spec(**bounds,closing_points=points)
    assert BRep_Tool.Surface_s(blend(supports,good).wrapped).IsVPeriodic()
    with pytest.raises(ValueError,match="行进方向相反"):
        blend(supports,good.model_copy(update={"reverse_second":False}))
    with pytest.raises(ValueError,match="奇点|扭转"):
        blend(supports,collar_spec(**bounds,closing_points={**points,"second":(-10,0,10)}))
    with pytest.raises(ValueError,match="同时为闭合边"):
        blend({**supports,"upper":bd.Edge.make_line((0,0,10),(10,0,10))},good)


def test_ellipse_station_wraps_through_original_seam_at_physical_arc_length(tmp_path):
    # The two witness points sit near the original 2*pi seam. Their next station crosses it.
    semiaxes = [(16,7), (12,9)]
    heights = [0,14]
    angles = [-.24,-.48]
    edges = [bd.Edge.make_ellipse(a,b,plane=bd.Plane(origin=(0,0,z)))
             for (a,b),z in zip(semiaxes,heights)]
    points = [(a*np.cos(t),b*np.sin(t),z) for (a,b),t,z in zip(semiaxes,angles,heights)]
    spec = collar_spec(first={"source":"lower"}, second={"source":"upper"},
                       closing_points={"first":points[0], "second":points[1]},
                       coupling_points=[{"first":.21, "second":.37}])
    patch = blend(dict(zip(("lower","upper"),edges)), spec)
    path = tmp_path / "ellipses.step"
    bd.export_step(patch,path)
    loaded, = bd.import_step(path).faces()
    surface = BRepAdaptor_Surface(loaded.wrapped)
    for i,((a,b),start,ratio) in enumerate(zip(semiaxes,angles,(.21,.37))):
        def speed(t):
            return np.hypot(a*np.sin(t), b*np.cos(t))
        target = ratio * quad(speed,0,2*np.pi)[0]
        end = brentq(lambda t: quad(speed,start,t)[0]-target,start,start+2*np.pi)
        assert surface.Value(i,.21).Coord() == pytest.approx(
            (a*np.cos(end), b*np.sin(end), heights[i]), abs=2e-6)
