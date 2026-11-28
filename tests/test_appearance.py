from hashlib import sha256
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image

from vibecatia import assembly
from vibecatia.appearance_model import RenderRequest, RenderScene
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.model import Document


def housing():
    return Document.model_validate(
        {
            "features": [
                {
                    "kind": "sketch",
                    "id": "outline",
                    "profiles": [{"kind": "rectangle", "width": 40, "height": 30}],
                },
                {"kind": "extrude", "id": "block", "sketch": "outline", "distance": 20},
                {"kind": "shell", "id": "housing", "body": "block", "opening": "+Z", "thickness": 2},
            ],
            "outputs": ["housing"],
        }
    )


def studio():
    return {
        "id": "studio",
        "width": 240,
        "height": 200,
        "background": "#142233",
        "camera": {"eye": [45, -65, 45], "target": [0, 0, 9], "projection": "orthographic", "height_mm": 62},
        "ambient": 0.4,
        "lights": [{"direction": [1, -1, 2], "intensity": 0.8}],
        "materials": {"lacquer": {"color": "#d92828"}, "enamel": {"color": "#1833d6", "roughness": 0.25}},
        "bindings": [
            {"instance": "case", "material": "lacquer"},
            {"instance": "case", "face": {"source": "case", "side": "-Y"}, "material": "enamel"},
        ],
    }


def test_reopen_housing_with_camera_local_face_finishes_lighting_and_depth(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=3)
    definitions = {source: ("Housing", housing())}
    saved = Assembly(instances=[{"id": "case", "name": "Housing", "source": source}], render_scenes=[studio()])
    revision = RenderRequest(scene="studio", revision=4, assembly_id=uuid4())

    def photo(document, filename, request=revision):
        path = tmp_path / filename
        result = assembly.evaluate(document, definitions, {}, path, "png", request)
        assert result["foreground_pixels"] > 5000, result
        with Image.open(path) as im:
            assert im.size == (240, 200)
            assert im.info["revision"] == str(request.revision) and im.info["assembly"] == str(
                revision.assembly_id
            )
            assert im.info["scene"] == "studio"
            return np.array(im), sha256(path.read_bytes()).hexdigest()

    pixels, digest = photo(saved, "original.png")
    assert tuple(pixels[0, 0]) == (20, 34, 51)

    def sample_at(xyz):
        # Independent orthographic projection of known points on the near and right walls.
        eye, center = np.array([45, -65, 45]), np.array([0, 0, 9])
        direction = (center - eye) / np.linalg.norm(center - eye)
        right = np.cross(direction, [0, 0, 1])
        right /= np.linalg.norm(right)
        up = np.cross(right, direction)
        x = int(120 + np.dot(xyz - center, right) * 200 / 62)
        y = int(100 - np.dot(xyz - center, up) * 200 / 62)
        return pixels[y, x].astype(float)

    red = sample_at(np.array([20, 0, 7]))
    blue = sample_at(np.array([0, -15, 7]))
    assert red[0] > 3 * red[2] and blue[2] > 3 * blue[0]
    reopened = Assembly.model_validate_json(saved.model_dump_json())
    assert photo(reopened, "reopened.png")[1] == digest
    changed = reopened.model_dump(mode="json")
    changed["render_scenes"][0]["lights"][0]["intensity"] = 0.2
    dimmed = Assembly.model_validate(changed)
    darker, _ = photo(dimmed, "dimmed.png", revision.model_copy(update={"revision": 5}))
    foreground = np.any(pixels != [20, 34, 51], axis=2)
    assert np.array_equal(foreground, np.any(darker != [20, 34, 51], axis=2))
    assert darker[foreground].mean() < pixels[foreground].mean()
    metrics = assembly.evaluate(dimmed, definitions, {})["measurements"]
    assert metrics["size"] == pytest.approx([40, 30, 20])
    assert metrics["volume"] == pytest.approx(40 * 30 * 20 - 36 * 26 * 18)
    assert metrics["bom"][0]["revision"] == 3
    changed["render_scenes"][0]["camera"].update(projection="perspective", eye=[-55, 50, 35])
    rotated, _ = photo(Assembly.model_validate(changed), "rotated.png")
    assert not np.array_equal(foreground, np.any(rotated != [20, 34, 51], axis=2))


def test_duplicate_face_and_missing_instance_bindings_cannot_replace_a_saved_scene():
    raw = studio()
    raw["bindings"].append(raw["bindings"][1])
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    doc = Assembly(instances=[{"id": "case", "name": "Housing", "source": source}], render_scenes=[raw])
    assert "重复" in assembly.evaluate(doc, {source: ("Housing", housing())}, {})["error"]["message"]
    raw["bindings"][1] = {"instance": "gone", "material": "enamel"}
    with pytest.raises(ValueError, match="实例"):
        Assembly(instances=doc.instances, render_scenes=[raw])
    raw["camera"].update(eye=[0, 0, 9])
    with pytest.raises(ValueError, match="相机"):
        RenderScene.model_validate(raw)
