"""Thresholded edge cleanup keeps protected boundaries and their adjacent faces in STEP."""
from uuid import uuid4

import build123d as bd
import pytest

from vibecatia import model, topology
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.surface_editing import simplify_short_edges


def segmented_panel():
    pts = [(0, 0), (10, 0), (10.05, 0), (20, 0), (20, 12), (10, 12), (9.95, 12), (0, 12)]
    edges = [bd.Edge.make_line((*a, 0), (*b, 0)) for a, b in zip(pts, pts[1:] + pts[:1])]
    return bd.Face(bd.Wire(edges), [bd.Wire.make_circle(2, bd.Plane(origin=(5, 6, 0)))])


def test_imported_panel_rebuilds_with_frozen_registration_edge_and_unmodified_hole(tmp_path):
    panel = segmented_panel()
    source_file = tmp_path / "raw.step"
    bd.export_step(panel, source_file)
    asset = uuid4()
    features = [{"kind": "step_import", "id": "skin", "name": source_file.name, "asset_id": asset}]
    def build(limit, output, suppressed=()):
        doc = model.Document.model_validate({"features": features, "outputs": [output],
                                             "parameters": {"limit": limit}, "suppressed": suppressed})
        return rebuild(doc, {asset: source_file})
    loaded = build(.1, "skin").shape
    edge = next(e for e in loaded.edges() if e.length < .1 and e.center().Y > 10)
    ref = topology.edge_reference("skin", loaded, edge)
    features.append({"kind": "surface_simplify", "id": "tidy", "surface": "skin", "short_edge_length": {"parameter": "limit"},
                     "protected_edges": [ref.model_dump()]})
    fixed = build(.1, "tidy")
    assert fixed.measurements()["short_edge_repairs"]["tidy"] == {
        "threshold_mm": .1, "original_edges": 9, "result_edges": 7, "protected_edges": 1,
        "original_short_edges": 2, "remaining_short_edges": 1}
    path = tmp_path / "repair.step"
    bd.export_step(fixed.shape, path)
    delivered = bd.import_step(path)
    assert delivered.area == pytest.approx(panel.area)
    circle, = [e for e in delivered.edges() if e.is_closed]
    assert circle.radius == pytest.approx(2)
    assert tuple(circle.arc_center) == pytest.approx((5, 6, 0))
    keep = topology.resolve_edge(delivered, ref)
    assert keep.length == pytest.approx(.05)
    assert tuple(keep.center()) == pytest.approx((9.975, 12, 0))
    assert len(build(.02, "tidy").shape.edges()) == 9
    assert len(build(.1, "tidy", ["tidy"]).shape.edges()) == 9
    features[-1]["protected_edges"] = []
    assert len(build(.1, "tidy").shape.edges()) == 5
    with pytest.raises(GeometryError, match="大于零"):
        build(-1, "tidy")


def test_short_corner_stays_and_unrelated_long_partitions_are_kept():
    pts = [(0, 0), (10, 0), (20, 0), (20, 9.95), (19.95, 10), (0, 10)]
    panel = bd.Face(bd.Wire([bd.Edge.make_line((*a, 0), (*b, 0)) for a, b in zip(pts, pts[1:] + pts[:1])]))
    feature = model.SurfaceSimplify(kind="surface_simplify", id="tidy", surface="panel", short_edge_length=.1)
    result, report = simplify_short_edges(panel, feature, .1)
    assert result.is_valid and len(result.edges()) == len(panel.edges())
    assert report["original_short_edges"] == report["remaining_short_edges"] == 1
    assert result.area == pytest.approx(panel.area)


def test_short_edge_protection_requires_the_same_surface_and_threshold():
    edge = {"source": "other", "samples": [(0, 0, 0), (1, 0, 0), (2, 0, 0)]}
    for limit in (None, .1):
        with pytest.raises(ValueError, match="冻结边"):
            model.SurfaceSimplify(kind="surface_simplify", id="tidy", surface="panel", protected_edges=[edge], short_edge_length=limit)


def test_inspection_pages_short_edges_and_returns_the_same_boundary_seen_after_import():
    from vibecatia.inspection_model import ShortEdgeInspection
    from vibecatia.surface_editing import inspect_short_edges

    panel = segmented_panel()
    shape = bd.Compound(children=[panel.moved(bd.Location((25*i, 0, 0))) for i in range(15)])
    request = ShortEdgeInspection(surface="multi", maximum_length_mm=.1)
    first = inspect_short_edges(shape, request)
    last = inspect_short_edges(shape, request.model_copy(update={"offset": 25}))
    assert first["total"] == last["total"] == 30
    assert (len(first["items"]), len(last["items"])) == (25, 5)
    found = set()
    for item in first["items"] + last["items"]:
        edge = topology.resolve_edge(shape, model.EdgeReference.model_validate(item["reference"]))
        assert edge.length == pytest.approx(item["length_mm"])
        assert tuple(edge.position_at(.5)) == pytest.approx(item["point_mm"])
        found.add(edge)
    assert len(found) == 30


def test_tangent_short_arc_joins_on_the_original_circle_without_removing_a_distant_station(tmp_path):
    from math import pi

    stops = [0, 60, 60.1, 130, 180]
    arcs = [bd.Edge.make_circle(10, start_angle=a, end_angle=b) for a, b in zip(stops, stops[1:])]
    line = bd.Edge.make_line((-10, 0, 0), (10, 0, 0))
    panel = bd.Face(bd.Wire([*arcs, line]))
    feature = model.SurfaceSimplify(id="tidy", kind="surface_simplify", surface="skin", short_edge_length=.05)
    fixed, report = simplify_short_edges(panel, feature, .05)
    assert (report["original_edges"], report["result_edges"], report["remaining_short_edges"]) == (5, 3, 0)
    path = tmp_path / "arc.step"
    bd.export_step(fixed, path)
    delivered = bd.import_step(path)
    circles = [e for e in delivered.edges() if e.geom_type == bd.GeomType.CIRCLE]
    assert sorted(e.length for e in circles) == pytest.approx(sorted(10*pi*a/180 for a in (130, 50)))
    assert all(e.radius == pytest.approx(10) for e in circles)
    assert delivered.area == pytest.approx(50*pi)
