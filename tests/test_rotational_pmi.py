import re
from uuid import uuid4

import build123d as bd
import ezdxf
import pytest
from pypdf import PdfReader
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDimTolObjects import (XCAFDimTolObjects_GeomToleranceType_CircularRunout,
                                    XCAFDimTolObjects_GeomToleranceType_Cylindricity,
                                    XCAFDimTolObjects_GeomToleranceType_TotalRunout)
from OCP.XCAFDoc import XCAFDoc_Datum, XCAFDoc_DimTolTool, XCAFDoc_DocumentTool, XCAFDoc_GeomTolerance, XCAFDoc_ShapeTool
from OCP.collections import Sequence_TDF_Label

from vibecatia import drawing, drawing_model, model, topology
from vibecatia.assembly_model import Assembly, PartSource
from vibecatia.geometry import rebuild


def stepped_shaft():
    source = "shaft"
    def rim(side, z):
        return {"source": source, "rim": {"plane": {"source": source, "side": side}, "center": [0,0,z]}}
    end = rim("+Z", 26)
    return {"features": [{"kind":"sketch", "id":"base", "profiles":[{"kind":"circle","diameter":12}]},
                         {"kind":"extrude","id":"large","sketch":"base","distance":14},
                         {"kind":"sketch","id":"tip","profiles":[{"kind":"circle","diameter":8}]},
                         {"kind":"extrude","id":"long","sketch":"tip","distance":26},
                         {"kind":"boolean","id":source,"base":"large","tool":"long","operation":"union"}],
            "outputs":[source], "manufacturing_marks":[
                {"kind":"datum","id":"bearing","reference":rim("-Z",0),"letter":"A"},
                {"kind":"circular_runout","id":"radial","reference":end,"value_mm":.016,"datums":["bearing"]},
                {"kind":"total_runout","id":"total","reference":end,"value_mm":.025,"datums":["bearing"]},
                {"kind":"cylindricity","id":"form","reference":end,"value_mm":.009}]}


def read_target(label):
    targets = Sequence_TDF_Label()
    assert XCAFDoc_DimTolTool.GetRefShapeLabel_s(label, targets, Sequence_TDF_Label()) and targets.Length() == 1
    face = bd.Face.cast(XCAFDoc_ShapeTool.GetShape_s(targets.Value(1)))
    assert face.geom_type == bd.GeomType.CYLINDER
    return face


def verify_exchange_graph(path):
    # Walk the Part 21 file independently of XCAF and of the writer's entity numbering.
    data = path.read_text().split("DATA;", 1)[1].split("ENDSEC;", 1)[0]
    entities = {int(i): "".join(record.split()) for i,record in re.findall(r"#(\d+)\s*=\s*(.*?);", data, re.S)}
    def refs(record):
        return [int(n) for n in re.findall(r"#(\d+)",record)]
    def cylinder_radius(aspect):
        usages = [refs(record) for record in entities.values() if record.startswith("GEOMETRIC_ITEM_SPECIFIC_USAGE(")]
        [face] = [links[-1] for links in usages if links[0] == aspect]
        assert entities[face].startswith("ADVANCED_FACE(")
        surface = entities[refs(entities[face])[-1]]
        return float(re.fullmatch(r"CYLINDRICAL_SURFACE\('',#\d+,([\d.E+-]+)\)",surface)[1])

    for token,value in (("CIRCULAR_RUNOUT_TOLERANCE",.016),("TOTAL_RUNOUT_TOLERANCE",.025),("CYLINDRICITY_TOLERANCE",.009)):
        [tolerance] = [record for record in entities.values() if token+"(" in record]
        measure, target = map(int,re.search(r"(?:GEOMETRIC_TOLERANCE|CYLINDRICITY_TOLERANCE)\('[^']*','[^']*',#(\d+),#(\d+)\)",tolerance).groups())
        magnitude = entities[measure]
        assert float(re.search(r"LENGTH_MEASURE\(([\d.E+-]+)\)",magnitude)[1]) == pytest.approx(value)
        assert "SI_UNIT(.MILLI.,.METRE.)" in entities[refs(magnitude)[0]]
        assert cylinder_radius(target) == pytest.approx(4)
        group = re.search(r"GEOMETRIC_TOLERANCE_WITH_DATUM_REFERENCE\(\(#(\d+)\)\)",tolerance)
        if token=="CYLINDRICITY_TOLERANCE":
            assert group is None
            continue
        system = entities[int(group[1])]
        assert system.startswith("DATUM_SYSTEM(")
        compartment = entities[refs(system)[-1]]
        assert compartment.startswith("DATUM_REFERENCE_COMPARTMENT(")
        datum = refs(compartment)[-1]
        assert entities[datum].startswith("DATUM(") and entities[datum].endswith("'A')")
        [feature] = [refs(record)[0] for record in entities.values() if record.startswith("SHAPE_ASPECT_RELATIONSHIP(")
                     and refs(record)[-1]==datum]
        assert entities[feature].startswith("DATUM_FEATURE(")
        assert cylinder_radius(feature) == pytest.approx(6)


def test_rotational_tolerances_bind_exact_different_cylinders_in_exchanged_ap242(tmp_path):
    source = stepped_shaft()
    shaft = rebuild(model.Document.model_validate(source))
    path = tmp_path/"stepped-shaft.step"
    shaft.export(path, "step")
    verify_exchange_graph(path)
    imported = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    assert reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(imported)
    tables = XCAFDoc_DocumentTool.DimTolTool_s(imported.Main())
    labels = Sequence_TDF_Label()
    tables.GetGeomToleranceLabels(labels)
    expected = {XCAFDimTolObjects_GeomToleranceType_CircularRunout:.016, XCAFDimTolObjects_GeomToleranceType_TotalRunout:.025,
                XCAFDimTolObjects_GeomToleranceType_Cylindricity:.009}
    for index in range(1, labels.Length()+1):
        label = labels.Value(index)
        tolerance = XCAFDoc_GeomTolerance.Set_s(label).GetObject()
        kind = tolerance.GetType()
        assert tolerance.GetValue() == pytest.approx(expected.pop(kind))
        cylinder = read_target(label)
        assert cylinder.radius == pytest.approx(4)
        assert cylinder.bounding_box().min.Z == pytest.approx(14)
        datums = Sequence_TDF_Label()
        XCAFDoc_DimTolTool.GetDatumWithObjectOfTolerLabels_s(label, datums)
        if kind == XCAFDimTolObjects_GeomToleranceType_Cylindricity:
            assert datums.Length() == 0
        else:
            assert datums.Length() == 1
            datum = datums.Value(1)
            assert XCAFDoc_Datum.Set_s(datum).GetObject().GetName().ToCString() == "A"
            bearing = read_target(datum)
            assert bearing.radius == pytest.approx(6)
            assert bearing.bounding_box().max.Z == pytest.approx(14)
    assert not expected
    del source["manufacturing_marks"][0]
    with pytest.raises(ValueError, match="radial.*missing datum"):
        model.Document.model_validate(source)


def test_stepped_shoulder_keeps_the_same_concentric_rim_after_resizing():
    source = stepped_shaft()
    body = rebuild(model.Document.model_validate(source)).shape
    ref = topology.select_edge([("shaft", body)], (0,6,14), .01)["reference"]
    assert tuple(ref["rim"]["concentric"]) == (2, 2)
    source["features"][0]["profiles"][0]["diameter"] = 16
    resized = rebuild(model.Document.model_validate(source)).shape
    assert topology.resolve_edge(resized, model.EdgeReference.model_validate(ref)).radius == pytest.approx(8)


def test_projection_reads_tolerances_from_the_pinned_part_and_exports_vector_frames(tmp_path):
    part_id = uuid4()
    first = stepped_shaft()
    items = [{"kind":"manufacturing_projection", "id":"drawing-"+mark["id"], "source_mark":mark["id"],
              "view":"front", "position":[16,160-10*i]} for i,mark in enumerate(first["manufacturing_marks"])]
    def page(source, revision, path=None):
        pinned = PartSource(kind="part",project_id=part_id,revision=revision)
        sheet = drawing_model.Drawing.model_validate({"title":"阶梯轴","source":pinned,
            "views":[{"id":"front","kind":"front"}],"annotations":items,"scale":1})
        root = Assembly(instances=[{"id":"part","name":"轴","source":pinned}])
        return drawing.evaluate(sheet, root, {pinned:("轴",model.Document.model_validate(source))}, {},
                                path, path.suffix[1:] if path else None)

    pdf = tmp_path/"shaft.pdf"
    first_sheet = page(first,1,pdf)["sheet"]
    assert {mark["characteristic"] for mark in first_sheet["annotations"]} == {"datum","circular_runout","total_runout","cylindricity"}
    datum, radial, _, form = first_sheet["annotations"]
    assert radial["source_mark"] == "radial" and radial["text"] == "0.016 · A" and form["text"] == "0.009"
    # A front view maps model X,Z to paper X,Y with the requested unit scale.
    for component, projected in ((0,0), (2,1)):
        distance = radial["model_point_mm"][component]-datum["model_point_mm"][component]
        assert radial["anchor_mm"][projected]-datum["anchor_mm"][projected] == pytest.approx(distance)
    words = PdfReader(pdf).pages[0].extract_text().split()
    assert {"0.016","0.025","0.009","A"} <= set(words)
    second = stepped_shaft()
    second["manufacturing_marks"][1]["value_mm"] = .021
    dxf = tmp_path/"revised.dxf"
    changed = page(second,2,dxf)["sheet"]["annotations"][1]
    assert changed["text"] == "0.021 · A" and changed["source_revision"] == 2
    assert changed["anchor_mm"] == pytest.approx(radial["anchor_mm"])
    layout = ezdxf.readfile(dxf).modelspace()
    assert "0.021" in {e.dxf.text for e in layout.query('TEXT[layer=="TOLERANCE"]')}
    assert layout.query('CIRCLE[layer=="TOLERANCE"]')
    assert page(first,1)["sheet"]["annotations"] == first_sheet["annotations"]
    del second["manufacturing_marks"][1]
    error = page(second,3)["error"]
    assert error["feature"] == "drawing-radial" and "radial" in error["message"]
