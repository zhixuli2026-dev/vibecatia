from io import StringIO
from uuid import uuid4

import ezdxf
import pytest
from pygltflib import GLTF2

from vibecatia import geometry, layout_view, model, publication_links


def drawing():
    detail = {
        "id": "foot",
        "holes": [
            {"id": "pin", "center": [2, 0], "diameter": 4},
            {"id": "bolt", "center": [-2, 0], "diameter": 3},
        ],
        "outline": [[-5, -4], [5, -4], [5, 4], [-5, 4]],
    }
    view = {
        "kind": "layout_view",
        "id": "plan",
        "plane": "XZ",
        "offset": 4,
        "details": [detail],
        "instances": [
            {"id": "left", "detail": "foot", "origin": [12, 4], "angle": 90},
            {"id": "right", "detail": "foot", "origin": [{"parameter": "pitch"}, 6], "angle": 180},
        ],
    }
    output = {
        "features": [
            view,
            {
                "kind": "datum_point",
                "id": "mount",
                "layout": {"source": "plan", "instance": "right", "hole": "pin"},
            },
        ],
        "parameters": {"pitch": 48},
        "outputs": ["plan"],
        "publications": {"mount_point": {"kind": "datum", "source": "mount"}},
    }
    return output


def test_component_instances_drive_published_3d_datum_and_dimensioned_dxf(tmp_path):
    doc = drawing()
    uid = uuid4()
    before = geometry.rebuild(model.Document.model_validate(doc))
    a = before.engineering["layouts"]["plan"]
    assert a["instances"]["left"]["holes"]["pin"]["position_mm"] == pytest.approx([12, -4, 6])
    assert before.publications["mount_point"]["origin"] == pytest.approx([46, -4, 6])
    path = tmp_path / "layout.glb"
    before.export(path, "glb")
    gltf = GLTF2().load_binary(path)
    lines = [p for mesh in gltf.meshes for p in mesh.primitives]
    assert len(lines) == 12 and all(p.mode == 3 for p in lines)
    doc["parameters"]["pitch"] = 60
    doc["features"][0]["details"][0]["holes"][0]["diameter"] = 6
    after = geometry.rebuild(model.Document.model_validate(doc))
    b = after.engineering["layouts"]["plan"]
    assert after.publications["mount_point"]["origin"] == pytest.approx([58, -4, 6])

    def decoded(report, rev):
        raw = layout_view.drawing(report, uid, rev, "plan")
        cad = ezdxf.read(StringIO(raw.decode()))
        refs = list(cad.modelspace().query("INSERT"))
        assert len(refs) == 2 and refs[0].dxf.name == refs[1].dxf.name
        assert len(cad.blocks[refs[0].dxf.name].query("CIRCLE")) == 2
        diam = {}
        dims = {}
        for ref in refs:
            metadata = [t.value for t in ref.get_xdata("VIBECATIA")]
            assert metadata[:3] == [str(uid), rev, "plan"]
            circles = [v for v in ref.virtual_entities() if v.dxftype() == "CIRCLE"]
            diam[metadata[3]] = [(tuple(v.dxf.center)[:2], 2 * v.dxf.radius) for v in circles]
        for dim in cad.modelspace().query("DIMENSION"):
            metadata = [t.value for t in dim.get_xdata("VIBECATIA")]
            dims[tuple(metadata[-2:])] = dim.get_measurement()
        return diam, dims

    old, dimensions1 = decoded(a, 1)
    new, dimensions2 = decoded(b, 2)
    assert dimensions1 == pytest.approx(
        {("left", "u"): 12, ("left", "v"): 4, ("right", "u"): 48, ("right", "v"): 6}
    )
    assert dimensions2["right", "u"] == pytest.approx(60)
    assert new["left"][0][0] == pytest.approx(old["left"][0][0])
    assert new["right"][0][0] == pytest.approx([58, 6])
    assert [new[k][0][1] for k in ("left", "right")] == pytest.approx([6, 6])
    assert [old[k][0][1] for k in ("left", "right")] == pytest.approx([4, 4])


def test_invalid_layout_anchor_cannot_silently_fall_back_to_a_different_hole():
    doc = drawing()
    doc["features"][1]["layout"]["hole"] = "deleted"
    with pytest.raises(geometry.GeometryError) as failure:
        geometry.rebuild(model.Document.model_validate(doc))
    assert failure.value.feature == "mount"
    assert "deleted" in str(failure.value)


def test_layout_publication_drives_bore_in_separate_part_only_after_revision_upgrade():
    source, target = uuid4(), uuid4()
    revisions = {}
    for revision, spacing in ((1, 48), (2, 60)):
        raw = drawing()
        raw["parameters"]["pitch"] = spacing
        version = model.Document.model_validate(raw)
        revisions[revision] = version, {"publications": geometry.rebuild(version).publications}

    def read(project, revision):
        assert project == source
        return revisions[revision]

    link = {"kind": "point_publication", "project_id": source, "revision": 1, "publication": "mount_point"}
    consumer = {
        "features": [
            {
                "id": "profile",
                "kind": "sketch",
                "profiles": [{"kind": "rectangle", "width": 160, "height": 50}],
            },
            {"id": "plate", "kind": "extrude", "sketch": "profile", "distance": 6},
            {"id": "center", "kind": "datum_point", "link": link},
            {"id": "top", "kind": "datum_plane", "origin": {"kind": "datum_point", "source": "center"}},
            {
                "id": "bore",
                "kind": "holes",
                "body": "plate",
                "diameter": 4,
                "support": {"kind": "datum_plane", "source": "top"},
                "centers": [{"id": "pin", "point": [0, 0]}],
            },
        ],
        "outputs": ["bore"],
    }
    original = publication_links.bind(target, model.Document.model_validate(consumer), read)
    upgrades = {
        identifier: value.model_copy(update={"revision": 2})
        for identifier, value in publication_links.links(original)
    }
    upgraded = publication_links.bind(target, publication_links.replace_links(original, upgrades), read)
    for document, expected in ((original, 46), (upgraded, 58), (original, 46)):
        built = geometry.rebuild(document)
        bores = [face for face in built.shape.faces() if face.geom_type.name == "CYLINDER"]
        assert len(bores) == 1
        assert tuple(bores[0].axis_of_rotation.position)[:2] == pytest.approx([expected, -4])
