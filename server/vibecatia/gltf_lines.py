"""Augment the CAD preview GLB with native point and line-strip primitives."""

import numpy as np
from pygltflib import (Accessor, Asset, Attributes, Buffer, BufferView, GLTF2, Material,
                       Mesh, Node, PbrMetallicRoughness, Primitive, Scene)


SELECTION_PREFIX = "vibecatia_selection_"


def tag_selection(path, labels):
    if not labels:
        return
    gltf = GLTF2().load_binary(path)
    for node in gltf.nodes:
        if node.name in labels:
            identifier, name = labels[node.name]
            node.extras = {**(node.extras or {}), "vibecatiaSelection": identifier}
            node.name = name
    gltf.save_binary(path)


def add_lines(path, shapes, append):
    if append:
        gltf = GLTF2().load_binary(path)
        content = bytearray(gltf.binary_blob() or b"")
    else:
        gltf = GLTF2(asset=Asset(version="2.0"), scenes=[Scene(nodes=[])], scene=0, buffers=[Buffer(byteLength=0)])
        content = bytearray()
    material = len(gltf.materials)
    gltf.materials.append(Material(pbrMetallicRoughness=PbrMetallicRoughness(baseColorFactor=[0.04, 0.3, 0.39, 1])))
    for shape in shapes:
        primitives = []
        edges = shape.edges()
        groups = ((3, edge.positions(deflection=0.02)) for edge in edges) if edges else [(0, (v.center() for v in shape.vertices()))]
        for mode, group in groups:
            positions = np.asarray([(point.X / 1000, point.Z / 1000, -point.Y / 1000)
                                    for point in group], dtype="<f4")
            if len(positions) < (2 if mode == 3 else 1):
                continue
            binary = positions.tobytes()
            view = len(gltf.bufferViews)
            gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(content), byteLength=len(binary), target=34962))
            accessor = len(gltf.accessors)
            gltf.accessors.append(Accessor(bufferView=view, componentType=5126, type="VEC3", count=len(positions),
                                          min=positions.min(axis=0).tolist(), max=positions.max(axis=0).tolist()))
            content.extend(binary)
            primitives.append(Primitive(attributes=Attributes(POSITION=accessor), mode=mode, material=material))
        if primitives:
            gltf.nodes.append(Node(mesh=len(gltf.meshes), name=shape.label))
            gltf.meshes.append(Mesh(primitives=primitives))
            gltf.scenes[gltf.scene].nodes.append(len(gltf.nodes) - 1)
    gltf.buffers[0].byteLength = len(content)
    gltf.set_binary_blob(bytes(content))
    gltf.save_binary(path)
