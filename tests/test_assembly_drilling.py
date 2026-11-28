from math import pi
from uuid import uuid4

import build123d as bd
import pytest

from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, AssemblySource, ManufacturingGeometryPick, PartSource
from vibecatia.conversation import FaceSelection
from vibecatia.drawing import evaluate as draw
from vibecatia.drawing_model import Drawing
from vibecatia.model import Document


def test_three_plate_operation_follows_guide_and_spares_second_occurrence(tmp_path):
    part = PartSource(kind="part", project_id=uuid4(), revision=1)
    fixture = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    plate = Document.model_validate({"features": [{"id": "outline", "kind": "sketch",
                        "profiles": [{"kind": "rectangle", "width": 50, "height": 30}]},
                        {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 12}], "outputs": ["plate"]})

    def instance(identifier, source, x, z):
        return {"id": identifier, "name": identifier, "source": source, "translation": [x, 0, z], "fixed": True}

    stack = Assembly(instances=[instance(name, part, 0, z) for name, z in (("top", 26), ("middle", 13), ("bottom", 0))])
    definitions = {part: ("Stock", plate), fixture: ("Fixture", stack)}
    hole = {"id": "locating", "guide": {"path": ["guide"], "part": part, "geometry": {"source": "plate", "side": "+Z"}},
            "centers": [[-8, 0], [8, 0]], "targets": [
                {"path": ["left", name], "part": part, "body": "plate", "diameter": diameter, **extra}
                for name, diameter, extra in (("top", 6, {"seat": {"kind": "counterbore", "diameter": 10, "depth": 3}}),
                    ("middle", 6, {}), ("bottom", 5, {"depth": 9,
                        "thread": {"nominal_diameter": 6, "pitch": 1, "depth": 7}}))]}
    removed = [2 * pi * (9 * 12 + (25 - 9) * 3), 2 * pi * 9 * 12, 2 * pi * 2.5**2 * 9]
    for shift in (0, 2):
        top = Assembly(instances=[instance("left", fixture, 0, 0), instance("right", fixture, 70, 0),
                                  instance("guide", part, shift, 42)], drilling=[hole])
        path = tmp_path / f"drill-{shift}.step"
        result = evaluate(top, definitions, {}, path, "step")
        assert "error" not in result, result
        measure = result["measurements"]
        assert measure["bom"] == [{"project_id": str(part.project_id), "revision": 1, "name": "Stock", "quantity": 7}]
        targets = measure["drilling"]["locating"]["targets"]
        assert [t["volume_removed_mm3"] for t in targets] == pytest.approx(removed)
        assert [t["callout"] for t in targets[-1]["threads"]] == ["M6×1 ↧7"] * 2
        solids = bd.import_step(path).solids()
        assert len(solids) == 7
        for solid in solids:
            bounds = solid.bounding_box()
            if bounds.min.X > 30 or bounds.min.Z > 40:
                assert solid.volume == pytest.approx(50 * 30 * 12)
                assert not solid.faces().filter_by(bd.GeomType.CYLINDER)
                continue
            index = {26: 0, 13: 1, 0: 2}[round(bounds.min.Z)]
            walls = solid.faces().filter_by(bd.GeomType.CYLINDER)
            assert solid.volume == pytest.approx(50 * 30 * 12 - removed[index])
            assert {round(face.axis_of_rotation.position.X, 5) for face in walls} == {shift - 8, shift + 8}
            expected = ({(3, 9), (5, 3)}, {(3, 12)}, {(2.5, 9)})[index]
            assert {(round(face.radius, 4), round(face.bounding_box().size.Z, 4)) for face in walls} == expected
        picked = evaluate(top, definitions, {}, pair=ManufacturingGeometryPick(
            kind="edge", path=("left", "top"), point=(shift + 13, 0, 38), normal=(0, 0, 1), tolerance=0.1))
        assert picked["part"] == part.model_dump(mode="json") and picked["geometry"]["source"] == "plate"
        hit = evaluate(top, definitions, {}, pair=FaceSelection(kind="face", source="left",
                       point=(shift + 13, 0, 37), normal=(-1, 0, 0)))
        assert hit["path"] == ("left", "top") and hit["surface"]["type"] == "cylinder"
        assert hit["document"] == part.model_dump(mode="json")
    mounted = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=2)
    wrapper = Assembly(instances=[instance("wrapper", mounted, 0, 0)])
    drawing = Drawing(title="Drill assembly", source=mounted, include_bom=True, views=[{"id": "top", "kind": "top"}])
    sheet = draw(drawing, wrapper, {**definitions, mounted: ("Machined", top)}, {})
    assert sheet["measurements"]["bom"][0]["quantity"] == 7
    stale = {**hole, "targets": [{**hole["targets"][0], "path": ["left", "retired"]}]}
    error = evaluate(Assembly(instances=top.instances, drilling=[stale]), definitions, {})["error"]
    assert error["feature"] == "locating" and "left/retired" in error["message"]
    assert not stack.drilling and len(plate.features) == 2
