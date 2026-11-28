from math import dist, sqrt
from uuid import uuid4

import ezdxf
from pypdf import PdfReader
import pytest

from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.drawing import evaluate
from vibecatia.drawing_model import Drawing
from vibecatia.model import Document


def view(identifier, kind, **settings):
    return {"id": identifier, "kind": kind, "construction": {"kind": kind, **settings}}


def test_offset_cut_follows_moved_hole_and_auxiliary_recovers_sloping_face(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    root = Assembly(instances=[{"id": "model", "name": "Plate", "source": source}])
    drawing = Drawing(source=source, title="Fixture sections", scale=1, paper="A3",
                      views=[view("A-A", "stepped_section", stations=[{"publication": "P1"}, {"publication": "P2"}])],
                      additional_pages=[{"title": "Mating face", "views": [view("AUX", "auxiliary", plane={"publication": "Slope"})]}])
    for shift in (0, 4):
        plate = Document.model_validate({"features": [
            {"id": "outline", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 80, "height": 26}]},
            {"id": "plate", "kind": "extrude", "sketch": "outline", "distance": 10},
            {"id": "machined", "kind": "holes", "body": "plate", "diameter": 6,
             "support": {"source": "plate", "side": "+Z"}, "centers": [{"id": "a", "point": [-18, -4]},
                                                                      {"id": "b", "point": [16 + shift, 6]}]},
            {"id": "faceprofile", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 20, "height": 12}]},
            {"id": "blank", "kind": "extrude", "sketch": "faceprofile", "distance": 3},
            {"id": "inclined", "kind": "transform", "source": "blank", "axis": "X", "angle": 30, "translation": [55, 0, 0]}],
            "outputs": ["machined", "inclined"], "publications": {
                "P1": {"kind": "feature_hole", "source": "machined", "center": "a"},
                "P2": {"kind": "feature_hole", "source": "machined", "center": "b"},
                "Slope": {"kind": "plane", "reference": {"source": "inclined", "normal": [0, -0.5, sqrt(3) / 2]}}}})
        parts = {source: ("Plate", plate)}
        file = tmp_path / "fixture.dxf"
        result = evaluate(drawing, root, parts, {}, file, "dxf")
        assert "error" not in result, result
        report = result["measurements"]
        assert report["views"][0]["station_centers_mm"] == [(-18, -4), (16 + shift, 6)]
        dxf = ezdxf.readfile(file)

        def segment(entity):
            return (tuple(entity.dxf.start)[:2], tuple(entity.dxf.end)[:2])

        def belongs(entity, name):
            return entity.has_xdata("VIBECATIA_VIEW") and entity.get_xdata("VIBECATIA_VIEW")[0].value == name

        lines = [segment(e) for e in dxf.modelspace().query('LINE[layer=="VISIBLE"]') if belongs(e, "A-A")]
        walls = sorted({round(a[0], 4) for a, b in lines if abs(a[0] - b[0]) < 1e-6 and abs(dist(a, b) - 10) < 1e-6})
        # The outer left wall at model x=-40 is independent of the drafting projection.
        assert [x - walls[0] for x in walls[:5]] == pytest.approx([0, 19, 25, 53 + shift, 59 + shift], abs=1e-4)
        assert dxf.modelspace().query('LINE[layer=="HATCH"]')
        scale = report["additional_pages"][0]["scale"]
        auxiliary = [segment(e) for e in dxf.layouts.get("Sheet 2").query('LINE[layer=="VISIBLE"]') if belongs(e, "AUX")]
        assert any(abs(dist(*edge) / scale - 20) < 1e-5 for edge in auxiliary)
        assert any(abs(dist(*edge) / scale - 12) < 1e-5 for edge in auxiliary)
        pdf = tmp_path / "fixture.pdf"
        assert "error" not in evaluate(drawing, root, parts, {}, pdf, "pdf")
        first, second = PdfReader(pdf).pages
        assert "A-A" in first.extract_text() and "AUX" in second.extract_text()


def test_broken_shaft_and_local_cut_keep_real_dimension_and_material_depth(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=3)
    root = Assembly(instances=[{"id": "model", "name": "Shaft", "source": source}])
    shaft = Document.model_validate({"features": [{"id": "profile", "kind": "sketch", "plane": "YZ",
                                   "profiles": [{"kind": "circle", "diameter": 16}]},
                                   {"id": "shaft", "kind": "extrude", "sketch": "profile", "distance": 120}], "outputs": ["shaft"]})
    parts = {source: ("Shaft", shaft)}
    views = [view("shortened", "broken", interval=[20, 90], gap_mm=5),
             view("inspection", "breakout", projection="top", depth_mm=4, outline=[(8, -4), (18, -4), (18, 4), (8, 4)])]
    stamp = {"kind": "dimension", "id": "length", "measure": "width", "view": "shortened"}
    drawing = Drawing(title="Shaft", source=source, paper="A3", scale=1, views=views, annotations=[stamp])
    path = tmp_path / "shaft.dxf"
    result = evaluate(drawing, root, parts, {}, path, "dxf")
    assert "error" not in result, result
    first, local = result["measurements"]["views"]
    assert first["size"][0] == pytest.approx(120) and first["drawn_width_mm"] == pytest.approx(55)
    assert local["cut_plane_mm"] == pytest.approx(4) and local["cut_area_mm2"] == pytest.approx(80)
    assert result["measurements"]["annotations"][0]["value_mm"] == pytest.approx(120)
    space = ezdxf.readfile(path).modelspace()
    extents = [p.x for e in space.query('LINE[layer=="VISIBLE"]') if e.get_xdata("VIBECATIA_VIEW")[0].value == "shortened"
               for p in (e.dxf.start, e.dxf.end)]
    assert max(extents) - min(extents) == pytest.approx(55)
    assert len(space.query('LWPOLYLINE[layer=="BREAK"]')) == 2
    assert any(e.dxf.text == "120" for e in space.query('TEXT[layer=="DIMENSION"]'))
    bad = drawing.model_copy(update={"views": [drawing.views[1].model_copy(update={
        "construction": drawing.views[1].construction.model_copy(update={"depth_mm": 30})})]})
    assert evaluate(bad, root, parts, {})["error"]["feature"] == "inspection"
