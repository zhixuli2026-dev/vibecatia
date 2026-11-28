from uuid import uuid4

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from scipy.optimize import minimize
from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document


def surface(x, y):
    return 0.01 * x**2 - 0.018 * y**2 + 0.006 * x * y


def panel(tmp_path, plane="XY"):
    features, assets = [], {}
    order = {"XY": [0, 1, 2], "XZ": [0, 2, 1], "YZ": [2, 0, 1]}[plane]
    for name, xs, ys in [
        ("left", np.linspace(-10, 0, 9), np.linspace(-8, 8, 9)),
        ("right", np.linspace(0, 10, 9), np.linspace(-8, 8, 9)),
        ("inspection", [-6.5, -2.5, 2.5, 6.5], [-5.5, -1.5, 1.5, 5.5]),
    ]:
        data = np.array([[x, y, surface(x, y)] for x in xs for y in ys])
        if name == "inspection":
            data[6, 2] -= 0.25
        path = tmp_path / (name + ".xyz")
        np.savetxt(path, data[:, order])
        asset = uuid4()
        assets[asset] = path
        features.append(
            {"id": name, "kind": "xyz_import", "asset_id": asset, "name": path.name}
        )
    features.append(
        {
            "kind": "scan_freeform",
            "id": "panel",
            "scans": [{"source": "left"}, {"source": "right"}],
            "check_scans": [{"source": "inspection"}],
            "plane": plane,
            "u_range": [-10, 10],
            "v_range": [-8, 8],
            "tolerance_mm": 0.1,
        }
    )
    return {"features": features, "outputs": ["panel"]}, assets


@pytest.mark.parametrize("plane", ["XY", "XZ", "YZ"])
def test_saddle_measured_by_separate_station_and_roundtripped(tmp_path, plane):
    spec, assets = panel(tmp_path, plane)
    result = rebuild(Document.model_validate(spec), assets)
    report = result.engineering["scan_patches"]["panel"]
    assert report["fit_count"] == 162 and report["check_count"] == 16
    assert report["fit_rms_height_mm"] < 1e-9
    assert not report["within_tolerance"]
    worst = report["worst"][0]
    assert (worst["source"], worst["point_number"]) == ("inspection", 7)
    x, y = -2.5, 1.5
    z = surface(x, y) - 0.25

    def square_distance(uv):
        a, b = uv
        return (a - x) ** 2 + (b - y) ** 2 + (surface(a, b) - z) ** 2

    closest = minimize(square_distance, [x, y], bounds=[(-10, 10), (-8, 8)])
    assert closest.success
    independent = np.sqrt(closest.fun)
    assert worst["signed_mm"] == pytest.approx(-independent, abs=1e-7)
    assert report["rms_mm"] == pytest.approx(independent / 4, abs=1e-7)
    assert report["maximum_mm"] == pytest.approx(independent, abs=1e-7)
    result.export(tmp_path / "panel.step", "step")
    (face,) = bd.import_step(tmp_path / "panel.step").faces()
    assert face.geom_type == bd.GeomType.BSPLINE
    spline = BRepAdaptor_Surface(face.wrapped).BSpline()
    assert (spline.UDegree(), spline.VDegree()) == (3, 3)
    assert 320 < face.area < 340
    # Sample the recovered STEP surface independently of the generating object's UV frame.
    order = {"XY": [0, 1, 2], "XZ": [0, 2, 1], "YZ": [2, 0, 1]}[plane]
    for a, b in [(-8, -5), (0, 0), (7, 4)]:
        point = np.array([a, b, surface(a, b)])[order]
        assert face.distance_to(bd.Vertex(*point)) < 1e-7


def test_cropped_saddle_can_be_supported_by_measurements_around_its_edges(tmp_path):
    spec, assets = panel(tmp_path)
    spec["features"][-1].update(u_range=[-9.6, 9.6], v_range=[-7.6, 7.6])
    result = rebuild(Document.model_validate(spec), assets)
    report = result.engineering["scan_patches"]["panel"]
    assert all(station["border_support"] > 0 for station in report["scans"])
    assert report["fit_rms_height_mm"] < 1e-9
    bounds = result.shape.bounding_box()
    assert bounds.min.X == pytest.approx(-9.6, abs=1e-6)
    assert bounds.max.Y == pytest.approx(7.6, abs=1e-6)


def test_refuses_duplicate_station_and_unsupported_rectangle(tmp_path):
    spec, assets = panel(tmp_path)
    fit = spec["features"][-1]
    fit["u_range"] = [-11, 10]
    with pytest.raises(GeometryError, match="未覆盖"):
        rebuild(Document.model_validate(spec), assets)
    fit["u_range"] = [-10, 10]
    left, _, inspection = assets.values()
    np.savetxt(inspection, np.loadtxt(left)[::-1])
    with pytest.raises(GeometryError, match="测站数据重复"):
        rebuild(Document.model_validate(spec), assets)
