"""Exercise cross-part planes under source changes, approval and transfer."""

from uuid import uuid4

import pytest
from test_api import client  # noqa: F401
from test_geometry import plate

from vibecatia import model, publication_links
from vibecatia.assembly_context import Pair, occurrences, relative
from vibecatia.assembly_model import Assembly
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.package_process import calculate
from vibecatia.project_package import Package, Part, reidentify
from vibecatia.topology import select_edge


def part(depth=3, support=None, name="mount"):
    sketch = {"kind": "sketch", "id": "profile", "profiles": [{"kind": "rectangle", "width": 20, "height": 10}]}
    if support:
        sketch.update(support=support, offset=2)
    return {"features": [sketch, {"kind": "extrude", "id": "pad", "sketch": "profile", "distance": depth}],
            "outputs": ["pad"], "publications": {name: {"kind": "plane", "reference": {"source": "pad", "side": "+Z"}}}}


def link(project, revision, name="mount"):
    return {"kind": "publication", "project_id": str(project), "revision": revision, "publication": name}


def test_nested_assembly_context_resolves_part_coordinates_by_occurrence():
    root, group, source, target = uuid4(), uuid4(), uuid4(), uuid4()
    records = {
        (root, 1): (Assembly(instances=[
            {"id": "sub", "name": "组", "source": {"kind": "assembly", "assembly_id": group, "revision": 4}},
            {"id": "target", "name": "随动板", "source": {"kind": "part", "project_id": target, "revision": 1}},
        ]), {"sub": {"translation": [20, 0, 0], "rotation": [0, 0, 90]},
              "target": {"translation": [10, 1, 2], "rotation": [0, 0, 90]}}),
        (group, 4): (Assembly(instances=[
            {"id": "source", "name": "源板", "source": {"kind": "part", "project_id": source, "revision": 2}},
        ]), {"source": {"translation": [4, 0, 0], "rotation": [0, 0, 90]}}),
    }
    output = occurrences(root, 1, lambda identifier, revision: records[identifier, revision])
    assert output["sub", "source"][0] == ("组", "源板")
    selector = Pair(source=("sub", "source"), target=("target",), source_project_id=source, source_revision=2,
                    target_project_id=target)
    transform = relative(output, selector)
    assert transform["translation"] == pytest.approx([3, -10, -2])
    assert transform["rotation"] == pytest.approx([0, 0, 90])
    with pytest.raises(ValueError, match="不匹配"):
        relative(output, selector.model_copy(update={"source_revision": 3}))


def test_pinned_geometry_transform_and_native_package_verification(tmp_path):
    anchor, middle, root = uuid4(), uuid4(), uuid4()
    origin = model.Document.model_validate(part(6))
    prototype = model.Document.model_validate(part(support=link(anchor, 3)))
    consumer = model.Document.model_validate(part(support=link(middle, 8)))
    records = {(anchor, 3): (origin, rebuild(origin).measurements())}

    def read(project, revision):
        return records[project, revision]

    prototype = publication_links.bind(middle, prototype, read)
    records[middle, 8] = prototype, rebuild(prototype).measurements()
    assert records[middle, 8][1]["publications"]["mount"]["origin"][2] == pytest.approx(11)
    consumer = publication_links.bind(root, consumer, read)
    assert rebuild(consumer).publications["mount"]["origin"][2] == pytest.approx(16)

    transformed = {**link(anchor, 3), "rotation": [0, 90, 0], "translation": [4, 0, 0]}
    moved = publication_links.bind(root, model.Document.model_validate(part(support=transformed)), read)
    moved_model = rebuild(moved)
    assert moved_model.shape.bounding_box().min.X == pytest.approx(12)
    assert moved_model.shape.bounding_box().max.X == pytest.approx(15)
    assert moved_model.shape.bounding_box().max.Z == pytest.approx(10)

    package = Package(root=root, parts={root: Part(name="末端", revisions={1: consumer}),
        middle: Part(name="中间", revisions={8: prototype}), anchor: Part(name="源", revisions={3: origin})})
    transferred = reidentify(package)
    updated = transferred.parts[transferred.root].revisions[1]
    assert updated.features[0].support.project_id != middle and updated.features[0].support.revision == 1
    assert calculate(transferred, tmp_path)["parts"][str(transferred.root)]["1"]["publications"]["mount"]["origin"][2] == pytest.approx(16)

    reference = updated.features[0].support
    forged = reference.model_copy(update={"frame": reference.frame.model_copy(update={"origin": (0, 0, 20)})})
    patched = publication_links.replace_links(updated, {"profile": forged})
    parts = {**transferred.parts, transferred.root: Part(name="末端", revisions={1: patched})}
    with pytest.raises(ValueError, match="坐标系与源修订不符"):
        calculate(transferred.model_copy(update={"parts": parts}), tmp_path)


def test_hole_rim_publication_drives_cross_part_point_and_axis(tmp_path):
    anchor, consumer = uuid4(), uuid4()
    raw = plate()
    geometry = rebuild(model.Document.model_validate(raw))
    rim = select_edge([("mounting_holes", geometry.shape)], (30, 18, 6), 0.2)["reference"]
    assert rim["rim"]["center"] == pytest.approx([30, 15, 6])
    raw["publications"] = {
        name: {"kind": "circular_edge", "component": kind, "reference": rim}
        for name, kind in (("孔中心", "point"), ("孔轴线", "axis"))
    }
    source = model.Document.model_validate(raw)
    report = rebuild(source).measurements()
    assert report["publications"]["孔轴线"]["direction"] == pytest.approx([0, 0, 1])
    revised = {**raw, "parameters": {**raw["parameters"], "hole_diameter": 8}}
    revised["features"] = [dict(feature, distance=9) if feature["id"] == "plate" else feature for feature in raw["features"]]
    updated = model.Document.model_validate(revised)
    after = rebuild(updated).measurements()
    assert after["publications"]["孔中心"]["origin"] == pytest.approx([30, 15, 9])

    target = part()
    basis = {**link(anchor, 1), "translation": [10, 0, 2], "rotation": [90, 0, 0],
             "frame": {"origin": [0, 0, 0]}}
    target["features"] += [
        {"id": "origin", "kind": "datum_point", "link": {**basis, "kind": "point_publication", "publication": "孔中心"}},
        {"id": "drill", "kind": "datum_axis", "link": {**basis, "kind": "axis_publication", "publication": "孔轴线", "frame": None}},
        {"id": "axis_system", "kind": "coordinate_system", "origin": {"kind": "datum_point", "source": "origin"}},
    ]
    revision_records = {(anchor, 1): (source, report), (anchor, 2): (updated, after)}
    read = lambda identifier, revision: revision_records[identifier, revision]
    bound = publication_links.bind(consumer, model.Document.model_validate(target), read)
    datums = rebuild(bound).measurements()["datums"]
    assert datums["origin"]["origin"] == pytest.approx([40, -6, 17])
    assert datums["axis_system"]["origin"] == pytest.approx([40, -6, 17])
    assert datums["drill"]["direction"] == pytest.approx([0, -1, 0])
    references = {identifier: datum.model_copy(update={"revision": 2}) for identifier, datum in publication_links.links(bound)}
    linked_update = publication_links.bind(consumer, publication_links.replace_links(bound, references), read)
    assert rebuild(linked_update).measurements()["datums"]["drill"]["origin"] == pytest.approx([40, -9, 17])
    package = Package(root=consumer, parts={consumer: Part(name="引用项目", revisions={1: linked_update}),
                                           anchor: Part(name="孔板", revisions={2: updated})})
    transferred = reidentify(package)
    restored = calculate(transferred, tmp_path)["parts"][str(transferred.root)]["1"]
    assert restored["datums"]["origin"]["origin"] == pytest.approx([40, -9, 17])


def test_feature_hole_publication_follows_named_driving_center_after_reordering():
    raw = plate()
    raw["parameters"]["locator_x"] = 30
    hole = raw["features"][-1]
    hole["centers"][-1] = {"id": "locator", "point": [{"parameter": "locator_x"}, 15]}
    hole["support"] = {"source": "plate", "side": "+Z"}
    raw["publications"] = {"定位轴": {"kind": "feature_hole", "source": "mounting_holes", "center": "locator", "component": "axis"}}
    first = rebuild(model.Document.model_validate(raw)).publications["定位轴"]
    assert first["origin"] == pytest.approx([30, 15, 6])
    assert first["direction"] == pytest.approx([0, 0, 1])
    raw["parameters"]["locator_x"] = 25
    hole["centers"].reverse()
    assert rebuild(model.Document.model_validate(raw)).publications["定位轴"]["origin"] == pytest.approx([25, 15, 6])
    hole["centers"].pop(0)
    with pytest.raises(GeometryError, match="缺少已命名孔位 locator"):
        rebuild(model.Document.model_validate(raw))


def test_linked_point_sets_machining_plane_origin_and_moves_downstream_hole():
    source_id, target_id = uuid4(), uuid4()
    source_doc = model.Document.model_validate(part())
    upstream = {index: {"publications": {"mount-center": {"kind": "point", "origin": [x, 2, 3]}}}
                for index, x in ((1, 2), (2, 5))}

    def read(identifier, revision):
        assert identifier == source_id
        return source_doc, upstream[revision]

    raw = part()
    raw["features"] += [
        {"kind": "datum_point", "id": "mount", "link": {
            **link(source_id, 1, "mount-center"), "kind": "point_publication"}},
        {"kind": "datum_plane", "id": "landing", "origin": {"kind": "datum_point", "source": "mount"}},
        {"kind": "holes", "id": "opening", "body": "pad", "diameter": 2,
         "support": {"kind": "datum_plane", "source": "landing"}, "centers": [{"id": "exact", "point": [0, 0]}]},
    ]
    raw["outputs"] = ["opening"]
    raw["publications"]["following-axis"] = {
        "kind": "feature_hole", "component": "axis", "source": "opening", "center": "exact",
    }
    for revision, x in ((1, 2), (2, 5)):
        raw["features"][2]["link"]["revision"] = revision
        built = rebuild(publication_links.bind(target_id, model.Document.model_validate(raw), read))
        assert built.publications["following-axis"]["origin"] == pytest.approx([x, 2, 3])
        bore = next(face for face in built.shape.faces() if face.geom_type.name == "CYLINDER")
        assert tuple(bore.axis_of_rotation.position)[:2] == pytest.approx([x, 2])


def test_publication_link_preview_repair_ownership_cycle_and_downstream_documents(client):
    headers = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}

    def post(path, payload, expected=201, auth=headers):
        response = client.post(path, headers=auth, json=payload)
        assert response.status_code == expected, response.text
        return response.json()

    def create(name, auth=headers):
        row = post("/api/projects", {"name": name}, auth=auth)
        return row["id"], "/api/projects/" + row["id"]

    def save(path, base, document, expected=201, auth=headers):
        return post(path + "/revisions", {"base_revision": base, "document": document, "command_id": str(uuid4())}, expected, auth)

    def published(row):
        return row["measurements"]["publications"]["mount"]["origin"][2]

    a, upstream = create("驱动发布板")
    b, middle = create("派生板")
    c, downstream = create("末端板")
    private, secret = create("另一身份的源", other)
    save(secret, 0, part(9), auth=other)
    save(upstream, 0, part(6))
    bad = save(middle, 0, part(support=link(private, 1)), 422)
    assert bad["detail"]["feature"] == "profile" and "不可读取" in bad["detail"]["message"]
    forged = {**link(a, 1), "frame": {"origin": [0, 0, 60], "direction": [0, 0, 1], "x_direction": [1, 0, 0]}}
    first = save(middle, 0, part(support=forged))
    assert first["document"]["features"][0]["support"]["frame"]["origin"][2] == 6
    assert published(first) == pytest.approx(11)
    assert published(save(downstream, 0, part(support=link(b, 1)))) == pytest.approx(16)
    assembly_path = downstream + "/assemblies"
    assembly = post(assembly_path, {"name": "派生总装"})
    save(assembly_path + "/" + assembly["id"], 0, {"instances": [
        {"id": "plate", "name": "派生板", "source": {"kind": "part", "project_id": b, "revision": 1}},
    ]})
    drawing_path = downstream + "/drawings"
    drawing = post(drawing_path, {"name": "派生图纸"})
    save(drawing_path + "/" + drawing["id"], 0, {"title": "派生图纸", "views": [{"id": "top", "kind": "top"}],
         "source": {"kind": "assembly", "assembly_id": assembly["id"], "revision": 1}})

    save(upstream, 1, part(10))
    check = post(middle + "/links/status", {"base_revision": 1, "document": first["document"]}, 200)
    assert check[0]["state"] == "update" and check[0]["latest_revision"] == 2
    candidate = part(support=link(a, 2))
    preview = post(middle + "/preview", {"base_revision": 1, "document": candidate}, 200)
    assert published(preview) == pytest.approx(15)
    second = save(middle, 1, candidate)
    assert published(second) == pytest.approx(15)
    assert published(save(downstream, 1, part(support=link(b, 2)))) == pytest.approx(20)
    cycle = save(upstream, 2, part(support=link(c, 2)), 422)
    assert "循环" in cycle["detail"]["message"]

    save(upstream, 2, part(12, name="new_mount"))
    check = post(middle + "/links/status", {"base_revision": 2, "document": second["document"]}, 200)
    assert check[0]["state"] == "repair"
    rebound = save(middle, 2, part(support=link(a, 3, "new_mount")))
    assert published(rebound) == pytest.approx(17)
    isolated = {"kind": "fixed_plane", "frame": rebound["document"]["features"][0]["support"]["frame"]}
    assert published(save(middle, 3, part(support=isolated))) == pytest.approx(17)
    assert client.get(upstream + "/links/impact", headers=other).status_code == 404
    affected = client.get(upstream + "/links/impact", headers=headers)
    assert affected.status_code == 200, affected.text
    assert {(row["name"], row["depth"], row["source_revision"]) for row in affected.json()} == {
        ("末端板", 2, 2), ("派生总装", 2, 1), ("派生图纸", 3, 1),
    }
    exported = client.get(downstream + "/package", headers=headers)
    assert exported.status_code == 200, exported.text
    imported = client.post("/api/projects/import-package", headers=other, content=exported.content)
    assert imported.status_code == 201, imported.text
    copied = client.get("/api/projects/" + imported.json()["id"] + "/revisions/2", headers=other).json()
    assert published(copied) == pytest.approx(20)
    assert copied["document"]["features"][0]["support"]["project_id"] != b
