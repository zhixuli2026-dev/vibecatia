"""Reuse a machining history with two independently bound supports and hole pitches."""

from uuid import uuid4

import build123d as bd
import pytest
from test_api import client  # noqa: F401

from vibecatia import feature_templates, model
from vibecatia.geometry import rebuild


def template():
    return {
        "parameters": {"pitch": {"value": 30, "unit": "mm"},
                       "half-pitch": {"expression": "[pitch] / 2"},
                       "left": {"expression": "-[half-pitch]"}},
        "features": [
            {"kind": "sketch", "id": "plate", "profiles": [{"kind": "rectangle", "width": 60, "height": 20}]},
            {"kind": "extrude", "id": "stock", "sketch": "plate", "distance": 6},
            {"kind": "holes", "id": "boring", "body": "stock", "diameter": 4,
             "centers": [[{"parameter": "left"}, 0], [{"parameter": "half-pitch"}, 0]]},
        ],
        "outputs": ["boring"],
        "templates": {"bracket": {"name": "双孔支座", "outputs": ["boring"], "parameters": {"space": "pitch"},
                                 "planes": {"mount": "plate"}}},
    }


def base():
    return {
        "parameters": {"target-pitch": {"value": 38, "unit": "mm"}},
        "features": [
            {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 80, "height": 40}]},
            {"kind": "extrude", "id": "base", "sketch": "outline", "distance": 5},
            {"kind": "transform", "id": "other", "source": "base", "translation": [0, 0, 20]},
        ],
        "outputs": ["base", "other"],
    }


def test_template_instantiates_twice_with_exact_faces_and_linked_parameter():
    source = model.Document.model_validate(template())
    common = {"base_revision": 0, "template_project_id": str(uuid4()), "template_revision": 1,
              "template": "bracket"}
    first = feature_templates.Instantiate.model_validate({
        **common, "prefix": "lower", "draft": base(),
        "parameters": {"space": {"parameter": "target-pitch"}}, "planes": {"mount": {"source": "base", "side": "+Z"}},
    })
    instance = feature_templates.instantiate(source, first)
    second = feature_templates.Instantiate.model_validate({
        **common, "prefix": "upper", "draft": instance.model_dump(),
        "parameters": {"space": {"value": 4.4, "unit": "cm"}}, "planes": {"mount": {"source": "other", "side": "+Z"}},
    })
    complete = feature_templates.instantiate(source, second)
    built = rebuild(complete)
    assert complete.outputs == ["base", "other", "lower-boring", "upper-boring"]
    assert built.features["lower-boring"].bounding_box().min.Z == pytest.approx(5)
    assert built.features["upper-boring"].bounding_box().min.Z == pytest.approx(25)
    for name, expected in [("lower-boring", [-19, 19]), ("upper-boring", [-22, 22])]:
        axes = [face.axis_of_rotation.position.X for face in built.features[name].faces() if face.geom_type == bd.GeomType.CYLINDER]
        assert sorted(axes) == pytest.approx(expected)
    assert complete.parameters["lower-pitch"].expression == "[target-pitch]"
    assert complete.parameters["lower-left"].expression == "-[lower-half-pitch]"
    assert complete.parameters["upper-pitch"].value == 4.4
    with pytest.raises(ValueError, match="前缀"):
        feature_templates.instantiate(source, second.model_copy(update={"prefix": "lower"}))
    with pytest.raises(ValueError, match="量纲"):
        feature_templates.instantiate(source, first.model_copy(update={"parameters": {"space": model.UnitValue(value=12, unit="deg")}}))


def test_template_preview_is_owner_scoped_and_commits_as_ordinary_features(client):
    headers = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}

    def post(path, data, expected=201, auth=headers):
        result = client.post(path, headers=auth, json=data)
        assert result.status_code == expected, result.text
        return result.json()

    def part(name, auth=headers):
        return post("/api/projects", {"name": name}, auth=auth)

    master = part("模板母版")
    work = part("应用模板")
    stranger = part("其他身份", other)
    source = "/api/projects/" + master["id"]
    target = "/api/projects/" + work["id"]
    post(source + "/revisions", {"base_revision": 0, "command_id": str(uuid4()), "document": template()})
    request = {"base_revision": 0, "draft": base(), "template_project_id": master["id"], "template_revision": 1,
               "template": "bracket", "prefix": "trial", "planes": {"mount": {"source": "base", "side": "+Z"}},
               "parameters": {"space": {"value": 42, "unit": "mm"}}}
    post("/api/projects/" + stranger["id"] + "/templates/instantiate", request, 404, other)
    result = post(target + "/templates/instantiate", request, 200)
    assert result["measurements"]["solid_count"] == 3
    assert client.get(target, headers=headers).json()["current_revision"] == 0
    commit = post(target + "/revisions", {"base_revision": 0, "command_id": str(uuid4()), "document": result["document"]})
    assert commit["revision"] == 1 and "trial-boring" in commit["document"]["outputs"]
    post(target + "/templates/instantiate", request, 409)
