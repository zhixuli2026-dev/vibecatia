"""Exercise named geometric interfaces through component revision replacement."""

from uuid import uuid4

import pytest

from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.geometry import rebuild
from vibecatia.model import Document


def plate(thickness, published=True):
    publications = {
        "上安装面": {"kind": "plane", "reference": {"source": "plate", "side": "+Z"}},
        "底安装面": {"kind": "plane", "reference": {"source": "plate", "side": "-Z"}},
        "定位点": {"kind": "point", "position": [0, 0, {"parameter": "thickness"}]},
        "定位轴": {"kind": "axis", "direction": "Z"},
    }
    return Document.model_validate({
        "parameters": {"thickness": thickness},
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]},
            {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": {"parameter": "thickness"}},
        ],
        "outputs": ["plate"], "publications": publications if published else {},
    })


def test_plane_and_axis_mates_use_exact_published_geometry_of_pinned_revision():
    base, moving = uuid4(), uuid4()
    first = PartSource(kind="part", project_id=base, revision=1)
    replacement = PartSource(kind="part", project_id=base, revision=2)
    missing = PartSource(kind="part", project_id=base, revision=3)
    second = PartSource(kind="part", project_id=moving, revision=1)
    definitions = {first: ("底座", plate(6)), replacement: ("底座", plate(10)),
                   missing: ("旧接口", plate(10, published=False)), second: ("支架", plate(3))}

    def make(source):
        return Assembly.model_validate({
            "instances": [
                {"id": "base", "name": "底座", "source": source, "fixed": True},
                {"id": "moving", "name": "支架", "source": second},
            ],
            "mates": [
                {"kind": "plane", "id": "mount", "gap": 3, "first": {"instance": "base", "publication": "上安装面"},
                 "second": {"instance": "moving", "publication": "底安装面"}},
                {"kind": "coaxial", "id": "axis", "first": {"instance": "base", "publication": "定位轴"},
                 "second": {"instance": "moving", "publication": "定位轴"}},
            ],
        })

    before = evaluate(make(first), definitions, {})["measurements"]
    after = evaluate(make(replacement), definitions, {})["measurements"]
    assert before["placements"]["moving"]["translation"] == pytest.approx([0, 0, 9])
    assert after["placements"]["moving"]["translation"] == pytest.approx([0, 0, 13])
    assert after["constraints"]["degrees_of_freedom"] == 1
    assert rebuild(definitions[replacement][1]).measurements()["publications"]["定位点"]["origin"] == pytest.approx([0, 0, 10])
    broken = evaluate(make(missing), definitions, {})
    assert "上安装面" in broken["error"]["message"] and "重新绑定" in broken["error"]["message"]
