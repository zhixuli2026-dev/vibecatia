from math import pi
from uuid import uuid4

import build123d as bd
import pytest

from vibecatia.feature_recognition import recognize
from vibecatia.geometry import rebuild
from vibecatia.model import Document


def plate_with_cuts(overlap=False):
    plate = bd.Box(60, 40, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    plate = bd.chamfer(plate.edges().filter_by(bd.Axis.Z), 1)
    hole = bd.Pos(8 if overlap else -14, 0, 5) * bd.Cylinder(3, 10)
    pocket = bd.Pos(0, 0, 8) * bd.Box(18, 12, 4)
    return plate.cut(pocket, hole)


@pytest.mark.parametrize("overlap", [False, True])
def test_recover_native_cuts_and_verify_original_and_edited_step(tmp_path, overlap):
    placement = bd.Pos(17, -8, 4) * bd.Rot(23, 11, 34)
    step = tmp_path / "original.step"
    bd.export_step(placement * plate_with_cuts(overlap), step)
    asset = uuid4()
    assets = {asset: step}
    original = Document(features=[{"kind": "step_import", "id": "input", "asset_id": asset, "name": step.name}], outputs=["input"])
    proposal = recognize(original, "input", assets)
    assert "error" not in proposal, proposal
    assert proposal["difference_mm3"] < 1e-6
    assert len(proposal["intersections"]) == int(overlap)
    hole, pocket = proposal["candidates"]
    assert [hole["profile"]["diameter"], hole["depth"], pocket["depth"]] == pytest.approx([6, 10, 4])
    native = Document.model_validate(proposal["document"])
    assert native.outputs == [pocket["id"]]
    edit = next(item for item in proposal["document"]["features"] if item["id"] == hole["id"])
    assert edit["kind"] == "holes"
    edit["diameter"] = 8
    changed = rebuild(Document.model_validate(proposal["document"]), assets)
    changed.export(tmp_path / "changed.step", "step")
    solid = placement.inverse() * bd.import_step(tmp_path / "changed.step")
    expected_hole = bd.Pos(8 if overlap else -14, 0, 5) * bd.Cylinder(4, 10)
    expected = plate_with_cuts(overlap).cut(expected_hole)
    assert solid.cut(expected).volume + expected.cut(solid).volume == pytest.approx(0, abs=1e-6)
    assert [face.radius for face in solid.faces() if face.geom_type == bd.GeomType.CYLINDER] == pytest.approx([4])
    floor = [face for face in solid.faces() if face.geom_type == bd.GeomType.PLANE and abs(face.center().Z - 6) < 1e-6]
    assert len(floor) == 1
    if not overlap:
        assert plate_with_cuts().volume - solid.volume == pytest.approx(70 * pi)
        assert floor[0].area == pytest.approx(18 * 12)
        edit["diameter"] = 4
        narrowed = rebuild(Document.model_validate(proposal["document"]), assets)
        assert narrowed.shape.volume - plate_with_cuts().volume == pytest.approx(50 * pi)
    assert original.outputs == ["input"] and len(original.features) == 1
