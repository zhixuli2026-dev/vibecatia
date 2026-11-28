from math import asin, cos, pi

import build123d as bd
import ezdxf
import numpy as np
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_CylindricalSurface
from OCP.gp import gp_Ax3
from scipy.integrate import quad
from vibecatia.sheet_metal import export_flat
from vibecatia.trimmed_development import cut_pattern


def cylinder_window():
    return bd.Face(
        BRepBuilderAPI_MakeFace(
            Geom_CylindricalSurface(gp_Ax3(), 20), 0.15, 2.9, 0, 30, 1e-7
        ).Face()
    )


def pierced(face, holes):
    for z, radius in holes:
        tool = bd.Solid.make_cylinder(
            radius, 40, bd.Plane(origin=(0, 0, z), z_dir=(0, 1, 0))
        )
        (face,) = face.cut(tool).faces()
    return face


def test_two_cross_drills_unroll_to_non_circular_cut_loops_at_physical_positions(
    tmp_path,
):
    holes = [(11, 3.0), (22, 2.0)]
    sheet = pierced(cylinder_window(), holes)
    flat = cut_pattern(sheet, 0.005)
    assert flat["length"] == pytest.approx(55)
    assert flat["width"] == pytest.approx(30)
    assert len(flat["inner_contours"]) == 2
    net = 55 * 30
    for points, (z, radius) in zip(
        sorted(flat["inner_contours"], key=lambda pts: min(p[1] for p in pts)), holes
    ):
        x, y = np.array(points).T
        np.testing.assert_allclose(
            (20 * np.cos(0.15 + x / 20)) ** 2 + (y - z) ** 2, radius**2, atol=0.001
        )
        assert x.min() == pytest.approx(
            20 * (pi / 2 - 0.15 - asin(radius / 20)), abs=0.006
        )
        assert x.max() == pytest.approx(
            20 * (pi / 2 - 0.15 + asin(radius / 20)), abs=0.006
        )
        net -= quad(
            lambda t, radius=radius: (
                4
                * radius**2
                * cos(t) ** 2
                / (1 - (radius * np.sin(t) / 20) ** 2) ** 0.5
            ),
            0,
            pi / 2,
        )[0]
    assert flat["surface_area_mm2"] == pytest.approx(net, abs=0.002)
    assert flat["cut_area_mm2"] == pytest.approx(net, abs=0.08)
    assert flat["max_chord_bound_mm"] <= 0.005
    assert (
        max(
            abs(a - b)
            for a, b in zip(flat["contour_lengths_mm"], flat["cut_contour_lengths_mm"])
        )
        <= 0.005
    )
    for i, loop in enumerate([flat["outline"], *flat["inner_contours"]]):
        x, y = np.array(loop).T
        assert bool(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)) > 0) == (i == 0)
    path = tmp_path / "rolled-panel.dxf"
    export_flat(flat, path)
    curves = ezdxf.readfile(path).modelspace().query('LWPOLYLINE[layer=="CUT"]')
    assert len(curves) == 3 and all(c.closed for c in curves)
    for curve, loop in zip(curves, [flat["outline"], *flat["inner_contours"]]):
        np.testing.assert_allclose(curve.get_points("xy"), loop)


def test_folded_or_curved_material_requires_an_explicit_cut_or_a_developable_surface():
    full = next(
        f
        for f in bd.Solid.make_cylinder(20, 30).faces()
        if f.geom_type == bd.GeomType.CYLINDER
    )
    with pytest.raises(ValueError, match="接缝"):
        cut_pattern(full, 0.01)
    with pytest.raises(ValueError, match="直纹"):
        cut_pattern(bd.Solid.make_sphere(5).faces()[0], 0.01)


def test_ruled_spline_with_a_trimmed_window_keeps_its_net_geometry_after_reparameterization():
    from vibecatia.model import SurfaceReparameterize
    from vibecatia.surface_parameters import reparameterize, tensor_face

    # Exact parabolic cylinder: S(u,v)=(10v, 6v², 12u).
    sheet = tensor_face(
        [[(0, 0, z), (5, 0, z), (10, 6, z)] for z in (0, 12)],
        ((0, 1), (2, 2), 1),
        ((0, 1), (3, 3), 2),
    )
    tool = bd.Solid.make_cylinder(1.5, 20, bd.Plane(origin=(5, -5, 6), z_dir=(0, 1, 0)))
    (sheet,) = sheet.cut(tool).faces()
    spec = SurfaceReparameterize(
        kind="surface_reparameterize",
        id="scaled",
        surface="trim",
        bounds=(20, 70, -10, 45),
    )
    scaled = reparameterize(sheet, spec)
    flat = cut_pattern(scaled, 0.004)
    assert len(flat["inner_contours"]) == 1
    assert flat["length"] == pytest.approx(12, abs=1e-6)
    true_length = quad(lambda x: (1 + (0.12 * x) ** 2) ** 0.5, 0, 10)[0]
    assert flat["width"] == pytest.approx(true_length, abs=1e-5)
    opening = np.asarray(flat["inner_contours"][0])
    from scipy.optimize import brentq

    for across, station in opening[::4]:
        x = brentq(
            lambda x, station=station: (
                quad(lambda s: (1 + (0.12 * s) ** 2) ** 0.5, 0, x)[0] - station
            ),
            0,
            10,
        )
        assert (across - 6) ** 2 + (x - 5) ** 2 == pytest.approx(1.5**2, abs=0.0002)


def test_specifying_a_generator_opens_a_closed_tube_and_splits_crossed_holes_at_both_margins():
    from math import sin

    from OCP.Geom import Geom_ConicalSurface

    whole = bd.Face(
        BRepBuilderAPI_MakeFace(
            Geom_CylindricalSurface(gp_Ax3(), 20), 0, 2 * pi, 0, 30, 1e-7
        ).Face()
    )
    wall = pierced(whole, [(11, 3), (22, 2)])
    away = cut_pattern(wall, 0.005, (20, 0, 15))
    assert len(away["inner_contours"]) == 2
    assert away["length"] == pytest.approx(40 * pi, abs=0.00001)
    assert away["width"] == pytest.approx(30)
    opened = cut_pattern(wall, 0.005, (0, 20, 16))
    assert opened["source_inner_loops"] == 2 and opened["inner_contours"] == []
    assert opened["cut_area_mm2"] == pytest.approx(away["cut_area_mm2"], abs=0.04)
    for center, radius in [(11, 3), (22, 2)]:
        for position in (0, 40 * pi):
            expected = np.array(
                [[position, center - radius], [position, center + radius]]
            )
            outer = np.array(opened["outline"])
            for vertex in expected:
                assert np.linalg.norm(outer - vertex, axis=1).min() < 1e-5
    # Two cut lips run only through material. Across the two openings the two lips lose 20 mm.
    assert sum(away["contour_lengths_mm"]) - sum(
        opened["contour_lengths_mm"]
    ) == pytest.approx(20, abs=0.0002)
    with pytest.raises(ValueError, match="材料"):
        cut_pattern(wall, 0.005, (0, 20, 11))
    angle = 0.3
    cone = Geom_ConicalSurface(gp_Ax3(), angle, 12)
    face = bd.Face(BRepBuilderAPI_MakeFace(cone, 0, 2 * pi, 2, 10, 1e-7).Face())
    point = cone.Value(1.8, 5)
    flat = cut_pattern(face, 0.005, point.Coord())
    assert not flat["inner_contours"]
    assert flat["cut_area_mm2"] == pytest.approx(
        pi * (24 + 12 * sin(angle)) * 8, abs=0.15
    )
    assert flat["contour_lengths_mm"][0] == pytest.approx(
        2 * pi * (24 + 12 * sin(angle)) + 16, abs=0.00001
    )


def test_hole_crossing_old_kernel_seam_becomes_a_whole_hole_after_relocating_cut_on_a_tilted_tube():
    from math import sin

    surface = Geom_CylindricalSurface(gp_Ax3(), 20)
    whole = bd.Face(BRepBuilderAPI_MakeFace(surface, 0, 2 * pi, 0, 30, 1e-7).Face())
    (wall,) = whole.cut(
        bd.Solid.make_cylinder(3, 40, bd.Plane(origin=(0, 0, 11), z_dir=(1, 0, 0)))
    ).faces()
    angle = 0.8
    point = bd.Vector(20 * cos(angle), 20 * sin(angle), 15)
    shift = bd.Location((12, -5, 17), (17, 39, -21))
    moved = wall.moved(shift)
    witness = bd.Vertex(*point).moved(shift).center()
    result = cut_pattern(moved, 0.005, tuple(witness))
    assert len(result["inner_contours"]) == 1
    pts = np.array(result["inner_contours"][0])
    center = 20 * (2 * pi - angle)
    assert abs((pts[:, 0].max() + pts[:, 0].min()) / 2 - center) < 0.01
    np.testing.assert_allclose(
        (20 * np.sin((pts[:, 0] - center) / 20)) ** 2 + (pts[:, 1] - 11) ** 2,
        9,
        atol=0.001,
    )


def test_tapered_and_planar_cuts_remain_valid_when_the_face_orientation_reverses():
    from math import sin

    from OCP.Geom import Geom_ConicalSurface

    cone = Geom_ConicalSurface(gp_Ax3(), 0.3, 12.0)
    sector = bd.Face(BRepBuilderAPI_MakeFace(cone, 0.1, 1.1, 2, 10, 1e-7).Face())
    for face in (sector, bd.Face(sector.wrapped.Reversed())):
        profile = cut_pattern(face, 0.003)
        area = 0.5 * (24 + 12 * sin(0.3)) * 8
        assert profile["surface_area_mm2"] == pytest.approx(area, abs=1e-6)
        assert profile["cut_area_mm2"] == pytest.approx(area, abs=0.02)
    outer = bd.Wire.make_polygon(
        [(0, 0, 0), (30, 0, 0), (30, 22, 0), (18, 22, 0), (18, 16, 0), (0, 16, 0)]
    )
    inner = bd.Wire.make_polygon([(4, 5, 0), (9, 5, 0), (8, 10, 0), (4, 8, 0)])
    sheet = bd.Face(outer, [inner]).rotate(bd.Axis.Y, 32).translate((7, 9, 11))
    profile = cut_pattern(sheet, 0.001)
    assert len(profile["outline"]) == 6 and len(profile["inner_contours"][0]) == 4
    assert profile["cut_area_mm2"] == pytest.approx(sheet.area, abs=1e-7)


def test_step_roundtrip_and_vector_drawing_retain_each_trim_segment(tmp_path):
    from uuid import uuid4

    from vibecatia.assembly_model import Assembly, PartSource
    from vibecatia.drawing import evaluate
    from vibecatia.drawing_model import Drawing
    from vibecatia.geometry import rebuild
    from vibecatia.model import Document

    source_file = tmp_path / "input.step"
    bd.export_step(pierced(cylinder_window(), [(11, 3), (22, 2)]), source_file)
    asset = uuid4()
    assets = {asset: source_file}
    doc = Document(
        features=[
            {
                "kind": "step_import",
                "id": "body",
                "asset_id": asset,
                "name": "pierced.step",
            },
            {
                "kind": "surface_develop",
                "id": "cut",
                "surface": "body",
                "flat_tolerance_mm": 0.005,
            },
        ],
        outputs=["body"],
    )
    rebuilt = rebuild(doc, assets)
    assert (
        len(rebuilt.shape.faces()) == 1
        and len(rebuilt.shape.faces()[0].inner_wires()) == 2
    )
    flat = rebuilt.engineering["developed_faces"]["cut"]
    source = PartSource(kind="part", project_id=uuid4(), revision=2)
    wrapper = Assembly(instances=[{"id": "sheet", "name": "卷板", "source": source}])
    drawing = Drawing(
        title="卷板开孔下料",
        source=source,
        views=[{"id": "blank", "kind": "flat_pattern", "flat_feature": "cut"}],
    )
    file = tmp_path / "drawing.dxf"
    result = evaluate(drawing, wrapper, {source: ("卷板", doc)}, assets, file, "dxf")
    assert "error" not in result, result
    paper = ezdxf.readfile(file).modelspace()
    edges = paper.query('LINE[layer=="VISIBLE"]')
    ends = np.asarray([[tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]] for e in edges])
    ends = (ends - ends.min(axis=(0, 1))) / result["sheet"]["scale"]

    def endpoints(p, q):
        return tuple(sorted((tuple(np.round(p, 5)), tuple(np.round(q, 5)))))

    delivered = sorted(endpoints(a, b) for a, b in ends)
    wanted = sorted(
        endpoints(loop[i - 1], p)
        for loop in [flat["outline"], *flat["inner_contours"]]
        for i, p in enumerate(loop)
    )
    assert delivered == wanted
    pdf = tmp_path / "drawing.pdf"
    result = evaluate(drawing, wrapper, {source: ("卷板", doc)}, assets, pdf, "pdf")
    assert "error" not in result
    from pypdf import PdfReader

    pages = PdfReader(pdf).pages
    assert len(pages) == 1
    page = pages[0]
    assert page.mediabox.width > page.mediabox.height
    assert sum(op == b"l" for _, op in page.get_contents().operations) >= len(wanted)


def test_double_curvature_is_rejected_even_for_a_bilinear_spline():
    from vibecatia.surface_parameters import tensor_face

    patch = tensor_face(
        [[(0, 0, 0), (0, 12, 0)], [(8, 0, 0), (8, 12, 5)]],
        ((0, 1), (2, 2), 1),
        ((0, 1), (2, 2), 1),
    )
    with pytest.raises(ValueError, match="高斯曲率"):
        cut_pattern(patch, 0.01)


def test_seam_uses_the_literal_material_coordinate_or_the_actual_picked_witness():
    from vibecatia.developable_intent import _seam_reference

    assert _seam_reference(
        "以我刚才在视口点击的位置所在的母线作切缝，轮廓公差 0.005 mm。"
    ) == (None, True, False)
    assert _seam_reference("将切缝移动到经过点 (0,2,1.6) cm 的母线。") == (
        (0.0, 20.0, 16.0),
        False,
        False,
    )
    assert _seam_reference("切缝经过点 (0,20,16) 或经过点 (20,0,16)。")[2]


def test_continuing_a_picked_imported_face_preserves_the_source_and_the_original_witness():
    from types import SimpleNamespace

    from vibecatia.agent import Draft, apply_plan
    from vibecatia.developable_intent import PatternRequest, pattern_plan
    from vibecatia.model import SurfaceDevelop

    draft = Draft(
        features=[
            {
                "kind": "surface_control_net",
                "id": "skin",
                "poles": [[[0, 0, 0], [0, 5, 0]], [[6, 0, 0], [6, 5, 0]]],
                "degrees": [1, 1],
            }
        ],
        outputs=["skin"],
    )
    pick = {"kind": "face", "source": "skin", "point_mm": [1.0, 2.0, 0.0]}
    context = {
        "focused_part": {"id": "panel", "name": "导入板", "revision": 2},
        "selected_part_id": "panel",
        "selected": [pick],
    }

    def ask(action, sheet, tolerance=None):
        reply = PatternRequest(
            action=action, sheet=sheet, flat_tolerance_mm=tolerance, message="展开"
        )
        return pattern_plan(
            SimpleNamespace(complete=lambda *args: reply),
            draft,
            "展开板面",
            None,
            context,
            None,
        )

    plan = ask("picked_face", "skin", 0.02)
    assert apply_plan(draft, plan).outputs == ["skin"]
    new = plan.commands
    assert len(new) == 1 and new[0].kind == "add_feature"
    feature = new[0].feature
    assert ask("picked_face", "future_pattern_name", 0.02).commands == new
    assert (
        isinstance(feature, SurfaceDevelop)
        and feature.surface == "skin"
        and feature.point == (1.0, 2.0, 0.0)
    )
    draft.features.append(feature)
    assert ask("picked_face", "skin", 0.02).action == "inspect"
    context["selected"] = []
    edit = ask("edit", feature.id, 0.005)
    assert apply_plan(draft, edit).outputs == ["skin"]
    updated = edit.commands[0].feature
    assert updated == feature.model_copy(update={"flat_tolerance_mm": 0.005})
    assert ask("download", feature.id).action == "inspect" and draft.outputs == ["skin"]
    context["selected"] = [pick, {**pick, "point_mm": [1.0, 3.0, 0.0]}]
    assert ask("picked_face", "skin").action == "clarify"
