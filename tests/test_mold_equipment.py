from math import cos, radians, sin
from uuid import uuid4

import build123d as bd
import ezdxf
import pytest
from pypdf import PdfReader

from vibecatia import drawing, drawing_model, model
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.geometry import GeometryError, rebuild


def housing_tool(y=-8):
    equipment = {
        "series": "M80-63",
        "plate_mm": 6,
        "eject_stroke_mm": 6,
        "ejectors": [
            {"id": "left", "center": [-6, 5], "diameter_mm": 3},
            {"id": "rib", "center": [6, 0], "diameter_mm": 2},
        ],
        "circuits": [
            {
                "id": "supply",
                "half": "core",
                "diameter_mm": 3,
                "points": [[-26, y, -3], [8, y, -3], [8, -19, -3]],
            }
        ],
        "feed": {"inlet_xy": [-8, -4], "gate_xy": [0, -4]},
    }
    return {
        "features": [
            {"id": "profile", "kind": "sketch", "profiles": [{"kind": "rectangle", "width": 40, "height": 26}]},
            {"id": "blank", "kind": "extrude", "sketch": "profile", "distance": 12},
            {"id": "housing", "kind": "shell", "body": "blank", "opening": "-Z", "thickness": 2},
            {
                "id": "web",
                "kind": "rib",
                "body": "housing",
                "plane": "XY",
                "offset": 6,
                "points": [[-12, 0], [12, 0]],
                "thickness": 4,
                "height": 4,
            },
            {
                "id": "tool",
                "kind": "mold_tooling",
                "body": "web",
                "stock_margin": 6,
                "parting_offset": 11,
                "opening_mm": 18,
                "axis": "Z",
                "equipment": equipment,
            },
        ],
        "outputs": ["tool"],
    }


def test_cooling_bores_ejector_travel_and_real_stepped_base(tmp_path):
    doc = model.Document.model_validate(housing_tool())
    result = rebuild(doc)
    equipment = result.measurements()["molds"]["tool"]["equipment"]
    assert equipment["status"] == "clear", equipment["issues"]
    assert equipment["ejectors"]["pin_left"]["wall_mm"] == pytest.approx(2)
    assert equipment["ejectors"]["pin_rib"]["wall_mm"] == pytest.approx(6)
    measured = equipment["circuits"]["water_supply"]
    assert measured["connected"] and measured["length_mm"] == pytest.approx(34 + 11)
    assert measured["pin_checks"][0]["axis_distance_mm"] == pytest.approx(13)
    assert measured["pin_checks"][0]["gap_mm"] == pytest.approx(10)
    assert measured["pin_checks"][0]["steel_web_mm"] == pytest.approx(9.95)
    assert equipment["min_opened_cavity_gap_mm"] > 10
    assert equipment["feed"]["connected"]
    path = tmp_path / "housing-mold.step"
    result.export(path, "step")
    exchanged = bd.import_step(path)
    shapes = {s.label: s for s in exchanged.children}
    assert set(shapes) == {item["id"] for item in equipment["bom"]}
    assert len(shapes) == 13
    assert shapes["pin_left"].bounding_box().max.Z == pytest.approx(10)
    core = shapes["core"].solids()[0]
    for i in range(-25, 9):
        assert not core.is_inside((i, -8, -3))
    for j in range(-18, -7):
        assert not core.is_inside((8, j, -3))
    assert core.is_inside((0, -6.2, -3))
    assert not shapes["cavity"].solids()[0].is_inside((0, -4, 13.5))
    assert not shapes["cavity"].solids()[0].is_inside((-4, -4, 15))
    assert not shapes["top_clamp"].solids()[0].is_inside((-8, -4, 20))
    assert shapes["top_clamp"].solids()[0].is_inside((-4, -4, 20))
    collision = rebuild(model.Document.model_validate(housing_tool(5))).measurements()["molds"]["tool"][
        "equipment"
    ]
    assert collision["status"] == "conflict"
    assert any(
        issue["first"] == "pin_left" and issue["second"] == "water_supply" and issue["overlap_mm3"] > 0
        for issue in collision["issues"]
    )


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"circuits": [{"id": "blind", "diameter_mm": 2, "points": [[-26, -8, -3], [0, -8, -3]]}]}, "进出口"),
        ({"series": "custom", "custom_size_mm": [30, 20]}, "夹板"),
        ({"ejectors": [{"id": "miss", "center": [0, 15], "diameter_mm": 2}]}, "未命中"),
    ],
)
def test_impossible_tooling_is_diagnosed(change, reason):
    doc = housing_tool()
    doc["features"][-1]["equipment"].update(change)
    with pytest.raises(GeometryError, match=reason):
        rebuild(model.Document.model_validate(doc))


def test_rotated_housing_ejectors_use_tool_coordinates_and_world_pick_points():
    part = housing_tool()
    tool = part["features"].pop()
    turn = radians(30)
    part["features"].append({"kind":"transform", "id":"tilted", "source":"web", "axis":"X",
                             "translation":[0,0,0], "angle":30})
    tool.update(body="tilted", opening_direction=[0,-sin(turn),cos(turn)])
    tool["equipment"].update(circuits=[],feed=None)
    part["features"].append(tool)
    result = rebuild(model.Document.model_validate(part))
    report = result.measurements()["molds"]["tool"]["equipment"]
    assert report["status"] == "clear"
    assert report["ejectors"]["pin_left"]["tip_mm"] == pytest.approx(
        [-6, 5*cos(turn)-10*sin(turn), 5*sin(turn)+10*cos(turn)],abs=1e-6)
    assert report["ejectors"]["pin_left"]["wall_mm"] == pytest.approx(2)
    assert report["ejectors"]["pin_rib"]["wall_mm"] == pytest.approx(6)


def test_released_mold_drawing_preserves_member_identity_and_check_state(tmp_path):
    identity = uuid4()

    def release(y, revision, path, member=None):
        source = PartSource(kind="part", project_id=identity, revision=revision)
        sheet = drawing_model.Drawing(
            title="Mold base", source=source, include_tooling_bom=True, views=[{"id": "front", "kind": "front"}]
        )
        root = Assembly(instances=[{"id": "tool", "name": "Mold", "source": source}])
        part = housing_tool(y)
        part["features"][-1]["equipment_member"] = member
        output = drawing.evaluate(
            sheet, root, {source: ("Mold", model.Document.model_validate(part))}, {}, path, path.suffix[1:]
        )
        assert "error" not in output, output
        return output["measurements"]["tooling_bom"]

    bad = release(5, 2, tmp_path / "interference.dxf")
    assert len(bad) == 13 and all(row["status"] == "conflict" and row["revision"] == 2 for row in bad)
    fixed = release(-8, 3, tmp_path / "fixed.pdf")
    assert {row["id"] for row in fixed} == {row["id"] for row in bad}
    assert all(row["status"] == "clear" and row["revision"] == 3 for row in fixed)
    page = PdfReader(tmp_path / "fixed.pdf").pages[0].extract_text()
    assert "pin_left" in page and "pin_rib" in page and "R3" in page
    old = [
        item.dxf.text
        for item in ezdxf.readfile(tmp_path / "interference.dxf").modelspace().query('TEXT[layer=="BOM"]')
    ]
    assert any("R2" in value and "余量不足" in value for value in old)
    extracted = release(-8, 3, tmp_path / "ejector.dxf", "pin_left")
    assert len(extracted) == 1 and extracted[0]["id"] == "pin_left"
