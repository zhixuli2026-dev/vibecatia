"""Reproject exact model revisions and verify printable and DXF vector sheets."""

from uuid import uuid4

import ezdxf
import pytest

from test_api import client  # noqa: F401
from test_geometry import plate
from test_sheet_metal import definition as sheet_metal
from vibecatia.assembly_model import Assembly, AssemblySource, PartSource
from vibecatia.drawing import evaluate
from vibecatia.drawing_model import Drawing
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def drawing(source):
    return {
        "title": "安装板图纸", "source": source, "paper": "A4",
        "views": [{"id": "front", "kind": "front"}, {"id": "top", "kind": "top"},
                  {"id": "right", "kind": "right"}, {"id": "section", "kind": "section", "section_height": 3}],
        "notes": [{"id": "note1", "text": "去除锐边", "position": [15, 26]}],
    }


def test_vector_sheet_pdf_and_dxf_have_real_geometry(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    document = Drawing.model_validate(drawing(source))
    root = Assembly(instances=[{"id": "model", "name": "安装板", "source": source}])
    definitions = {source: ("安装板", Document.model_validate(plate(8)))}
    pdf = tmp_path / "plate.pdf"
    result = evaluate(document, root, definitions, {}, pdf, "pdf")
    assert "error" not in result, result
    assert pdf.read_bytes().startswith(b"%PDF-")
    sheet = result["sheet"]
    assert (sheet["width"], sheet["height"]) == (297, 210)
    indexed = {item["kind"]: item for item in sheet["views"]}
    assert indexed["front"]["size"] == pytest.approx((80, 6))
    assert indexed["top"]["size"] == pytest.approx((80, 50))
    assert indexed["right"]["size"] == pytest.approx((50, 6))
    assert indexed["section"]["size"] == pytest.approx((80, 50))
    assert indexed["front"]["hidden_edges"] >= 4
    assert {entry["layer"] for entry in sheet["lines"]} >= {"FRAME", "VISIBLE", "HIDDEN", "DIMENSION"}
    assert any(text["text"] == "去除锐边" and text["layer"] == "NOTE" for text in sheet["texts"])
    dxf = tmp_path / "plate.dxf"
    assert "error" not in evaluate(document, root, definitions, {}, dxf, "dxf")
    opened = ezdxf.readfile(dxf)
    assert opened.units == ezdxf.units.MM
    circles = list(opened.modelspace().query("CIRCLE"))
    assert len(circles) >= 8
    assert all(circle.dxf.radius == pytest.approx(4 * sheet["scale"]) for circle in circles)
    assert any(entity.dxf.text == "去除锐边" for entity in opened.modelspace().query("TEXT"))


def test_drawing_preserves_notes_when_switching_model_revision(client):
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    project = client.post("/api/projects", headers=owner, json={"name": "图纸项目"}).json()["id"]
    base = f"/api/projects/{project}"
    root = base + "/drawings"

    def part(known, width):
        response = client.post(base + "/revisions", headers=owner, json={
            "base_revision": known, "command_id": str(uuid4()), "document": plate(8, width),
        })
        assert response.status_code == 201, response.text

    part(0, 80)
    created = client.post(root, headers=owner, json={"name": "安装板图纸"})
    assert created.status_code == 201, created.text
    path = root + "/" + created.json()["id"]
    definition = drawing({"kind": "part", "project_id": project, "revision": 1})
    candidate = {"base_revision": 0, "document": definition}
    assert client.post(path + "/preview", headers=other, json=candidate).status_code == 404
    assert client.post(path + "/preview", headers=owner, json=candidate).status_code == 200
    request = {**candidate, "command_id": str(uuid4())}
    assert client.post(path + "/revisions", headers=owner, json=request).status_code == 201
    assert client.post(path + "/revisions", headers=owner, json=request).json()["revision"] == 1

    part(1, 100)
    first = client.get(path + "/revisions/1/sheet", headers=owner).json()
    assert first["views"][0]["size"] == pytest.approx((80, 6))
    definition["source"]["revision"] = 2
    updated = client.post(path + "/revisions", headers=owner, json={
        "base_revision": 1, "command_id": str(uuid4()), "document": definition,
    })
    assert updated.status_code == 201, updated.text
    assert updated.json()["measurements"]["views"][0]["size"] == pytest.approx((100, 6))
    assert updated.json()["document"]["notes"] == definition["notes"]
    delivered = client.get(path + "/revisions/2/export/pdf", headers=owner)
    assert delivered.status_code == 200 and delivered.content.startswith(b"%PDF-")


def test_hole_callouts_and_bill_of_materials_follow_pinned_geometry(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    master = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    assembly = Assembly(instances=[{"id": "a", "name": "左", "source": source},
                                    {"id": "b", "name": "右", "source": source, "translation": [100, 0, 0]}])
    wrapper = Assembly(instances=[{"id": "model", "name": "装配", "source": master}])
    document = Drawing.model_validate({"title": "钻孔组件", "source": master, "include_bom": True,
                                      "views": [{"id": "plan", "kind": "top", "center_marks": True, "hole_callouts": True}]})
    for diameter in (6, 8):
        definitions = {master: ("钻孔组件", assembly), source: ("安装板", Document.model_validate(plate(diameter)))}
        filename = tmp_path / f"holes-{diameter}.dxf"
        result = evaluate(document, wrapper, definitions, {}, filename, "dxf")
        assert "error" not in result, result
        sheet = result["sheet"]
        assert sheet["views"][0]["holes"] == [{"diameter_mm": diameter, "count": 8}]
        assert sheet["bom"] == [{"item": 1, "name": "安装板", "revision": 1, "quantity": 2}]
        entities = ezdxf.readfile(filename).modelspace()
        assert len([item for item in entities.query("LINE") if item.dxf.layer == "CENTER"]) == 16
        assert any(item.dxf.text == f"8×Ø{diameter}" for item in entities.query("TEXT"))


def test_tapped_holes_follow_actual_walls_and_pinned_occurrences(tmp_path):
    from math import pi
    import build123d as bd

    block = [{"kind": "sketch", "id": "sk", "profiles": [{"kind": "rectangle", "width": 40, "height": 30}]},
             {"kind": "extrude", "id": "body", "sketch": "sk", "distance": 24}]
    tap = {"kind": "holes", "id": "tap", "body": "body", "support": {"source": "body", "side": "+Z"},
           "diameter": 6.8, "depth": 18, "centers": [[4, 0]],
           "thread": {"nominal_diameter": 8, "pitch": 1.25, "depth": {"parameter": "engagement"}}}
    repeat = {"kind": "rectangular_pattern", "id": "row", "source": "tap", "directions": [{"axis": "X", "spacing": 48, "count": 2}]}
    def part(depth, feature=tap, following=()):
        return Document.model_validate({"features": [*block, feature, *following], "parameters": {"engagement": depth},
                                        "outputs": [(following[-1] if following else feature)["id"]]})

    result = rebuild(part(12))
    assert result.shape.volume == pytest.approx(40 * 30 * 24 - pi * 3.4**2 * 18)
    cyl, = result.shape.faces().filter_by(bd.GeomType.CYLINDER)
    assert cyl.radius == pytest.approx(3.4)
    assert cyl.bounding_box().size.Z == pytest.approx(18)
    for depth, feature, diagnostic in [(19, tap, "底孔深度"), (26, {**tap, "depth": None}, "连续圆柱壁"),
                                      (17, {**tap, "seat": {"kind": "counterbore", "depth": 2, "diameter": 9}}, "孔座深度")]:
        with pytest.raises(GeometryError, match=diagnostic):
            rebuild(part(depth, feature))
    enlarged = {**tap, "id": "reamed", "body": "tap", "diameter": 9, "thread": None,
                "support": {"source": "tap", "side": "+Z"}}
    assert not rebuild(part(12, following=[enlarged])).threads
    src = PartSource(kind="part", project_id=uuid4(), revision=1)
    asm = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    fixture = Assembly(instances=[{"id": "left", "name": "left", "source": src},
                                  {"id": "right", "name": "right", "source": src, "translation": [0, 50, 0], "rotation": [0, 0, 180]}])
    root = Assembly(instances=[{"id": "root", "name": "fixture", "source": asm}])
    drawing = Drawing(title="Taps", source=asm, views=[{"id": "top", "kind": "top", "hole_callouts": True}])
    for engagement in (12, 14):
        path = tmp_path / f"threads-{engagement}.dxf"
        solved = evaluate(drawing, root, {src: ("plate", part(engagement, following=[repeat])), asm: ("Fixture", fixture)}, {}, path, "dxf")
        assert "error" not in solved, solved
        label = f"M8×1.25 ↧{engagement}"
        assert solved["measurements"]["views"][0]["holes"] == [{"diameter_mm": 6.8, "count": 4, "thread": label}]
        assert f"4×{label}" in [item.dxf.text for item in ezdxf.readfile(path).modelspace().query("TEXT")]


def test_manual_marks_follow_model_and_export_vector_symbols(tmp_path):
    project = uuid4()
    source = PartSource(kind="part", project_id=project, revision=1)
    marks = [
        {"id": "width", "kind": "dimension", "view": "plan", "measure": "width", "tolerance": [0.2, 0.3]},
        {"id": "bore", "kind": "dimension", "view": "plan", "measure": "hole_diameter", "hole": [-30, -15], "tolerance": [0.1, 0.1]},
        {"id": "pitch", "kind": "dimension", "view": "plan", "measure": "hole_x", "hole": [-30, -15]},
        {"id": "datum_a", "kind": "datum", "view": "plan", "letter": "A", "position": [166, 110]},
        {"id": "position", "kind": "geometric_tolerance", "view": "plan", "characteristic": "position",
         "value_mm": 0.15, "diametral": True, "datums": ["A"], "hole": [30, 15], "position": [189, 122]},
        {"id": "finish", "kind": "roughness", "view": "plan", "side": "right", "ra_um": 1.6, "position": [243, 94]},
    ]

    def run(diameter, width, revision, filename, format, moved=False):
        pinned = source.model_copy(update={"revision": revision})
        raw = plate(diameter, width)
        if moved:
            raw["features"][2]["centers"][0] = [-25, -15]
        document = Drawing(title="有公差的安装板", source=pinned, views=[{"id": "plan", "kind": "top"}], annotations=marks)
        assembly = Assembly(instances=[{"id": "model", "name": "安装板", "source": pinned}])
        return evaluate(document, assembly, {pinned: ("安装板", Document.model_validate(raw))}, {}, filename, format)

    first_path = tmp_path / "marks.pdf"
    first = run(6, 80, 1, first_path, "pdf")
    assert "error" not in first, first
    assert first_path.read_bytes().startswith(b"%PDF-")
    assert {item["id"]: item["text"] for item in first["measurements"]["annotations"]} == {
        "width": "80 +0.3/−0.2", "bore": "Ø6 ±0.1", "pitch": "10", "datum_a": "A", "position": "Ø0.15 · A", "finish": "Ra 1.6",
    }
    second_path = tmp_path / "updated.dxf"
    updated = run(8, 100, 2, second_path, "dxf")
    assert "error" not in updated, updated
    measured = {item["id"]: item.get("value_mm") for item in updated["measurements"]["annotations"]}
    assert (measured["width"], measured["bore"], measured["pitch"]) == pytest.approx((100, 8, 20))
    layers = {entity.dxf.layer for entity in ezdxf.readfile(second_path).modelspace()}
    assert {"DIMENSION", "DATUM", "TOLERANCE", "ROUGHNESS"} <= layers
    missing = run(8, 100, 3, None, None, moved=True)
    assert missing["error"]["feature"] == "bore"
    assert "重新选择孔" in missing["error"]["message"]
    with pytest.raises(ValueError, match="undefined datum"):
        Drawing(title="缺失基准", source=source, views=[{"id": "plan", "kind": "top"}], annotations=[marks[4]])


def test_nested_balloon_tracks_bom_number_by_occurrence_path(tmp_path):
    part_a = PartSource(kind="part", project_id=uuid4(), revision=1)
    part_b = PartSource(kind="part", project_id=uuid4(), revision=2)
    sub = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    master = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    local = Assembly(instances=[{"id": "child", "name": "左侧板", "source": part_a, "translation": [110, 0, 0]}])
    outer = Assembly(instances=[{"id": "right", "name": "右侧板", "source": part_b},
                                {"id": "group", "name": "子装配", "source": sub, "translation": [0, 65, 0]}])
    wrapper = Assembly(instances=[{"id": "model", "name": "总成", "source": master}])
    definitions = {master: ("总成", outer), sub: ("子装配", local), part_a: ("A 板", Document.model_validate(plate())),
                   part_b: ("B 板", Document.model_validate(plate(8)))}
    document = Drawing(title="明细图", source=master, include_bom=True, views=[{"id": "plan", "kind": "top"}], annotations=[
        {"kind": "balloon", "id": "left_item", "view": "plan", "occurrence": ["group", "child"], "position": [269, 83]},
        {"kind": "datum", "id": "gap_datum", "view": "plan", "letter": "A", "position": [269, 105]},
    ])
    path = tmp_path / "balloon.dxf"
    result = evaluate(document, wrapper, definitions, {}, path, "dxf")
    assert "error" not in result, result
    assert result["measurements"]["annotations"][0]["item"] == 2
    assert result["measurements"]["annotations"][1]["text"] == "A"
    items = {tuple(item["path"]): item for item in result["sheet"]["views"][0]["occurrences"]}
    nested = items["group", "child"]
    direct = items["right",]
    scale = result["sheet"]["scale"]
    assert nested["name"] == "子装配 / 左侧板"
    assert tuple(nested["anchor"][axis] - direct["anchor"][axis] for axis in (0, 1)) == pytest.approx((110 * scale, 65 * scale))
    assert any(entity.dxf.layer == "BALLOON" and entity.dxf.text == "2" for entity in ezdxf.readfile(path).modelspace().query("TEXT"))
    definitions[master] = ("总成", outer.model_copy(update={"instances": list(reversed(outer.instances))}))
    fresh = evaluate(document, wrapper, definitions, {})
    assert fresh["measurements"]["annotations"][0]["item"] == 1


def test_exact_detail_crop_and_developed_sheet_have_independent_slots(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    wrapper = Assembly(instances=[{"id": "model", "name": "钣金", "source": source}])
    definition = Drawing(title="生产图", source=source, views=[
        {"id": "top", "kind": "top"},
        {"id": "cut", "kind": "section", "section_height": 0},
        {"id": "detail_A", "kind": "detail", "detail_from": "top", "detail_center": [16, 0],
         "detail_size": [18, 10], "magnification": 3},
        {"id": "flat", "kind": "flat_pattern", "flat_feature": "sheet", "center_marks": True, "hole_callouts": True},
    ])
    # Use a crop at the part's real edge. This creates a partial straight edge in the detail.
    filename = tmp_path / "sheetmetal.dxf"
    source_document = Document.model_validate(sheet_metal())
    data = evaluate(definition, wrapper, {source: ("钣金", source_document)}, {}, filename, "dxf")
    assert "error" not in data, data
    sheet = data["sheet"]
    views = {view["id"]: view for view in sheet["views"]}
    assert views["detail_A"]["size"] == pytest.approx((18, 10))
    assert views["detail_A"]["scale"] == pytest.approx(3 * sheet["scale"])
    assert views["flat"]["size"] == pytest.approx((90.9690260418, 40))
    assert views["flat"]["holes"] == [{"diameter_mm": 6, "count": 1}]
    locations = {entry["text"].split(" · ")[0]: entry["position"] for entry in sheet["texts"]
                 if entry["text"].split(" · ")[0] in ("俯视图", "局部详图", "钣金展开")}
    assert len(set(locations.values())) == 3
    contents = ezdxf.readfile(filename).modelspace()
    assert any(item.dxf.layer == "DETAIL" for item in contents.query("LWPOLYLINE"))
    assert any(item.dxf.layer == "BEND_UP" and item.dxf.text == "上折 90°" for item in contents.query("TEXT"))
    assert any(item.dxf.radius == pytest.approx(3 * sheet["scale"]) for item in contents.query("CIRCLE"))
