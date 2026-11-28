from math import pi, sqrt
from uuid import uuid4

import pytest
from test_api import client  # noqa: F401
from vibecatia import assembly, enterprise_catalog as catalog, geometry, model, standard_parts
from vibecatia.assembly_model import Assembly, PartSource


def entry(id="short", pn="HX-624", length=24):
    return {
        "id": id,
        "part_number": pn,
        "category": "安装/圆柱头",
        "shank_mm": 6,
        "length_mm": length,
        "head_mm": 10,
        "head_height_mm": 6,
        "socket_mm": 5,
        "socket_depth_mm": 3,
        "pitch_mm": 1,
        "bore_range_mm": [6.2, 6.8],
        "engagement_range_mm": [6, 12],
    }


def library():
    return catalog.Library(
        name="机柜紧固件",
        entries=[
            entry(),
            entry("long", "HX-636", 36),
            {**entry("wide", "HX-824"), "shank_mm": 8, "bore_range_mm": [8.3, 8.8]},
        ],
    )


def grip_plate():
    return model.Document.model_validate(
        {
            "features": [
                {
                    "id": "shape",
                    "kind": "sketch",
                    "profiles": [{"kind": "rectangle", "width": 40, "height": 30}],
                    "openings": [{"kind": "circle", "diameter": 6.4}],
                },
                {"kind": "extrude", "id": "plate", "sketch": "shape", "distance": 14},
            ],
            "outputs": ["plate"],
        }
    )


def test_real_mounting_hole_and_grip_filter_native_fasteners_and_preserve_bom_editions():
    measured = catalog.measure_bores(grip_plate())["bores"]
    assert len(measured) == 1
    assert measured[0]["span_mm"] == pytest.approx(14)
    assert measured[0]["diameter_mm"] == pytest.approx(6.4)
    install = catalog.Installation(bore_mm=measured[0]["diameter_mm"], grip_mm=measured[0]["span_mm"])
    book = library()
    assert [r["part_number"] for r in catalog.matches(book, install)] == ["HX-624"]
    assert catalog.matches(book, install.model_copy(update={"bore_mm": 6.1})) == []
    assert catalog.matches(book, install.model_copy(update={"grip_mm": 29}))[0]["entry"] == "long"
    assert catalog.matches(book, install.model_copy(update={"category": "other"})) == []
    owner = uuid4()
    for edition, spec in (
        (1, book.entries[0]),
        (2, book.entries[0].model_copy(update={"part_number": "HX-626-B", "length_mm": 26})),
    ):
        origin = model.CatalogOrigin(
            library_project=owner,
            catalog="cabinet",
            edition=edition,
            entry=spec.id,
            part_number=spec.part_number,
            category=spec.category,
        )
        part = standard_parts.enterprise_screw(spec, origin)
        expected = pi * 3**2 * spec.length_mm + pi * 5**2 * 6 - sqrt(3) / 2 * 25 * 3
        assert geometry.rebuild(part).shape.volume == pytest.approx(expected)
        source = PartSource(kind="part", project_id=uuid4(), revision=1)
        installed = Assembly(
            instances=[{"id": "fastener", "name": "M6", "source": source, "translation": [10, 4, 2]}]
        )
        result = assembly.evaluate(installed, {source: (spec.part_number, part)}, {})["measurements"]
        assert result["size"] == pytest.approx([10, 10, spec.length_mm + 6])
        assert result["bom"][0]["part_number"] == spec.part_number
        assert result["bom"][0]["catalog_origin"]["edition"] == edition


def test_catalog_edition_compare_and_swap_and_project_scoped_native_snapshots(client):
    auth = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}

    def project(name):
        return client.post("/api/projects", headers=auth, json={"name": name}).json()["id"]

    library_id, target = project("目录来源"), project("设备工程")
    base = f"/api/projects/{library_id}/fastener-catalogs/cabinet/editions"
    doc = library().model_dump(mode="json")
    first = {"base_edition": 0, "command_id": str(uuid4()), "document": doc}

    def post(path, payload):
        return client.post(path, headers=auth, json=payload)

    assert post(base, first).status_code == 201
    assert post(base, first).json()["edition"] == 1
    assert post(base, {**first, "command_id": str(uuid4())}).status_code == 409
    assert client.get(base + "/1", headers=other).status_code == 404
    install = {"target_project": target, "entry": "short", "bore_mm": 6.4, "grip_mm": 14}
    assert post(base + "/1/parts", {**install, "entry": "long"}).status_code == 422
    a = post(base + "/1/parts", install)
    assert a.status_code == 201, a.text
    old = a.json()
    assert old["id"] == post(base + "/1/parts", install).json()["id"]
    assert old["parent_project_id"] == target
    doc["entries"][0].update(length_mm=26, part_number="HX-626-B")
    assert post(base, {"base_edition": 1, "command_id": str(uuid4()), "document": doc}).status_code == 201
    new = post(base + "/2/parts", install).json()
    assert new["id"] != old["id"]
    for version, row, height in ((1, old, 30), (2, new, 32)):
        part = client.get("/api/projects/" + row["id"] + "/revisions/1", headers=auth).json()
        assert part["document"]["catalog_origin"]["edition"] == version
        assert part["measurements"]["size"][2] == pytest.approx(height)
