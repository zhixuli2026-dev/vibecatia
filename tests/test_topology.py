"""Resolve selected geometry without relying on a tessellated triangle index."""

from math import pi

import build123d as bd
import pytest

from vibecatia.geometry import rebuild
from vibecatia.model import Document, EdgeReference, PlanarFaceReference
from vibecatia.topology import resolve_edge, select_edge, select_face, support_plane


def test_curved_workbench_pick_highlights_only_the_hit_face_and_supplies_context_without_a_mesh():
    solids = bd.Cylinder(6, 8, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)) + bd.Cylinder(
        3, 4, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)).translate((0, 0, 8))
    shapes = [("shaft", solids)]
    for r, z, height in ((6, 4, 8), (3, 10, 4)):
        point, normal = (r, 0, z), (1, 0, 0)
        with pytest.raises(ValueError, match="没有可引用的平面"):
            select_face(shapes, point, normal)
        hit = select_face(shapes, point, normal, contextual=True, highlight=True)
        assert hit["source"] == "shaft" and hit["surface"]["type"] == "cylinder"
        assert hit["point_mm"] == pytest.approx(point) and hit["surface"]["normal"] == pytest.approx(normal)
        assert hit["surface"]["area_mm2"] == pytest.approx(2*pi*r*height)
        vertices = hit["vertices"]
        assert all(x*x + y*y == pytest.approx(r*r) for x,y,_ in vertices)
        assert max(v[2] for v in vertices) - min(v[2] for v in vertices) == pytest.approx(height)
        assert all(0 <= index < len(vertices) for triangle in hit["triangles"] for index in triangle)
        followup = select_face(shapes, hit["point_mm"], hit["surface"]["normal"], contextual=True)
        assert followup == {k:v for k,v in hit.items() if k not in ("vertices","triangles")}
    plane = select_face(shapes, (0,0,12), (0,0,1), contextual=True, highlight=True)
    assert plane["reference"] == {"source":"shaft","side":"+Z"}
    assert plane["triangles"] and "surface" not in plane


def test_pick_and_rebuild_attached_sketch_after_thickness_change():
    spec = {
        "parameters": {"thickness": 6},
        "features": [
            {"kind": "sketch", "id": "base", "profiles": [{"kind": "rectangle", "width": 80, "height": 50}]},
            {"kind": "extrude", "id": "plate", "sketch": "base", "distance": {"parameter": "thickness"}},
        ],
        "outputs": ["plate"],
    }
    first = rebuild(Document.model_validate(spec))
    picked = select_face([("plate", first.shape)], (2, 3, 6), (0, 0, 1))
    assert picked["reference"] == {"source": "plate", "side": "+Z"}
    assert picked["triangles"] and all(vertex[2] == pytest.approx(6) for vertex in picked["vertices"])
    spec["features"].extend([
        {"kind": "constrained_sketch", "id": "cap", "support": picked["reference"],
         "points": {"a": [-5, -5], "b": [5, -5], "c": [5, 5], "d": [-5, 5]}, "outline": ["a", "b", "c", "d"]},
        {"kind": "extrude", "id": "boss", "sketch": "cap", "distance": 2},
    ])
    spec["outputs"].append("boss")
    assert rebuild(Document.model_validate(spec)).measurements()["size"] == pytest.approx((80, 50, 8))
    spec["parameters"]["thickness"] = 11
    second = rebuild(Document.model_validate(spec))
    assert second.features["boss"].bounding_box().min.Z == pytest.approx(11)
    assert second.measurements()["size"] == pytest.approx((80, 50, 13))


def test_support_requires_one_planar_face_at_the_envelope():
    first = bd.Box(20, 10, 6)
    second = first.translate((30, 0, 0))
    shapes = bd.Compound(children=[first, second])
    reference = PlanarFaceReference(source="body", side="+Z")
    with pytest.raises(ValueError, match="多个候选"):
        support_plane(shapes, reference)
    with pytest.raises(ValueError, match="不可用"):
        support_plane(bd.Sphere(10), reference)
    with pytest.raises(ValueError, match="多个面"):
        select_face([("first", first), ("duplicate", first)], (0, 0, 3), (0, 0, 1))


def test_blind_hole_follows_supported_face_and_cuts_inward():
    document = Document.model_validate({
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
            {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6},
            {"kind": "holes", "id": "blind", "body": "plate", "support": {"source": "plate", "side": "+Z"},
             "diameter": 4, "centers": [[0, 0]], "depth": 2},
        ],
        "outputs": ["blind"],
    })
    result = rebuild(document)
    assert result.measurements()["volume"] == pytest.approx(1200 - 8 * pi)
    bore, = (face for face in result.shape.faces() if face.geom_type == bd.GeomType.CYLINDER)
    assert bore.bounding_box().min.Z == pytest.approx(4)
    assert bore.bounding_box().max.Z == pytest.approx(6)


def test_sloped_exact_plane_regenerates_a_supported_blind_hole():
    normal = bd.Vector(0.5, 0, 3**0.5 / 2)
    raw = {
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
            {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6},
            {"kind": "transform", "id": "sloped", "source": "plate", "axis": "Y", "angle": 30},
        ],
        "outputs": ["sloped"],
    }
    original = rebuild(Document.model_validate(raw))
    picked = select_face([("sloped", original.shape)], tuple(normal * 6), tuple(normal))
    assert picked["reference"]["normal"] == pytest.approx(tuple(normal))
    assert "side" not in picked["reference"]
    raw["features"][1]["distance"] = 11
    raw["features"].append({"kind": "holes", "id": "bored", "body": "sloped", "support": picked["reference"],
                             "diameter": 4, "centers": [[0, 0]], "depth": 2})
    raw["outputs"] = ["bored"]
    measured = rebuild(Document.model_validate(raw))
    assert measured.measurements()["volume"] == pytest.approx(2200 - 8 * pi)
    assert support_plane(measured.features["sloped"], PlanarFaceReference.model_validate(picked["reference"])).origin.dot(normal) == pytest.approx(11)


def test_selected_edge_uses_adjacent_faces_to_follow_parameter_changes():
    raw = {
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
            {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6},
        ],
        "outputs": ["plate"],
    }
    original = rebuild(Document.model_validate(raw))
    selected = select_edge([("plate", original.shape)], (10, 0, 6), 0.5)
    reference = EdgeReference.model_validate(selected["reference"])
    assert {face.side for face in reference.adjacent} == {"+X", "+Z"}
    assert selected["vertices"]
    raw["features"][1]["distance"] = 9
    raw["features"].append({"kind": "chamfer", "id": "edge_chamfer", "body": "plate", "edge_ref": selected["reference"], "size": 1})
    raw["outputs"] = ["edge_chamfer"]
    measured = rebuild(Document.model_validate(raw))
    assert resolve_edge(measured.features["plate"], reference).center().Z == pytest.approx(9)
    assert measured.measurements()["volume"] == pytest.approx(20 * 10 * 9 - 0.5 * 10)
