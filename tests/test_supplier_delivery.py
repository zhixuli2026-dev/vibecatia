from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import build123d as bd
import pytest

from vibecatia import assembly, model, project_package as packages
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.package_process import calculate
from vibecatia.supplier_model import SupplierRequest


def example():
    cover = PartSource(kind="part", project_id=uuid4(), revision=3)
    private = PartSource(kind="part", project_id=uuid4(), revision=4)
    doc = model.Document.model_validate(
        {
            "parameters": {"SECRET_WALL": 2},
            "features": [
                {
                    "id": "SECRET_PROFILE",
                    "kind": "sketch",
                    "profiles": [{"kind": "rectangle", "width": 40, "height": 26}],
                },
                {"id": "SECRET_OUTER", "kind": "extrude", "sketch": "SECRET_PROFILE", "distance": 18},
                {
                    "id": "SECRET_HOLLOW",
                    "kind": "shell",
                    "body": "SECRET_OUTER",
                    "opening": "+Z",
                    "thickness": {"parameter": "SECRET_WALL"},
                },
            ],
            "outputs": ["SECRET_HOLLOW"],
            "publications": {
                "SECRET_TOP": {"kind": "plane", "reference": {"source": "SECRET_OUTER", "side": "-Z"}},
                "SECRET_AXIS": {"kind": "axis", "origin": [3, 4, 2], "direction": "X"},
            },
            "manufacturing_marks": [
                {
                    "kind": "flatness",
                    "id": "SECRET_TOL",
                    "reference": {"source": "SECRET_HOLLOW", "side": "-Y"},
                    "value_mm": 0.06,
                },
                {
                    "kind": "flatness",
                    "id": "SECRET_HIDDEN",
                    "reference": {"source": "SECRET_HOLLOW", "side": "+X"},
                    "value_mm": 0.02,
                },
            ],
        }
    )
    private_body = model.Document.model_validate(
        {
            "features": [
                {"id": "SECRET_DRIVE", "kind": "sketch", "profiles": [{"kind": "circle", "diameter": 12}]},
                {"id": "SECRET_SPINDLE", "kind": "extrude", "sketch": "SECRET_DRIVE", "distance": 10},
            ],
            "outputs": ["SECRET_SPINDLE"],
        }
    )
    raw = {
        "instances": [
            {
                "id": "SECRET_COVER",
                "name": "SECRET COVER",
                "source": cover,
                "translation": [12, -6, 4],
                "rotation": [0, 0, 25],
                "fixed": True,
            },
            {"id": "SECRET_MOTOR", "name": "SECRET MOTOR", "source": private, "fixed": True},
        ],
        "supplier_releases": [
            {
                "id": "internalPlan",
                "title": "Vendor assembly",
                "components": [
                    {
                        "path": ["SECRET_COVER"],
                        "alias": "Housing",
                        "exterior": "SECRET_OUTER",
                        "publications": {"Mount": "SECRET_TOP"},
                        "marks": {"FlatA": "SECRET_TOL"},
                    }
                ],
            }
        ],
    }
    return raw, {cover: ("SECRET HOUSING", doc), private: ("SECRET MOTOR", private_body)}


def test_recipient_reads_only_approved_outer_geometry_interface_and_flatness_then_mates_it(tmp_path):
    raw, definitions = example()
    source = Assembly.model_validate(raw)
    validated = assembly.evaluate(source, definitions, {})
    assert validated["measurements"]["supplier_releases"]["internalPlan"] == {
        "components": 1,
        "interfaces": 1,
        "marks": 1,
    }
    original_id = uuid4()
    request = SupplierRequest(release="internalPlan", revision=2, assembly_id=original_id)
    out = tmp_path / "release.vibecatia"
    verified = assembly.evaluate(source, definitions, {}, out, "supplier", request)
    assert verified == {"components": 1, "objects": 1}, verified
    with ZipFile(out) as data:
        assert len(data.namelist()) == 2
        contents = b"".join(data.read(k) for k in data.namelist())
        for private in (
            b"SECRET",
            b"internalPlan",
            str(original_id).encode(),
            *(str(s.project_id).encode() for s in definitions),
        ):
            assert private not in contents
    package = packages.reidentify(packages.unpack(out, tmp_path))
    recipient = next(iter(package.assemblies.values())).revisions[1]
    assert [i.id for i in recipient.instances] == ["Housing"]
    published = recipient.instances[0]
    assert tuple(published.translation) == pytest.approx([12, -6, 4])
    assert list(published.rotation) == pytest.approx([0, 0, 25])
    exported = package.parts[published.source.project_id]
    part = exported.revisions[1]
    assert not part.parameters and len(part.features) == 2 and list(part.publications) == ["Mount"]
    assert [m.id for m in part.manufacturing_marks] == ["FlatA"]
    measures = calculate(package, tmp_path)["parts"][str(published.source.project_id)]["1"]
    assert measures["volume"] == pytest.approx(40 * 26 * 18)
    assert measures["publications"]["Mount"]["direction"] == pytest.approx([0, 0, -1])
    assert measures["manufacturing_marks"][0]["value_mm"] == pytest.approx(0.06)
    digest = next(iter(exported.sources.values())).sha256
    asset = next(iter(exported.sources))
    assert len(bd.import_step(tmp_path / digest).faces()) == 6
    # Use the restored supplier plane as the constrained mounting interface in a recipient assembly.
    second = published.model_copy(
        update={"id": "Peer", "name": "Peer", "fixed": False, "translation": (12, -6, 52)}
    )
    mated = Assembly(
        instances=[published, second],
        mates=[
            {
                "id": "seat",
                "kind": "plane",
                "first": {"instance": "Housing", "publication": "Mount"},
                "second": {"instance": "Peer", "publication": "Mount"},
                "gap": 30,
                "opposite": False,
            }
        ],
    )
    assembled = assembly.evaluate(mated, {published.source: ("Housing", part)}, {asset: tmp_path / digest})
    assert "error" not in assembled, assembled
    assert abs(assembled["measurements"]["placements"]["Peer"]["translation"][2] - 4) == pytest.approx(30)


def test_invalid_external_approval_cannot_fall_back_to_private_finished_model():
    raw, definitions = example()
    component = raw["supplier_releases"][0]["components"][0]
    component["exterior"] = "deleted"
    result = assembly.evaluate(Assembly.model_validate(raw), definitions, {})
    assert result["error"]["feature"] == "internalPlan"
