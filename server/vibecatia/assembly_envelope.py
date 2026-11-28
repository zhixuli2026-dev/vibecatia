"""Lightweight, revision-bound occurrence boxes in assembly coordinates."""

from itertools import product
from math import prod

import numpy as np
from scipy.spatial.transform import Rotation


def describe(occurrences, read_part, assembly, include_routes=False):
    sources = {}
    boxes = []
    corners = []

    def append(path, name, low, high, translation, rotation):
        low, high = np.asarray(low), np.asarray(high)
        extent = np.maximum(high - low, 0.001)
        center = rotation.apply((low + high) / 2) + translation
        corners.extend(rotation.apply(list(product(*zip(-extent / 2, extent / 2)))) + center)
        boxes.append({"path": path, "name": name, "center_mm": center.tolist(), "size_mm": extent.tolist(),
                      "rotation_xyzw": rotation.as_quat().tolist()})

    for path, (names, source, pose) in occurrences.items():
        if source not in sources:
            sources[source] = read_part(source)
        bounds = sources[source]
        append(path, names[-1], bounds["minimum"], bounds["maximum"], pose.translation, pose.rotation)
    if include_routes:
        # Installed services may extend beyond every part. Retain the full solved assembly extent.
        append((), "含布置件的总装外包络", assembly["minimum"], assembly["maximum"], np.zeros(3), Rotation.identity())
    minimum, maximum = np.min(corners, axis=0), np.max(corners, axis=0)
    volume = sum(prod(box["size_mm"]) for box in boxes)
    return {"boxes": boxes, "leaf_count": len(occurrences), "includes_route_bound": include_routes,
            "minimum": minimum.tolist(), "maximum": maximum.tolist(), "sum_box_volume_mm3": volume,
            "exact_volume_mm3": assembly["volume"], "sum_excess_mm3": volume - assembly["volume"],
            "outward_minus_mm": (assembly["minimum"] - minimum).tolist(),
            "outward_plus_mm": (maximum - assembly["maximum"]).tolist()}


def write(boxes, path, format):
    if format == "step":
        import build123d as bd
        from OCP.gp import gp_Quaternion, gp_Trsf, gp_Vec

        shapes = []
        prototypes = {}
        for box in boxes:
            transform = gp_Trsf()
            transform.SetRotation(gp_Quaternion(*box["rotation_xyzw"]))
            transform.SetTranslationPart(gp_Vec(*box["center_mm"]))
            size = tuple(box["size_mm"])
            if size not in prototypes:
                prototypes[size] = bd.Box(*size)
            shape = prototypes[size].located(bd.Location(transform))
            shape.label = "/".join(box["path"]) or box["name"]
            shapes.append(shape)
        root = bd.Compound(children=shapes, label="Assembly envelope")
        if not bd.export_step(root, path):
            raise ValueError("装配外包络 STEP 写入失败。")
        return
    from pygltflib import (Accessor, Asset, Attributes, Buffer, BufferView, GLTF2, Material, Mesh, Node,
                           PbrMetallicRoughness, Primitive, Scene)

    vertices, normals = [], []
    # Flat face normals allow the six faces of a single shared unit cube to be shaded independently.
    for axis in range(3):
        for sign in (-1, 1):
            normal = np.eye(3)[axis] * sign
            tangent = np.eye(3)[(axis + 1) % 3]
            bitangent = np.cross(normal, tangent)
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1)):
                vertices.append((normal + a * tangent + b * bitangent) / 2)
                normals.append(normal)
    vertex_data = np.asarray(vertices, dtype="<f4").tobytes()
    binary = vertex_data + np.asarray(normals, dtype="<f4").tobytes()
    views = [BufferView(buffer=0, byteOffset=offset, byteLength=len(vertex_data), target=34962)
             for offset in (0, len(vertex_data))]
    accessors = [Accessor(bufferView=i, componentType=5126, count=36, type="VEC3", **bounds)
                 for i, bounds in enumerate([{"min": [-.5] * 3, "max": [.5] * 3}, {}])]
    cad_to_gltf = Rotation.from_euler("x", -90, degrees=True)
    nodes = [Node(mesh=0, name=box["name"], extras={"vibecatiaSelection": "/".join(box["path"]),
                "vibecatiaOccurrence": box["path"]}, translation=(cad_to_gltf.apply(box["center_mm"]) / 1000).tolist(),
                rotation=(cad_to_gltf * Rotation.from_quat(box["rotation_xyzw"])).as_quat().tolist(),
                scale=(np.asarray(box["size_mm"]) / 1000).tolist()) for box in boxes]
    material = Material(pbrMetallicRoughness=PbrMetallicRoughness(baseColorFactor=[.44, .62, .7, 1], metallicFactor=0))
    gltf = GLTF2(asset=Asset(version="2.0"), scene=0, scenes=[Scene(nodes=list(range(len(nodes))))], nodes=nodes,
                 buffers=[Buffer(byteLength=len(binary))], bufferViews=views, accessors=accessors, materials=[material],
                 meshes=[Mesh(primitives=[Primitive(attributes=Attributes(POSITION=0, NORMAL=1), material=0)])])
    gltf.set_binary_blob(binary)
    gltf.save_binary(path)
