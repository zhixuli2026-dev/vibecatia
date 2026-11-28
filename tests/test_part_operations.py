"""Verify new solid operations against exact measurements and revisions."""

from math import pi

import numpy as np
import pytest
from pygltflib import GLTF2
from scipy.spatial.transform import Rotation

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def build(features, output, parameters=None):
    return rebuild(Document.model_validate({"parameters": parameters or {}, "features": features, "outputs": [output]}))


def rectangle(name="profile", width=20, height=10, *, center=(0, 0), offset=0):
    return {"id": name, "kind": "sketch", "offset": offset, "profiles": [
        {"kind": "rectangle", "width": width, "height": height, "center": center},
    ]}


def box(center=(0, 0)):
    return [rectangle(center=center), {"id": "body", "kind": "extrude", "sketch": "profile", "distance": 6}]


def test_rotated_part_glb_uses_global_cad_axes_and_keeps_selection_identity(tmp_path):
    part = build([*box(), {"id": "angled", "kind": "transform", "source": "body", "angle": 30,
                          "translation": [13, -4, 7]}], "angled")
    target = tmp_path / "angled.glb"
    part.export(target, "glb")
    gltf = GLTF2().load_binary(target)
    assert [node.extras.get("vibecatiaSelection") for node in gltf.nodes if node.extras] == ["angled"]

    def vertices(index, parent):
        node = gltf.nodes[index]
        transform = np.eye(4)
        if node.matrix:
            transform = np.array(node.matrix).reshape((4, 4), order="F")
        else:
            transform[:3, :3] = Rotation.from_quat(node.rotation or [0, 0, 0, 1]).as_matrix() @ np.diag(node.scale or [1, 1, 1])
            transform[:3, 3] = node.translation or [0, 0, 0]
        world = parent @ transform
        if node.mesh is not None:
            for primitive in gltf.meshes[node.mesh].primitives:
                accessor = gltf.accessors[primitive.attributes.POSITION]
                buffer = gltf.bufferViews[accessor.bufferView]
                offset = (buffer.byteOffset or 0) + (accessor.byteOffset or 0)
                points = np.ndarray((accessor.count, 3), dtype="<f4", buffer=gltf.binary_blob(), offset=offset,
                                    strides=(buffer.byteStride or 12, 4))
                yield points @ world[:3, :3].T + world[:3, 3]
        for child in node.children:
            yield from vertices(child, world)

    points = np.vstack([value for root in gltf.scenes[gltf.scene].nodes for value in vertices(root, np.eye(4))])
    measurements = part.measurements()
    xmin, ymin, zmin = measurements["minimum"]
    xmax, ymax, zmax = measurements["maximum"]
    assert points.min(axis=0) * 1000 == pytest.approx([xmin, zmin, -ymax], abs=1e-6)
    assert points.max(axis=0) * 1000 == pytest.approx([xmax, zmax, -ymin], abs=1e-6)


def test_face_terminated_extrusion_follows_an_edited_target():
    features = box()
    features[1]["distance"] = {"parameter": "reference_height"}
    features += [rectangle("boss", 5, 5, center=(20, 0)),
                 {"id": "bounded", "kind": "extrude", "sketch": "boss", "up_to": {"source": "body", "side": "+Z"}}]
    for height in (6, 12):
        result = build(features, "bounded", {"reference_height": height})
        assert result.measurements()["size"] == pytest.approx([5, 5, height])

    features[-1]["up_to"]["side"] = "+X"
    with pytest.raises(GeometryError, match="终止面必须平行"):
        build(features, "bounded", {"reference_height": 6})


def test_taper_and_two_section_loft():
    features = [rectangle(), rectangle("top", 10, 5, offset=20),
                {"id": "transition", "kind": "loft", "sections": ["profile", "top"], "ruled": True}]
    assert build(features, "transition").measurements()["volume"] == pytest.approx(20 / 3 * (200 + 50 + 100))

    features = box()
    features[-1]["taper"] = 10
    result = build(features, "body")
    assert result.measurements()["size"] == pytest.approx([20, 10, 6])
    assert 0 < result.measurements()["volume"] < 1200


def test_sweep_and_hollow_box():
    circle = {"id": "section", "kind": "sketch", "profiles": [{"kind": "circle", "diameter": 4}]}
    tube = {"id": "swept", "kind": "sweep", "sketch": "section", "path": [[0, 0, 0], [0, 0, 25]]}
    assert build([circle, tube], "swept").measurements()["volume"] == pytest.approx(100 * pi)
    tube["path"][0] = [0, 0, 1]
    with pytest.raises(GeometryError, match="起点必须在截面平面"):
        build([circle, tube], "swept")

    shell = {"id": "hollow", "kind": "shell", "body": "body", "opening": "+Z", "thickness": 1}
    result = build([*box(), shell], "hollow").measurements()
    assert result["size"] == pytest.approx([20, 10, 6])
    assert result["volume"] == pytest.approx(1200 - 18 * 8 * 5)


def test_patterns_and_mirror_preserve_instance_geometry():
    patterns = [
        {"id": "grid", "kind": "rectangular_pattern", "source": "body", "directions": [
            {"axis": "X", "count": 3, "spacing": 30}, {"axis": "Y", "count": 2, "spacing": 15},
        ]},
        {"id": "ring", "kind": "circular_pattern", "source": "body", "count": 4},
        {"id": "mirrored", "kind": "mirror", "source": "body"},
    ]
    grid, ring, mirrored = [build([*box((30, 0)), item], item["id"]).measurements() for item in patterns]
    assert grid["solid_count"] == 6
    assert grid["size"] == pytest.approx([80, 25, 6])
    assert ring["solid_count"] == 4
    assert ring["size"] == pytest.approx([80, 80, 6])
    assert mirrored["solid_count"] == 2
    assert mirrored["size"] == pytest.approx([80, 10, 6])

    grid_feature = patterns[0]
    grid_feature["directions"] = [{"axis": "X", "count": 2, "spacing": 10}]
    grid_feature["merge"] = True
    fused = build([*box(), grid_feature], "grid").measurements()
    assert fused["solid_count"] == 1
    assert fused["volume"] == pytest.approx(1800)


@pytest.mark.parametrize(("seat", "removed_volume"), [
    ({"kind": "counterbore", "diameter": 8, "depth": 2}, 48 * pi),
    ({"kind": "countersink", "diameter": 8, "angle": 90}, 104 * pi / 3),
])
def test_supported_counterbores_and_countersinks(seat, removed_volume):
    hole = {"id": "fastener_hole", "kind": "holes", "body": "body", "diameter": 4,
            "centers": [[0, 0]], "support": {"source": "body", "side": "+Z"}, "seat": seat}
    result = build([*box(), hole], "fastener_hole")
    assert result.measurements()["volume"] == pytest.approx(1200 - removed_volume)
    hole["support"]["side"] = "-Z"
    assert build([*box(), hole], "fastener_hole").measurements()["volume"] == pytest.approx(1200 - removed_volume)


def test_variable_fillet_interpolates_actual_sections_on_selected_edge(tmp_path):
    import build123d as bd

    body = [rectangle(width=32, height=26), {"kind": "extrude", "id": "body", "sketch": "profile", "distance": 24}]
    blend = {"kind": "fillet", "id": "round", "body": "body", "size": 1, "end_radius": 3,
             "stations": [{"at": 0.5, "radius": {"parameter": "middle"}}], "edge_ref": {"source": "body",
             "adjacent": [{"source": "body", "side": "+X"}, {"source": "body", "side": "+Y"}]}}
    for middle in (1.6, 2.25):
        result = build([*body, blend], "round", {"middle": middle})
        path = tmp_path / "machined.step"
        result.export(path, "step")
        reread = bd.import_step(path)
        for z, radius in ((0, 1), (12, middle), (24, 3)):
            section = bd.section(reread, section_by=bd.Plane.XY, height=z)
            arc, = [edge for edge in section.edges() if edge.geom_type != bd.GeomType.LINE]
            assert arc.length == pytest.approx(pi * radius / 2, abs=1e-4)
            for t in (0, 0.25, 0.5, 0.75, 1):
                point = arc.position_at(t)
                assert np.hypot(point.X - (16 - radius), point.Y - (13 - radius)) == pytest.approx(radius, abs=2e-4)
    with pytest.raises(GeometryError, match="半径必须大于零"):
        build([*body, blend], "round", {"middle": -1})
