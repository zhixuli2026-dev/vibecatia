"""Evaluate closed quad cages at dyadic Catmull–Clark limit points and sew bounded spline faces."""

from collections import defaultdict

import build123d as bd
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Pnt, gp_Vec
from OCP.GProp import GProp_GProps
from scipy.interpolate import make_interp_spline

from .model import BranchedCage
from .surface_parameters import tensor_face
from .surface_quality import close_shell, sewn_shell


def quad_frames(cage):
    vertices = np.asarray(cage.vertices)
    faces = vertices[np.asarray(cage.quads)]
    local = faces - vertices.mean(axis=0)
    signed_volume = (
        sum(
            np.einsum(
                "ij,ij->i", local[:, 0], np.cross(local[:, j], local[:, j + 1])
            ).sum()
            for j in (1, 2)
        )
        / 6
    )
    normals = np.cross(faces[:, 2] - faces[:, 0], faces[:, 3] - faces[:, 1])
    lengths = np.linalg.norm(normals, axis=1)
    if min(lengths) < 1e-10 or abs(signed_volume) < 1e-10:
        raise ValueError("控制笼或所选笼面的外法向退化。")
    return faces.mean(axis=1), normals * (np.sign(signed_volume) / lengths[:, None])


def locate_quad(cage, outward, near=None, index=None):
    centers, normals = quad_frames(cage)
    axis = "XYZ".index(outward[1])
    scores = normals[:, axis] * (1 if outward[0] == "+" else -1)
    candidates = [index] if index is not None else range(len(centers))
    fixed = {port.quad for port in cage.interfaces}
    candidates = [
        i
        for i in candidates
        if 0 <= i < len(centers) and i not in fixed and scores[i] > 0.70710678
    ]
    if not candidates:
        raise ValueError("该方向上找不到可挤出的自由笼面。")
    best = max(scores[i] for i in candidates)
    candidates = [i for i in candidates if scores[i] >= best - 1e-7]
    if near is not None:
        distances = {i: np.linalg.norm(centers[i] - near) for i in candidates}
        shortest = min(distances.values())
        candidates = [i for i in candidates if distances[i] <= shortest + 1e-7]
    if len(candidates) != 1:
        raise ValueError("同一方向有多个笼面，请指定靠近的位置或笼面号。")
    return candidates[0]


def extrude_quad(
    cage: BranchedCage, quad_index: int, distance: float, interface: str | None = None
):
    """Extend one quad along its outward normal while retaining every existing vertex ID."""
    if not 0 <= quad_index < len(cage.quads) or not 0 < distance < float("inf"):
        raise ValueError("请选择有效笼面和正的挤出距离。")
    if any(item.quad == quad_index for item in cage.interfaces):
        raise ValueError("固定接口不能作为挤出的起始面。")
    topology(cage.quads, len(cage.vertices), check_links=True)
    vertices = np.asarray(cage.vertices)
    quad = cage.quads[quad_index]
    face = vertices[list(quad)]
    _, normals = quad_frames(cage)
    normal = normals[quad_index]
    if interface and max(abs((face - face[0]) @ normal)) > 1e-7:
        raise ValueError("新增固定接口需要平面四边形。")
    top = list(range(len(vertices), len(vertices) + 4))
    quads = list(cage.quads)
    quads[quad_index] = top
    for i, a in enumerate(quad):
        j = (i + 1) % 4
        quads.append([a, quad[j], top[j], top[i]])
    interfaces = [item.model_dump() for item in cage.interfaces]
    if interface:
        interfaces.append({"quad": quad_index, "name": interface})
    return BranchedCage.model_validate(
        {
            **cage.model_dump(),
            "vertices": [*cage.vertices, *(face + normal * distance).tolist()],
            "quads": quads,
            "interfaces": interfaces,
        }
    )


def topology(quads, count, check_links=False):
    adjacent = defaultdict(list)
    incident = [[] for _ in range(count)]
    neighbors = [set() for _ in range(count)]
    for f, quad in enumerate(quads):
        for i, a in enumerate(quad):
            b = quad[(i + 1) % 4]
            edge = tuple(sorted((a, b)))
            adjacent[edge].append((f, a))
            incident[a].append(f)
            neighbors[a].add(b)
            neighbors[b].add(a)
    if any(
        len(faces) != 2 or faces[0][1] == faces[1][1] for faces in adjacent.values()
    ):
        raise ValueError("每条笼边必须由两个方向相反的四边形共用。")
    if any(
        len(faces) != len(ring) or len(ring) < 3
        for faces, ring in zip(incident, neighbors, strict=True)
    ):
        raise ValueError("笼顶点邻域须为闭合面扇，请检查未使用或退化的顶点。")
    if check_links:
        for vertex, faces in enumerate(incident):
            remaining = set(faces)
            queue = [remaining.pop()]
            while queue:
                face = queue.pop()
                quad = quads[face]
                index = quad.index(vertex)
                for side in (quad[index - 1], quad[(index + 1) % 4]):
                    for target, _ in adjacent[tuple(sorted((vertex, side)))]:
                        if target in remaining:
                            remaining.remove(target)
                            queue.append(target)
            if remaining:
                raise ValueError("多个独立面扇共用一个顶点，不能构造有界实体。")
    return adjacent, incident, neighbors


def edge_rings(sharp, count):
    result = [[] for _ in range(count)]
    for a, b in sharp:
        result[a].append(b)
        result[b].append(a)
    return result


def vertex_rules(points, quads, topology_data, sharp, fixed, limit):
    _, incident, neighbors = topology_data
    face_points = points[np.asarray(quads)].mean(axis=1)
    edge_neighbors = edge_rings(sharp, len(points))
    values = np.empty_like(points)
    for i, original in enumerate(points):
        creases = edge_neighbors[i]
        n = len(neighbors[i])
        if i in fixed or len(creases) >= 3:
            values[i] = original
        elif len(creases) == 2:
            weight = 4 if limit else 6
            values[i] = (weight * original + points[creases].sum(axis=0)) / (weight + 2)
        elif limit:
            diagonal = [quads[f][(quads[f].index(i) + 2) % 4] for f in incident[i]]
            values[i] = (
                n * n * original
                + 4 * points[sorted(neighbors[i])].sum(axis=0)
                + points[diagonal].sum(axis=0)
            ) / (n * (n + 5))
        else:
            values[i] = (
                face_points[incident[i]].mean(axis=0)
                + points[sorted(neighbors[i])].mean(axis=0)
                + (n - 2) * original
            ) / n
    return values, face_points


def refine(points, quads, sharp, semi, fixed, charts, links):
    adjacent, _, _ = links
    old, centers = vertex_rules(points, quads, links, sharp | semi.keys(), fixed, False)
    fading = {edge: weight for edge, weight in semi.items() if weight <= 1}
    if fading:
        child_rules = sharp | {edge for edge in semi if edge not in fading}
        after, _ = vertex_rules(points, quads, links, child_rules, fixed, False)
        weights = defaultdict(list)
        for (a, b), weight in fading.items():
            weights[a].append(weight)
            weights[b].append(weight)
        for i, terms in weights.items():
            fraction = sum(terms) / len(terms)
            old[i] = fraction * old[i] + (1 - fraction) * after[i]
    edges, edge_points, next_sharp = {}, [], set()
    next_semi = {}
    for edge, pair in adjacent.items():
        a, b = edge
        index = len(old) + len(edge_points)
        edges[edge] = index
        midpoint = (points[a] + points[b]) / 2
        if edge in sharp:
            edge_points.append(midpoint)
            next_sharp.update((tuple(sorted((a, index))), tuple(sorted((b, index)))))
        else:
            smooth = (2 * midpoint + centers[pair[0][0]] + centers[pair[1][0]]) / 4
            weight = semi.get(edge, 0.0)
            edge_points.append(smooth + min(1.0, weight) * (midpoint - smooth))
            if weight > 1:
                for vertex in edge:
                    next_semi[tuple(sorted((vertex, index)))] = weight - 1
    center_offset = len(points) + len(edge_points)
    faces, next_charts = [], []
    for f, (quad, (base, coordinates)) in enumerate(zip(quads, charts, strict=True)):
        mids = (coordinates + np.roll(coordinates, -1, axis=0)) / 2
        mid = coordinates.mean(axis=0)
        for i, vertex in enumerate(quad):
            prev, following = quad[i - 1], quad[(i + 1) % 4]
            faces.append(
                (
                    vertex,
                    edges[tuple(sorted((vertex, following)))],
                    center_offset + f,
                    edges[tuple(sorted((prev, vertex)))],
                )
            )
            next_charts.append(
                (base, np.array([coordinates[i], mids[i], mid, mids[i - 1]]))
            )
    return (
        np.vstack([old, edge_points, centers]),
        faces,
        next_sharp,
        next_semi,
        next_charts,
    )


def boundary_layers(grid, side):
    """Rows run counterclockwise around the parameter square, from a corner to the next."""
    if side == 0:
        return grid[:, 0], grid[:, 1], grid[:, 2]
    if side == 1:
        return grid[-1, :], grid[-2, :], grid[-3, :]
    if side == 2:
        return grid[::-1, -1], grid[::-1, -2], grid[::-1, -3]
    return grid[0, ::-1], grid[1, ::-1], grid[2, ::-1]


def boundary_derivatives(feature, grids, edges, sharp, fixed, neighbors):
    """Match transverse spline derivatives in the shared edge parameter on every smooth seam."""
    scale = len(grids[0]) - 1
    inward, rays = {}, {}
    for (a, b), pair in edges.items():
        sides = []
        for face, start in pair:
            side = feature.quads[face].index(start)
            end = b if start == a else a
            boundary, near, far = boundary_layers(grids[face], side)
            rays[start, end] = (
                scale * (-3 * boundary[0] + 4 * boundary[1] - boundary[2]) / 2
            )
            rays[end, start] = (
                scale * (-3 * boundary[-1] + 4 * boundary[-2] - boundary[-3]) / 2
            )
            sides.append((face, side))
            inward[face, side] = scale * (-3 * boundary + 4 * near - far) / 2
        if (a, b) not in sharp:
            first, second = sides
            matched = (inward[first] - inward[second][::-1]) / 2
            inward[first], inward[second] = matched.copy(), -matched[::-1].copy()
    # At regular vertices opposite rays share a derivative. Extraordinary corners use a
    # singular chart so that unrelated rays are not forced into a four-valent tangent frame.
    tangents = {}
    crease_vertices = {i for edge in sharp for i in edge}
    for (a, b), direction in rays.items():
        if len(neighbors[a]) != 4 or a in fixed or a in crease_vertices:
            tangents[a, b] = np.zeros(3)
        else:
            ring = set(neighbors[a]) - {b}
            for face, _ in edges[tuple(sorted((a, b)))]:
                quad = feature.quads[face]
                i = quad.index(a)
                ring.difference_update((quad[i - 1], quad[(i + 1) % 4]))
            (opposite,) = ring
            tangents[a, b] = (direction - rays[a, opposite]) / 2
    for (face, side), values in inward.items():
        quad = feature.quads[face]
        values[0] = tangents[quad[side], quad[side - 1]]
        values[-1] = tangents[quad[(side + 1) % 4], quad[(side + 2) % 4]]
    return inward


def fit_face(grid, sides, corner_planes):
    parameters = np.linspace(0, 1, len(grid))

    def spline(values, first, last):
        return make_interp_spline(
            parameters, values, k=3, axis=0, bc_type=([(1, first)], [(1, last)])
        )

    along_u = spline(grid, sides[3][::-1], -sides[1])
    # The zero mixed partial at each chart corner is shared by both incident patches.
    zero = np.zeros(3)
    v0 = spline(sides[0], zero, zero)
    v1 = spline(-sides[2][::-1], zero, zero)
    along_v = spline(along_u.c.swapaxes(0, 1), v0.c, v1.c)

    def knots(spline):
        values, counts = np.unique(spline.t, return_counts=True)
        return values.tolist(), counts.tolist(), spline.k

    poles = along_v.c.swapaxes(0, 1)
    for corner, normal in corner_planes.items():
        # Project the two leading pure second derivatives and the transverse edge jets
        # into the same tangent plane in all charts incident at an extraordinary point.
        # Projection is linear, so opposite cross-boundary derivatives still match.
        chart = np.flip(poles, axis=0) if corner in (1, 2) else poles
        if corner in (2, 3):
            chart = np.flip(chart, axis=1)
        for i, j in ((2, 0), (2, 1), (0, 2), (1, 2)):
            delta = chart[i, j] - chart[0, 0]
            chart[i, j] -= (delta @ normal) * normal
    return tensor_face(poles, knots(along_u), knots(along_v))


def interface_measures(face):
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, properties, 1e-11)
    return {
        "area_mm2": properties.Mass(),
        "center_mm": list(properties.CentreOfMass().Coord()),
    }


def inspect_seams(feature, faces, fixed_faces, edges):
    chart = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=float)
    curves = [BRepAdaptor_Surface(face.wrapped) for face in faces]
    crease_ids = {tuple(sorted(edge)) for edge in feature.crease_edges}
    smooth_angles, crease_angles, gaps = [], {}, []
    for (a, b), pair in edges.items():
        is_rim = any(face in fixed_faces for face, _ in pair)
        angles = []
        parameters = np.unique(
            [1e-4, 0.001, 0.01, *np.linspace(1 / 32, 31 / 32, 31), 0.99, 0.999, 0.9999]
        )
        for t in parameters:
            positions, normals = [], []
            for face, start in pair:
                quad = feature.quads[face]
                i = quad.index(start)
                s = t if start == a else 1 - t
                if face in fixed_faces:
                    points = np.asarray(feature.vertices)
                    positions.append(
                        (1 - s) * points[start] + s * points[quad[(i + 1) % 4]]
                    )
                    continue
                u, v = (1 - s) * chart[i] + s * chart[(i + 1) % 4]
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                curves[face].D1(float(u), float(v), point, du, dv)
                positions.append(np.array(point.Coord()))
                normal = np.cross(du.Coord(), dv.Coord())
                if np.linalg.norm(normal) < 1e-10:
                    raise ValueError("笼面在接缝检查位置的法向退化。")
                normals.append(normal / np.linalg.norm(normal))
            if is_rim:
                segment = np.asarray(feature.vertices[b]) - feature.vertices[a]
                offset = (
                    positions[
                        next(
                            (
                                k
                                for k, (f, _) in enumerate(pair)
                                if f not in fixed_faces
                            ),
                            0,
                        )
                    ]
                    - feature.vertices[a]
                )
                nearest = (
                    np.clip(offset @ segment / (segment @ segment), 0, 1) * segment
                )
                gaps.append(float(np.linalg.norm(offset - nearest)))
            else:
                gaps.append(float(np.linalg.norm(positions[0] - positions[1])))
            if not is_rim:
                n, m = normals
                angles.append(
                    float(np.degrees(np.arctan2(np.linalg.norm(np.cross(n, m)), n @ m)))
                )
        if (a, b) in crease_ids and angles:
            crease_angles[f"{a}-{b}"] = max(angles)
        elif angles:
            smooth_angles.extend(angles)
    return {
        "max_seam_gap_mm": max(gaps),
        "max_smooth_angle_deg": max(smooth_angles, default=0.0),
        "crease_angle_deg": crease_angles,
        "samples_per_seam": len(parameters),
    }


def rebuild(feature):
    points, quads = np.array(feature.vertices, dtype=float), list(feature.quads)
    links = topology(quads, len(points), check_links=True)
    original_edges = links[0]
    original_neighbors = links[2]
    extraordinary = {
        str(i): len(ring) for i, ring in enumerate(links[2]) if len(ring) != 4
    }
    chart = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=float)
    charts = [(i, chart) for i in range(len(quads))]
    sharp = {tuple(sorted(edge)) for edge in feature.crease_edges}
    semi = {
        tuple(sorted(mark.edge)): mark.sharpness for mark in feature.semi_sharp_edges
    }
    if (sharp | semi.keys()) - links[0].keys():
        raise ValueError("折痕必须是实际存在的一条笼边。")
    fixed, caps, faces = set(), {}, []
    for interface in feature.interfaces:
        quad = quads[interface.quad]
        cap = bd.Face(
            bd.Wire.make_polygon([tuple(points[i]) for i in quad], close=True)
        )
        if not cap.is_valid or cap.geom_type != bd.GeomType.PLANE:
            raise ValueError(
                f"接口 {interface.name} 的四个顶点须围成同一平面的非退化四边形。"
            )
        caps[interface.quad] = cap
        fixed.update(quad)
        sharp.update(tuple(sorted((a, quad[(i + 1) % 4]))) for i, a in enumerate(quad))
    if any(edge in sharp for edge in semi):
        raise ValueError("固定接口边界保持尖锐，请为接口外的笼边设置半锐折痕。")
    original_sharp = sharp.copy()
    levels = 4
    for _ in range(levels):
        points, quads, sharp, semi, charts = refine(
            points, quads, sharp, semi, fixed, charts, links
        )
        links = topology(quads, len(points))
    limits, _ = vertex_rules(points, quads, links, sharp, fixed, True)
    creases = edge_rings(original_sharp, len(feature.vertices))
    planes = {}
    for vertex, ring in enumerate(original_neighbors):
        if (
            vertex not in fixed
            and len(creases[vertex]) < 2
            and (len(ring) != 4 or creases[vertex])
        ):
            rays = limits[sorted(links[2][vertex])] - limits[vertex]
            _, singular, vectors = np.linalg.svd(rays, full_matrices=False)
            if singular[1] < 1e-9:
                raise ValueError(f"分支顶点 {vertex} 的切平面退化。")
            planes[vertex] = vectors[-1]
    size = 2**levels
    grids = np.zeros((len(feature.quads), size + 1, size + 1, 3))
    for quad, (base, uv) in zip(quads, charts, strict=True):
        indices = np.rint(uv * size).astype(int)
        grids[base, indices[:, 0], indices[:, 1]] = limits[list(quad)]
    inward = boundary_derivatives(
        feature, grids, original_edges, original_sharp, fixed, original_neighbors
    )
    for i, grid in enumerate(grids):
        corner_planes = {
            corner: planes[vertex]
            for corner, vertex in enumerate(feature.quads[i])
            if vertex in planes
        }
        fitted = fit_face(grid, [inward[i, side] for side in range(4)], corner_planes)
        if i in caps:
            # Use the common curved parameterization of the straight rim on the exact plane.
            caps[i] = bd.Face(fitted.outer_wire())
        faces.append(caps.get(i, fitted))
    solid = close_shell(sewn_shell(faces, 1e-6))
    if not solid.is_valid or len(solid.solids()) != 1:
        raise ValueError("笼面在当前形状下未生成一个有效封闭实体。")
    return solid, {
        **inspect_seams(feature, faces, caps, original_edges),
        "cage_vertices": len(feature.vertices),
        "cage_quads": len(feature.quads),
        "extraordinary_vertices": extraordinary,
        "crease_edges": len(feature.crease_edges),
        "semi_sharp_edges": [mark.model_dump() for mark in feature.semi_sharp_edges],
        "control_edges": list(original_edges),
        "surface_patches": len(faces),
        "interfaces": {
            i.name: interface_measures(caps[i.quad]) for i in feature.interfaces
        },
        "cage_lines": [
            [feature.vertices[a], feature.vertices[b]] for a, b in original_edges
        ],
    }
