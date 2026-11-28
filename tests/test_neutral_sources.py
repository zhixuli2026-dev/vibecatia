"""Verify the exact geometry retained in IGES and planar DXF sources."""

from math import pi
from uuid import uuid4

import build123d as bd
import ezdxf
import pytest
from ezdxf import units
from pygltflib import GLTF2

from vibecatia.geometry import GeometryError, rebuild
from vibecatia.geometry_assets import import_iges
from vibecatia.model import Document


def imported(path, format, *operations):
    identifier = uuid4()
    feature = {"id": "source", "kind": format + "_import", "asset_id": identifier, "name": path.name}
    document = Document.model_validate({"features": [feature, *operations],
                                        "outputs": [operations[-1]["id"] if operations else "source"]})
    return rebuild(document, {identifier: path})


def test_iges_retains_free_curve_and_trimmed_surface_after_mesh(tmp_path):
    source = Document.model_validate({
        "features": [
            {"kind": "curve", "id": "guide", "points": [[0, 0, 0], [30, 0, 0]]},
            {"kind": "surface_extrude", "id": "panel", "curve": "guide", "axis": "Y", "distance": 20},
            {"kind": "surface_trim", "id": "trimmed", "surface": "panel", "plane": "YZ", "offset": 15},
        ],
        "outputs": ["trimmed", "guide"],
    })
    model = rebuild(source)
    path, glb = tmp_path / "panel.igs", tmp_path / "panel.glb"
    model.export(glb, "glb")
    model.export(path, "iges")
    result = imported(path, "iges")
    assert result.measurements()["surface_area"] == pytest.approx(300)
    assert result.measurements()["curve_length"] == pytest.approx(30)
    assert result.measurements()["solid_count"] == 0
    assert len(import_iges(path).faces()) == 1
    result.export(glb, "glb")
    modes = {primitive.mode for mesh in GLTF2().load_binary(glb).meshes for primitive in mesh.primitives}
    assert modes >= {3, 4}


def test_dxf_uses_exact_round_edges_nested_openings_and_inch_units(tmp_path):
    drawing = ezdxf.new(units=units.IN)
    modelspace = drawing.modelspace()
    modelspace.add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True)
    modelspace.add_circle((1, 0.5), 0.25)
    modelspace.add_circle((1, 0.5), 0.10)
    modelspace.add_text("ignored annotation")
    # A second island made from a native semicircular arc and a line.
    modelspace.add_arc((4, 0), 1, 0, 180)
    modelspace.add_line((3, 0), (5, 0))
    path = tmp_path / "profile.dxf"
    drawing.saveas(path)
    result = imported(path, "dxf", {"kind": "extrude", "id": "body", "sketch": "source", "distance": 6})
    expected_area = (2 - pi * 0.25**2 + pi * 0.1**2 + pi / 2) * 25.4**2
    assert result.measurements()["volume"] == pytest.approx(expected_area * 6)
    assert result.measurements()["size"] == pytest.approx((127, 25.4, 6))
    assert result.measurements()["minimum"][2] == pytest.approx(0)
    assert result.measurements()["solid_count"] == 3
    radii = sorted(face.radius for face in result.shape.faces() if face.geom_type == bd.GeomType.CYLINDER)
    assert radii == pytest.approx([2.54, 6.35, 25.4])


def test_dxf_rejects_open_profiles_and_crossing_loops(tmp_path):
    drawing = ezdxf.new(units=units.MM)
    drawing.modelspace().add_line((0, 0), (5, 0))
    path = tmp_path / "outline.dxf"
    drawing.saveas(path)
    with pytest.raises(GeometryError, match="闭合轮廓"):
        imported(path, "dxf")
    drawing = ezdxf.new(units=units.MM)
    drawing.modelspace().add_circle((0, 0), 3)
    drawing.modelspace().add_circle((4, 0), 3)
    drawing.saveas(path)
    with pytest.raises(GeometryError, match="轮廓边界"):
        imported(path, "dxf")
