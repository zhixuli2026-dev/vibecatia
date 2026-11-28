"""Validate dedicated pocket, groove and rib volume changes."""

from math import pi

import pytest

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def plate_features():
    return [{"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 20, "height": 20}]},
            {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6}]


def volume(*features):
    document = Document.model_validate({"features": [*plate_features(), *features], "outputs": [features[-1]["id"]]})
    return rebuild(document).measurements()["volume"]


def test_blind_pocket_and_through_prismatic_cut():
    profile = {"kind": "sketch", "id": "section", "offset": 6,
               "profiles": [{"kind": "circle", "diameter": 8}]}
    pocket = {"kind": "pocket", "id": "cut", "body": "plate", "sketch": "section", "depth": 2}
    assert volume(profile, pocket) == pytest.approx(2400 - 32 * pi)
    assert volume({**profile, "offset": 30}, {**pocket, "depth": None}) == pytest.approx(2400 - 96 * pi)


def test_revolved_groove_and_exact_attached_rib():
    profile = {"kind": "sketch", "id": "section", "plane": "XZ",
               "profiles": [{"kind": "rectangle", "width": 4, "height": 2, "center": [4, 3]}]}
    groove = {"kind": "groove", "id": "swivel", "body": "plate", "sketch": "section", "axis": "Z"}
    assert volume(profile, groove) == pytest.approx(2400 - 64 * pi)
    rib = {"kind": "rib", "id": "wall", "body": "plate", "support": {"source": "plate", "side": "+Z"},
           "points": [[-6, 0], [6, 0]], "thickness": 2, "height": 4}
    assert volume(rib) == pytest.approx(2496)
    with pytest.raises(GeometryError, match="必须与原实体相连"):
        volume({**rib, "offset": 8})
