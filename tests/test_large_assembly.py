from itertools import product
from math import pi

import build123d as bd
import numpy as np
import pytest
from pygltflib import GLTF2
from scipy.spatial.transform import Rotation

from vibecatia.assembly_context import Pose
from vibecatia.assembly_envelope import describe, write


def test_512_leaf_delivery_reloads_as_512_placed_solids_and_one_shared_preview_mesh(tmp_path):
    part = {"minimum": [-6, -5, 0], "maximum": [6, 5, 4], "volume": 480 - 4 * pi}
    occurrences = {}
    for k, j, i in product(range(8), repeat=3):
        path = (f"layer{k}", f"row{j}", f"plate{i}")
        occurrences[path] = (path, "plate-r1", Pose(np.array([20*i, 15*j, 10*k]), Rotation.identity()))
    reads = []

    def read(source):
        reads.append(source)
        return part

    exact = {"minimum": [-6, -5, 0], "maximum": [146, 110, 74], "volume": 512 * part["volume"]}
    envelope = describe(occurrences, read, exact)
    assert reads == ["plate-r1"]
    assert envelope["leaf_count"] == 512
    assert envelope["outward_minus_mm"] == envelope["outward_plus_mm"] == [0, 0, 0]
    assert envelope["sum_excess_mm3"] == pytest.approx(2048 * pi)
    step = tmp_path / "delivered.step"
    write(envelope["boxes"], step, "step")
    shapes = bd.import_step(step).solids()
    assert len(shapes) == 512
    centers = {tuple(round(v, 4) for v in solid.center()) for solid in shapes}
    assert centers == {(20*i, 15*j, 10*k + 2) for k, j, i in product(range(8), repeat=3)}
    for solid in shapes:
        assert solid.volume == pytest.approx(480)
        assert len(solid.faces()) == 6
    preview = tmp_path / "preview.glb"
    write(envelope["boxes"], preview, "glb")
    gltf = GLTF2().load_binary(preview)
    assert len(gltf.meshes) == 1 and len(gltf.nodes) == 512
    assert len({node.extras["vibecatiaSelection"] for node in gltf.nodes}) == 512
    for node in gltf.nodes:
        k, j, i = [int(key[-1]) for key in node.extras["vibecatiaOccurrence"]]
        assert node.translation == pytest.approx([20*i/1000, (10*k + 2)/1000, -15*j/1000])


def test_oriented_local_envelope_preserves_offset_and_general_rotation(tmp_path):
    rotation = Rotation.from_euler("xyz", [21, 17, 54], degrees=True)
    pose = Pose(np.array([25, -40, 11]), rotation)
    part = {"minimum": [-2, 4, 0], "maximum": [10, 12, 5], "volume": 395}
    local = list(product((-2, 10), (4, 12), (0, 5)))
    corners = rotation.apply(local) + pose.translation
    bounds = {"minimum": corners.min(axis=0), "maximum": corners.max(axis=0), "volume": 395}
    envelope = describe({("clamp", "jaw"): (("Clamp", "Jaw"), "Jaw-r1", pose)}, lambda _: part, bounds)
    path = tmp_path / "jaw.step"
    write(envelope["boxes"], path, "step")
    solid = bd.import_step(path).solids()[0]
    vertices = {tuple(round(v, 5) for v in vertex) for vertex in solid.vertices()}
    assert vertices == {tuple(np.round(point, 5)) for point in corners}
    assert solid.volume == pytest.approx(480)
