"""External stop faces position repeated clamps in the parent assembly's coordinate frame."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from test_assembly import item, part_model
from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, AssemblySource, PartSource
from vibecatia.model import Document
from vibecatia.step_assembly import convert


def fixture():
    jaw = PartSource(kind="part", project_id=uuid4(), revision=1)
    clamp = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    model = Document.model_validate({**part_model(), "publications": {
        "止挡面": {"kind": "plane", "reference": {"source": "body", "side": "-X"}}}})
    source = Assembly(instances=[{**item("base", jaw), "fixed": True}, item("slide", jaw, 22)],
                      mates=[{"kind": "plane", "id": "opening", "gap": 2, "first": {"instance": "base", "side": "+X"},
                              "second": {"instance": "slide", "side": "-X"}}])
    refs = {jaw: ("Jaw", model), clamp: ("Clamp", source)}
    left = {"kind": "external_plane", "target": {"instance": "left_stop", "side": "-X"}}
    right = {"kind": "external_plane", "target": {"instance": "right_stop", "publication": "止挡面"}, "offset": 2}
    # The right station faces +Y. Its stop's -X publication points toward -Y in world coordinates.
    components = [{**item("left", clamp), "fixed": True, "mate_drives": {"opening": left}},
                  {**item("right", clamp, 100, rotation=(0, 0, 90)), "fixed": True, "mate_drives": {"opening": right}},
                  {**item("left_stop", jaw, 30), "fixed": True},
                  {**item("right_stop", jaw, rotation=(0, 0, 90)), "translation": [100, 52, 0], "fixed": True}]
    return refs, source, components


def test_parent_stops_drive_independent_work_positions_and_neutral_geometry(tmp_path):
    definitions, source, components = fixture()
    for stop, gap in ((30, 10), (35, 15)):
        components[2]["translation"] = [stop, 0, 0]
        top = Assembly(instances=components)
        filename = tmp_path / f"clamps-{stop}.step"
        measured = evaluate(top, definitions, {}, filename, "step")
        assert "error" not in measured, measured
        values = measured["measurements"]
        for station, expected in (("left", gap), ("right", 30)):
            drive = values["external_drives"][f"{station}/opening"]
            assert abs(drive["residual_mm"]) < 1e-5
            assert drive["resolved_gap_mm"] == pytest.approx(expected, abs=1e-5)
            assert values["driven_placements"][station]["slide"]["translation"][0] == pytest.approx(20 + expected)
        assert values["subassembly_bom"][0]["quantity"] == 2
        assert values["bom"][0]["quantity"] == 6
        package, root = convert(filename, filename.name, tmp_path)
        stations = package.assemblies[root].revisions[1].instances[:2]
        for placed, travel in zip(stations, (gap, 30)):
            exported = package.assemblies[placed.source.assembly_id].revisions[1].instances
            assert exported[1].translation[0] == pytest.approx(20 + travel)
        assert source.mates[0].gap == 2


def test_external_drive_rejects_missing_self_nonparallel_and_unreachable_faces():
    definitions, _, components = fixture()
    left = components[0]["mate_drives"]["opening"]
    for target in ("gone", "left"):
        left["target"] = {"instance": target, "side": "-X"}
        with pytest.raises(ValidationError, match="另一个组件"):
            Assembly(instances=components)
    left["target"] = {"instance": "left_stop", "side": "+Z"}
    assert "不平行" in evaluate(Assembly(instances=components), definitions, {})["error"]["message"]
    left["target"] = {"instance": "left_stop", "side": "-X"}
    left["moving"] = "first"
    assert "无法满足" in evaluate(Assembly(instances=components), definitions, {})["error"]["message"]
