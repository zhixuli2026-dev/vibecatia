from pathlib import Path
from uuid import uuid4

import build123d as bd
import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from pygltflib import GLTF2

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.model import Document, ScanCylinder
from vibecatia.scan_fitting import read_xyz, registration


FIXTURES = Path(__file__).parent / "fixtures"
CENTRE = np.array([2., -3., 6.])
AXIS = np.array([0., .6, .8])
OFFSET = np.array([20., -8., 3.])
c, s = np.cos(np.radians(27)), np.sin(np.radians(27))
ROTATION = np.array([[c,-s,0], [s,c,0], [0,0,1]])


def input_document():
    features, assets = [], {}
    for scan in ("left", "right"):
        asset = uuid4()
        path = FIXTURES / f"cylinder-{scan}.xyz"
        assets[asset] = path
        features.append({"id": scan, "kind": "xyz_import", "name": path.name, "asset_id": asset})
    marks = [np.array(p) for p in [(1,2,0), (2,12,1), (0,2,11), (3,1,4)]]
    feature = {"id": "fit", "kind": "scan_cylinder", "tolerance_mm": .1, "neighbor_radius_mm": 4.,
               "scans": [{"source": "left"}, {"source": "right", "landmarks": [
                   {"local": p.tolist(), "reference": (ROTATION @ p + OFFSET).tolist()} for p in marks]}]}
    return {"features": [*features, feature], "outputs": ["fit"]}, assets


def test_registered_scans_keep_independent_witnesses_and_export_analytic_face(tmp_path):
    spec, assets = input_document()
    def build():
        return rebuild(Document.model_validate(spec), assets)

    first = build().engineering["scan_surfaces"]["fit"]
    assert not first["within_tolerance"]
    assert .74 < first["maximum_mm"] < .85
    assert first["worst"][0]["source"] == "right"
    witness = np.array(first["worst"][0]["position_mm"])
    spec["features"][-1]["exclusions"] = [{"center": witness.tolist(), "radius": 5.5}]
    result = build()
    final = result.engineering["scan_surfaces"]["fit"]
    assert final["within_tolerance"] and final["holdout_count"] > 150
    assert final["scans"][1]["translation_mm"] == pytest.approx(OFFSET)
    assert final["scans"][1]["registration_rms_mm"] < 1e-10
    assert [p["isolated"] for p in final["scans"]] == [6, 6]
    assert 294 < final["angle_deg"] < 296
    assert final["radius_mm"] == pytest.approx(12.5, abs=.01)
    assert np.linalg.norm(np.cross(final["axis"], AXIS)) < .001
    assert np.linalg.norm(np.cross(np.array(final["origin_mm"])-CENTRE, AXIS)) < .012

    result.export(tmp_path/"rebuilt.step", "step")
    face, = bd.import_step(tmp_path/"rebuilt.step").faces()
    assert face.geom_type == bd.GeomType.CYLINDER
    cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
    axis = np.array(cylinder.Axis().Direction().Coord())
    center = np.array(cylinder.Location().Coord())
    radius = cylinder.Radius()
    assert radius == pytest.approx(final["radius_mm"], abs=1e-7)
    assert np.linalg.norm(np.cross(AXIS, axis)) < .001
    assert face.area == pytest.approx(radius*np.radians(295)*24, rel=.001)
    errors, original = [], []
    for index, path in enumerate(assets.values()):
        points = np.loadtxt(path)
        if index:
            points = points @ ROTATION.T + OFFSET
        in_region = np.linalg.norm(points-witness, axis=1) <= 5.5
        assert final["scans"][index]["region_excluded"] == in_region.sum()
        for i, point in enumerate(points[::5]):
            radial = np.linalg.norm(np.cross(point-center, axis)) - radius
            original.append(radial)
            if not in_region[5*i] and 5*i < len(points)-6:
                errors.append(radial)
    assert len(errors) == final["holdout_count"]
    assert final["rms_mm"] == pytest.approx(np.sqrt(np.mean(np.square(errors))), abs=1e-7)
    assert final["maximum_mm"] == pytest.approx(max(map(abs, errors)), abs=1e-7)
    assert final["raw_maximum_mm"] == pytest.approx(max(map(abs, original)), abs=1e-7)

    # Moving a reserved measurement cannot change the surface parameters or its bounds.
    asset = next(iter(assets))
    values = np.loadtxt(assets[asset])
    values[::5] += .25
    assets[asset] = tmp_path/"changed.xyz"
    np.savetxt(assets[asset], values)
    changed = build().engineering["scan_surfaces"]["fit"]
    for field in ("axis", "radius_mm", "origin_mm", "angle_deg", "axial_range_mm"):
        assert changed[field] == pytest.approx(final[field], abs=1e-10)
    assert changed["maximum_mm"] > .2


def test_raw_scan_glb_contains_measured_point_positions(tmp_path):
    spec, assets = input_document()
    spec.update(features=spec["features"][:1], outputs=["left"])
    result = rebuild(Document.model_validate(spec), assets)
    path = tmp_path/"raw.glb"
    result.export(path, "glb")
    gltf = GLTF2().load_binary(path)
    primitive, = gltf.meshes[0].primitives
    assert primitive.mode == 0
    accessor = gltf.accessors[primitive.attributes.POSITION]
    source = np.loadtxt(next(iter(assets.values())))
    assert accessor.count == result.engineering["point_clouds"]["left"]["count"] == len(source)
    view = gltf.bufferViews[accessor.bufferView]
    points = np.frombuffer(gltf.binary_blob(), dtype="<f4", count=len(source)*3, offset=view.byteOffset or 0).reshape(-1,3)
    expected = source[:, [0,2,1]] * [1e-3,1e-3,-1e-3]
    assert np.allclose(points, expected, atol=1e-8)


def test_scan_input_and_registration_diagnostics(tmp_path):
    path = tmp_path/"invalid.xyz"
    path.write_text("# station\n1 2 3\nnan 0 0", encoding="utf-8")
    with pytest.raises(ValueError, match="3"):
        read_xyz(path)
    spec, assets = input_document()
    original = spec["features"][-1]
    marks = original["scans"][1]["landmarks"]
    marks[-1]["reference"][2] += 5
    with pytest.raises(GeometryError, match="配准偏差"):
        rebuild(Document.model_validate(spec), assets)
    for i, mark in enumerate(marks):
        mark.update(local=[i,0,0], reference=[i,0,0])
    with pytest.raises(ValueError, match="共线"):
        registration(ScanCylinder.model_validate(original).scans[1], .1)
