import build123d as bd
import numpy as np
import pytest
from OCP.BRep import BRep_Tool
from pydantic import ValidationError

from vibecatia.geometry import rebuild
from vibecatia.model import Document


def grip(*, crease=False, offset=None):
    half = [(0,9),(7,8),(10,3),(9,-4),(6,-7),(0,-8)]
    scales = [(0,1),(15,.92),(34,.75),(57,.84),(79,1.1),(90,1)]
    feature = {"id": "handle", "kind": "subdivision_cage", "crease_columns": [1] if crease else [],
               "stations": [{"x": x, "half_profile": [(y*k,z*k) for y,z in half]} for x,k in scales]}
    if offset is not None:
        feature["refinements"] = [{"span":2, "column":2, "displacement":offset}]
    return {"features":[feature], "outputs":["handle"]}


def test_symmetric_refinement_and_crease_survive_step(tmp_path):
    smooth = rebuild(Document.model_validate(grip()))
    partitioned = rebuild(Document.model_validate(grip(offset=(0,0,0))))
    assert partitioned.shape.volume == pytest.approx(smooth.shape.volume, abs=1e-6)
    assert partitioned.shape.area == pytest.approx(smooth.shape.area, abs=1e-6)
    unedited = rebuild(Document.model_validate(grip(crease=True)))
    edited = rebuild(Document.model_validate(grip(crease=True, offset=(0,1.5,1))))
    report = edited.engineering["subdivision_cages"]["handle"]
    assert report["cage_quads"] == 50 and report["refined_quads"] == 2
    assert report["smooth_angle_deg"] < 1e-6 and report["symmetry_gap_mm"] < 1e-6
    assert edited.shape.volume-unedited.shape.volume > 20
    path = tmp_path/"handle.step"
    edited.export(path, "step")
    body, = bd.import_step(path).solids()
    shell, = body.shells()
    assert body.is_valid and BRep_Tool.IsClosed_s(shell.wrapped)
    assert body.volume == pytest.approx(edited.shape.volume, abs=1e-5)
    assert body.bounding_box().size.X == pytest.approx(90, abs=1e-5)
    sides = [face for face in body.faces() if face.geom_type != bd.GeomType.PLANE]
    assert len(sides) == report["surface_patches"] == 56
    faces = bd.Compound(sides)
    # Inspect the re-imported topology, including the T junctions at locally refined patches.
    edges = {}
    for face in sides:
        point = face.position_at(.32,.58)
        mirrored = bd.Vertex(point.X,-point.Y,point.Z)
        assert faces.distance_to(mirrored) < 1e-6
        for edge in face.edges():
            edges.setdefault(edge, []).append(face)
    sharp = []
    for edge, neighbors in edges.items():
        if len(neighbors) == 1:
            assert min(abs(edge.center().X),abs(edge.center().X-90)) < 1e-5
            continue
        first, second = neighbors
        point = edge.position_at(.5)
        angle = first.normal_at(point).get_angle(second.normal_at(point))
        if angle > 1e-4:
            sharp.append(angle)
    assert len(sharp) == 10
    assert np.all((np.array(sharp) > 50) & (np.array(sharp) < 52))
    assert min(sharp) == pytest.approx(report["crease_angle_range_deg"][0], abs=.05)


@pytest.mark.parametrize("amend,reason", [
    (lambda f: f["stations"][2].update(x=3), "严格递增"),
    (lambda f: f.update(crease_columns=[6]), "纵棱"),
    (lambda f: f.update(refinements=[{"span":99,"column":2}]), "加密格"),
    (lambda f: f["stations"][0]["half_profile"].__setitem__(0,(1,2)), "对称面"),
])
def test_cage_rejects_invalid_source_geometry(amend, reason):
    spec = grip()
    amend(spec["features"][0])
    with pytest.raises(ValidationError, match=reason):
        Document.model_validate(spec)
