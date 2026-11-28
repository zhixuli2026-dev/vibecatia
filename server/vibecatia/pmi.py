"""Resolve revision-bound manufacturing marks and export STEP AP242 semantics."""

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.StepBasic import StepBasic_SiUnitAndLengthUnit, StepBasic_Unit, StepBasic_spMilli, StepBasic_sunMetre
from OCP.StepData import StepData_LFalse
from OCP.StepDimTol import (
    StepDimTol_GeometricTolerance, StepDimTol_GTTPositionTolerance, StepDimTol_ToleranceZone,
    StepDimTol_ToleranceZoneForm, StepDimTol_ToleranceZoneTarget,
)
from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDimTolObjects import (
    XCAFDimTolObjects_DatumObject, XCAFDimTolObjects_DimensionObject, XCAFDimTolObjects_DimensionType_Size_Diameter,
    XCAFDimTolObjects_GeomToleranceMatReqModif_L, XCAFDimTolObjects_GeomToleranceMatReqModif_M,
    XCAFDimTolObjects_GeomToleranceObject, XCAFDimTolObjects_GeomToleranceType_Flatness,
    XCAFDimTolObjects_GeomToleranceType_CircularRunout, XCAFDimTolObjects_GeomToleranceType_Cylindricity,
    XCAFDimTolObjects_GeomToleranceType_TotalRunout,
    XCAFDimTolObjects_GeomToleranceType_Parallelism, XCAFDimTolObjects_GeomToleranceType_Perpendicularity,
    XCAFDimTolObjects_GeomToleranceType_Position, XCAFDimTolObjects_GeomToleranceType_ProfileOfSurface,
)
from OCP.XCAFDoc import XCAFDoc_Datum, XCAFDoc_Dimension, XCAFDoc_DocumentTool, XCAFDoc_GeomTolerance
from OCP.collections import HArray1_StepDimTol_ToleranceZoneTarget, Sequence_TDF_Label
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from .model import EdgeReference
from .topology import resolve_edge, resolve_face


TOLERANCES = {"flatness": XCAFDimTolObjects_GeomToleranceType_Flatness,
              "surface_profile": XCAFDimTolObjects_GeomToleranceType_ProfileOfSurface,
              "parallelism": XCAFDimTolObjects_GeomToleranceType_Parallelism,
              "perpendicularity": XCAFDimTolObjects_GeomToleranceType_Perpendicularity,
              "cylindricity": XCAFDimTolObjects_GeomToleranceType_Cylindricity,
              "circular_runout": XCAFDimTolObjects_GeomToleranceType_CircularRunout,
              "total_runout": XCAFDimTolObjects_GeomToleranceType_TotalRunout,
              "position": XCAFDimTolObjects_GeomToleranceType_Position}
MATERIAL = {"MMC": XCAFDimTolObjects_GeomToleranceMatReqModif_M, "LMC": XCAFDimTolObjects_GeomToleranceMatReqModif_L}


def cylindrical_face(shape, edge):
    if edge.geom_type != bd.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError("所选边须为一条完整圆边。")
    cylinders = [face for face in shape.faces() if face.geom_type == bd.GeomType.CYLINDER
                 and any(rim.is_same(edge) for rim in face.edges())]
    if len(cylinders) != 1:
        raise ValueError("所选圆边须唯一关联到圆柱面。")
    return cylinders[0]


def resolve_target(mark, reference, shape):
    details = {}
    if isinstance(reference, EdgeReference):
        selected = resolve_edge(shape, reference)
        if selected.geom_type != bd.GeomType.CIRCLE or not selected.is_closed:
            raise ValueError("请为圆柱标注选择一条完整圆边。")
        value = selected.radius * 2
        location = selected.position_at(0.25)
        if mark.kind != "diameter":
            selected = cylindrical_face(shape, selected)
            cylinder = BRepAdaptor_Surface(selected.wrapped).Cylinder()
            details.update(radius_mm=cylinder.Radius(), axis_origin_mm=cylinder.Location().Coord(),
                           axis_direction=cylinder.Axis().Direction().Coord())
            value = None if mark.kind == "datum" else mark.value_mm
            if mark.kind == "datum":
                details.update(letter=mark.letter, datum_geometry="cylinder")
            if mark.kind == "position":
                details["material"] = mark.material
    else:
        selected = resolve_face(shape, reference)
        _, location, _ = selected.distance_to_with_closest_points(bd.Vertex(*selected.center()))
        value = None if mark.kind == "datum" else mark.value_mm
        if mark.kind == "datum":
            details["letter"] = mark.letter
    return selected, {"id": mark.id, "kind": mark.kind, "source": reference.source,
                      "value_mm": value, "position_mm": tuple(location), **details}


def resolve(items, shapes):
    result = []
    datum_faces = {}
    letters = {item.id: item.letter for item in items if item.kind == "datum"}
    for mark in items:
        identifier = mark.reference.source
        try:
            selected, details = resolve_target(mark, mark.reference, shapes[identifier])
            if mark.kind == "datum":
                if any(face.is_same(selected) for face in datum_faces.values()):
                    raise ValueError("每个基准字母需要不同的面。")
                datum_faces[mark.id] = selected
            if mark.kind in ("parallelism", "perpendicularity", "position", "circular_runout", "total_runout"):
                details["datums"] = [{"id": item, "letter": letters[item]} for item in mark.datums]
        except (KeyError, ValueError) as error:
            reason = error.args[0] if isinstance(error, ValueError) else "成品几何已变更。"
            raise ValueError(f"三维标注 {mark.id} 无法绑定到 {identifier}，请重新选择目标。{reason}") from error
        result.append((selected, details))
    return result


def _finish_step_tolerances(model):
    # OCCT 8.0.1 can write metre units for millimetre tolerances without a dimension.
    # Its diameter-zone writer also attaches runout entities to ordinary position.
    millimetre = StepBasic_SiUnitAndLengthUnit()
    millimetre.Init(True, StepBasic_spMilli, StepBasic_sunMetre)
    unit = StepBasic_Unit()
    unit.SetValue(millimetre)
    for index in range(1, model.NbEntities() + 1):
        item = model.Value(index)
        if not isinstance(item, StepDimTol_GeometricTolerance):
            continue
        if model.Number(millimetre) == 0:
            model.AddEntity(millimetre)
        item.Magnitude().SetUnitComponent(unit)
        if not hasattr(item, "GetToleranceType") or item.GetToleranceType() != StepDimTol_GTTPositionTolerance:
            continue
        form = StepDimTol_ToleranceZoneForm()
        form.Init(TCollection_HAsciiString("cylindrical or circular"))
        target = StepDimTol_ToleranceZoneTarget()
        target.SetValue(item)
        targets = HArray1_StepDimTol_ToleranceZoneTarget(1, 1)
        targets.SetValue(1, target)
        zone = StepDimTol_ToleranceZone()
        zone.Init(TCollection_HAsciiString(), TCollection_HAsciiString(), item.TolerancedShapeAspect().ShapeAspect().OfShape(),
                  StepData_LFalse, targets, form)
        model.AddEntity(form)
        model.AddEntity(zone)


def attach(shape, marks, root, shapes, tables):
    targets = {}
    for entity, mark in marks:
        target = root if shape.is_same(entity) else shapes.AddSubShape(root, entity.wrapped)
        if target.IsNull():
            raise ValueError(f"三维标注 {mark['id']} 所选几何不属于当前导出实体。")
        targets[mark["id"]] = target
    datums = {mark["id"]: (entity, mark) for entity, mark in marks if mark["kind"] == "datum"}
    datum_labels = {}

    def datum_label(identifier, position):
        key = (identifier, position)
        if key not in datum_labels:
            entity, mark = datums[identifier]
            item = XCAFDimTolObjects_DatumObject()
            item.SetName(TCollection_HAsciiString(mark["letter"]))
            item.SetSemanticName(TCollection_HAsciiString(identifier))
            point = gp_Pnt(*mark["position_mm"])
            if mark.get("datum_geometry") == "cylinder":
                cylinder = BRepAdaptor_Surface(entity.wrapped).Cylinder()
                item.SetPlane(gp_Ax2(cylinder.Location(), cylinder.Axis().Direction()))
            else:
                item.SetPlane(gp_Ax2(point, gp_Dir(*entity.normal_at())))
            item.SetPoint(point)
            item.SetPosition(position)
            label = tables.AddDatum()
            XCAFDoc_Datum.Set_s(label).SetObject(item)
            attached = Sequence_TDF_Label()
            attached.Append(targets[identifier])
            tables.SetDatum(attached, label)
            datum_labels[key] = label
        return datum_labels[key]

    used_datums = {datum["id"] for _, mark in marks for datum in mark.get("datums", [])}
    for identifier in datums:
        if identifier not in used_datums:
            datum_label(identifier, 0)
    for _, mark in marks:
        if mark["kind"] == "datum":
            continue
        target = targets[mark["id"]]
        name = TCollection_HAsciiString(mark["id"])
        if mark["kind"] == "diameter":
            item = XCAFDimTolObjects_DimensionObject()
            item.SetType(XCAFDimTolObjects_DimensionType_Size_Diameter)
            item.SetValue(mark["value_mm"])
            item.SetSemanticName(name)
            label = tables.AddDimension()
            XCAFDoc_Dimension.Set_s(label).SetObject(item)
            tables.SetDimension(target, label)
        else:
            item = XCAFDimTolObjects_GeomToleranceObject()
            item.SetType(TOLERANCES[mark["kind"]])
            item.SetValue(mark["value_mm"])
            if mark["kind"] == "position" and mark["material"]:
                item.SetMaterialRequirementModifier(MATERIAL[mark["material"]])
            item.SetPoint(gp_Pnt(*mark["position_mm"]))
            item.SetSemanticName(name)
            label = tables.AddGeomTolerance()
            XCAFDoc_GeomTolerance.Set_s(label).SetObject(item)
            tables.SetGeomTolerance(target, label)
            for index, datum in enumerate(mark.get("datums", []), 1):
                tables.SetDatumToGeomTol(datum_label(datum["id"], index), label)


def write_document(writer, doc, path, dimensioned, assembly_annotations=None):
    if not dimensioned:
        return writer.Transfer(doc, STEPControl_AsIs) and writer.Write(str(path)) == IFSelect_RetDone
    writer.SetDimTolMode(True)
    parameter = "write.step.schema"
    previous = Interface_Static.CVal_s(parameter)
    if not Interface_Static.SetCVal_s(parameter, "AP242DIS"):
        raise ValueError("内核不支持 STEP AP242 输出。")
    try:
        if not writer.Transfer(doc, STEPControl_AsIs):
            return False
        _finish_step_tolerances(writer.Writer().Model())
        if assembly_annotations:
            assembly_annotations.prepare(writer)
        if writer.Write(str(path)) != IFSelect_RetDone:
            return False
        if assembly_annotations:
            assembly_annotations.write(path)
        return True
    finally:
        Interface_Static.SetCVal_s(parameter, previous)


def write(shape, marks, path):
    doc = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    root = shapes.AddShape(shape.wrapped, False)
    attach(shape, marks, root, shapes, XCAFDoc_DocumentTool.DimTolTool_s(doc.Main()))
    return write_document(STEPCAFControl_Writer(), doc, path, True)
