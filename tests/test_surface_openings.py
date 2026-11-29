"""Single-opening repairs on prismatic, periodic and non-planar shells."""

from math import asin, pi

import build123d as bd
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

from vibecatia import inspection_model, model, topology
from vibecatia.geometry import rebuild
from vibecatia.surface_editing import cap_opening
from vibecatia.surface_openings import boundary_groups, resolve_opening_pick, verify_cap
from vibecatia.surface_quality import close_shell, continuity


def report(shell):
    return continuity({"walls": shell}, inspection_model.SurfaceContinuity(first="walls"))


def cap(shell, opening, level="g0"):
    return cap_opening(shell, model.SurfaceCap(kind="surface_cap", id="cap", edge=opening["edge"], continuity=level))


def level_of(inspection, opening):
    index = opening["seed_index"]
    return inspection["open_boundaries"][index]["points"][4][2]


def test_prismatic_openings_rebuild_independently_and_close(tmp_path):
    features = [
        {"kind":"curve","id":"rim","curve_type":"polyline","closed":True,
         "points":[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]},
        {"kind":"surface_extrude","id":"walls","curve":"rim","axis":"Z","distance":10},
    ]
    def build(output):
        return rebuild(model.Document.model_validate({"features":features,"outputs":[output]}))
    original = build("walls").shape
    inspection = report(original)
    assert len(inspection["open_boundaries"]) == 8
    lower, upper = sorted(inspection["openings"], key=lambda o:level_of(inspection,o))
    assert all(o["closed"] and len(o["edges"]) == 4 and o["length_mm"] == pytest.approx(70) for o in (lower,upper))
    features.append({"kind":"surface_cap","id":"bottom","edge":lower["edge"]})
    bottom = build("bottom").shape
    assert bottom.area == pytest.approx(1000)
    remaining, = report(bottom)["openings"]
    assert level_of(report(bottom), remaining) == pytest.approx(10)
    features[1]["distance"] = 14
    raised = build("bottom").shape
    last, = report(raised)["openings"]
    assert level_of(report(raised), last) == pytest.approx(14)
    features.append({"kind":"surface_cap","id":"lid","edge":{**last["edge"],"source":"bottom"}})
    features.append({"kind":"surface_close","id":"solid","surface":"lid"})
    made = build("solid")
    path=tmp_path/"closed.step"
    bd.export_step(made.shape,path)
    delivered=bd.import_step(path)
    assert len(delivered.solids()) == 1 and len(delivered.faces()) == 6
    assert delivered.volume == pytest.approx(4200)
    shared = next(e for e in original.edges() if abs(e.center().Z-5)<1e-6)
    with pytest.raises(ValueError, match="壳内共边"):
        cap(original, {"edge":topology.edge_reference("walls",original,shared)})


def test_join_of_two_independently_capped_ends_counts_shared_walls_once():
    features=[
        {"kind":"curve","id":"rim","closed":True,"points":[[0,0,0],[20,0,0],[20,15,0],[0,15,0]]},
        {"kind":"surface_extrude","id":"walls","curve":"rim","axis":"Z","distance":10},
    ]
    def build(output, suppressed=()):
        return rebuild(model.Document.model_validate({"features":features,"outputs":[output],"suppressed":suppressed}))
    openings=report(build("walls").shape)["openings"]
    for name, opening in zip(("lower","upper"),openings,strict=True):
        features.append({"kind":"surface_cap","id":name,"edge":opening["edge"]})
    features.append({"kind":"surface_join","id":"whole","surfaces":["walls","lower","upper"]})
    joined=build("whole").shape
    assert len(joined.faces()) == 6 and close_shell(joined).volume == pytest.approx(3000)
    opened=build("whole",["lower"]).shape
    assert len(opened.faces()) == 5 and len(report(opened)["openings"]) == 1
    features.append({"kind":"surface_join","id":"again","surfaces":["walls","lower","whole"]})
    assert close_shell(build("again").shape).volume == pytest.approx(3000)
    # A second unrelated feature that covers the same hole remains a genuine overlapping face.
    features.append({"kind":"surface_cap","id":"duplicate","edge":openings[0]["edge"]})
    features.append({"kind":"surface_join","id":"ambiguous","surfaces":["whole","duplicate"]})
    with pytest.raises(ValueError):
        build("ambiguous")


def test_ring_holes_can_be_filled_selectively_without_covering_the_existing_sheet():
    outer=bd.Wire.make_rect(40,30)
    holes=[bd.Wire.make_circle(radius,bd.Plane(origin=(x,0,0))) for x,radius in [(-8,3),(8,4)]]
    sheet=bd.Face(outer,holes)
    inspection=report(sheet)
    small,large,outside=sorted(inspection["openings"],key=lambda o:o["length_mm"])
    patched=cap(sheet,small,"g2")
    assert patched.area == pytest.approx(1200-16*pi)
    assert sorted(o["length_mm"] for o in report(patched)["openings"]) == pytest.approx([8*pi,140])
    with pytest.raises(ValueError,match="覆盖"):
        cap(sheet,outside)
    # Both separate holes remain available on the original shape.
    assert large["length_mm"] == pytest.approx(8*pi)


def test_periodic_seam_is_not_an_opening(tmp_path):
    side=next(face for face in bd.Solid.make_cylinder(7,18).faces() if face.geom_type==bd.GeomType.CYLINDER)
    original=report(side)
    assert len(original["open_boundaries"]) == 2
    assert all(o["closed"] and len(o["edges"]) == 1 for o in original["openings"])
    first=cap(side,original["openings"][0])
    second,=report(first)["openings"]
    solid=close_shell(cap(first,second))
    path=tmp_path/"tube.step"
    bd.export_step(solid,path)
    restored=bd.import_step(path)
    assert restored.volume == pytest.approx(pi*49*18)
    assert len(restored.solids()) == 1


def test_warped_opening_is_bounded_by_four_original_spatial_edges(tmp_path):
    ring=bd.Wire.make_polygon([(0,0,0),(20,0,2),(20,12,0),(0,12,3)],close=True)
    side=bd.Shell.extrude(ring,bd.Vector(0,0,10))
    before=report(side)
    lower=min(before["openings"],key=lambda o:level_of(before,o))
    result=cap(side,lower)
    path=tmp_path/"formed.step"
    bd.export_step(result,path)
    restored=bd.import_step(path)
    assert len(restored.shells()) == 1 and len(restored.faces()) == 5
    assert len(report(restored)["openings"]) == 1
    patch=min(restored.faces(),key=lambda f:f.center().Z)
    assert patch.geom_type != bd.GeomType.PLANE
    assert all(patch.distance_to(e.position_at(t)) < .001 for e in ring.edges() for t in (0,.25,.5,.75,1))


def test_restore_one_window_on_the_exact_cylinder_and_keep_the_other_three_openings(tmp_path):
    cylinder = bd.Solid.make_cylinder(12, 20)
    for x, z in [(-3,4),(3,12)]:
        cutter = bd.Solid.make_box(2,15,4,bd.Plane(origin=(x-1,0,z)))
        cylinder = cylinder.cut(cutter)
    skin = next(face for face in cylinder.faces() if face.geom_type == bd.GeomType.CYLINDER)
    before = report(skin)
    window = next(o for o in before["openings"] if o["length_mm"] < 20 and level_of(before,o) < 10)
    feature = model.SurfaceCap(kind="surface_cap",id="sealed",edge=window["edge"],construction="support")
    restored = cap_opening(skin, feature)
    path=tmp_path/"trimmed-skin.step"
    bd.export_step(restored,path)
    imported=bd.import_step(path)
    patch_area=4*12*(asin(4/12)-asin(2/12))
    assert imported.area == pytest.approx(2*pi*12*20-patch_area)
    assert len(imported.shells()) == 1 and len(imported.faces()) == 2
    assert all(f.geom_type == bd.GeomType.CYLINDER and f.radius == pytest.approx(12) for f in imported.faces())
    assert len(report(imported)["openings"]) == 3
    end=next(o for o in before["openings"] if len(o["edges"])==1)
    with pytest.raises(ValueError,match="内裁剪环"):
        cap_opening(skin,feature.model_copy(update={"edge":model.EdgeReference.model_validate(end["edge"])}))


def test_support_mode_restores_double_curvature_on_a_trimmed_bspline(tmp_path):
    feature = {"id":"skin","kind":"surface_control_net","degrees":[2,2],
               "poles":[[[x,y,(i-1)*(j-1)*7+(4 if i==1 and j==1 else 0)]
                         for j,y in enumerate((-8,0,8))] for i,x in enumerate((-10,0,10))]}
    original = rebuild(model.Document.model_validate({"features":[feature],"outputs":["skin"]})).shape.faces()[0]
    trimmed = original.cut(bd.Solid.make_box(6,4,40,bd.Plane(origin=(-3,-2,-20)))).faces()[0]
    inspection = report(trimmed)
    hole=min(inspection["openings"],key=lambda o:o["length_mm"])
    restored=cap_opening(trimmed, model.SurfaceCap(kind="surface_cap",id="surface",edge=hole["edge"],construction="support"))
    path=tmp_path/"restored-spline.step"
    bd.export_step(restored,path)
    reread=bd.import_step(path)
    assert reread.area == pytest.approx(original.area,rel=3e-6)
    assert len(reread.faces()) == 2 and len(report(reread)["openings"]) == 1
    patch=min(reread.faces(),key=lambda f:f.area)
    assert patch.geom_type == bd.GeomType.BSPLINE
    for u,v in [(0.5,0.5),(.4,.44),(.6,.57)]:
        pt=original.position_at(u,v)
        assert patch.distance_to(pt) < 1e-6
        assert abs(patch.normal_at(pt).dot(original.normal_at(pt))) > 1-1e-7


def test_cap_preserves_a_disconnected_shell_in_the_same_imported_part(tmp_path):
    case = bd.Solid.make_box(20,15,10)
    walls = bd.Shell([f for f in case.faces() if abs(f.center().Z-5)<1e-6])
    separate = bd.Solid.make_cylinder(2,7,bd.Plane(origin=(40,0,0))).shells()[0]
    item = bd.Compound(children=[walls,separate])
    inspection=report(item)
    assert len(inspection["openings"]) == 2
    patched=cap(item,inspection["openings"][0])
    file=tmp_path/"two-shells.step"
    bd.export_step(patched,file)
    restored=bd.import_step(file)
    assert len(restored.shells()) == 2
    retained=next(s for s in restored.shells() if s.center().X>30)
    assert retained.area == pytest.approx(2*pi*2*(7+2))
    assert len(retained.faces()) == 3
    assert len(report(patched)["openings"]) == 1


def test_branched_boundary_cannot_be_treated_as_two_independent_holes():
    pts = [bd.Vertex(*p) for p in [(0,0,0),(2,0,0),(1,2,0),(-2,0,0),(-1,-2,0)]]
    edges=[bd.Edge(BRepBuilderAPI_MakeEdge(pts[a].wrapped,pts[b].wrapped).Edge())
           for a,b in [(0,1),(1,2),(2,0),(0,3),(3,4),(4,0)]]
    assert boundary_groups([(None,edge) for edge in edges]) == [(list(range(6)),False)]


def test_diagnosed_edge_remains_unambiguous_between_two_visually_close_boundaries():
    features=[{"id":"rim","kind":"curve","closed":True,"points":[[0,0,0],[20,0,0],[20,.001,0],[0,.001,0]]},
              {"id":"sheet","kind":"surface_fill","curve":"rim"}]
    made=rebuild(model.Document.model_validate({"features":features,"outputs":["sheet"]}))
    shape=made.features["sheet"]
    edge=next(e for e in shape.edges() if e.length>19 and abs(e.center().Y)<1e-7)
    middle=tuple(edge.position_at(.5))
    reference=topology.edge_reference("sheet",shape,edge)
    with pytest.raises(ValueError,match="多条边"):
        topology.select_edge(made.pickable_outputs("sheet"),middle,.01)
    assert resolve_opening_pick(made,reference,middle,.01)["point_on_edge"] == pytest.approx(middle)
    with pytest.raises(ValueError,match="见证点"):
        resolve_opening_pick(made,reference,[10,2,0],.01)


def test_patch_crossing_an_existing_face_is_rejected():
    rim=bd.Wire.make_rect(14,12)
    patch=bd.Face(rim)
    crossing=bd.Face(bd.Wire.make_rect(4,6,bd.Plane.YZ))
    with pytest.raises(ValueError,match="内部穿过"):
        verify_cap(crossing,patch,rim.edges(),.001)
