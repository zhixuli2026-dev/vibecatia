from collections import defaultdict
from itertools import pairwise

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Pnt, gp_Vec
from OCP.GProp import GProp_GProps
from vibecatia import agent, branched_cage
from vibecatia.model import BranchedCage


def tee():
    xs, ys, zs = [-24, -5, 5, 24], [-26, -5, 5], [-3, 3]
    cells = [(0, 1), (1, 0), (1, 1), (2, 1)]
    nodes, faces, interfaces = {}, [], []

    def vertex(i, j, k):
        key = (xs[i], ys[j], zs[k])
        return nodes.setdefault(key, len(nodes))

    def add(points, name=None):
        if name:
            interfaces.append({"name": name, "quad": len(faces)})
        faces.append([vertex(*pos) for pos in points])

    for i, j in cells:
        add([(i, j, 0), (i, j + 1, 0), (i + 1, j + 1, 0), (i + 1, j, 0)])
        add([(i, j, 1), (i + 1, j, 1), (i + 1, j + 1, 1), (i, j + 1, 1)])
        if (i - 1, j) not in cells:
            add(
                [(i, j, 0), (i, j, 1), (i, j + 1, 1), (i, j + 1, 0)],
                "left" if i == 0 else None,
            )
        if (i + 1, j) not in cells:
            add(
                [(i + 1, j, 0), (i + 1, j + 1, 0), (i + 1, j + 1, 1), (i + 1, j, 1)],
                "right" if i == 2 else None,
            )
        if (i, j - 1) not in cells:
            add(
                [(i, j, 0), (i + 1, j, 0), (i + 1, j, 1), (i, j, 1)],
                "stem" if j == 0 else None,
            )
        if (i, j + 1) not in cells:
            add([(i, j + 1, 0), (i, j + 1, 1), (i + 1, j + 1, 1), (i + 1, j + 1, 0)])
    return {
        "id": "handle",
        "kind": "branched_cage",
        "vertices": list(nodes),
        "quads": faces,
        "interfaces": interfaces,
    }, nodes


def test_branch_faces_form_a_solid_and_keep_three_planar_ends(tmp_path):
    spec, nodes = tee()
    initial, data = branched_cage.rebuild(BranchedCage.model_validate(spec))
    assert 5 in data["extraordinary_vertices"].values()
    assert data["interfaces"]["stem"]["center_mm"] == pytest.approx([0, -26, 0])
    assert [v["area_mm2"] for v in data["interfaces"].values()] == pytest.approx(
        [60, 60, 60]
    )
    spec["crease_edges"] = [(nodes[(-5, -5, 3)], nodes[(5, -5, 3)])]
    marked, changed = branched_cage.rebuild(BranchedCage.model_validate(spec))
    assert changed["interfaces"] == data["interfaces"]
    assert changed["crease_edges"] == 1
    assert changed["max_smooth_angle_deg"] < 1e-4 and changed["max_seam_gap_mm"] < 1e-7
    assert next(iter(changed["crease_angle_deg"].values())) > 1
    assert abs(marked.volume - initial.volume) > 1
    path = tmp_path / "handle.step"
    bd.export_step(marked, path)
    (solid,) = bd.import_step(path).solids()
    assert solid.is_valid and solid.volume == pytest.approx(marked.volume, rel=1e-6)
    planar = [face for face in solid.faces() if face.geom_type == bd.GeomType.PLANE]

    def area(face):
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face.wrapped, properties, 1e-10)
        return properties.Mass()

    for description in data["interfaces"].values():
        assert any(
            (face.center() - bd.Vector(*description["center_mm"])).length < 1e-5
            and abs(area(face) - description["area_mm2"]) < 1e-6
            for face in planar
        )
    adjacency = defaultdict(list)
    corner_fans = defaultdict(list)
    for face in solid.faces():
        for edge in face.edges():
            adjacency[edge].append(face)
        if face not in planar:
            surface = BRepAdaptor_Surface(face.wrapped)
            for u in (0, 1):
                for v in (0, 1):
                    point = tuple(round(n, 6) for n in surface.Value(u, v).Coord())
                    corner_fans[point].append((surface, u, v))
    assert len(adjacency) == 36 and all(len(pair) == 2 for pair in adjacency.values())
    angles = []
    for edge, pair in adjacency.items():
        if any(face in planar for face in pair):
            continue
        values = []
        for t in (0.1, 0.25, 0.5, 0.75, 0.9):
            point = edge.position_at(t)
            a, b = [tuple(f.normal_at(point)) for f in pair]
            values.append(
                np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b)), np.dot(a, b)))
            )
        angles.append(max(values))
    assert sorted(angles)[-2] < 0.01 and max(angles) > 1
    junctions = [fan for fan in corner_fans.values() if len(fan) == 5]
    assert len(junctions) == 4
    for fan in junctions:
        normals = []
        for surface, u, v in fan:
            for a, b in ((1, 0.25), (1, 1), (0.25, 1)):
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surface.D1(
                    u + (1 - 2 * u) * a * 1e-6,
                    v + (1 - 2 * v) * b * 1e-6,
                    point,
                    du,
                    dv,
                )
                n = np.cross(du.Coord(), dv.Coord())
                normals.append(n / np.linalg.norm(n))
        assert max(np.linalg.norm(np.cross(normals[0], n)) for n in normals) < 1e-3


def test_fractional_crease_levels_change_shape_and_preserve_smooth_seams():
    spec, _ = tee()
    volumes = []
    for level in (0, 0.5, 1, 1.5, 2, 4):
        spec["semi_sharp_edges"] = (
            [{"edge": [5, 13], "sharpness": level}] if level else []
        )
        solid, report = branched_cage.rebuild(BranchedCage.model_validate(spec))
        assert solid.is_valid and report["max_seam_gap_mm"] < 1e-7
        assert report["max_smooth_angle_deg"] < 1e-4
        assert report["crease_angle_deg"] == {}
        assert all(
            abs(item["area_mm2"] - 60) < 1e-7 for item in report["interfaces"].values()
        )
        volumes.append(solid.volume)
    assert all(a - b > 0.1 for a, b in pairwise(volumes))


def test_extruded_fourth_branch_has_outward_direction_and_keeps_source_references():
    spec, _ = tee()
    original = BranchedCage.model_validate(spec)
    assert branched_cage.locate_quad(original, "+Y", [0, 5, 0]) == 12
    with pytest.raises(ValueError, match="多个笼面"):
        branched_cage.locate_quad(original, "+Y")
    with pytest.raises(ValueError, match="找不到"):
        branched_cage.locate_quad(original, "+Y", index=7)
    changed = branched_cage.extrude_quad(original, 12, 16, "rear")
    assert changed.vertices[:20] == original.vertices
    assert changed.edges() >= original.edges()
    assert changed.interfaces[:3] == original.interfaces
    assert changed.quads[12] == (20, 21, 22, 23)
    solid, info = branched_cage.rebuild(changed)
    assert solid.is_valid and info["cage_quads"] == 22
    assert info["interfaces"]["rear"]["center_mm"] == pytest.approx(
        [0, 21, 0], abs=1e-8
    )
    assert info["interfaces"]["rear"]["area_mm2"] == pytest.approx(60, abs=1e-7)
    assert info["max_smooth_angle_deg"] < 0.001
    flipped = BranchedCage.model_validate(
        {**spec, "quads": [tuple(reversed(q)) for q in original.quads]}
    )
    assert sorted(branched_cage.extrude_quad(flipped, 12, 16).vertices[-4:]) == sorted(
        changed.vertices[-4:]
    )
    with pytest.raises(ValueError, match="固定接口"):
        branched_cage.extrude_quad(original, 2, 10)


def test_invalid_edges_and_pinned_edits_leave_original_cage_intact():
    spec, _ = tee()
    cage = BranchedCage.model_validate(spec)
    with pytest.raises(ValueError, match="实际存在"):
        BranchedCage.model_validate({**spec, "crease_edges": [(3, 19)]})
    with pytest.raises(ValueError, match="固定接口"):
        BranchedCage.model_validate(
            {**spec, "semi_sharp_edges": [{"edge": (0, 1), "sharpness": 1.5}]}
        )
    broken = {**spec, "quads": [list(reversed(spec["quads"][0])), *spec["quads"][1:]]}
    with pytest.raises(ValueError, match="方向相反"):
        branched_cage.rebuild(BranchedCage.model_validate(broken))
    draft = agent.Draft(features=[cage], outputs=["handle"])
    for command in (
        {
            "kind": "move_cage_vertex",
            "feature": "handle",
            "vertex": 0,
            "position": [1, 2, 3],
        },
        {
            "kind": "set_cage_crease",
            "feature": "handle",
            "edge": [1, 0],
            "sharpness": "hard",
        },
    ):
        plan = agent.Plan(action="change", message="edit", commands=[command])
        with pytest.raises(agent.InvalidPlan, match="固定接口"):
            agent.apply_plan(draft, plan)
    assert draft.features[0] == BranchedCage.model_validate(spec)


def test_agent_creates_sized_three_port_handle_as_an_editable_output():
    create = agent.AddBranchedHandle(
        kind="add_branched_handle",
        id="grip",
        port_width=8,
        port_height=5,
        left_reach=18,
        right_reach=22,
        stem_reach=21,
    )
    document = agent.apply_plan(
        agent.Draft(), agent.Plan(action="change", message="build", commands=[create])
    )
    assert document.outputs == ["grip"]
    _, info = branched_cage.rebuild(document.features[0])
    for name, position in {
        "left": [-18, 0, 0],
        "right": [22, 0, 0],
        "stem": [0, -21, 0],
    }.items():
        assert info["interfaces"][name]["center_mm"] == pytest.approx(
            position, abs=1e-7
        )
        assert info["interfaces"][name]["area_mm2"] == pytest.approx(40)


def test_followup_uses_confirmed_cage_edits_only_in_current_part(monkeypatch):
    spec, _ = tee()
    draft = agent.Draft(
        features=[BranchedCage.model_validate(spec)], outputs=["handle"]
    )
    change = {
        "kind": "set_cage_crease",
        "feature": "handle",
        "edge": [5, 13],
        "sharpness": "hard",
    }
    attempts = [("other", 2), ("current", None), ("current", 5), ("current", 2)]
    history = [
        {
            "document": {"id": part},
            "confirmed_revision": number,
            "cage_edits": [change if i == 3 else {**change, "edge": [0, 1]}],
        }
        for i, (part, number) in enumerate(attempts)
    ]

    def choose(self, instructions, schema, context):
        assert context["recent_confirmed_cage_edits"] == [change]
        assert context["cages"][0]["face_frames"][12] == {
            "quad": 12,
            "center_mm": [0, 5, 0],
            "normal": [0, 1, 0],
        }
        return schema(
            action="change",
            message="修改上次的棱",
            commands=[{**change, "sharpness": 1.5}],
        )

    monkeypatch.setattr(agent.ModelService, "complete", choose)
    plan = agent.ModelService("http://unused.invalid", "test").generate(
        draft,
        "刚才那条改成半锐",
        None,
        conversation={
            "focused_part": {"id": "current", "revision": 3},
            "history": history,
        },
    )
    edited = agent.apply_plan(draft, plan).features[0]
    assert edited.semi_sharp_edges[0].sharpness == 1.5 and edited.semi_sharp_edges[
        0
    ].edge == (5, 13)
