from copy import deepcopy
from io import BytesIO, StringIO
from math import cos, hypot, pi, radians, sin
from uuid import uuid4

import ezdxf
import numpy as np
from pypdf import PdfReader
import pytest

from vibecatia import model, ply_delivery
from vibecatia.geometry import GeometryError, rebuild


def tool_fixture(shift=(0, 0, 0), edge=0.15):
    reference = [[0, 0, 0], [32, 0, 0], [0, 44, 0]]
    fixture = [[100 - y + shift[0], 20 + x + shift[1], 10 + z + shift[2]] for x, y, z in reference]
    targets = [
        {"id": f"T{i}", "nominal": {"kind": "datum_point", "source": f"target{i}"}, "measured_mm": ref}
        for i, ref in enumerate(fixture, 1)
    ]
    angles = [0, 45, 90]
    return {
        "features": [
            *[{"id": f"target{i}", "kind": "datum_point", "position": p} for i, p in enumerate(reference, 1)],
            {"id": "rail", "kind": "curve", "points": [[20, 0, 0], [20, 0, 30]]},
            {"id": "skin", "kind": "surface_revolve", "curve": "rail", "angle": 90},
            {
                "id": "shell",
                "kind": "composite_laminate",
                "surface": "skin",
                "zones": [
                    {
                        "id": "panel",
                        "bounds": [0, 1, 0, 1],
                        "plies": [
                            {
                                "id": f"L{i}",
                                "material": "CFRP",
                                "thickness": 0.25,
                                "angle": angle,
                                "density_kg_m3": 1550,
                                "coverage": coverage,
                            }
                            for i, (angle, coverage) in enumerate(
                                zip(angles, [[0, 1, 0, 1], [edge, 0.9, 0.1, 0.9], [0.35, 0.7, 0.3, 0.7]]), 1
                            )
                        ],
                    }
                ],
                "placement": {"tool": "bench", "chord_mm": 0.03, "targets": targets},
            },
        ],
        "outputs": ["shell"],
    }


def solved(spec):
    return rebuild(model.Document.model_validate(spec)).measurements()["laminates"]["shell"]


def test_files_hold_true_rotated_contact_radii_and_flat_cut_sizes():
    project = uuid4()
    measured = solved(tool_fixture())
    manifest = ply_delivery.release(project, 2, "shell", measured)
    reread = ezdxf.read(StringIO(ply_delivery.projection_dxf(manifest).decode()))
    outlines = list(reread.modelspace().query('POLYLINE[layer=="PLACEMENT"]'))
    assert len(outlines) == 3
    assert {tuple(p.dxf.location) for p in reread.modelspace().query('POINT[layer=="TOOL_TARGET"]')} == {
        (100, 20, 10),
        (100, 52, 10),
        (56, 20, 10),
    }
    pages = PdfReader(BytesIO(ply_delivery.ply_book(manifest))).pages
    assert len(pages) == 3
    for i, (layer, page, item) in enumerate(zip(outlines, pages, manifest["pieces"])):
        assert layer.is_3d_polyline and layer.is_closed
        points = np.array(list(layer.points()))
        # The inverse of a +90-degree fixture rotation followed by a translation.
        x = points[:, 1] - 20
        y = 100 - points[:, 0]
        z = points[:, 2] - 10
        radius = 20 + i * 0.25
        assert np.hypot(x, y) == pytest.approx(np.full(len(x), radius), abs=1e-6)
        left, right, bottom, top = ([0, 1, 0, 1], [0.15, 0.9, 0.1, 0.9], [0.35, 0.7, 0.3, 0.7])[i]
        theta = np.arctan2(y, x)
        assert [min(theta), max(theta), min(z), max(z)] == pytest.approx(
            [left * pi / 2, right * pi / 2, bottom * 30, top * 30]
        )
        extent = np.ptp(item["flat_mm"], axis=0)
        assert extent == pytest.approx([(radius + 0.125) * (right - left) * pi / 2, (top - bottom) * 30])
        for a, b in zip(points, np.roll(points, -1, axis=0)):
            mid = (a + b) / 2
            assert radius - hypot(mid[1] - 20, 100 - mid[0]) <= 0.030001
        mid_angle = (left + right) * pi / 4
        roll = radians([0, 45, 90][i])
        assert item["warp"] == pytest.approx(
            [-cos(mid_angle) * cos(roll), -sin(mid_angle) * cos(roll), sin(roll)]
        )
        assert item["id"] in page.extract_text() and "R2" in page.extract_text()

    newer = solved(tool_fixture((5, -2, 7), 0.25))
    verified = ply_delivery.check_release(manifest, project, "shell", measured, 3, newer)
    assert verified == {
        "status": "outdated",
        "file_revision": 2,
        "current_revision": 3,
        "changed_pieces": ["panel/L2"],
        "registration_changed": True,
    }
    assert ply_delivery.check_release(manifest, project, "shell", measured, 2, measured)["status"] == "current"
    assert ply_delivery.check_release(manifest, project, "shell", measured, 3, {})["status"] == "withdrawn"
    damaged = deepcopy(manifest)
    damaged["pieces"][0]["warp"] = [0, 0, 1]
    assert ply_delivery.check_release(damaged, project, "shell", measured, 2, measured)["status"] == "invalid"


def test_registration_rejects_inconsistent_and_collinear_targets():
    spec = tool_fixture()
    targets = spec["features"][-1]["placement"]["targets"]
    targets[2]["measured_mm"] = [7, 20, 10]
    with pytest.raises(GeometryError, match="配准偏差"):
        solved(spec)
    targets[2]["measured_mm"] = [100, 42, 10]
    with pytest.raises(GeometryError, match="共线"):
        solved(spec)


def test_projection_hash_survives_browser_json_number_formatting():
    assert ply_delivery.digest([0., -0., 45., 1e-7]) == ply_delivery.digest([0, 0, 45, 0.0000001])
    assert ply_delivery.digest([1]) != ply_delivery.digest([True])
    assert ply_delivery.digest([1]) != ply_delivery.digest(["1"])


@pytest.mark.parametrize("support", ["plane", "sphere", "spline"])
def test_contact_contours_follow_the_selected_native_support(support):
    spec = tool_fixture()
    part = spec["features"][-1]
    if support == "sphere":
        r = 40
        x, z = r * cos(0.2), r * sin(0.2)
        generating = [
            {
                "id": "meridian",
                "kind": "constrained_sketch",
                "plane": "XZ",
                "points": {"c": [0, 0], "a": [x, -z], "b": [x, z]},
                "entities": [
                    {"id": "arc", "kind": "arc", "center": "c", "points": ["a", "b"]},
                    {"id": "chord", "kind": "line", "points": ["b", "a"]},
                ],
            },
            {"id": "faces", "kind": "surface_revolve", "curve": "meridian", "axis": "Z", "angle": 60},
            {
                "id": "skin",
                "kind": "surface_extract",
                "surface": "faces",
                "point": [r * cos(pi / 6), r * sin(pi / 6), 0],
            },
        ]
        part["spherical_drape"] = {"samples": 10}
    elif support == "plane":
        generating = [
            {"id": "rail", "kind": "curve", "points": [[0, 0, 0], [20, 0, 0]]},
            {"id": "skin", "kind": "surface_extrude", "curve": "rail", "axis": "Y", "distance": 16},
        ]
    else:
        nodes = [[(x, y, 0.016 * (x * x - y * y) + 0.002 * x * y) for y in (-8, 0, 8)] for x in (-8, 0, 8)]
        generating = [
            {"id": "skin", "kind": "surface_control_net", "degrees": [2, 2], "poles": nodes},
            {"id": "rail", "kind": "curve", "points": [[-7, 0, 0], [0, 0, 0], [7, 0, 0]]},
        ]
        part["energy_drape"] = {
            "guide": "rail",
            "samples": 7,
            "cuts": [{"id": "split", "zone": "panel", "axis": "U", "station": 0.5}],
        }
    spec["features"] = spec["features"][:3] + generating + [part]
    measured = solved(spec)
    pieces = measured["placement"]["pieces"]
    assert len(pieces) == (6 if support == "spline" else 3)
    for piece in pieces:
        assert len(piece["outline_mm"]) >= 4
        assert np.dot(piece["warp"], piece["normal"]) == pytest.approx(0, abs=1e-7)
        assert np.linalg.norm(piece["normal"]) == pytest.approx(1)
        if support == "sphere":
            points = np.array(piece["outline_mm"]) - [100, 20, 10]
            radius = 40 + (piece["sequence"] - 1) * 0.25
            assert np.linalg.norm(points, axis=1) == pytest.approx(np.full(len(points), radius), abs=1e-5)
