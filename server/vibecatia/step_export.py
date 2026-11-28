"""Write assembly definitions and occurrence attributes as an XDE STEP file."""

from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool
from OCP.gp import gp_Trsf

import build123d as bd

from .assembly_model import PartSource
from .assembly_pmi_step import AssemblyAnnotations
from . import pmi


def _location(pose):
    matrix = pose.rotation.as_matrix()
    values = [coordinate for row, translation in zip(matrix, pose.translation) for coordinate in (*row, translation)]
    transform = gp_Trsf()
    transform.SetValues(*values)
    return TopLoc_Location(transform)


def write(path, root, name, definitions, parts, positions, routes=None, manufacturing=None):
    document = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(document, 0.001)
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    assembly_annotations = AssemblyAnnotations(root, definitions, manufacturing) if manufacturing else None
    dimensioned = assembly_annotations is not None or any(part.manufacturing for part in parts.values())
    annotations = XCAFDoc_DocumentTool.DimTolTool_s(document.Main()) if dimensioned else None
    shapes.SetAutoNaming_s(False)
    indexed = {}

    def set_name(label, title):
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(title, True))

    def add_assembly(parent, contents, source):
        poses = positions[source]
        for instance in contents.instances:
            node = shapes.AddComponent(parent, add_definition(instance.source), _location(poses[instance.id]))
            title = assembly_annotations.occurrence_name(source, instance.id, instance.name) if assembly_annotations else instance.name
            set_name(node, title)
            if instance.color is not None:
                # A located shape may be shared across assembly branches at equal local placements.
                # The component label uniquely identifies the occurrence when STEP writes its style.
                color = bd.Color(*instance.color).wrapped
                colors.SetColor(node, color, XCAFDoc_ColorGen)
        for route in (routes or {}).get(source, {}).values():
            definition = shapes.AddShape(BRepBuilderAPI_Copy(route.wrapped, False).Shape(), False)
            set_name(definition, route.label)
            node = shapes.AddComponent(parent, definition, TopLoc_Location())
            set_name(node, route.label)
            if route.color is not None:
                colors.SetColor(node, route.color.wrapped, XCAFDoc_ColorGen)

    def add_definition(source):
        if source in indexed:
            return indexed[source]
        title, contents = definitions[source]
        if isinstance(source, PartSource):
            part = parts[source]
            solid = part.shape
            copied = BRepBuilderAPI_Copy(solid.wrapped, False)
            if assembly_annotations:
                assembly_annotations.copies[source] = copied
            definition = bd.Shape.cast(copied.Shape())
            label = shapes.AddShape(definition.wrapped, False)
            if part.manufacturing:
                marks = [(bd.Shape.cast(copied.ModifiedShape(entity.wrapped)), mark) for entity, mark in part.manufacturing]
                pmi.attach(definition, marks, label, shapes, annotations)
            if solid.color is not None:
                colors.SetColor(label, solid.color.wrapped, XCAFDoc_ColorGen)
        else:
            label = shapes.NewShape()
            add_assembly(label, contents, source)
        indexed[source] = label
        set_name(label, title)
        return label

    label = shapes.NewShape()
    set_name(label, name)
    add_assembly(label, root, None)
    shapes.UpdateAssemblies()
    if assembly_annotations:
        for source, marks in manufacturing.items():
            contents = root if source is None else definitions[source][1]
            if contents.annotation_views and marks:
                assembly_label = label if source is None else indexed[source]
                assembly_annotations.bounds[source] = bd.Shape.cast(shapes.GetShape_s(assembly_label)).bounding_box()
    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    writer.SetSHUOMode(True)
    return pmi.write_document(writer, document, path, dimensioned, assembly_annotations=assembly_annotations)
