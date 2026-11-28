"""Build an independently dimensioned curved cavity with a central island."""

from math import ceil, pi, sqrt
from pathlib import Path
import re
import sys

import build123d as bd
import numpy as np
from scipy.spatial.transform import Rotation


BORE_RADIUS = 6.
ISLAND_RADIUS = .85
CENTER_Z = 9.
TOP = 5.
ORIGIN = np.array([1., -2., 5.])
PIVOT = np.array([.5, -.75, 2.])
OFFSETS = np.array([0., .4, 6.])
DIAMETER = .9
GAUGE = 5.


def cavity():
    blank = bd.Box(14, 14, TOP, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    bowl = bd.Solid.make_sphere(BORE_RADIUS, bd.Plane(origin=(0, 0, CENTER_Z)))
    island = bd.Solid.make_cylinder(ISLAND_RADIUS, 14)
    return blank.cut(bowl.cut(island))


def cavity_volume():
    opening = BORE_RADIUS**2 - (CENTER_Z - TOP)**2
    integrals = ((BORE_RADIUS**2 - ISLAND_RADIUS**2)**1.5 - (BORE_RADIUS**2 - opening)**1.5) / 3
    return 2 * pi * (integrals - (CENTER_Z - TOP) * (opening - ISLAND_RADIUS**2) / 2)


def inverse(pose):
    """Independently transform vectors about the fixture, then the tilted tool reference."""
    rotary = Rotation.from_euler("z", pose[4], degrees=True)
    tilt = Rotation.from_euler("x", pose[3], degrees=True)
    work_point = pose[:3] + ORIGIN
    carrier_point = rotary.apply(work_point - PIVOT)
    tool_axis = rotary.apply(tilt.apply([0., 0., 1.], inverse=True), inverse=True)
    return tilt.apply(carrier_point - OFFSETS) + PIVOT + OFFSETS, tool_axis


def program_poses(program):
    line = re.compile(r"^G1 X(\S+) Y(\S+) Z(\S+) A(\S+) C(\S+) F(\S+)$", re.M)
    entry = re.search(r"^\(Entry pose with active tool and G54: X(\S+) Y(\S+) Z(\S+) A(\S+) C([^\s)]+)\)$", program, re.M)
    rows = line.findall(program)
    assert entry and rows and len(rows) == len(re.findall(r"^G1 ", program, re.M))
    assert all(float(row[-1]) > 0 for row in rows)
    return np.array([entry.groups(), *(row[:-1] for row in rows)], dtype=float)


def replay(program, spacing=.10):
    """Replay NC spatial coordinates on a finer analytic reference blank and cavity."""
    a, b, c = -7., -7., 0.
    lengths = (14., 14., TOP)
    coordinates = [low + (np.arange(round(length / spacing)) + .5) * spacing
                   for low, length in zip((a, b, c), lengths)]
    x, y, z = np.ix_(*coordinates)
    wanted = ((x*x + y*y < ISLAND_RADIUS**2) | (x*x + y*y + (z - CENTER_Z)**2 > BORE_RADIUS**2))
    cleared = np.zeros(wanted.shape, bool)
    radius = DIAMETER / 2
    poses = program_poses(program)
    min_joints, max_joints = np.full(3, np.inf), np.full(3, -np.inf)
    for i in range(1, len(poses)):
        start, end = poses[i-1:i+1]
        scale = np.linalg.norm(end[:3] - start[:3]) + np.deg2rad(np.abs(end[3:] - start[3:]).sum()) * GAUGE
        for row in np.linspace(start, end, max(2, ceil(scale/(spacing*.35)) + 1)):
            location, direction = inverse(row)
            min_joints = np.minimum(min_joints, location)
            max_joints = np.maximum(max_joints, location)
            tip = row[:3] + ORIGIN
            if tip[2] >= TOP + radius:
                continue
            top = tip + direction * GAUGE
            low, high = np.minimum(tip, top) - radius, np.maximum(tip, top) + radius
            ix = tuple(slice(np.searchsorted(v, first), np.searchsorted(v, last, side="right"))
                       for v, first, last in zip(coordinates, low, high))
            px, py, pz = np.ix_(*(v[select] for v, select in zip(coordinates, ix)))
            delta = np.stack(np.broadcast_arrays(px-tip[0], py-tip[1], pz-tip[2]), axis=-1)
            distance = np.linalg.norm(delta - direction * radius, axis=-1)
            height = delta @ direction
            transverse = np.linalg.norm(np.cross(delta, direction), axis=-1)
            cleared[ix] |= (distance <= radius) | ((transverse <= radius) & (height >= radius) & (height <= GAUGE))
    removed = float(cleared.sum()) * spacing**3
    overcut = float((wanted & cleared).sum()) * spacing**3
    return {"volume_mm3": cavity_volume(), "residual_mm3": cavity_volume() - removed + overcut,
            "overcut_mm3": overcut, "removed_mm3": removed,
            "joint_ranges_mm": [[float(a), float(b)] for a, b in zip(min_joints, max_joints)]}


def study():
    from vibecatia.model import MachiningPlan

    return MachiningPlan.model_validate({
        "id": "bowlcam", "target": "bowl",
        "stock": {"origin": [-7, -7, 0], "size": [14, 14, TOP]},
        "work_origin": [1, -2, 5], "safe_z_mm": 9., "volume_tolerance_mm3": 8.,
        "tools": [{"number": 1, "diameter_mm": .9, "gauge_mm": 5., "holder_diameter_mm": 2.4,
                   "holder_length_mm": 4., "length_compensation_mm": 5., "tip": "ball"}],
        "machine": {"linear_joint_limits": {"origin": [-30, -30, -30], "size": [60, 60, 60]},
                    "a_limits_deg": [-35, 35], "c_limits_deg": [-60, 60], "simulation_grid_mm": .3,
                    "g54_machine_mm": [1., -2., 5.], "rotary_offsets_mm": [.4, 1.], "pivot_mm": [.5, -.75, 2.]},
        "operations": [{
            "kind": "surface_pocket", "id": "bowlfinish", "tool": 1, "feed_mm_min": 330., "spindle_rpm": 4200,
            "support_point": [2., 0., CENTER_Z - sqrt(BORE_RADIUS**2 - 2**2)], "step_down_mm": .75,
            "step_over_mm": .45, "finish_feed_mm_min": 210., "plunge_mm_min": 115.,
        }, {
            "kind": "axis_path", "id": "tiltfinish", "tool": 1, "feed_mm_min": 170., "spindle_rpm": 4200,
            "poses": [{"point_mm": [2.6, 0, 9.], "a_deg": 8, "c_deg": 11},
                      {"point_mm": [2.6, 0, 4.1], "a_deg": 10, "c_deg": 14, "cutting": True},
                      {"point_mm": [2.8, .27, 4.1], "a_deg": 15, "c_deg": 19, "cutting": True},
                      {"point_mm": [2.8, .27, 9.], "a_deg": 11, "c_deg": 13, "cutting": True}],
        }],
    })


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--nc":
        import json

        print(json.dumps(replay(Path(sys.argv[2]).read_text()), indent=2))
    elif len(sys.argv) > 1:
        bd.export_step(cavity(), Path(sys.argv[1]))
    else:
        from vibecatia.machining import nc, verify

        report = verify(study(), cavity())
        fields = ("verified", "issues", "machine", "simulation")
        print({name: report.get(name) for name in fields})
        print({phase: sum(item["phase"] == phase for item in report["operations"])
               for phase in ("rough", "finish", "multi_axis")})
        print(replay(nc(report, "reference", 1, "bowlcam")))
