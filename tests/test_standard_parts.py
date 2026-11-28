"""Verify catalog geometry and deterministic, owner-scoped native part creation."""

from math import pi, sqrt

import pytest
from test_api import client  # noqa: F401

from vibecatia import standard_parts
from vibecatia.geometry import rebuild


def test_explicit_nominal_catalog_specs_keep_exact_sizes_and_deduplicate():
    selections = standard_parts.mentioned("用 ISO 4762 M6×10、ISO4762 M6x10、ISO 7089 M8，规格 M60 不成立。")
    assert selections == [standard_parts.Selection(family="iso4762", size=6, length=10),
                          standard_parts.Selection(family="iso7089", size=8)]
    assert standard_parts.mentioned("选 ISO 4762 M6 或 ISO 7089 M80。") == []


def test_washer_and_socket_screw_dimensions_and_named_interfaces():
    name, washer = standard_parts.build(standard_parts.Selection(family="iso7089", size=8))
    result = rebuild(washer).measurements()
    assert "M8" in name and result["size"] == pytest.approx([16, 16, 1.6])
    assert result["volume"] == pytest.approx(pi * (8**2 - 4.2**2) * 1.6)
    assert result["publications"]["中心轴"]["direction"] == (0, 0, 1)
    _, screw = standard_parts.build(standard_parts.Selection(family="iso4762", size=8, length=30))
    result = rebuild(screw).measurements()
    assert result["solid_count"] == 1 and result["size"] == pytest.approx([13, 13, 38])
    expected = pi * (4**2 * 30 + 6.5**2 * 8) - (sqrt(3) / 2 * 6**2) * 4
    assert result["volume"] == pytest.approx(expected)
    assert result["publications"]["座面中心"]["origin"] == pytest.approx([0, 0, 30])
    assert screw.parameters["thread_pitch"].value == 1.25


def test_catalog_creates_one_saved_native_part_per_spec_and_owner(client):
    owner = {"Authorization": "Bearer " + "a" * 40}
    other = {"Authorization": "Bearer " + "b" * 40}
    path = "/api/catalog/standard-parts"
    assert client.get(path, headers=owner).json()[0]["sizes"] == [6, 8, 10, 12, 16, 20]
    spec = {"family": "iso4762", "size": 8, "length": 30}
    first = client.post(path, headers=owner, json=spec)
    assert first.status_code == 201, first.text
    row = first.json()
    assert row["source_revision"] == row["current_revision"] == 1
    assert client.post(path, headers=owner, json=spec).json()["id"] == row["id"]
    assert client.post(path, headers=other, json=spec).json()["id"] != row["id"]
    revision = f"/api/projects/{row['id']}/revisions/1"
    assert client.get(revision, headers=other).status_code == 404
    assert client.get(revision, headers=owner).json()["document"]["outputs"] == ["screw"]
    assert client.post(path, headers=owner, json={**spec, "size": 13}).status_code == 422
