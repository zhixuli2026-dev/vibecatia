from uuid import uuid4

import build123d as bd
import ezdxf
import pytest

from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.drawing import evaluate
from vibecatia.drawing_model import Drawing
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def frame(span=100, *, height=60):
    return {"features": [{"id": "rail", "kind": "curve", "closed": True,
                          "points": [[0, 0, 0], [span, 0, 0], [span, height, 0], [0, height, 0]]},
                         {"id": "stand", "kind": "structural_frame", "skeleton": "rail", "width": 10, "height": 8,
                          "wall": 1, "material": "S235", "welds": [{"id": "W1", "vertex": 1, "leg": 3, "length": 6}]}],
            "outputs": ["stand"]}


@pytest.mark.parametrize("span", [100, 125])
def test_member_cuts_weld_and_associated_fabrication_drawing(span, tmp_path):
    document = Document.model_validate(frame(span))
    result = rebuild(document)
    report = result.engineering["structural_frames"]["stand"]
    step = tmp_path / "frame.step"
    result.export(step, "step")
    readback = bd.import_step(step)
    pieces = {item.label: item for item in readback.children}
    assert len(readback.solids()) == len(pieces) == 5
    for index, (member, centerline) in enumerate(zip(report["members"], (span, 60, span, 60))):
        shape = pieces[member["mark"]]
        # Independent planes, axial extent and volume from the delivered solid.
        tangent = bd.Vector((1,0,0) if index % 2 == 0 else (0,1,0))
        axial = [vertex.center().dot(tangent) for vertex in shape.vertices()]
        assert max(axial) - min(axial) == pytest.approx(member["cut_length_mm"])
        assert member["cut_length_mm"] == pytest.approx(centerline + 10)
        angles = sorted(abs(face.normal_at().dot(tangent)) for face in shape.faces() if len(face.inner_wires()) == 1)
        assert angles == pytest.approx([2**-0.5, 2**-0.5])
        assert member["end_angles_deg"] == pytest.approx([45,45])
        assert shape.volume == pytest.approx(centerline * (10 * 8 - 8 * 6))
    bead = pieces["W1"]
    assert bead.bounding_box().size.Z == pytest.approx(6)
    assert bead.volume == pytest.approx(27)
    assert bead.bounding_box().min.X == pytest.approx(span-8)
    assert report["total_cut_length_mm"] == pytest.approx(2 * span + 160)
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    sheet = Drawing(title="机架下料", source=source, include_frame_schedule=True, views=[{"id": "top", "kind": "top"}])
    root = Assembly(instances=[{"id": "frame", "name": "Frame", "source": source}])
    dxf = tmp_path / "fabrication.dxf"
    generated = evaluate(sheet, root, {source: ("Frame", document)}, {}, dxf, "dxf")
    assert "error" not in generated, generated
    assert generated["measurements"]["frame_schedule"]["stand"]["members"] == report["members"]
    layers = ezdxf.readfile(dxf).modelspace()
    labels = [entity.dxf.text for entity in layers.query('TEXT[layer=="CUT_LIST"]')]
    assert "stand-01" in labels and f"{span+10} mm" in labels and "45° / 45°" in labels
    weld_text = [entity.dxf.text for entity in layers.query('TEXT[layer=="WELD"]')]
    assert "W1" in weld_text and "6 mm" in weld_text and "z3" in weld_text
    assert any(item["layer"] == "WELD" and item.get("view") == "top" for item in generated["sheet"]["lines"])


def test_frame_rejects_crossing_end_cuts_and_weld_longer_than_member_height():
    with pytest.raises(GeometryError, match="斜切面相交"):
        rebuild(Document.model_validate(frame(height=4)))
    invalid = frame()
    invalid["features"][1]["welds"][0]["length"] = 9
    with pytest.raises(GeometryError, match="可焊面"):
        rebuild(Document.model_validate(invalid))
