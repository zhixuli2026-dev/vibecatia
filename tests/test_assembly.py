"""Exercise pinned components, nested geometry, BOM and exact pair inspection."""

from dataclasses import replace
from uuid import uuid4

import build123d as bd
import pytest
from pygltflib import GLTF2

from test_api import client  # noqa: F401
from test_part_operations import box
from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, AssemblySource, DragTarget, Explosion, InterferencePair, PartSource
from vibecatia.model import Document


def part_model():
    return {"features": box(), "outputs": ["body"]}


def item(identifier, source, x=0, *, rotation=(0, 0, 0)):
    return {"id": identifier, "name": identifier, "source": source,
            "translation": [x, 0, 0], "rotation": rotation}


def test_exact_component_pair_status_and_bom():
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Test part", Document.model_validate(part_model()))}
    pair = InterferencePair(first="left", second="right")
    for offset, status, gap, overlap in ((10, "interference", 0, 600), (20, "contact", 0, 0), (23, "clearance", 3, 0)):
        assembly = Assembly(instances=[item("left", source), item("right", source, offset)])
        result = evaluate(assembly, definitions, {}, pair=pair)["proximity"]
        assert result["status"] == status
        assert result["gap_mm"] == pytest.approx(gap)
        assert result["overlap_mm3"] == pytest.approx(overlap)
    summary = evaluate(assembly, definitions, {})["measurements"]
    assert summary["size"] == pytest.approx((43, 10, 6))
    assert summary["instance_count"] == 2
    assert summary["bom"] == [{"project_id": str(source.project_id), "revision": 1, "name": "Test part", "quantity": 2}]


def test_flexible_clamp_occurrences_hold_independent_working_positions_in_step(tmp_path):
    from vibecatia.step_assembly import convert
    from vibecatia.drawing import evaluate as draw
    from vibecatia.drawing_model import Drawing

    body = PartSource(kind="part", project_id=uuid4(), revision=1)
    clamp = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    fixture = AssemblySource(kind="assembly", assembly_id=uuid4(), revision=1)
    gap = {"id": "opening", "kind": "plane", "first": {"instance": "fixed", "side": "+X"},
           "second": {"instance": "slide", "side": "-X"}, "gap": 2}
    source = Assembly(instances=[{**item("fixed", body), "fixed": True}, item("slide", body, 22)], mates=[gap])
    refs = {body: ("Jaw", Document.model_validate(part_model())), clamp: ("Clamp", source)}
    for travel in (10, 15):
        top = Assembly(instances=[{**item("left", clamp), "fixed": True, "mate_drives": {"opening": travel}},
                                  {**item("right", clamp, 100), "fixed": True, "mate_drives": {"opening": 30}}])
        path = tmp_path / "work-positions.step"
        result = evaluate(top, refs, {}, path, "step")
        assert "error" not in result, result
        measurements = result["measurements"]
        assert measurements["subassembly_bom"] == [{"assembly_id": str(clamp.assembly_id), "revision": 1, "name": "Clamp", "quantity": 2}]
        assert measurements["bom"][0]["quantity"] == 4
        assert measurements["driven_placements"]["left"]["slide"]["translation"][0] == pytest.approx(20 + travel)
        assert measurements["driven_placements"]["right"]["slide"]["translation"][0] == pytest.approx(50)
        package, identifier = convert(path, path.name, tmp_path)
        left, right = package.assemblies[identifier].revisions[1].instances
        assert left.source != right.source
        lparts, rparts = [package.assemblies[i.source.assembly_id].revisions[1].instances for i in (left, right)]
        assert lparts[1].source == rparts[1].source
        assert lparts[1].translation[0] == pytest.approx(20 + travel)
        assert rparts[1].translation[0] == pytest.approx(50)
        wrapper = Assembly(instances=[{**item("wrapper", fixture), "fixed": True}])
        sheet = Drawing(title="Fixture", source=fixture, include_bom=True, views=[{"id": "top", "kind": "top"}])
        drawn = draw(sheet, wrapper, {**refs, fixture: ("Fixture", top)}, {})
        assert "error" not in drawn, drawn
        positions = drawn["measurements"]["views"][0]["occurrences"]
        assert len(positions) == 4
        assert source.mates[0].gap == 2
    invalid = top.model_copy(update={"instances": [top.instances[0].model_copy(update={"mate_drives": {"stale": 10}})]})
    assert "stale" in evaluate(invalid, refs, {})["error"]["message"]


def test_gltf_tracks_distinct_occurrences_with_the_same_display_name(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Test part", Document.model_validate(part_model()))}
    instances = [{**item(identifier, source, 0), "name": "同名零件"} for identifier in ("left", "right")]
    target = tmp_path / "occurrences.glb"
    result = evaluate(Assembly(instances=instances), definitions, {}, target, "glb")
    assert result["measurements"]["instance_count"] == 2
    tagged = [(node.name, node.extras["vibecatiaSelection"]) for node in GLTF2().load_binary(target).nodes if node.extras]
    assert tagged == [("同名零件", "left"), ("同名零件", "right")]


def test_plane_mate_fits_exact_faces_and_reports_conflicting_dimensions():
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Test part", Document.model_validate(part_model()))}
    inputs = {"instances": [{**item("base", source), "fixed": True}, item("cap", source)], "mates": [
        {"kind": "plane", "id": "spacing", "first": {"instance": "base", "side": "+Z"},
         "second": {"instance": "cap", "side": "-Z"}, "gap": 3},
    ]}
    aligned = evaluate(Assembly.model_validate(inputs), definitions, {})["measurements"]
    assert aligned["size"] == pytest.approx((20, 10, 15))
    assert aligned["placements"]["cap"]["translation"] == pytest.approx([0, 0, 9], abs=1e-6)
    assert aligned["constraints"]["degrees_of_freedom"] == 3
    inputs["mates"].append({**inputs["mates"][0], "id": "duplicate"})
    redundant = evaluate(Assembly.model_validate(inputs), definitions, {})["measurements"]
    assert redundant["constraints"]["redundant"] == ["duplicate"]
    inputs["mates"][-1]["gap"] = 5
    conflict = evaluate(Assembly.model_validate(inputs), definitions, {})["error"]
    assert "spacing" in conflict["message"] and "duplicate" in conflict["message"]


def test_underconstrained_plane_preserves_the_initial_spin_and_contact():
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definition = {"features": box(), "outputs": ["body"]}
    profile = definition["features"][0]["profiles"][0]
    profile.update(width=60, height=40)
    definitions = {source: ("Test part", Document.model_validate(definition))}
    pair = InterferencePair(first="base", second="cap")
    mate = {"kind": "plane", "id": "contact", "first": {"instance": "base", "side": "+Z"},
            "second": {"instance": "cap", "side": "-Z"}, "gap": 0}
    for spin in (0, 12):
        assembly = Assembly.model_validate({"instances": [{**item("base", source), "fixed": True},
                                                            item("cap", source, rotation=(0, 0, spin))], "mates": [mate]})
        measured = evaluate(assembly, definitions, {})["measurements"]
        assert measured["placements"]["cap"]["translation"] == pytest.approx([0, 0, 6], abs=1e-8)
        assert measured["placements"]["cap"]["rotation"] == pytest.approx([0, 0, spin], abs=1e-5)
        assert evaluate(assembly, definitions, {}, pair=pair)["proximity"]["status"] == "contact"


def test_drag_respects_mate_and_explosion_preserves_original_solid_placements(tmp_path):
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Test part", Document.model_validate(part_model()))}
    assembly = Assembly.model_validate({"instances": [{**item("base", source), "fixed": True}, item("cap", source)],
        "mates": [{"kind": "plane", "id": "gap", "first": {"instance": "base", "side": "+Z"},
                   "second": {"instance": "cap", "side": "-Z"}, "gap": 3}]})
    dragged = evaluate(assembly, definitions, {}, pair=DragTarget(instance="cap", translation=(7, 4, 18)))
    assert "error" not in dragged, dragged
    assert dragged["drag"]["solved"] == pytest.approx((7, 4, 9), abs=1e-6)
    assert dragged["drag"]["distance_mm"] == pytest.approx(9, abs=1e-6)
    candidate = Assembly.model_validate(dragged["document"])
    assert candidate.instances[0] == assembly.instances[0] and candidate.mates == assembly.mates
    assert candidate.instances[1].translation == pytest.approx((7, 4, 9), abs=1e-6)
    denied = evaluate(assembly, definitions, {}, pair=DragTarget(instance="base", translation=(10, 0, 0)))
    assert "固定" in denied["error"]["message"]
    native = evaluate(candidate, definitions, {})["measurements"]
    glb = tmp_path / "exploded.glb"
    exploded = evaluate(candidate, definitions, {}, glb, "glb", Explosion(axis="X", spacing=12))["measurements"]
    assert glb.read_bytes()[:4] == b"glTF"
    assert native["size"] == pytest.approx((27, 14, 15), abs=1e-6)
    assert exploded["size"] == pytest.approx((52, 14, 15), abs=1e-6)
    assert exploded["volume"] == pytest.approx(native["volume"])
    assert evaluate(candidate, definitions, {})["measurements"]["size"] == pytest.approx(native["size"])


def test_origins_coaxiality_and_angle_can_fully_locate_a_rotated_component():
    source = PartSource(kind="part", project_id=uuid4(), revision=1)
    definitions = {source: ("Test part", Document.model_validate(part_model()))}
    inputs = {"instances": [{**item("base", source), "fixed": True}, item("moving", source, 25, rotation=(12, 15, 24))],
              "mates": [
                  {"kind": "coincident", "id": "position", "first": {"instance": "base", "point": [0, 0, 6]},
                   "second": {"instance": "moving"}},
                  {"kind": "coaxial", "id": "alignment", "first": {"instance": "base"}, "second": {"instance": "moving"}},
                  {"kind": "angle", "id": "orientation", "first": {"instance": "base", "axis": "X"},
                   "second": {"instance": "moving", "axis": "Y"}, "angle": 90},
              ]}
    body = Assembly.model_validate(inputs)
    measured = evaluate(body, definitions, {})["measurements"]
    assert measured["constraints"]["degrees_of_freedom"] == 0
    assert measured["placements"]["moving"]["translation"] == pytest.approx([0, 0, 6], abs=1e-6)
    assert measured["placements"]["moving"]["rotation"] == pytest.approx([0, 0, 0], abs=1e-5)
    contact = evaluate(body, definitions, {}, pair=InterferencePair(first="base", second="moving"))["proximity"]
    assert contact["status"] == "contact"


def test_assembly_agent_uses_publications_from_the_pinned_component_revision(client):
    headers = {"Authorization": "Bearer " + "a" * 40}
    project = client.post("/api/projects", headers=headers, json={"name": "命名装配面"}).json()
    root = f"/api/projects/{project['id']}"

    def save(path, base, document):
        response = client.post(path + "/revisions", headers=headers, json={
            "base_revision": base, "command_id": str(uuid4()), "document": document,
        })
        assert response.status_code == 201, response.text

    publications = {name: {"kind": "plane", "reference": {"source": "body", "side": side}}
                    for name, side in (("安装上表面", "+Z"), ("安装下表面", "-Z"))}
    save(root, 0, {**part_model(), "publications": publications})
    save(root, 1, {**part_model(), "publications": {"新发布": publications["安装上表面"]}})
    created = client.post(root + "/assemblies", headers=headers, json={"name": "发布面对接"}).json()
    path = root + "/assemblies/" + created["id"]
    source = {"kind": "part", "project_id": project["id"], "revision": 1}
    save(path, 0, {"instances": [{**item("base", source), "fixed": True}, item("cover", source)]})

    class Planner:
        def complete(self, instructions, plan_type, context):
            geometry, = context["published_geometry"]
            assert geometry["instances"] == ["base", "cover"]
            assert set(geometry["frames"]) == set(publications)
            assert geometry["frames"]["安装上表面"]["direction"] == [0, 0, 1]
            return plan_type(action="change", message="安装面间距 3 mm", commands=[{"kind": "set_mate", "mate": {
                "kind": "plane", "id": "gap", "first": {"instance": "base", "publication": "安装上表面"},
                "second": {"instance": "cover", "publication": "安装下表面"}, "gap": 3,
            }}])

    client.app.state.settings = replace(client.app.state.settings, model_service=Planner())
    proposal = client.post(path + "/agent/proposals", headers=headers, json={
        "base_revision": 1, "prompt": "用安装面建立 3 mm 配合",
    })
    assert proposal.status_code == 201, proposal.text
    position = proposal.json()["measurements"]["measurements"]["placements"]["cover"]["translation"]
    assert position == pytest.approx([0, 0, 9], abs=1e-6)


def test_assembly_api_pins_parts_and_subassemblies(client, tmp_path):
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}

    def project(name, headers=owner):
        return client.post("/api/projects", json={"name": name}, headers=headers).json()["id"]

    def save_part(part, base, document):
        response = client.post(f"/api/projects/{part}/revisions", headers=owner, json={
            "base_revision": base, "command_id": str(uuid4()), "document": document,
        })
        assert response.status_code == 201, response.text

    part = project("Assembly test part")
    save_part(part, 0, part_model())
    owner_project = project("Assembly test project")
    parent = f"/api/projects/{owner_project}/assemblies"
    child = client.post(parent, json={"name": "Child"}, headers=owner).json()["id"]
    child_path = parent + "/" + child
    part_source = {"kind": "part", "project_id": part, "revision": 1}
    definition = {"instances": [item("left", part_source), item("right", part_source, 10)]}
    candidate = {"base_revision": 0, "document": definition}
    assert client.get(parent, headers=other).status_code == 404
    private = project("Private part", other)
    inaccessible = {"instances": [item("hidden", {**part_source, "project_id": private})]}
    assert client.post(child_path + "/preview", headers=owner,
                       json={"base_revision": 0, "document": inaccessible}).status_code == 404
    preview = client.post(child_path + "/preview/mesh", headers=owner, json=candidate)
    assert preview.status_code == 200 and preview.content.startswith(b"glTF")
    submit = {**candidate, "command_id": str(uuid4())}
    first = client.post(child_path + "/revisions", headers=owner, json=submit)
    assert first.status_code == 201, first.text
    assert first.json()["measurements"]["size"] == pytest.approx((30, 10, 6))
    assert client.post(child_path + "/revisions", headers=owner, json=submit).json()["revision"] == 1
    assert client.post(child_path + "/preview", headers=owner, json=candidate).status_code == 409
    pair = client.post(child_path + "/revisions/1/proximity", json={"first": "left", "second": "right"}, headers=owner)
    assert pair.status_code == 200 and pair.json()["overlap_mm3"] == pytest.approx(600)

    changed_part = part_model()
    changed_part["features"][0]["profiles"][0]["width"] = 28
    save_part(part, 1, changed_part)
    master = client.post(parent, json={"name": "Parent"}, headers=owner).json()["id"]
    master_path = parent + "/" + master
    nested = {"kind": "assembly", "assembly_id": child, "revision": 1}
    contents = {"instances": [item("group", nested), item("spare", part_source, 38)]}
    saved = client.post(master_path + "/revisions", headers=owner, json={
        "base_revision": 0, "command_id": str(uuid4()), "document": contents,
    })
    assert saved.status_code == 201, saved.text
    assert saved.json()["measurements"]["bom"][0]["quantity"] == 3
    assert saved.json()["measurements"]["bom"][0]["revision"] == 1
    assert saved.json()["measurements"]["size"] == pytest.approx((58, 10, 6))
    step = client.get(master_path + "/revisions/1/export/step", headers=owner)
    assert step.status_code == 200, step.text
    path = tmp_path / "assembly.step"
    path.write_bytes(step.content)
    result = bd.import_step(path)
    assert len(result.solids()) == 3
    assert tuple(result.bounding_box().size) == pytest.approx((58, 10, 6))

    cycle = {"instances": [item("cycle", {"kind": "assembly", "assembly_id": master, "revision": 1})]}
    candidate = {"base_revision": 1, "document": cycle}
    rejected = client.post(child_path + "/preview", headers=owner, json=candidate)
    assert rejected.status_code == 422 and "形成循环" in rejected.json()["detail"]["message"]
    restore = client.post(child_path + "/revisions/1/restore", headers=owner, json={
        "base_revision": 1, "command_id": str(uuid4()),
    })
    assert restore.status_code == 201 and restore.json()["revision"] == 2
