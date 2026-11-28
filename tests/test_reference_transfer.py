import pytest
from vibecatia.model import Document
from vibecatia.reference_transfer import transfer_part


def stock(height, width=40, *, drilled=False, round_plate=False):
    profile = (
        {"kind": "circle", "diameter": width}
        if round_plate
        else {"kind": "rectangle", "width": width, "height": 24}
    )
    openings = [{"kind": "circle", "diameter": 6}] if drilled else []
    return Document(
        features=[
            {"kind": "sketch", "id": "profile", "profiles": [profile], "openings": openings},
            {"kind": "extrude", "id": "plate", "sketch": "profile", "distance": height},
        ],
        outputs=["plate"],
    )


def test_solid_revisions_follow_paired_faces_edges_and_corner_with_different_displacements():
    old, new = stock(8), stock(14, 60)
    picks = [
        {"kind": "face", "source": "plate", "point": [7, 3, 8], "normal": [0, 0, 1]},
        {"kind": "edge", "point": [10, 12, 8], "tolerance": 0.1},
        {"kind": "vertex", "source": "plate", "point": [20, 12, 8], "tolerance": 0.2},
    ]
    result = transfer_part(new, old, picks)["items"]
    assert [r["pick"]["point"] for r in result] == [(7, 3, 14), (15, 12, 14), (30, 12, 14)]
    assert all(r["pick"]["source"] == "plate" for r in result)


def test_cut_away_anchor_is_reported_individually():
    picks = [{"kind": "face", "point": [x, 0, 8], "normal": [0, 0, 1]} for x in (7, 0)]
    rows = transfer_part(stock(14, drilled=True), stock(8), picks)["items"]
    assert rows[0]["pick"]["point"] == (7, 0, 14)
    assert "切除" in rows[1]["reason"] and "pick" not in rows[1]


def test_widened_cylinder_preserves_rim_azimuth_and_fractional_wall_height():
    picks = [
        {"kind": "edge", "point": [0, 20, 8], "tolerance": 0.05},
        {"kind": "face", "point": [0, 20, 2], "normal": [0, 1, 0]},
    ]
    rows = transfer_part(stock(16, 60, round_plate=True), stock(8, 40, round_plate=True), picks)["items"]
    assert rows[0]["pick"]["point"] == pytest.approx((0, 30, 16))
    assert rows[1]["pick"]["point"] == pytest.approx((0, 30, 4))
    assert rows[1]["pick"]["normal"] == pytest.approx((0, 1, 0))


def test_edited_trimmed_spline_follows_original_uv_through_new_parameter_ranges_and_rejects_removed_material():
    import build123d as bd
    from OCP.BRep import BRep_Tool
    from vibecatia.geometry import rebuild

    def patch(lift, cut, bounds):
        net = {
            "id": "net",
            "kind": "surface_control_net",
            "degrees": [2, 2],
            "poles": [[[x, y, (2 if x == 5 else 0)] for y in (0, 5, 10)] for x in (0, 5, 10)],
        }
        edit = {
            "id": "sculpt",
            "kind": "surface_pole_edit",
            "surface": "net",
            "u": 2,
            "v": 2,
            "displacement": [0, 0, lift],
        }
        trim = {
            "id": "trim",
            "kind": "surface_trim",
            "surface": "sculpt",
            "plane": "YZ",
            "offset": cut,
            "keep": "top",
        }
        final = {"id": "skin", "kind": "surface_reparameterize", "surface": "trim", "bounds": bounds}
        return Document(features=[net, edit, trim, final], outputs=["skin"])

    old, new = patch(1, 1, [2, 8, -3, 7]), patch(9, 4, [5, 35, 10, 20])
    face = rebuild(old).shape.faces()[0]
    surface = BRep_Tool.Surface_s(face.wrapped)
    picks = []
    for u in (0.7, 0.2):
        point = bd.Vector(surface.Value(2 + 6 * u, 2.0))
        picks.append(
            {"kind": "face", "source": "skin", "point": tuple(point), "normal": tuple(face.normal_at(point))}
        )
    rows = transfer_part(new, old, picks)["items"]
    # Quadratic center-pole weights at (u=.7, v=.5) are .42 and .5.
    assert rows[0]["pick"]["point"] == pytest.approx([7, 5, 0.42 * 2 + 0.42 * 0.5 * 9], abs=2e-6)
    assert "裁去" in rows[1]["reason"]


def test_periodic_control_net_retains_material_on_both_sides_of_the_seam():
    from math import cos, pi, sin

    import build123d as bd
    from OCP.BRep import BRep_Tool
    from vibecatia.geometry import rebuild

    def sleeve(radial_scale, offset):
        poles = [
            [
                [radial_scale * cos(i * pi / 4), radial_scale * sin(i * pi / 4), z + offset]
                for z in (0, 7, 14, 21)
            ]
            for i in range(8)
        ]
        return Document(
            features=[
                {
                    "id": "sleeve",
                    "kind": "surface_control_net",
                    "poles": poles,
                    "degrees": [3, 3],
                    "periodic": [True, False],
                }
            ],
            outputs=["sleeve"],
        )

    old, new = sleeve(20, 0), sleeve(24, 3)
    face = rebuild(old).shape.faces()[0]
    surface = BRep_Tool.Surface_s(face.wrapped)
    picks = []
    for u in (0.015, 0.985):
        point = bd.Vector(surface.Value(u, 0.4))
        picks.append({"kind": "face", "point": tuple(point), "normal": tuple(face.normal_at(point))})
    result = transfer_part(new, old, picks)["items"]
    for old_pick, row in zip(picks, result, strict=True):
        x, y, z = old_pick["point"]
        assert row["pick"]["point"] == pytest.approx([1.2 * x, 1.2 * y, z + 3], abs=2e-6)


def test_switching_to_another_sketch_with_identical_geometry_requires_a_new_pick():
    previous = stock(8)
    outline, extrusion = previous.features
    other = outline.model_copy(update={"id": "different"})
    current = Document(
        features=[outline, other, extrusion.model_copy(update={"sketch": "different"})], outputs=["plate"]
    )
    report = transfer_part(
        current, previous, [{"kind": "face", "source": "plate", "point": [1, 1, 8], "normal": [0, 0, 1]}]
    )
    assert "来源" in report["items"][0]["reason"]


def test_unchanged_imported_toroidal_face_is_repaired_but_a_replacement_asset_is_not(tmp_path):
    from uuid import uuid4

    import build123d as bd

    asset, replacement = uuid4(), uuid4()
    path = tmp_path / "supplier.step"
    bd.export_step(bd.Solid.make_torus(18, 3), path)
    imported = {"kind": "step_import", "id": "supplier", "asset_id": asset, "name": "供应商环.step"}
    previous = Document(features=[imported], outputs=["supplier"])

    def with_plate(source):
        return Document(features=[source, *stock(4).features], outputs=["supplier", "plate"])

    picks = [{"kind": "face", "point": [21, 0, 0], "normal": [1, 0, 0], "source": "supplier"}]
    files = {asset: path, replacement: path}
    matched = transfer_part(with_plate(imported), previous, picks, files)["items"][0]
    assert matched["pick"]["point"] == pytest.approx([21, 0, 0], abs=1e-7)
    assert (
        "来源"
        in transfer_part(with_plate({**imported, "asset_id": replacement}), previous, picks, files)["items"][
            0
        ]["reason"]
    )
