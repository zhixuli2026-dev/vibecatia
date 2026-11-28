from copy import deepcopy

import numpy as np
import pytest

from machining_curve_reference import TOP, cavity, inverse, program_poses, replay, study
from vibecatia import machining
from vibecatia.machine5axis import Pose, joints
from vibecatia.model import MachiningPlan


def test_curve_pocket_machine_post_replays_material_and_certified_axis_limits():
    plan = study()
    target = cavity()
    report = machining.verify(plan, target)
    assert report["verified"], report["issues"]
    assert {row["phase"] for row in report["operations"]} == {"rough", "finish", "multi_axis"}
    assert report["machine"]["holder_clearance_mm"] > 1
    assert report["machine"]["segments_checked"] > 500
    assert report["machine"]["certified_joint_ranges"]["A"] == [0, 15]
    assert report["machine"]["certified_joint_ranges"]["C"] == [0, 19]
    program = machining.nc(report, "work", 2, "bowlcam")
    assert "G61\nG93\n" in program and "Project work revision 2 plan bowlcam" in program
    assert "G92.2\nG97\n" in program
    assert "Setup SHA256 " + report["setup_sha256"] in program
    assert "G43 H1\nM0" in program
    oracle = replay(program)
    assert target.volume == pytest.approx(14**2 * TOP - oracle["volume_mm3"], abs=1e-5)
    assert report["residual_mm3"] == pytest.approx(oracle["residual_mm3"], abs=.45)
    assert report["removed_mm3"] == pytest.approx(oracle["removed_mm3"], abs=.7)
    assert oracle["overcut_mm3"] < .04 and report["overcut_mm3"] < .04
    assert abs(report["simulation"][0]["removed_mm3"] - report["removed_mm3"]) < .8
    rows = program_poses(program)
    assert rows[0].tolist() == rows[-1].tolist()
    for code, (low, high) in zip("XYZ", oracle["joint_ranges_mm"]):
        bounds = report["machine"]["certified_joint_ranges"][code]
        assert bounds[0] <= low + 1e-7 <= high + 1e-7 <= bounds[1] + 2e-7


def test_physical_joint_excursion_between_safe_rotary_endpoints_is_rejected():
    target = cavity()
    raw = study().model_dump()
    raw["machine"]["linear_joint_limits"] = {"origin": [-20, -20, -20], "size": [40, 25.5, 40]}
    raw["machine"]["c_limits_deg"] = [-90, 90]
    raw["operations"] = [
        {"kind": "axis_path", "id": "interior", "tool": 1, "feed_mm_min": 300, "spindle_rpm": 5000,
         "poses": [{"point_mm": [0, 6, 9], "c_deg": -60}, {"point_mm": [0, 6, 9], "c_deg": 60}]},
    ]
    plan = MachiningPlan.model_validate(raw)
    machine = plan.machine
    for angle in (-60, 0, 60):
        row = np.array([-1, 8, 4, 0, angle])
        xyz, _ = inverse(row)
        assert joints(Pose((0, 6, 9), c=angle), machine, np.array(plan.work_origin), 5) == pytest.approx(xyz)
        assert (xyz[1] > 5.5) == (angle == 0)
    result = machining.verify(plan, target)
    assert not result["verified"]
    assert result["issues"][0]["code"] == "joint_limit"
    assert result["issues"][0]["axis"] == "Y"


def test_rotary_holder_fixture_and_overcut_failures_are_distinct():
    def validate(raw):
        return machining.verify(MachiningPlan.model_validate(raw), target)

    target = cavity()
    setup = study().model_dump()
    rotary = deepcopy(setup)
    rotary["machine"]["a_limits_deg"] = [-12, 12]
    holder = deepcopy(setup)
    holder["tools"][0]["gauge_mm"] = 1.1
    fixture = deepcopy(setup)
    fixture["fixtures"] = [{"origin": [2.4, -.2, 5], "size": [.4, .4, 1.4]}]
    overcut = deepcopy(setup)
    overcut["volume_tolerance_mm3"] = .2
    overcut["operations"][1]["poses"][1:3] = [
        {"point_mm": [.3, 0, 3.4], "a_deg": 10, "c_deg": 14, "cutting": True},
        {"point_mm": [.3, .27, 3.4], "a_deg": 15, "c_deg": 19, "cutting": True},
    ]
    for candidate, code in ((rotary, "rotary_limit"), (holder, "holder"), (fixture, "fixture"), (overcut, "overcut_mm3")):
        result = validate(candidate)
        assert not result["verified"]
        assert code in {item["code"] for item in result["issues"]}, result["issues"]
