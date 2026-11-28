"""Use one definition to verify folded solids, cut geometry and the developed DXF."""

from math import pi
from uuid import uuid4

import ezdxf
import pytest

from test_api import client  # noqa: F401
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document
from vibecatia.sheet_metal import export_flat


def definition(angle=90, factor=0.4):
    return {"features": [{"id": "sheet", "kind": "sheet_metal", "width": 40, "thickness": 2, "k_factor": factor,
                          "panels": [{"id": "base", "length": 60, "bend": {"radius": 3, "angle": angle}},
                                     {"id": "flange", "length": 25}],
                          "holes": [{"id": "mount", "panel": "flange", "along": 10, "across": 20, "diameter": 6}]}],
            "outputs": ["sheet"]}


@pytest.mark.parametrize("angle", [90, -90])
def test_bend_radius_k_factor_and_hole_share_one_definition(angle, tmp_path):
    result = rebuild(Document.model_validate(definition(angle)))
    profile = result.flat_profiles["sheet"]
    allowance = pi / 2 * (3 + 0.4 * 2)
    assert profile["length"] == pytest.approx(85 + allowance)
    assert profile["bends"][0]["allowance"] == pytest.approx(allowance)
    assert profile["bends"][0]["direction"] == ("up" if angle > 0 else "down")
    assert profile["holes"][0]["x"] == pytest.approx(70 + allowance)
    assert result.measurements()["size"] == pytest.approx([65, 40, 30])
    volume = (85 + 4 * pi / 2) * 2 * 40 - pi * 3**2 * 2
    assert result.measurements()["volume"] == pytest.approx(volume)

    path = tmp_path / "flat.dxf"
    export_flat(profile, path)
    drawing = ezdxf.readfile(path)
    model = drawing.modelspace()
    assert drawing.units == ezdxf.units.MM
    outline, = model.query("LWPOLYLINE")
    assert outline.closed
    assert max(point[0] for point in outline.get_points("xy")) == pytest.approx(85 + allowance)
    bend, = model.query("LINE")
    assert bend.dxf.layer == ("BEND_UP" if angle > 0 else "BEND_DOWN")
    hole, = model.query("CIRCLE")
    assert hole.dxf.center.x == pytest.approx(70 + allowance)
    assert hole.dxf.radius == 3


def test_k_factor_changes_only_length_and_near_bend_hole_fails():
    first = rebuild(Document.model_validate(definition(factor=0.4)))
    second = rebuild(Document.model_validate(definition(factor=0.5)))
    assert second.measurements()["volume"] == pytest.approx(first.measurements()["volume"])
    assert second.flat_profiles["sheet"]["length"] - first.flat_profiles["sheet"]["length"] == pytest.approx(pi / 10)
    invalid = definition()
    invalid["features"][0]["holes"][0]["along"] = 2
    with pytest.raises(GeometryError, match="必须完整位于同一板段内"):
        rebuild(Document.model_validate(invalid))


@pytest.mark.parametrize("angle", [90, -90])
def test_process_table_and_reliefs_are_shared_by_fold_and_cutting_file(angle, tmp_path):
    draft = definition(angle=angle)
    original = rebuild(Document.model_validate(draft)).measurements()
    feature = draft["features"][0]
    feature["allowance_table"] = [{"id": "process", "thickness": 2, "radius": 3, "angle": 90, "allowance": 7}]
    feature["cuts"] = [
        {"id": "window", "kind": "rectangle", "panel": "base", "along": 18, "across": 13, "length": 12, "width": 6},
        {"id": "slot", "kind": "slot", "panel": "flange", "along": 17, "across": 30, "length": 12, "width": 4,
         "direction": "across"},
        {"id": "corner", "kind": "corner_relief", "panel": "base", "end": "start", "side": "near", "length": 5, "depth": 4},
        {"id": "fold_relief", "kind": "bend_relief", "panel": "base", "side": "far", "before": 3, "after": 4, "depth": 4},
    ]
    model = rebuild(Document.model_validate(draft))
    profile = model.flat_profiles["sheet"]
    assert profile["length"] == pytest.approx(92)
    assert profile["allowance_method"] == "table"
    assert profile["bends"][0]["allowance_row"] == "process"
    assert profile["holes"][0]["x"] == pytest.approx(77)
    assert profile["bends"][0]["end_y"] == pytest.approx(36)
    assert len(profile["outline"]) == 10
    assert model.measurements()["volume"] == pytest.approx(original["volume"] - 144 - 2 * (32 + 4 * pi) - 40 - 8 * (7 + 2 * pi))

    exported = tmp_path / "cutting.dxf"
    export_flat(profile, exported)
    dxf = ezdxf.readfile(exported).modelspace()
    outlines = list(dxf.query("LWPOLYLINE"))
    assert all(item.closed for item in outlines)
    slot = next(item for item in outlines if any(abs(value) > 0 for _, _, value in item.get_points("xyb")))
    assert [value for _, _, value in slot.get_points("xyb")] == [0, 1, 0, 1]
    bend, = dxf.query("LINE")
    assert bend.dxf.end.y == pytest.approx(36)

    feature["allowance_table"][0]["radius"] = 2
    with pytest.raises(GeometryError, match="唯一的板厚、内半径和绝对角度补偿记录"):
        rebuild(Document.model_validate(draft))
    feature["allowance_table"][0]["radius"] = 3
    feature["cuts"][1]["along"] = 10
    feature["cuts"][1]["across"] = 22
    with pytest.raises(GeometryError, match="切口 slot 与 mount 重叠或接触"):
        rebuild(Document.model_validate(draft))


def test_flat_dxf_endpoint_belongs_to_the_saved_project_revision(client, tmp_path):
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    project = client.post("/api/projects", headers=owner, json={"name": "折弯板"}).json()["id"]
    base = f"/api/projects/{project}"
    saved = client.post(base + "/revisions", json={"base_revision": 0, "command_id": str(uuid4()),
                                                    "document": definition()}, headers=owner)
    assert saved.status_code == 201, saved.text
    pattern = base + "/revisions/1/sheet-metal/sheet/flat.dxf"
    assert client.get(pattern, headers=other).status_code == 404
    response = client.get(pattern, headers=owner)
    assert response.status_code == 200, response.text
    assert response.headers["Content-Disposition"] == 'attachment; filename="sheet-r1.dxf"'
    file = tmp_path / "sheet.dxf"
    file.write_bytes(response.content)
    assert len(ezdxf.readfile(file).modelspace().query("CIRCLE")) == 1
