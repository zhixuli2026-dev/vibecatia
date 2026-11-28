"""Read neutral CAD geometry without detaching it from the stored source."""

import build123d as bd
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESControl import IGESControl_Controller, IGESControl_Reader, IGESControl_Writer
from OCP.TopoDS import TopoDS_Iterator


def components(shape):
    """Visit compound leaves while retaining solids, shells and wires intact."""
    if not isinstance(shape, bd.Compound) or isinstance(shape, (bd.Part, bd.Sketch, bd.Curve)) or not shape.edges():
        yield shape
        return
    iterator = TopoDS_Iterator(shape.wrapped)
    while iterator.More():
        child = bd.Shape.cast(iterator.Value())
        child.label = shape.label
        yield from components(child)
        iterator.Next()


def import_iges(path):
    reader = IGESControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.TransferRoots():
        raise ValueError("IGES 文件无法解析为有效几何。")
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError("IGES 文件中没有可用的线框、曲面或实体。")
    return bd.Shape.cast(shape)


def export_iges(shape, path):
    IGESControl_Controller.Init_s()
    writer = IGESControl_Writer("MM", 1)
    return all(writer.AddShape(item.wrapped) for item in components(shape)) and writer.Write(str(path))
