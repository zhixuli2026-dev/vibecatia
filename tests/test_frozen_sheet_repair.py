"""Independently check the fitted seam, fixed boundary and trimmed shape after STEP exchange."""
from math import pi
from uuid import uuid4

import build123d as bd
import pytest

from vibecatia import model
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.surface_constrained_heal import repair
from vibecatia.surface_quality import sewn_shell
from vibecatia.topology import edge_reference


def plate(x0, x1, hole=False):
    outer = bd.Wire.make_polygon([(x0, 0, 0), (x1, 0, 0), (x1, 10, 0), (x0, 10, 0)], close=True)
    bores = [bd.Wire.make_circle(1, bd.Plane(origin=((x0 + x1) / 2, 5, 0)))] if hole else []
    return bd.Face(outer, bores)


def rail(shape, x):
    return next(
        edge for edge in shape.edges() if all(abs(edge.position_at(f).X - x) < 1e-6 for f in (0, 0.5, 1))
    )


def test_repair_keeps_one_straight_datum_and_a_hole_through_step(tmp_path):
    support = plate(-5, 0)
    panels = sewn_shell([plate(0.1, 10), plate(10, 20, True)], 1e-5)
    refs = (rail(support, 0), rail(panels, 0.1), rail(panels, 20))
    data = tmp_path / "panels.step"
    bd.export_step(panels, data)
    restored = bd.import_step(data)
    edges = [rail(restored, 0.1), rail(restored, 20)]
    fitted, report = repair(restored, refs[0], *edges, 0.11)
    assert report["face_count"] == 2
    assert report["displacement_bound_mm"] == pytest.approx(0.1, abs=1e-7)
    assert report["seam_gap_mm"] < 1e-7 and report["frozen_deviation_mm"] < 1e-7
    assert len(fitted.faces()) == 2
    joined = sewn_shell([*support.faces(), *fitted.faces()], 1e-5)
    out = tmp_path / "closed-gap.step"
    bd.export_step(joined, out)
    read = bd.import_step(out)
    stretch = 20 / 19.9
    assert len(read.shells()) == 1 and len(read.faces()) == 3
    asset = uuid4()
    imported = model.Document.model_validate(
        {
            "features": [{"kind": "step_import", "id": "delivery", "asset_id": asset, "name": out.name}],
            "outputs": ["delivery"],
        }
    )
    restored_area = rebuild(imported, assets={asset: out}).measurements()["surface_area"]
    assert restored_area == pytest.approx(250 - pi * stretch, abs=1e-6)
    for x in (-5, 0, 20, 20 - 10 * stretch):
        edge = rail(read, x)
        assert abs(edge.length - 10) < 1e-6
    (inner,) = [wire for f in read.faces() for wire in f.inner_wires()]
    bounds = inner.bounding_box()
    assert bounds.min.X == pytest.approx(20 + (14 - 20) * stretch, abs=5e-7)
    assert bounds.max.X == pytest.approx(20 + (16 - 20) * stretch, abs=5e-7)
    assert (bounds.min.Y, bounds.max.Y) == pytest.approx((4, 6), abs=5e-7)
    with pytest.raises(ValueError, match="整个片体的修复位移上界"):
        repair(restored, refs[0], *edges, 0.05)
    with pytest.raises(ValueError, match="必须不同"):
        repair(restored, refs[0], edges[1], edges[1], 0.2)
    (circle,) = [e for e in restored.edges() if e.geom_type == bd.GeomType.CIRCLE]
    with pytest.raises(ValueError, match="需要三条直线"):
        repair(restored, refs[0], edges[0], circle, 0.2)


def test_saved_feature_rebuild_suppression_and_legacy_repair():
    def panel(identifier, x0, x1):
        rail_id = identifier + "_rail"
        return [
            {"kind": "curve", "id": rail_id, "points": [[x0, 0, 0], [x1, 0, 0]]},
            {"kind": "surface_extrude", "id": identifier, "curve": rail_id, "axis": "Y", "distance": 10},
        ]

    features = panel("left", -5, 0) + panel("near", 0.1, 10) + panel("far", 10, 20)
    features.append({"kind": "surface_join", "id": "panel", "surfaces": ["near", "far"]})
    job = {
        "kind": "surface_heal",
        "id": "repair",
        "fixed": {"source": "left", "side": "x_max"},
        "moving": {"source": "panel", "side": "x_min"},
        "frozen_boundary": {"source": "panel", "side": "x_max"},
        "maximum_displacement": 0.11,
    }

    def build(f, suppressed=()):
        return rebuild(
            model.Document.model_validate(
                {"features": [*features, f], "outputs": ["repair"], "suppressed": suppressed}
            )
        )

    original = build(job, ["repair"])
    assert original.measurements()["surface_area"] == pytest.approx(199)
    changed = build(job)
    assert changed.measurements()["surface_area"] == pytest.approx(200)
    assert changed.measurements()["frozen_boundary_repairs"]["repair"][
        "displacement_bound_mm"
    ] == pytest.approx(0.1, abs=1e-7)
    with pytest.raises(GeometryError, match="整个片体"):
        build({**job, "maximum_displacement": 0.09})
    with pytest.raises(ValueError, match="Frozen-edge repair"):
        build({**job, "frozen_boundary": {"source": "far", "side": "x_max"}})
    without = job.copy()
    del without["frozen_boundary"]
    with pytest.raises(GeometryError, match="单张可移动面"):
        build(without)
    assert build({**without, "moving": {"source": "near", "side": "x_min"}}).measurements()[
        "surface_area"
    ] == pytest.approx(99)


def test_exact_shared_registration_edge_can_be_frozen_without_selecting_either_face():
    from vibecatia.surface_editing import heal

    shape = sewn_shell([plate(0.1, 10), plate(10, 20)], 1e-5)
    datums = {"fixed": plate(-5, 0), "panel": shape}
    shared = rail(shape, 10)
    frozen = {"source": "panel", "edge": edge_reference("panel", shape, shared)}
    task = model.SurfaceHeal(
        kind="surface_heal",
        id="patch",
        fixed={"source": "fixed", "side": "x_max"},
        moving={"source": "panel", "side": "x_min"},
        frozen_boundary=frozen,
        maximum_displacement=0.11,
    )
    repaired = heal(datums, task)
    seam = rail(repaired, 10)
    assert sum(any(e.is_same(seam) for e in f.edges()) for f in repaired.faces()) == 2
    assert repaired.bounding_box().max.X == pytest.approx(10 + 10 * 10 / 9.9, abs=1e-6)
    with pytest.raises(ValueError, match="外侧"):
        heal(datums, task.model_copy(update={"moving": task.frozen_boundary, "frozen_boundary": task.moving}))


def test_periodic_parameter_seam_is_not_a_free_edge_to_fit():
    barrel = next(f for f in bd.Cylinder(5, 10).faces() if f.geom_type == bd.GeomType.CYLINDER)
    seam = next(e for e in barrel.edges() if e.geom_type == bd.GeomType.LINE)
    rim = next(e for e in barrel.edges() if e.geom_type == bd.GeomType.CIRCLE)
    with pytest.raises(ValueError, match="外侧"):
        repair(barrel, seam, seam, rim, 0.2)


def test_affine_repair_of_folded_panels_bounds_motion_beyond_the_fitted_edge():
    bottom = plate(0, 10)
    flap = bd.Face(bd.Wire.make_polygon([(0, 10, 0), (10, 10, 0), (20, 10, 12), (0, 10, 12)], close=True))
    sheet = sewn_shell([bottom, flap], 1e-5)
    stationary = next(
        e for e in sheet.edges() if abs(e.position_at(0.5).X) < 1e-7 and abs(e.position_at(0.5).Z) < 1e-7
    )
    moving = rail(bottom, 10)
    moving = next(e for e in sheet.edges() if e.distance_to(moving.position_at(0.5)) < 1e-7)
    target = rail(plate(10.1, 16), 10.1)
    with pytest.raises(ValueError, match="0.2 mm"):
        repair(sheet, target, moving, stationary, 0.15)
    repaired, report = repair(sheet, target, moving, stationary, 0.21)
    assert report["displacement_bound_mm"] == pytest.approx(0.2, abs=1e-7)
    assert repaired.bounding_box().max.X == pytest.approx(20.2, abs=1e-6)
    assert repaired.bounding_box().max.Z == pytest.approx(12, abs=1e-6)
