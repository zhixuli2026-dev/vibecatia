from math import cos, hypot, pi, sin

import build123d as bd
import pytest
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.Geom2d import Geom2d_Line
from OCP.gp import gp_Dir2d, gp_Pnt2d

from vibecatia import surface_region_deform
from vibecatia.geometry import rebuild
from vibecatia.model import Document, SurfaceRegionDeform
from vibecatia.surface_quality import SurfaceError


def periodic_panel():
    poles = [[[20 * cos(i * pi / 4), 20 * sin(i * pi / 4), z] for z in (0, 7, 14, 21)] for i in range(8)]
    feature = {"id": "sleeve", "kind": "surface_control_net", "poles": poles, "degrees": [3, 3], "periodic": [True, False]}
    face = rebuild(Document(features=[feature], outputs=["sleeve"])).shape.faces()[0]
    surface = BRep_Tool.Surface_s(face.wrapped)
    assert surface.IsUPeriodic() and not surface.IsVPeriodic()
    wire = BRepBuilderAPI_MakeWire()
    corners = [(.06, .35), (.06, .65), (.16, .65), (.16, .35)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        pcurve = Geom2d_Line(gp_Pnt2d(*a), gp_Dir2d(dx, dy))
        edge = BRepBuilderAPI_MakeEdge(pcurve, surface, 0., hypot(dx, dy)).Edge()
        BRepLib.BuildCurves3d_s(edge, 1e-7)
        wire.Add(edge)
    cut = BRepBuilderAPI_MakeFace(face.wrapped)
    cut.Add(wire.Wire())
    result = bd.Face(cut.Face())
    BRepLib.BuildCurves3d_s(result.wrapped, 1e-7)
    assert result.is_valid and len(result.inner_wires()) == 1
    return result


def test_local_periodic_edit_keeps_aperture_and_matches_seam_derivatives(tmp_path):
    face = periodic_panel()
    original = BRep_Tool.Surface_s(face.wrapped)
    operation = SurfaceRegionDeform(kind="surface_region_deform", id="adjust", surface="sleeve",
                                    periodic_pole=(2, 2), motion="X", amplitude=1.5, maximum_deviation=1.5, continuity="g2")
    result, report = surface_region_deform.deform(face, operation)
    changed = BRep_Tool.Surface_s(result.faces()[0].wrapped)
    assert report["inner_loops"] == 1
    assert report["periodic_seams"]["U"]["derivative_gaps"] == pytest.approx([0, 0], abs=1e-7)
    near = 1e-6
    for u in [near, 1 - near]:
        displacement = changed.Value(u, .4).X() - original.Value(u, .4).X()
        assert .03 < displacement < 1.5
    assert changed.Value(.6, .4).Distance(original.Value(.6, .4)) < 1e-9
    for degree in (1, 2):
        assert (changed.DN(near, .4, degree, 0) - changed.DN(1 - near, .4, degree, 0)).Magnitude() < .05
    name = tmp_path / "sleeve.step"
    bd.export_step(result, name)
    restored = bd.import_step(name).faces()[0]
    assert len(restored.inner_wires()) == 1
    assert restored.area == pytest.approx(result.area, rel=1e-6)
    for edge in restored.inner_wires()[0].edges():
        assert result.inner_wires()[0].distance_to(edge.position_at(.5)) < 1e-5
    with pytest.raises(SurfaceError, match="1.5 mm"):
        surface_region_deform.deform(face, operation.model_copy(update={"maximum_deviation": 1.}))
    with pytest.raises(SurfaceError, match="接缝连续性"):
        surface_region_deform.deform(face, operation.model_copy(update={"continuity": "g3"}))


def test_whole_shell_spatial_deformation_reconstructs_both_periodic_pcurves():
    face = periodic_panel()
    operation = SurfaceRegionDeform(kind="surface_region_deform", id="bow", surface="sleeve", driver="Z", motion="X",
                                    amplitude=.5, maximum_deviation=.5)
    result, report = surface_region_deform.deform(face, operation)
    previous = BRep_Tool.Surface_s(face.wrapped)
    output = BRep_Tool.Surface_s(result.faces()[0].wrapped)
    assert output.IsUPeriodic() and len(result.inner_wires()) == report["inner_loops"] == 1
    for u in (0., .03, .37, .99999):
        for v in (0., .2, .5, 1.):
            a, b = previous.Value(u, v), output.Value(u, v)
            assert b.Coord() == pytest.approx((a.X() + 2 * v * (1 - v), a.Y(), a.Z()), abs=1e-6)
