from math import cos, pi, radians, sin, sqrt

import build123d as bd
import pytest
from scipy.integrate import quad

from vibecatia.assembly import proximity
from vibecatia.assembly_model import ServicePath
from vibecatia.service_path import interval, travel


def path_for(motion):
    return ServicePath.model_validate({
        "id": "poppet", "name": "阀芯维修", "moving": "valve", "obstacles": ["guard"],
        "steps": [motion],
    })


@pytest.mark.parametrize("bottom,top,shift", [
    (4, 2, (0, 0, 5)), (2, 4, (5, 0, 0)), (2, 4, (5, 0, 3)), (4, 0, (-5, 0, -3)),
])
def test_translated_cone_matches_projected_area(tmp_path, bottom, top, shift):
    height = 6
    valve = bd.Solid.make_cone(bottom, top, height)
    motion = path_for({"kind": "translate", "by": shift}).steps[0]
    result = interval(valve, motion)
    output = tmp_path / "translated.step"
    assert bd.export_step(result, output)
    solid, = bd.import_step(output).solids()
    # Independent projected area times displacement for a convex frustum.
    dx, _, dz = shift
    slope = (top - bottom) / height
    integral = quad(lambda angle: max(0, dx*cos(angle) - slope*dz), 0, 2*pi,
                    epsabs=1e-9)[0]
    side = (top + bottom)*height/2 * integral
    cap = pi*(top**2*max(0, dz) + bottom**2*max(0, -dz))
    assert solid.is_valid
    assert solid.volume == pytest.approx(valve.volume + side + cap, rel=2e-6)


def test_offset_rotary_valve_hits_guard_only_during_positive_swing(tmp_path):
    height, bottom, top, radius = 6, 4, 2, 12
    valve = bd.Solid.make_cone(bottom, top, height).translate((radius, 0, 0))
    guard = bd.Solid.make_sphere(.5).translate((radius/sqrt(2), radius/sqrt(2), height/2))
    bodies = {"valve": valve, "guard": guard}
    assert min(valve.distance_to(guard), valve.rotate(bd.Axis.Z, 90).distance_to(guard)) > 4
    for angle, status in [(90, "interference"), (-90, "clearance")]:
        motion = {"kind": "rotate", "origin": [0, 0, 0], "axis": [0, 0, 1], "degrees": angle}
        swept, report = travel(bodies, path_for(motion), proximity)
        output = tmp_path / f"valve-{angle}.step"
        assert bd.export_step(swept, output)
        solid, = bd.import_step(output).solids()
        # Every horizontal section is a circular arc of length R*theta dilated by a disk.
        expected = valve.volume + radius*radians(abs(angle))*height*(bottom+top)
        assert solid.is_valid and solid.volume == pytest.approx(expected, rel=1e-6)
        assert report["swept_volume_mm3"] == pytest.approx(expected, rel=1e-6)
        assert report["status"] == status
        check = report["segments"][0]["checks"][0]
        if angle > 0:
            assert check["overlap_mm3"] == pytest.approx(guard.volume, rel=1e-6)
        else:
            assert solid.distance_to(guard) == pytest.approx(check["gap_mm"], abs=1e-6)
            assert check["gap_mm"] > 4


def test_stationary_spin_and_unsupported_hinge_direction():
    valve = bd.Solid.make_cone(2, 4, 6)
    move = {"kind": "rotate", "axis": [0, 0, 1], "origin": [0, 0, -6], "degrees": 25}
    stationary = interval(valve, path_for(move).steps[0])
    assert stationary.volume == pytest.approx(valve.volume, rel=1e-7)
    with pytest.raises(ValueError, match="平行"):
        interval(valve, path_for({**move, "axis": [0, 1, 0]}).steps[0])


def test_seat_with_internal_cone_preserves_the_bore_during_withdrawal(tmp_path):
    shell = bd.Solid.make_cylinder(6, 6).cut(bd.Solid.make_cone(2, 4, 6))
    motion = path_for({"kind": "translate", "by": [0, 0, 4]}).steps[0]
    swept = interval(shell, motion)
    output = tmp_path / "seat.step"
    assert bd.export_step(swept, output)
    solid, = bd.import_step(output).solids()
    assert solid.is_valid
    assert solid.volume == pytest.approx(shell.volume + 4*pi*(6**2-2**2), rel=1e-6)
    assert solid.distance_to(bd.Vertex(0, 0, 4)) == pytest.approx(2)


def test_withdrawal_of_an_imported_valve_uses_assembly_coordinates(tmp_path):
    tilt, pivot = 37, (18, 24, -12)
    def placed(shape):
        return shape.rotate(bd.Axis.X, tilt).translate(pivot)

    valve = placed(bd.Solid.make_cone(4, 2, 6).translate((12, 0, 0)))
    guard = placed(bd.Solid.make_sphere(.5).translate((12/sqrt(2), 12/sqrt(2), 3)))
    source = tmp_path / "tilted-valve-assembly.step"
    assert bd.export_step(bd.Compound(children=[valve, guard]), source)
    imported_valve, imported_guard = sorted(bd.import_step(source).solids(), key=lambda s: -s.volume)
    axis = [0, -sin(radians(tilt)), cos(radians(tilt))]
    motion = path_for({"kind":"rotate", "axis":axis, "origin":pivot, "degrees":90})
    swept, report = travel({"valve":imported_valve, "guard":imported_guard}, motion, proximity)
    assert report["status"] == "interference"
    assert report["segments"][0]["checks"][0]["overlap_mm3"] == pytest.approx(guard.volume, rel=1e-6)
    result = tmp_path / "tilted-valve-sweep.step"
    assert bd.export_step(swept, result)
    solid, = bd.import_step(result).solids()
    assert solid.is_valid and solid.volume == pytest.approx(272*pi, rel=1e-6)
