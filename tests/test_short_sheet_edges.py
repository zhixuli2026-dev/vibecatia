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
