"""Round trip STEP product definitions, nested placements, names, and instance colors."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from test_assembly import part_model
from test_exports_live import settings  # noqa: F401
from vibecatia.api import create_app
from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, AssemblySource, PartSource
from vibecatia.model import Document
from vibecatia.package_process import calculate
from vibecatia.step_assembly import convert


def example(path):
    part = PartSource(kind="part", project_id=uuid4(), revision=1)
    assembly = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=2)
    group = Assembly(instances=[
        {"id": "lower", "name": "底板 A", "source": part, "fixed": True, "color": [1, 0, 0, 1]},
        {"id": "upper", "name": "侧板 B", "source": part, "fixed": True, "color": [0, 0, 1, 1],
         "translation": [28, 6, 3], "rotation": [0, 0, 90]},
    ])
    root = Assembly(instances=[
        {"id": "first", "name": "左部件", "source": assembly, "translation": [0, 40, 0], "fixed": True},
        {"id": "second", "name": "右部件", "source": assembly, "translation": [100, 0, 20],
         "rotation": [0, 0, -90], "fixed": True},
    ])
    mapping = {part: ("零件 定义", Document.model_validate(part_model())), assembly: ("部件 定义", group)}
    original = evaluate(root, mapping, {}, path, "step", label="法兰示例 总装")
    assert "error" not in original, original
    return original


def test_step_product_round_trip_has_distinct_labels_and_reused_definitions(tmp_path):
    path = tmp_path / "assembly.step"
    original = example(path)
    package, identifier = convert(path, path.name, tmp_path)
    assert len(package.parts) == 2 and len(package.assemblies) == 2
    saved = package.assemblies[identifier]
    assert saved.name == "法兰示例 总装"
    first, second = saved.revisions[1].instances
    assert first.source == second.source
    assert first.name == "左部件" and second.name == "右部件"
    assert second.translation == pytest.approx((100, 0, 20))
    assert second.rotation == pytest.approx((0, 0, -90))
    subassembly = package.assemblies[first.source.assembly_id]
    assert subassembly.name == "部件 定义"
    left, right = subassembly.revisions[1].instances
    assert left.source == right.source and package.parts[left.source.project_id].name == "零件 定义"
    assert left.name == "底板 A" and right.name == "侧板 B"
    assert left.color == pytest.approx((1, 0, 0, 1)) and right.color == pytest.approx((0, 0, 1, 1))
    assert right.translation == pytest.approx((28, 6, 3))
    assert right.rotation == pytest.approx((0, 0, 90))
    report = calculate(package, tmp_path)["assembly"][str(identifier)]["1"]
    assert report["instance_count"] == 4
    assert report["size"] == pytest.approx(original["measurements"]["size"])
    assert report["volume"] == pytest.approx(original["measurements"]["volume"])


def test_step_preserves_colors_for_shared_part_at_two_local_origins(tmp_path):
    part = PartSource(kind="part", project_id=uuid4(), revision=1)
    child = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    group = Assembly(instances=[
        {"id": "blue", "name": "蓝色底板", "source": part, "fixed": True, "color": [0, 0, 1, 1]},
    ])
    root = Assembly(instances=[
        {"id": "red", "name": "红色底板", "source": part, "fixed": True, "color": [1, 0, 0, 1]},
        {"id": "side", "name": "侧边组件", "source": child, "fixed": True, "translation": [100, 0, 20]},
    ])
    path = tmp_path / "styles.step"
    definitions = {part: ("底板", Document.model_validate(part_model())), child: ("含蓝色底板", group)}
    assert "error" not in evaluate(root, definitions, {}, path, "step")
    package, identifier = convert(path, path.name, tmp_path)
    red, side = package.assemblies[identifier].revisions[1].instances
    blue, = package.assemblies[side.source.assembly_id].revisions[1].instances
    assert red.source == blue.source
    assert side.translation == pytest.approx([100, 0, 20])
    assert red.color == pytest.approx([1, 0, 0, 1])
    assert blue.color == pytest.approx([0, 0, 1, 1])


def test_step_upload_stores_original_and_editable_parts(settings, tmp_path):
    source = tmp_path / "physical.step"
    original = example(source)
    headers = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    with TestClient(create_app(settings)) as client:
        uploaded = client.post("/api/projects/import-step-assembly?filename=physical.step", headers=headers,
                               content=source.read_bytes())
        assert uploaded.status_code == 201, uploaded.text
        imported = uploaded.json()
        root = "/api/projects/" + imported["id"]
        assembly_path = root + "/assemblies/"
        saved_path = assembly_path + imported["assembly_id"] + "/revisions/1"
        assert client.get(saved_path, headers=other).status_code == 404
        saved = client.get(saved_path, headers=headers).json()
        assert saved["measurements"]["size"] == pytest.approx(original["measurements"]["size"])
        assert saved["measurements"]["bom"][0]["quantity"] == 4

        main = client.get(root + "/revisions/1", headers=headers).json()["document"]["features"][0]
        retained = client.get(root + "/assets/" + main["asset_id"] + "/file", headers=headers)
        assert retained.content == source.read_bytes()
        sub_id = saved["document"]["instances"][0]["source"]["assembly_id"]
        part_id = client.get(assembly_path + sub_id + "/revisions/1", headers=headers).json()["document"]["instances"][0]["source"]["project_id"]
        leaf = "/api/projects/" + part_id + "/revisions"
        definition = client.get(leaf + "/1", headers=headers).json()["document"]
        definition["features"].append({"kind": "holes", "id": "machined", "body": "reference", "diameter": 4, "centers": [[0, 0]]})
        definition["outputs"] = ["machined"]
        next_revision = client.post(leaf, headers=headers, json={
            "base_revision": 1, "command_id": str(uuid4()), "document": definition,
        })
        assert next_revision.status_code == 201, next_revision.text
        assert next_revision.json()["measurements"]["volume"] < saved["measurements"]["volume"] / 4
        exported = client.get(saved_path + "/export/step", headers=headers)
        assert exported.status_code == 200 and exported.content.startswith(b"ISO-10303-21;")
        restored = tmp_path / "second.step"
        restored.write_bytes(exported.content)
        package, assembly_id = convert(restored, restored.name, tmp_path)
        output = package.assemblies[assembly_id].revisions[1]
        assert output.instances[0].source == output.instances[1].source
        part_instances = package.assemblies[output.instances[0].source.assembly_id].revisions[1].instances
        assert part_instances[0].color == pytest.approx([1, 0, 0, 1])

        before = client.get("/api/projects", headers=headers).json()
        bad = client.post("/api/projects/import-step-assembly?filename=broken.step", headers=headers, content=b"bad")
        assert bad.status_code == 422
        assert client.get("/api/projects", headers=headers).json() == before
