import build123d as bd
import pytest
from vibecatia.assembly import proximity
from vibecatia.assembly_model import ServicePath
from vibecatia.service_path import travel


def motion(component, **move):
    return {"component": component, "motion": move}


def test_synchronous_lid_pin_and_drawer_detect_an_intermediate_collision(tmp_path):
    boxes = {
        "drawer": bd.Box(1, 1, 1).translate((-5, 0, 0)),
        "pin": bd.Box(1, 1, 1).translate((1, -5, 0)),
        "lid": bd.Box(6, 1, 2).translate((0, 8, 0)),
    }
    spec = {
        "id": "service",
        "name": "维修",
        "moving": "drawer",
        "obstacles": ["lid", "pin"],
        "steps": [
            {
                "kind": "coordinated",
                "moves": [
                    motion(
                        "lid",
                        kind="rotate",
                        origin=[-3, 8, 0],
                        axis=[0, 0, 1],
                        degrees=45,
                    )
                ],
            },
            {
                "kind": "coordinated",
                "moves": [
                    motion("drawer", kind="translate", by=[10, 0, 0]),
                    motion("pin", kind="translate", by=[0, 10, 0]),
                ],
            },
        ],
    }
    first = ServicePath.model_validate(spec)
    swept, report = travel(boxes, first, proximity)
    hit = report["first_impact"]
    assert hit["step"] == 2 and hit["components"] == ["drawer", "pin"]
    assert hit["fraction"][0] <= 0.5 <= hit["fraction"][1]
    assert hit["fraction"][1] - hit["fraction"][0] < 0.005
    assert not hit["unresolved_competitors"]
    assert report["interfering_steps"] == [2] and report["minimum_gap_mm"] == 0
    path = tmp_path / "envelope.step"
    bd.export_step(swept, path)
    assert bd.import_step(path).volume == pytest.approx(swept.volume, rel=1e-6)
    spec["steps"][1]["moves"][1]["motion"]["by"] = [0, -10, 0]
    _, clear = travel(boxes, ServicePath.model_validate(spec), proximity)
    assert clear["status"] == "clearance" and clear["gap_lower_bound_mm"] > 0
    assert clear["first_impact"] is None
    assert first.steps[1].moves[1].motion.by == (0, 10, 0)


def test_same_sweep_at_different_times_is_clear():
    bodies = {"part": bd.Box(1, 1, 1), "guide": bd.Box(1, 1, 1).translate((3, 0, 0))}
    path = ServicePath.model_validate(
        {
            "id": "pass",
            "name": "移动",
            "moving": "part",
            "obstacles": ["guide"],
            "steps": [
                {
                    "kind": "coordinated",
                    "moves": [
                        motion("part", kind="translate", by=[10, 0, 0]),
                        motion("guide", kind="translate", by=[10, 0, 0]),
                    ],
                }
            ],
        }
    )
    _, report = travel(bodies, path, proximity)
    assert report["status"] == "clearance"
    assert report["minimum_gap_mm"] == pytest.approx(2)
    assert report["gap_lower_bound_mm"] == pytest.approx(2, abs=1e-6)
    assert report["segments"][0]["checks"][0]["sample_count"] == 3
