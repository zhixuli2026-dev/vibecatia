"""Verify exact spatial analysis on mechanical samples."""

from math import pi

import build123d as bd
import pytest

from test_geometry import plate
from vibecatia.assembly import motion
from vibecatia.inspection import evaluate_difference, evaluate_measurement, evaluate_section, pick_vertex
from vibecatia.inspection_model import GeometryMeasurement, Motion, Section
from vibecatia.geometry import rebuild
from vibecatia.model import Document, PlanarFaceReference
from vibecatia.topology import resolve_edge, resolve_face, select_edge
from vibecatia.worker import pick_edge as pick_output_edge, pick_face as pick_output_face


def test_section_and_revision_difference_keep_exact_bore_geometry(tmp_path):
    before, after = (Document.model_validate(plate(diameter)) for diameter in (6, 8))
    result = evaluate_section(after, Section(plane="XY", offset=3))
    assert "error" not in result, result
    assert result["area_mm2"] == pytest.approx(80 * 50 - 4 * pi * 4**2)
    assert result["regions"] == 1 and len(result["curves"]) == 8
    assert result["bounds"] == pytest.approx([-40, -25, 40, 25])
    assert evaluate_section(after, Section(plane="XY", offset=20))["area_mm2"] == 0
    path = tmp_path / "difference.glb"
    compared = evaluate_difference(after, before, path)
    assert compared["added"]["count"] == 0
    assert compared["removed"]["count"] == 4
    assert compared["removed"]["volume_mm3"] == pytest.approx(4 * pi * (4**2 - 3**2) * 6)
    assert path.read_bytes().startswith(b"glTF")
    identical = evaluate_difference(after, after)
    assert identical["added"]["count"] == identical["removed"]["count"] == 0


def test_slider_and_revolute_travel_measure_saved_geometry():
    moving = bd.Box(10, 10, 10).translate((25, 0, 0))
    reference = bd.Box(10, 10, 10)
    locations = {"slider": moving, "obstacle": reference}
    result = motion(locations, Motion(moving="slider", obstacle="obstacle", joint="prismatic", axis="X",
                                      start=0, stop=-20, samples=5))
    assert [sample["status"] for sample in result["samples"]] == [
        "clearance", "clearance", "clearance", "contact", "interference",
    ]
    assert result["first_collision"]["position"] == pytest.approx(-20)
    assert result["first_collision"]["overlap_mm3"] == pytest.approx(500)
    assert result["samples"][0]["gap_mm"] == pytest.approx(15)
    swivel = motion(locations, Motion(moving="slider", obstacle="obstacle", joint="revolute", axis="Z",
                                      origin=(12.5, 0, 0), start=0, stop=180, samples=3))
    assert swivel["unit"] == "deg"
    assert swivel["first_collision"]["position"] == pytest.approx(180)
    assert swivel["first_collision"]["overlap_mm3"] == pytest.approx(1000)
    assert tuple(moving.bounding_box().center()) == pytest.approx([25, 0, 0])


def test_exact_feature_probes_find_distance_angle_radius_and_thickness():
    part = Document.model_validate(plate(8))
    source = "mounting_holes"
    top = {"kind": "face", "reference": {"source": source, "side": "+Z"}}
    right = {"kind": "face", "reference": {"source": source, "side": "+X"}}
    lower = {"kind": "face", "reference": {"source": source, "side": "-Z"}}
    edge = {"kind": "edge", "reference": {"source": source, "adjacent": [top["reference"], right["reference"]]}}
    hole = {"kind": "edge", "reference": {"source": source, "samples": [[34, 15, 6], [30, 19, 6], [26, 15, 6]]}}
    vertex = pick_vertex(part, [39.9, 24.9, 5.9], 0.5)
    assert vertex == {"kind": "vertex", "source": source, "coordinates": [40.0, 25.0, 6.0]}

    def check(kind, first, expected, second=None, witness=None):
        report = evaluate_measurement(part, GeometryMeasurement(kind=kind, first=first, second=second, witness=witness))
        assert "error" not in report, report
        assert report["value"] == pytest.approx(expected)
        return report

    assert check("angle", top, 90, right)["unit"] == "deg"
    check("angle", top, 0, edge)
    check("distance", vertex, 6, lower)
    check("length", edge, 50)
    check("area", top, 4000 - 64 * pi)
    assert check("radius", hole, 4)["segments"][0][0] == pytest.approx((30, 15, 6))
    check("diameter", hole, 8)
    check("hole_clearance", top, 6)
    measured = check("thickness", top, 6, witness=(0, 0, 6))
    assert measured["segments"] == [((0, 0, 6), (0, 0, 0))]


def test_picker_uses_explicit_output_to_resolve_overlapping_bodies():
    raw = plate()
    raw["features"].append({"id": "copy", "kind": "transform", "source": "mounting_holes"})
    raw["outputs"].append("copy")
    document = Document.model_validate(raw)
    assert "error" in pick_output_face(document, (0, 0, 6), (0, 0, 1))
    assert pick_output_face(document, (0, 0, 6), (0, 0, 1), "copy")["reference"]["source"] == "copy"
    assert pick_output_edge(document, (40, 0, 6), 0.2, "copy")["reference"]["source"] == "copy"
    assert pick_vertex(document, (39.9, 24.9, 6), 0.5, source="copy")["source"] == "copy"
    assert "error" in pick_output_face(document, (0, 0, 6), (0, 0, 1), "removed")


def test_local_thickness_stops_at_first_material_exit():
    part = Document(features=[
        {"id": "base", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
        {"id": "pad", "kind": "extrude", "sketch": "base", "distance": 8},
        {"id": "case", "kind": "shell", "body": "pad", "opening": "+Z", "thickness": 2},
    ], outputs=["case"])
    first = {"kind": "face", "reference": {"source": "case", "side": "+X"}}
    valid = evaluate_measurement(part, GeometryMeasurement(kind="thickness", first=first, witness=(10, 0, 4)))
    assert "error" not in valid, valid
    assert valid["value"] == pytest.approx(2)
    assert valid["segments"][0][1] == pytest.approx((8, 0, 4))
    invalid = evaluate_measurement(part, GeometryMeasurement(kind="thickness", first=first, witness=(10, 5, 4)))
    assert "重新选择" in invalid["error"]["message"]


def test_coplanar_face_from_a_pattern_keeps_the_picked_region():
    initial = plate()
    document = Document(parameters=initial["parameters"], features=[*initial["features"], {
        "kind": "rectangular_pattern", "id": "copies", "source": "mounting_holes",
        "directions": [{"axis": "X", "count": 2, "spacing": 100}],
    }], outputs=["copies"])
    result = pick_output_face(document, (100, 0, 6), (0, 0, 1), "copies")
    assert "error" not in result, result
    reference = PlanarFaceReference.model_validate(result["reference"])
    assert reference.region_point == (100, 0, 6)
    instance = resolve_face(rebuild(document).shape, reference)
    assert tuple(instance.center()) == pytest.approx((100, 0, 6))
    original = rebuild(Document.model_validate(initial)).shape
    with pytest.raises(ValueError, match="已不可用"):
        resolve_face(original, reference)


def test_circular_rim_tracks_hole_diameter_and_plane_offset():
    from vibecatia.model import EdgeReference

    initial = rebuild(Document.model_validate(plate(6))).shape
    selection = select_edge([("mounting_holes", initial)], [30, 18, 6], 0.25)
    edge = EdgeReference.model_validate(selection["reference"])
    assert edge.rim is not None and edge.rim.plane.side == "+Z"
    updated = plate(8)
    updated["features"][1]["distance"] = 9
    newer = rebuild(Document.model_validate(updated)).shape
    matched = resolve_edge(newer, edge)
    assert matched.radius == pytest.approx(4)
    assert tuple(matched.arc_center) == pytest.approx((30, 15, 9))
    updated["features"][2]["centers"] = [[-30, -15], [30, -15], [-30, 15], [25, 15]]
    moved = rebuild(Document.model_validate(updated)).shape
    with pytest.raises(ValueError, match="已不可用"):
        resolve_edge(moved, edge)
