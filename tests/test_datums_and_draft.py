"""Verify native construction frames and selective taper on exact faces."""

from math import radians, tan

import build123d as bd
import pytest

from test_part_operations import box
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def test_native_point_axis_plane_and_coordinate_system_drive_geometry():
    definition = {
        "parameters": {"target": {"value": 5, "unit": "mm"}},
        "features": [
            {"kind": "datum_point", "id": "p", "position": [30, 10, 5]},
            {"kind": "datum_axis", "id": "pin", "start": {"kind": "datum_point", "source": "p"}, "end": [30, 10, 25]},
            {"kind": "coordinate_system", "id": "local", "origin": {"kind": "datum_point", "source": "p"},
             "x_direction": [0, 1, 0], "z_direction": [0, 0, 1]},
            {"kind": "datum_plane", "id": "upper", "through": [{"kind": "datum_point", "source": "p"},
             [40, 10, 5], [30, 20, 5]], "offset": {"parameter": "target"}},
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
            {"kind": "extrude", "id": "pad", "sketch": "outline", "up_to": {"kind": "datum_plane", "source": "upper"}},
            {"kind": "transform", "id": "spun", "source": "pad", "axis": {"kind": "datum_axis", "source": "pin"}, "angle": 180},
        ], "outputs": ["spun"], "publications": {
            "旋转轴": {"kind": "datum", "source": "pin"},
            "安装参考": {"kind": "datum", "source": "local", "component": "XZ"},
        },
    }
    first = rebuild(Document.model_validate(definition)).measurements()
    assert first["size"] == pytest.approx([20, 10, 10])
    assert first["center_of_volume_mm"] == pytest.approx([60, 20, 5])
    assert first["publications"]["旋转轴"]["origin"] == pytest.approx([30, 10, 5])
    assert first["publications"]["安装参考"]["direction"] == pytest.approx([1, 0, 0])
    assert first["datums"]["local"]["kind"] == "system"
    definition["parameters"]["target"]["value"] = 8
    second = rebuild(Document.model_validate(definition)).measurements()
    assert second["size"] == pytest.approx([20, 10, 13])
    definition["suppressed"] = ["upper"]
    with pytest.raises(GeometryError, match="upper") as error:
        rebuild(Document.model_validate(definition))
    assert error.value.feature == "pad"


def test_draft_on_two_vertical_faces_keeps_neutral_width():
    specification = Document.model_validate({"features": [*box(),
        {"kind": "draft", "id": "side-draft", "body": "body",
         "faces": [{"source": "body", "side": "+X"}, {"source": "body", "side": "-X"}], "angle": 5},
    ], "outputs": ["side-draft"]})
    result = rebuild(specification)
    faces = sorted(result.shape.faces().filter_by(bd.Axis.Z), key=lambda face: face.center().Z)
    assert [face.area for face in faces] == pytest.approx([200, 200 - 2 * 6 * tan(radians(5)) * 10])
    assert result.measurements()["volume"] == pytest.approx(1200 - 10 * 6**2 * tan(radians(5)))
