from math import pi, sqrt
from uuid import uuid4

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface
import pytest

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def source_fixture(path, *, thickened=False):
    # Toolroom section. Explicit quarter-circles describe the stock independently of the sheet feature kernel.
    def contour(first, second):
        low, apex = (0,0,4-first), (32,0,4-first)
        tangent, end = (32+first,0,4), (32+first,0,26)
        turn, tip = (30,0,26+second), (14,0,26+second)
        return [bd.Edge.make_line(low, apex),
                bd.Edge.make_three_point_arc(apex, (32+first/sqrt(2),0,4-first/sqrt(2)), tangent),
                bd.Edge.make_line(tangent, end), bd.Edge.make_three_point_arc(end, (30+second/sqrt(2),0,26+second/sqrt(2)), turn),
                bd.Edge.make_line(turn, tip)]
    edges = contour(3, 5) + contour(5, 7)
    edges.extend([bd.Edge.make_line((0,0,1), (0,0,-1)), bd.Edge.make_line((14,0,31), (14,0,33))])
    body = bd.Solid.extrude(bd.Face(bd.Wire.combine(edges)[0]), (0,34,0))
    if thickened:
        body = body.fuse(bd.Box(6,12,1).translate((9,12,1.5))).clean()
    assert bd.export_step(body, path)


def document(asset, opened=(), drill=False):
    feature = {"id": "folds", "kind": "recognized_sheet", "source": "stock", "k_factor": .4, "open_bends": list(opened)}
    if drill:
        feature["holes"] = [{"id": "service", "panel": "wall2", "along": 9, "across": 14, "diameter": 4}]
    return Document.model_validate({"features": [{"id": "stock", "kind": "step_import", "asset_id": asset, "name": "press.step"}, feature], "outputs": ["folds"]})


def test_partial_open_drill_refold_keeps_hole_geometry_and_neutral_length(tmp_path):
    path = tmp_path/"press.step"
    source_fixture(path)
    asset = uuid4()
    assets = {asset: path}
    original = rebuild(document(asset), assets)
    result = original.engineering["recognized_sheets"]["folds"]
    assert result["width_mm"] == pytest.approx(34)
    assert result["thickness_mm"] == pytest.approx(2)
    assert result["difference_mm3"] < 1e-5
    assert [p["length"] for p in result["panels"]] == pytest.approx((32,22,16))
    for opened, axis, point in [(["wall1"], (0,0,1), (41+1.9*pi,14,0)), ([], (-1,0,0), (36,14,13))]:
        drilled = rebuild(document(asset, opened, True), assets)
        flat = drilled.flat_profiles["folds"]
        assert flat["length"] == pytest.approx(70 + pi/2 * (3.8+5.8))
        assert flat["holes"][0]["x"] == pytest.approx(41+1.9*pi)
        assert [b["id"] for b in flat["bends"] if b.get("opened")] == opened
        exported = tmp_path/"drilled.step"
        drilled.export(exported, "step")
        readback = bd.import_step(exported)
        cylinders = [BRepAdaptor_Surface(f.wrapped).Cylinder() for f in readback.faces() if f.geom_type == bd.GeomType.CYLINDER]
        assert len(cylinders) == (3 if opened else 5)
        hole, = [c for c in cylinders if abs(c.Radius()-2)<1e-6]
        normal = bd.Vector(hole.Axis().Direction().Coord())
        assert abs(normal.dot(bd.Vector(axis))) == pytest.approx(1)
        assert (bd.Vector(point)-bd.Vector(hole.Location().Coord())).cross(normal).length < 1e-5
        if not opened:
            assert original.shape.volume - readback.volume == pytest.approx(8*pi, abs=1e-4)


def test_variable_thickness_input_reports_affected_zone(tmp_path):
    asset = uuid4()
    path = tmp_path/"thickened.step"
    source_fixture(path, thickened=True)
    with pytest.raises(GeometryError, match=r"(变厚|截面变化).*\("):
        rebuild(document(asset), {asset: path})
