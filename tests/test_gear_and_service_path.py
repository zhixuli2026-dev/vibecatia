from math import pi, sqrt
from uuid import uuid4

import build123d as bd
import pytest
from pydantic import ValidationError

from vibecatia import agent, assembly, assembly_agent, kinematics
from vibecatia.assembly_model import ServicePath
from vibecatia.inspection_model import Mechanism
from vibecatia.service_path import travel


def gear_request():
    return {"drives":[{"component":"pinion","joint":"revolute","axis":"Z","stop":90,
                       "knots":[{"time":.4,"value":60}]}],
            "transmissions":[{"kind":"external_gear","driver":"pinion","component":"wheel","driver_teeth":20,
                              "follower_teeth":40,"module_mm":1,"origin":[30,0,0]}],
            "first":"pinion","second":"guard"}


def test_transmission_terminals_read_back_from_actual_placed_parts(tmp_path):
    spec = gear_request()
    spec["transmissions"].extend([
        {"kind":"internal_gear","driver":"wheel","component":"ring","driver_teeth":40,"follower_teeth":60,
         "module_mm":1,"origin":[40,0,0]},
        {"kind":"rack","driver":"pinion","component":"rack","driver_teeth":20,"module_mm":1,"positive_direction":[0,-1,0]},
        {"kind":"screw","driver":"wheel","component":"nut","lead_mm":-4}])
    mechanism = Mechanism.model_validate(spec)
    # Off-axis witness spheres of different radii identify each component in neutral STEP.
    positions = {"pinion":(3,0,0),"wheel":(34,0,0),"ring":(46,0,0),
                 "rack":(0,10,0),"nut":(30,0,8),"guard":(100,80,25)}
    bodies = {name:bd.Sphere(.25+i*.1).translate(p) for i,(name,p) in enumerate(positions.items())}
    report = kinematics.inspect(bodies, mechanism, assembly.proximity)
    assert report["status"] == "clearance"
    samples = {p["time"]:p["joint_values"] for p in report["samples"]}
    assert samples[.4]["wheel"] == pytest.approx(-30)
    assert samples[1] == pytest.approx({"pinion":90,"wheel":-45,"ring":-30,"rack":5*pi,"nut":.5})
    placed = kinematics.positioned(bodies,mechanism,1)
    path = tmp_path/"transmission.step"
    assert bd.export_step(bd.Compound(children=list(placed.values())),path)
    result = sorted(bd.import_step(path).solids(),key=lambda b:b.volume)
    expected = [(0,3,0),(30+2*sqrt(2),-2*sqrt(2),0),(40+3*sqrt(3),-3,0),
                (0,10-5*pi,0),(30,0,8.5),positions["guard"]]
    for body, center in zip(result, expected, strict=True):
        assert tuple(body.center()) == pytest.approx(center,abs=1e-6)
    spec["transmissions"][0]["origin"][0] += 1
    with pytest.raises(ValidationError,match="轴距"):
        Mechanism.model_validate(spec)


def removal(direction=1):
    return ServicePath.model_validate({"id":"withdraw","name":"维修抽出","moving":"cartridge","obstacles":["stop"],
        "steps":[{"kind":"translate","by":[10,0,0]},{"kind":"rotate","axis":[0,0,1],"origin":[10,0,0],"degrees":90*direction}]})


def test_change_and_recheck_resolves_path_in_candidate():
    fixtures = [{"id": name, "name": name, "fixed": True,
                 "source": {"kind": "part", "project_id": uuid4(), "revision": 1}} for name in ("cartridge", "stop")]
    draft = assembly_agent.Draft(instances=fixtures, service_paths=[removal()])
    plan = assembly_agent.Plan(action="change", message="反向转出并复查",
                               commands=[assembly_agent.SetServicePath(kind="set_service_path", path=removal(-1))],
                               service_path="withdraw")
    assert assembly_agent.apply(draft, plan).service_paths == [removal(-1)]
    assert draft.service_paths == [removal()]
    with pytest.raises(agent.InvalidPlan, match="找不到指定的拆装轨迹"):
        assembly_agent.apply(draft, plan.model_copy(update={"service_path": "missing"}))

    # Repeating an unchanged path while requesting its report must not propose a revision.
    assert assembly_agent.saved_path_inspection(draft, plan) is plan
    repeat = plan.model_copy(update={"commands":[assembly_agent.SetServicePath(kind="set_service_path", path=removal())]})
    for action in ("change", "inspect"):
        inspection = assembly_agent.saved_path_inspection(draft, repeat.model_copy(update={"action":action}))
        assert inspection.action == "inspect" and inspection.service_path == "withdraw"
        assert not inspection.commands and assembly_agent.apply(draft, inspection) is None
    pure_edit = repeat.model_copy(update={"service_path":None})
    assert assembly_agent.saved_path_inspection(draft, pure_edit) is pure_edit
    with pytest.raises(agent.InvalidPlan, match="inspect"):
        assembly_agent.apply(draft, pure_edit)


@pytest.mark.parametrize("blank", ["block","cylinder","sphere"])
def test_continuous_removal_sweep_step_and_between_pose_collision(tmp_path, blank):
    piece = {"block": lambda: bd.Box(8,4,4), "cylinder": lambda: bd.Cylinder(2,4),
             "sphere": lambda: bd.Sphere(2)}[blank]().translate((6,0,0))
    guard = bd.Box(1,1,3).translate((14,4,0))
    bodies = {"cartridge":piece,"stop":guard}
    # Both endpoints of the rotating segment clear the obstruction.
    first = piece.translate((10,0,0))
    for pose in [piece,first,first.rotate(bd.Axis((10,0,0),(0,0,1)),90)]:
        assert pose.distance_to(guard) > .4
    for direction in (1,-1):
        envelope, report = travel(bodies,removal(direction),assembly.proximity)
        path = tmp_path/f"sweep-{direction}.step"
        assert bd.export_step(envelope,path)
        solid, = bd.import_step(path).solids()
        assert solid.is_valid
        assert solid.volume == pytest.approx(report["swept_volume_mm3"], rel=1e-6)
        if blank == "sphere":
            ball = 4*pi*2**3/3
            for result, length in zip(report["segments"], [10, 6*pi/2]):
                assert result["volume_mm3"] == pytest.approx(ball + pi*4*length, rel=1e-6)
        if direction==1:
            assert report["interfering_steps"] == [2]
            intersection = solid.intersect(guard)
            volume = sum(s.volume for s in intersection.solids()) if hasattr(intersection,"solids") else sum(s.volume for s in intersection)
            assert volume == pytest.approx(report["segments"][1]["checks"][0]["overlap_mm3"], abs=1e-5)
            assert volume > 1.
        else:
            assert report["status"] == "clearance" and solid.distance_to(guard) > 1
            assert solid.distance_to(guard) == pytest.approx(report["minimum_gap_mm"], abs=1e-6)
