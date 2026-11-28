"""Register measured points, fit an analytic cylinder and inspect independent samples."""

from math import pi

import build123d as bd
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation


def read_xyz(path):
    points = []
    with path.open(encoding="utf-8-sig") as handle:
        for row, line in enumerate(handle, 1):
            line = line.partition("#")[0].strip()
            if not line:
                continue
            fields = line.split()
            try:
                if len(fields) != 3:
                    raise ValueError
                point = tuple(map(float, fields))
                if not np.isfinite(point).all():
                    raise ValueError
            except ValueError as error:
                raise ValueError(f"XYZ 第 {row} 行需要三个有限的毫米坐标。") from error
            points.append(point)
            if len(points) > 100_000:
                raise ValueError("单片扫描超过十万点，请分片导入。")
    if not points:
        raise ValueError("XYZ 文件没有测点。")
    return np.asarray(points)


def registration(placement, tolerance):
    if not placement.landmarks:
        rotation = Rotation.from_euler("xyz", placement.rotation, degrees=True)
        return rotation.as_matrix(), np.asarray(placement.translation), 0.
    local = np.array([pair.local for pair in placement.landmarks])
    target = np.array([pair.reference for pair in placement.landmarks])
    return rigid_registration(local, target, tolerance, placement.source)


def rigid_registration(local, target, tolerance, name):
    a, b = local-local.mean(axis=0), target-target.mean(axis=0)
    if min(np.linalg.matrix_rank(a), np.linalg.matrix_rank(b)) < 2:
        raise ValueError(f"{name} 的配准标志点共线。")
    u, _, vt = np.linalg.svd(a.T @ b)
    handed = np.linalg.det(vt.T @ u.T)
    rotation = vt.T @ np.diag([1., 1., np.sign(handed)]) @ u.T
    translation = target.mean(axis=0) - rotation @ local.mean(axis=0)
    errors = np.linalg.norm(local @ rotation.T + translation - target, axis=1)
    if errors.max() > tolerance:
        raise ValueError(f"{name} 标志点 {errors.argmax()+1} 配准偏差 {errors.max():.4g} mm 超出容差。")
    return rotation, translation, float(np.sqrt(np.mean(errors**2)))


def basis(axis):
    seed = np.eye(3)[np.argmin(np.abs(axis))]
    x = np.cross(axis, seed)
    x /= np.linalg.norm(x)
    return x, np.cross(axis, x)


def cylinder_fit(points, tolerance):
    # Compare three PCA directions. A short, wide patch can have its axis in any principal direction.
    middle = np.median(points, axis=0)
    centered = points-middle
    _, singular, axes = np.linalg.svd(centered, full_matrices=False)
    if singular[1] <= 1e-7 or singular[2] <= 1e-7:
        raise ValueError("有效扫描点未覆盖可辨识的圆柱曲面。")
    best = None
    span = max(np.ptp(points, axis=0))
    for seed in axes:
        x, y = basis(seed)
        xy = np.column_stack((centered @ x, centered @ y))
        a, b, c = np.linalg.lstsq(np.column_stack((2*xy, np.ones(len(xy)))), (xy**2).sum(axis=1), rcond=None)[0]
        radius = np.sqrt(max(c + a*a + b*b, 1e-12))

        def unpack(v):
            axis = seed + v[2]*x + v[3]*y
            return v[0]*x + v[1]*y, axis/np.linalg.norm(axis), v[4]

        def errors(v):
            center, axis, r = unpack(v)
            return np.linalg.norm(np.cross(centered-center, axis), axis=1)-r

        limit = span*1000
        if not 1e-7 < radius < limit:
            continue
        fit = least_squares(errors, [a,b,0,0,radius], loss="soft_l1", f_scale=tolerance/2,
                            bounds=([-np.inf,-np.inf,-2,-2,1e-7], [np.inf,np.inf,2,2,limit]), max_nfev=75)
        if fit.success and (best is None or fit.cost < best[0]):
            center, axis, r = unpack(fit.x)
            best = fit.cost, center+middle, axis, float(r)
    if best is None:
        raise ValueError("圆柱拟合未收敛，请检查配准、采样范围及坏区。")
    _, center, axis, radius = best
    if axis[np.argmax(np.abs(axis))] < 0:
        axis = -axis
    return center, axis, radius


def bounded_face(points, center, axis, radius):
    x, y = basis(axis)
    relative = points-center
    angles = np.sort(np.mod(np.arctan2(relative @ y, relative @ x), 2*pi))
    gaps = np.diff(angles, append=angles[0]+2*pi)
    after = gaps.argmax()
    low = angles[(after+1) % len(angles)]
    sweep = 2*pi-gaps[after]
    axial = relative @ axis
    if sweep < 1e-4 or np.ptp(axial) < 1e-5:
        raise ValueError("观察范围太小，无法生成有界圆柱面。")
    frame = gp_Ax3(gp_Pnt(*center), gp_Dir(*axis), gp_Dir(*x))
    face = bd.Face(BRepBuilderAPI_MakeFace(gp_Cylinder(frame, radius), low, low+sweep, axial.min(), axial.max()).Face())
    return face, float(np.degrees(sweep)), [float(axial.min()), float(axial.max())]


def rebuild(feature, clouds):
    training, samples, reports = [], [], []
    for scan in feature.scans:
        if scan.source not in clouds:
            raise ValueError(f"{scan.source} 需要已导入的 XYZ 测点。")
        rotation, offset, residual = registration(scan, feature.tolerance_mm)
        points = clouds[scan.source] @ rotation.T + offset
        indices = np.arange(len(points))
        reserved = indices % 5 == 0
        keep = np.ones(len(points), dtype=bool)
        for exclusion in feature.exclusions:
            keep &= np.linalg.norm(points-exclusion.center, axis=1) > exclusion.radius
        selected = keep.copy()
        if feature.neighbor_radius_mm is not None:
            # A validation point can never affect its neighbours' eligibility for fitting.
            tree = cKDTree(points[keep & ~reserved])
            counts = tree.query_ball_point(points, feature.neighbor_radius_mm, return_length=True)
            keep &= counts - (~reserved).astype(int) >= 2
        if (keep & ~reserved).sum() < 8 or (keep & reserved).sum() < 2:
            raise ValueError(f"{scan.source} 清理后需要至少八个拟合点和两个保留点。")
        training.append(points[keep & ~reserved])
        samples.append((scan.source, indices[reserved], points[reserved], keep[reserved]))
        reports.append({"source": scan.source, "count": len(points), "fit_count": int((keep & ~reserved).sum()),
                        "holdout_count": int((keep & reserved).sum()), "region_excluded": int((~selected).sum()),
                        "isolated": int((selected & ~keep).sum()), "rotation": rotation.tolist(),
                        "translation_mm": offset.tolist(), "registration_rms_mm": residual})

    # Balance the initial fit across scans even when a particular scanner samples more densely.
    fitting = np.vstack([group[np.linspace(0, len(group)-1, min(len(group), 3000), dtype=int)] for group in training])
    center, axis, radius = cylinder_fit(fitting, feature.tolerance_mm)
    def signed(points):
        return np.linalg.norm(np.cross(points-center, axis), axis=1)-radius
    active, raw, worst = [], [], []
    for name, indices, points, retained in samples:
        deviations = signed(points)
        raw.extend(deviations)
        active.extend(deviations[retained])
        order = np.where(retained)[0]
        for i in order[np.argsort(-np.abs(deviations[order]))[:8]]:
            worst.append({"source": name, "point_number": int(indices[i])+1, "position_mm": points[i].tolist(),
                          "signed_mm": float(deviations[i])})
    all_train = np.vstack(training)
    surface, angle, heights = bounded_face(all_train, center, axis, radius)
    maximum = float(np.max(np.abs(active)))
    worst.sort(key=lambda point: -abs(point["signed_mm"]))
    return surface, {"scans": reports, "axis": axis.tolist(), "origin_mm": center.tolist(), "radius_mm": radius,
                     "angle_deg": angle, "axial_range_mm": heights, "holdout_count": len(active), "fit_count": len(fitting),
                     "rms_mm": float(np.sqrt(np.mean(np.square(active)))), "maximum_mm": maximum,
                     "raw_maximum_mm": float(np.max(np.abs(raw))), "within_tolerance": maximum <= feature.tolerance_mm,
                     "worst": worst[:8]}
