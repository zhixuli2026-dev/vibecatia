from math import pi
import re
from uuid import uuid4

from vibecatia import geometry, machining, model

import pytest


def setup():
    features = []
    target = None
    for i, (a, b, r) in enumerate([(0, 22, 10), (22, 30, 13), (30, 33, 10), (33, 48, 13)]):
        sketch, solid = f"circle{i}", f"piece{i}"
        features.extend(
            [
                {
                    "kind": "sketch",
                    "id": sketch,
                    "offset": 48 - b,
                    "profiles": [{"kind": "circle", "diameter": 2 * r}],
                },
                {"kind": "extrude", "id": solid, "sketch": sketch, "distance": b - a},
            ]
        )
        if target:
            name = "shaft" if i == 3 else f"combined{i}"
            features.append(
                {"kind": "boolean", "id": name, "operation": "union", "base": target, "tool": solid}
            )
            target = name
        else:
            target = solid
    passes = [
        {
            "id": name,
            "kind": kind,
            "start_mm": a,
            "end_mm": b,
            "diameter_mm": diam,
            "tool": t,
            "feed_mm_min": 120,
            "spindle_rpm": 600,
        }
        for name, kind, a, b, diam, t in [
            ("rough", "outside", 0, 48, 26, 1),
            ("nose", "outside", 0, 22, 20, 1),
            ("relief", "groove", 30, 33, 20, 2),
            ("release", "partoff", 48, 50, 0, 2),
        ]
    ]
    plan = {
        "kind": "lathe",
        "id": "turn",
        "target": target,
        "stock_diameter_mm": 32,
        "stock_length_mm": 80,
        "stickout_mm": 62,
        "chuck_outer_diameter_mm": 64,
        "work_origin": [0, 0, 48],
        "tools": [{"number": i, "width_mm": 2, "projection_mm": 20, "holder_width_mm": 6} for i in (1, 2)],
        "operations": passes,
    }
    return features, target, plan


def test_turning_independent_nc_replay_and_jaw_interference():
    features, target, plan = setup()
    spec = model.TurningPlan.model_validate(plan)
    shape = geometry.rebuild(model.Document.model_validate({"features": features, "outputs": [target]})).shape
    good = machining.verify(spec, shape)
    assert good["verified"], good
    assert good["turning"]["cut_length_mm"] == 48
    program = machining.nc(good, uuid4(), 7, "turn")
    assert "G18" in program and "G7" in program and "G90" in program
    assert "T1 M6" in program and "T2 M6" in program and "revision 7" in program
    # Independently replay the exported diameter coordinates with a 2 mm blade against axial stations.
    stations = [(n + 0.5) / 10 for n in range(800)]
    diameters = [32.0] * len(stations)
    last = None
    for line in program.splitlines():
        command = re.fullmatch(r"(G0|G1) X([-.\d]+) Z([-.\d]+)(?: F([.\d]+))?", line)
        if not command:
            continue
        tip = (float(command[2]), -float(command[3]))
        if last:
            assert last[0] == tip[0] or last[1] == tip[1]
            for j, z in enumerate(stations):
                if min(last[1], tip[1]) - 2 < z < max(last[1], tip[1]):
                    diameter = min(last[0], tip[0])
                    if command[1] == "G1":
                        diameters[j] = min(diameters[j], diameter)
                    else:
                        assert diameters[j] <= diameter
        last = tip
    assert diameters == [
        20 if d < 22 or 30 < d < 33 else 26 if d < 48 else 0 if d < 50 else 32 for d in stations
    ]
    assert sum(pi * d * d / 4 * 0.1 for d in diameters[:480]) == pytest.approx(shape.volume)
    problem = machining.verify(spec.model_copy(update={"stickout_mm": 49}), shape)
    assert not problem["verified"]
    witness = next(issue["point_mm"] for issue in problem["issues"] if "卡爪" in issue["description"])
    assert 16 <= witness[0] <= 32 and witness[1] == 0 and -32 <= witness[2] <= -1
    assert problem["residual_mm3"] == pytest.approx(0, abs=1e-6)
    altered = spec.model_dump(mode="json")
    altered["operations"][1]["diameter_mm"] = 18
    assert machining.verify(model.TurningPlan.model_validate(altered), shape)["overcut_mm3"] > 500


def test_synchronized_turret_interference_between_pose_endpoints():
    features, target, plan = setup()

    def track(name, a, b):
        return {
            "id": name,
            "envelope_radius_mm": 2,
            "poses": [{"time_s": t, "center_mm": p} for t, p in [(0, a), (8, b)]],
        }

    plan["turrets"] = [track("upper", [12, 0, 0], [12, 0, 20]), track("lower", [13, 0, 20], [13, 0, 0])]
    shape = geometry.rebuild(model.Document.model_validate({"features": features, "outputs": [target]})).shape
    bad = machining.verify(model.TurningPlan.model_validate(plan), shape)
    assert not bad["verified"]
    assert bad["turning"]["turrets"]["gap_mm"] == pytest.approx(-3)
    assert bad["turning"]["turrets"]["time_s"] == pytest.approx(4)
    for pose in plan["turrets"][1]["poses"]:
        pose["center_mm"][0] += 9
    fixed = machining.verify(model.TurningPlan.model_validate(plan), shape)
    assert fixed["verified"]
    assert fixed["turning"]["turrets"]["gap_mm"] == pytest.approx(6)
