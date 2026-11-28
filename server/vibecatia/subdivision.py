"""Regular quad cage with mirrored local refinement and longitudinal hard creases."""

import build123d as bd
import numpy as np

from .surface_quality import close_shell, sewn_shell


MIRROR = np.array([1., -1., 1.])
# Uniform cubic B-spline interval expressed in a Bézier basis.
CARDINAL = np.array([[1,4,1,0], [0,4,2,0], [0,2,4,0], [0,1,4,1]]) / 6.
LEFT = np.array([[8,0,0,0], [4,4,0,0], [2,4,2,0], [1,3,3,1]]) / 8.
RIGHT = LEFT[::-1, ::-1]


def split_cell(net, offset):
    children = {}
    for u, split_u in enumerate((LEFT, RIGHT)):
        for v, split_v in enumerate((LEFT, RIGHT)):
            poles = np.einsum("ia,jb,abk->ijk", split_u, split_v, net)
            # Translate the new center and its incident tangent handles together.
            # The outer two rows of each cell side stay fixed at its original boundary.
            weights_u = [0,0,1,1] if u == 0 else [1,1,0,0]
            weights_v = [0,0,1,1] if v == 0 else [1,1,0,0]
            children[u,v] = poles + np.outer(weights_u, weights_v)[:,:,None]*offset
    return children


def cubic(t):
    s = 1-t
    return np.array([s**3, 3*t*s*s, 3*t*t*s, t**3]), 3*np.array([-s*s, s*s-2*t*s, 2*t*s-t*t, t*t])


def evaluate(cell, u, v):
    if len(cell) == 4:
        i, j = int(u >= .5), int(v >= .5)
        net = cell[i,j]
        u, v = 2*u-i, 2*v-j
    else:
        net = cell[0,0]
    a, da = cubic(u)
    b, db = cubic(v)
    def value(p, q):
        return np.einsum("i,j,ijk->k", p, q, net)
    normal = np.cross(value(da, b), value(a, db))
    length = np.linalg.norm(normal)
    if length < 1e-10:
        raise ValueError("细分笼曲面法向退化，请检查截面和局部控制点。")
    return value(a, b), normal/length


def check_seams(cells, spans, columns, creases):
    smooth, sharp, symmetry = [], [], []
    def angle(first, second):
        return float(np.degrees(np.arctan2(np.linalg.norm(np.cross(first, second)), first @ second)))
    for (i, j), cell in cells.items():
        for t in (.2, .5, .8):
            point, _ = evaluate(cell, t, .33)
            reflected, _ = evaluate(cells[i,columns-j-1], t, .67)
            symmetry.append(np.linalg.norm(point*MIRROR-reflected))
            _, left = evaluate(cells[i,(j-1) % columns], t, 1)
            _, right = evaluate(cell, t, 0)
            (sharp if j in creases else smooth).append(angle(left, right))
            if i < spans-1:
                _, first = evaluate(cell, 1, t)
                _, second = evaluate(cells[i+1,j], 0, t)
                smooth.append(angle(first, second))
            if len(cell) == 4:
                for k in (0,1):
                    _, a = evaluate({(0,0):cell[0,k]}, 1, t)
                    _, b = evaluate({(0,0):cell[1,k]}, 0, t)
                    smooth.append(angle(a,b))
                    _, a = evaluate({(0,0):cell[k,0]}, t, 1)
                    _, b = evaluate({(0,0):cell[k,1]}, t, 0)
                    smooth.append(angle(a,b))
    return {"symmetry_gap_mm": float(max(symmetry)), "smooth_angle_deg": max(smooth, default=0.),
            "crease_angle_range_deg": [min(sharp),max(sharp)] if sharp else None}


def rebuild(feature):
    rings = []
    for station in feature.stations:
        half = [[station.x,y,z] for y,z in station.half_profile]
        rings.append(np.vstack([half, np.asarray(half[-2:0:-1])*MIRROR]))
    rings = np.asarray(rings)
    stations, columns, _ = rings.shape
    extended = np.concatenate([[2*rings[0]-rings[1]], rings, [2*rings[-1]-rings[-2]]])
    sharp = {v for j in feature.crease_columns for v in (j, -j % columns)}
    offsets = {}
    for item in feature.refinements:
        offsets[item.span,item.column] = np.array(item.displacement)
        offsets[item.span,columns-1-item.column] = np.array(item.displacement)*MIRROR
    cells, faces, caps = {}, [], [[], []]
    for i in range(stations-1):
        longitudinal = np.einsum("ia,ajk->ijk", CARDINAL, extended[i:i+4])
        for j in range(columns):
            ids = (np.arange(j-1,j+3) % columns).tolist()
            net = np.einsum("jb,ibk->ijk", CARDINAL, longitudinal[:,ids])
            if j in sharp:
                net[:,0] = longitudinal[:,j]
            if (j+1) % columns in sharp:
                net[:,-1] = longitudinal[:,(j+1) % columns]
            if i == 0:
                caps[0].append(bd.Edge.make_bezier(*(tuple(p) for p in net[0])))
            if i == stations-2:
                caps[1].append(bd.Edge.make_bezier(*(tuple(p) for p in net[-1])))
            offset = offsets.get((i,j))
            children = {(0,0):net} if offset is None else split_cell(net, offset)
            cells[i,j] = children
            faces.extend(bd.Face.make_bezier_surface([[tuple(p) for p in row] for row in poles])
                         for poles in children.values())
    report = check_seams(cells, stations-1, columns, sharp)
    for edges in caps:
        wire, = bd.Wire.combine(edges)
        faces.append(bd.Face(wire))
    solid = close_shell(sewn_shell(faces, 1e-6))
    report.update(cage_vertices=stations*columns, cage_quads=(stations-1)*columns,
                  refined_quads=len(offsets), surface_patches=len(faces)-2, crease_edges=(stations-1)*len(sharp),
                  cage_lines=[np.vstack([ring, ring[0]]).tolist() for ring in rings]
                             + [rings[:,j].tolist() for j in range(columns)])
    return solid, report
