from copy import deepcopy
from math import dist
from uuid import uuid4

import numpy as np
import pytest

from vibecatia.assembly import evaluate
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.model import Document


def fixture():
    definitions, instances = {}, []
    # Rectangles are centred in XY and extruded from their local Z=0.
    for name, (w, h, d), base in (
        ("valve", (20, 24, 20), [510, 0, 90]),
        ("guard", (22, 50, 55), [400, 0, 17]),
        ("screen", (12, 65, 36), [250, 0, 145]),
    ):
        source = PartSource(kind="part", project_id=uuid4(), revision=1)
        doc = Document.model_validate(
            {
                "features": [
                    {
                        "kind": "sketch",
                        "id": "profile",
                        "profiles": [{"kind": "rectangle", "width": w, "height": h}],
                    },
                    {"kind": "extrude", "id": "body", "sketch": "profile", "distance": d},
                ],
                "outputs": ["body"],
            }
        )
        definitions[source] = (name, doc)
        instances.append({"id": name, "name": name, "source": source, "translation": base, "fixed": True})
    large = {
        "id": "long",
        "upper_mm": 300,
        "forearm_mm": 260,
        "shoulder": [0, 0, 100],
        "eye": [0, 0, 220],
        "radius_mm": 12,
    }
    small = {**large, "id": "short", "upper_mm": 230, "forearm_mm": 210}
    study = {
        "id": "valveCheck",
        "target_instance": "valve",
        "target_local": [-10, 0, 10],
        "obstacles": ["guard", "screen"],
        "operators": [large, small],
    }
    return {"instances": instances, "reach_studies": [study]}, definitions


def test_two_operator_profiles_reach_valve_with_independent_sight_and_arm_obstacles():
    raw, defs = fixture()

    def check():
        result = evaluate(Assembly.model_validate(raw), defs, {})
        assert "error" not in result, result
        return result["measurements"]["reach_studies"]["valveCheck"]

    first = check()
    assert first["target_mm"] == pytest.approx([500, 0, 100])
    long, short = first["operators"]["long"], first["operators"]["short"]
    assert short["status"] == "out_of_reach" and short["range_mm"] == [20, 440]
    assert long["status"] == "collision" and long["first_collision"]["instance"] == "guard"
    t = long["first_collision"]["time_fraction"]
    assert 0 < t < 1

    # Independent box-to-capsule check on a finely sampled bone immediately before and at contact.
    def clearance_at(time):
        end = np.array(list(long["angles"].values()))
        yaw, theta, flex = np.radians(np.array([0, -55, 80]) * (1 - time) + end * time)
        horizontal = np.array([np.cos(yaw), np.sin(yaw), 0])
        up = np.array([0, 0, 1])
        shoulder = np.array([0, 0, 100])
        elbow = shoulder + 300 * (np.cos(theta) * horizontal + np.sin(theta) * up)
        hand = elbow + 260 * (np.cos(theta + flex) * horizontal + np.sin(theta + flex) * up)
        pts = np.concatenate([np.linspace(shoulder, elbow, 2001), np.linspace(elbow, hand, 2001)])
        delta = np.maximum(np.maximum(np.array([389, -25, 17]) - pts, pts - [411, 25, 72]), 0)
        return np.linalg.norm(delta, axis=1).min() - 12

    assert -0.03 <= clearance_at(t) <= 0.04
    assert clearance_at(max(t - 0.01, 0)) > 0.04
    assert long["sight"]["first_obstruction"]["instance"] == "screen"
    assert long["sight"]["first_obstruction"]["point_mm"] == pytest.approx([244, 0, 220 - 244 * 120 / 500])
    assert dist(long["arm_mm"][0], long["arm_mm"][1]) == pytest.approx(300)
    assert long["arm_mm"][-1] == pytest.approx(first["target_mm"])
    raw["instances"][1]["translation"][1] = 140
    lifted = check()["operators"]["long"]
    assert lifted["reachable"] and not lifted["sight"]["visible"]
    raw["instances"][2]["translation"][1] = 140
    assert check()["operators"]["long"]["sight"]["visible"]
    raw["reach_studies"][0]["operators"][0]["flexion_limits"] = [75, 100]
    assert check()["operators"]["long"]["outside_limits"] == ["flexion_deg"]
    raw["reach_studies"][0]["operators"][0]["gaze"] = [-1, 0, 0]
    assert not check()["operators"]["long"]["sight"]["in_field"]


def test_target_tracks_assembly_transform_and_opaque_valve_can_hide_far_side():
    raw, defs = fixture()
    raw["reach_studies"][0]["obstacles"] = []
    far = deepcopy(raw)
    far["reach_studies"][0]["target_local"] = [10, 0, 10]

    def measured(request):
        return evaluate(Assembly.model_validate(request), defs, {})["measurements"]["reach_studies"][
            "valveCheck"
        ]

    assert measured(far)["operators"]["long"]["sight"]["first_obstruction"]["instance"] == "valve"
    raw["instances"][0].update(rotation=[0, 0, 90], translation=[400, 20, 90])
    assert measured(raw)["target_mm"] == pytest.approx([400, 10, 100])
