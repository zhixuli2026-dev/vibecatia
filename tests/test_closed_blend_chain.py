from math import cos, radians, sin

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec

from vibecatia.model import SurfaceBlend
from vibecatia.surface_editing import blend, coupling_report
from vibecatia.surface_quality import sewn_shell


def rim_point(angle, upper=False):
    a = radians(angle)
    radius = 12 if upper else 10
    return [radius*cos(a) + int(upper), radius*sin(a), 12 if upper else 4]


def duct(lower=(0,110,230,360), upper=(0,145,360), **changes):
    shapes, rails = {}, []
    for top, knots in ((False, lower), (True, upper)):
        entries = []
        for i, (a,b) in enumerate(zip(knots,knots[1:])):
            r, z = (12,12) if top else (10,0)
            plane = bd.Plane(origin=(int(top),0,z))
            edge = bd.Edge.make_circle(r,plane,a,b)
            name = ("upper" if top else "lower") + str(i)
            shapes[name] = bd.Face.extrude(edge,bd.Vector(0,0,4))
            entries.append({"source":name, "side":"z_min" if top else "z_max","continuity":"g2"})
        rails.append(entries)
    left, right = rails
    return shapes, SurfaceBlend.model_validate({
        "kind":"surface_blend", "id":"duct", "first":left[0], "first_chain":left[1:],
        "second":right[0], "second_chain":right[1:],
        "closing_points":{"first":rim_point(30),"second":rim_point(50,True)}, **changes})


def test_piecewise_closed_rims_reimport_with_shared_seam_and_correct_section_positions(tmp_path):
    shapes, feature = duct(first_law={"kind":"cosine_cycle", "end":1.3})
    band = blend(shapes,feature)
    report = coupling_report(band,feature,shapes)
    assert report["periodic"] and len(report["patch_ranges"]) == 6
    edge_angles = [0,80,95,200,310,330,360]
    np.testing.assert_allclose(report["patch_ranges"], np.array(list(zip(edge_angles,edge_angles[1:]))) / 360)
    assert len(report["stations"]) == 6
    assembly = sewn_shell([*shapes.values(),*band.faces()],.001)
    file = tmp_path/"segmented-duct.step"
    assert bd.export_step(assembly,file)
    result = bd.import_step(file)
    assert result.is_valid and len(result.shells()) == 1 and len(result.faces()) == 11
    patches = sorted((f for f in result.faces() if f.geom_type == bd.GeomType.BSPLINE),
                     key=lambda f:BRepAdaptor_Surface(f.wrapped).FirstVParameter())
    for f, following in zip(patches,patches[1:]+patches[:1]):
        assert sum(e.is_same(other) for e in f.edges() for other in following.edges()) == 1
        surface = BRepAdaptor_Surface(f.wrapped)
        adjacent = BRepAdaptor_Surface(following.wrapped)
        for u in (.15,.5,.85):
            normals = []
            for surf, t in ((surface,surface.LastVParameter()),(adjacent,adjacent.FirstVParameter())):
                p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surf.D1(u,t,p,du,dv)
                normals.append(du.Crossed(dv))
            assert normals[0].Angle(normals[1]) < radians(.1)
        for t in np.linspace(surface.FirstVParameter(),surface.LastVParameter(),7):
            for u, angle, top in ((0,30,False),(1,50,True)):
                assert surface.Value(u,t).Coord() == pytest.approx(rim_point(angle + 360*t,top),abs=.001)


def test_seam_on_joint_and_periodic_mapping_with_one_unsegmented_rim():
    shapes, feature = duct(upper=(0,360),closing_points={"first":rim_point(110),"second":rim_point(90,True)},
                           coupling_points=[{"first":.4,"second":.45}])
    band = blend(shapes,feature)
    report = coupling_report(band,feature,shapes)
    assert report["periodic"]
    sample = next(s for s in report["stations"] if s["first_ratio"] == .4)
    assert sample["section_mm"][0] == pytest.approx(rim_point(110+144),abs=.001)
    assert sample["section_mm"][-1] == pytest.approx(rim_point(90+162,True),abs=.001)


def test_closed_chain_diagnostics_keep_wrong_picks_and_open_ends_distinct():
    shapes, feature = duct(closing_points={"first":[0,0,4],"second":rim_point(0,True)})
    with pytest.raises(ValueError,match="起缝点不在"):
        blend(shapes,feature)
    shapes, feature = duct(upper=(0,180,340))
    with pytest.raises(ValueError,match="同时为闭合"):
        blend(shapes,feature)
    shapes, feature = duct(first_law={"kind":"linear","end":1.3})
    with pytest.raises(ValueError,match="周期张力"):
        blend(shapes,feature)


def test_two_semicircles_do_not_confuse_shared_endpoints_and_reject_a_half_turn():
    shapes = {}
    for name, z in (("a",0),("b",10)):
        for i in range(2):
            shapes[name+str(i)] = bd.Edge.make_circle(8,bd.Plane(origin=(0,0,z)),i*180,(i+1)*180)
    arguments = {"kind":"surface_blend","id":"shell","first":{"source":"a0"},"first_chain":[{"source":"a1"}],
                 "second":{"source":"b1"},"second_chain":[{"source":"b0"}],
                 "closing_points":{"first":[8,0,0],"second":[8,0,10]}}
    value = SurfaceBlend.model_validate(arguments)
    shell = blend(shapes,value)
    assert shell.is_valid and len(shell.faces()) == 2
    assert sum(e.is_same(other) for e in shell.faces()[0].edges() for other in shell.faces()[1].edges()) == 2
    assert shell.area == pytest.approx(160*np.pi, rel=5e-5)
    with pytest.raises(ValueError, match="方向相反"):
        blend(shapes,SurfaceBlend.model_validate({**arguments,"reverse_second":True}))
    arguments["closing_points"]["second"] = [-8,0,10]
    with pytest.raises(ValueError, match="奇点"):
        blend(shapes,SurfaceBlend.model_validate(arguments))
