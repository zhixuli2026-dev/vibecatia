from math import pi

import build123d as bd
import pytest

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def plate(diameter=6, width=80):
    return {
        "parameters": {"hole_diameter": diameter, "width": width},
        "features": [
            {"kind": "sketch", "id": "profile", "profiles": [
                {"kind": "rectangle", "width": {"parameter": "width"}, "height": 50},
            ]},
            {"kind": "extrude", "id": "plate", "sketch": "profile", "distance": 6},
            {"kind": "holes", "id": "mounting_holes", "body": "plate",
             "diameter": {"parameter": "hole_diameter"},
             "centers": [[-30, -15], [-30, 15], [30, -15], [30, 15]]},
        ],
        "outputs": ["mounting_holes"],
    }


@pytest.mark.parametrize("diameter", [6, 8])
def test_parameter_edit_and_step_roundtrip(diameter, tmp_path):
    result = rebuild(Document.model_validate(plate(diameter)))
    assert result.measurements()["size"] == pytest.approx((80, 50, 6))
    assert result.measurements()["volume"] == pytest.approx(80 * 50 * 6 - 4 * pi * (diameter / 2)**2 * 6)

    path = tmp_path / "plate.step"
    result.export(path, "step")
    restored = bd.import_step(path)
    assert len(restored.solids()) == 1
    assert tuple(restored.bounding_box().size) == pytest.approx((80, 50, 6))
    bores = [face for face in restored.faces() if face.geom_type == bd.GeomType.CYLINDER]
    assert sorted(face.radius for face in bores) == pytest.approx([diameter / 2] * 4)
    centers = sorted((face.axis_of_rotation.position.X, face.axis_of_rotation.position.Y)
                     for face in bores)
    assert centers == [(-30, -15), (-30, 15), (30, -15), (30, 15)]


def test_defect_identifies_its_feature():
    inputs = plate()
    inputs["features"][2]["centers"].append([100, 100])
    with pytest.raises(GeometryError, match="孔没有切除 plate 的材料") as exc:
        rebuild(Document.model_validate(inputs))
    assert exc.value.feature == "mounting_holes"
    assert "(100, 100, 0) mm" in str(exc.value)
    assert "(0, 0, 1)" in str(exc.value)
    assert "X [-40, 40], Y [-25, 25], Z [0, 6]" in str(exc.value)


def test_multiple_profiles_and_blind_hole():
    inputs = {
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [
                {"kind": "polygon", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
            ], "openings": [{"kind": "circle", "diameter": 2, "center": [2, 2]}]},
            {"kind": "extrude", "id": "block", "sketch": "outline", "distance": 5},
            {"kind": "holes", "id": "drilled", "body": "block", "diameter": 2,
             "centers": [[7, 7]], "offset": 5, "depth": 2},
        ],
        "outputs": ["drilled"],
    }
    result = rebuild(Document.model_validate(inputs))
    assert result.measurements()["volume"] == pytest.approx(500 - 7 * pi)


def test_boolean_transform_and_edge_treatment(tmp_path):
    inputs = {
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [
                {"kind": "rectangle", "width": 20, "height": 20},
            ]},
            {"kind": "extrude", "id": "block", "sketch": "outline", "distance": 5},
            {"kind": "fillet", "id": "rounded", "body": "block", "parallel_to": "Z", "size": 2},
            {"kind": "transform", "id": "offset", "source": "rounded", "translation": [7, 0, 0]},
            {"kind": "boolean", "id": "removed", "base": "rounded", "tool": "offset", "operation": "cut"},
        ],
        "outputs": ["removed"],
    }
    result = rebuild(Document.model_validate(inputs))
    assert 0 < result.measurements()["volume"] < 2000
    path = tmp_path / "preview.glb"
    result.export(path, "glb")
    assert path.read_bytes()[:4] == b"glTF"


def test_revolution_and_chamfer():
    inputs = {
        "features": [
            {"kind": "sketch", "id": "outline", "plane": "XZ", "profiles": [
                {"kind": "rectangle", "width": 2, "height": 5, "center": [3, 2.5]},
            ]},
            {"kind": "revolve", "id": "ring", "sketch": "outline", "axis": "Z"},
        ],
        "outputs": ["ring"],
    }
    result = rebuild(Document.model_validate(inputs))
    assert result.measurements()["volume"] == pytest.approx(pi * (16 - 4) * 5)

    spec = plate()
    spec["features"].append(
        {"kind": "chamfer", "id": "chamfered", "body": "mounting_holes", "parallel_to": "Z", "size": 1}
    )
    spec["outputs"] = ["chamfered"]
    assert rebuild(Document.model_validate(spec)).measurements()["volume"] == pytest.approx(
        rebuild(Document.model_validate(plate())).measurements()["volume"] - 12
    )
