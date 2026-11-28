"""Convert an XDE STEP product structure into a native revision package."""

import json
import sys
import unicodedata
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from uuid import uuid4, uuid5

import build123d as bd
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_ColorRGBA
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_ColorCurv, XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_ColorTool, XCAFDoc_DocumentTool
from OCP.collections import Sequence_TDF_Label
from scipy.spatial.transform import Rotation

from . import assembly_model as assembly, model, project_package as packages


def _labels(sequence):
    return (sequence.Value(index + 1) for index in range(sequence.Length()))


def _entry(label):
    entry = TCollection_AsciiString()
    TDF_Tool.Entry_s(label, entry)
    return entry.ToCString()


def _name(label):
    value = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), value):
        try:
            text = value.Get().ToExtString()
        except UnicodeDecodeError:
            return ""
        return "".join(char for char in text if unicodedata.category(char)[0] != "C").strip()[:120]
    return ""


def _color(label, instance=None):
    value = Quantity_ColorRGBA()
    for mode in (XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_ColorCurv):
        if XCAFDoc_ColorTool.GetColor_s(label, mode, value) or (
            instance is not None and instance[0].GetInstanceColor(instance[1], mode, value)
        ):
            rgb = value.GetRGB()
            return rgb.Red(), rgb.Green(), rgb.Blue(), value.Alpha()
    return None


def _placement(location):
    transform = location.Transformation()
    if transform.IsNegative() or abs(transform.ScaleFactor() - 1) > 1e-8:
        raise ValueError("STEP 装配包含不可转换为刚体位姿的镜像或缩放。")
    translation = tuple(transform.Value(row, 4) for row in range(1, 4))
    matrix = [[transform.Value(row, column) for column in range(1, 4)] for row in range(1, 4)]
    rotation = tuple(Rotation.from_matrix(matrix).as_euler("xyz", degrees=True, suppress_warnings=True))
    return translation, rotation


def _native_part(identifier, filename, drawing_name, path, directory):
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    target = directory / digest
    if not target.exists():
        copyfile(path, target)
    asset_id = uuid5(identifier, digest)
    source = packages.Source(name=filename, format="step", sha256=digest, size=target.stat().st_size)
    document = model.Document(features=[model.AssetImport(kind="step_import", id="reference", asset_id=asset_id, name=filename)],
                              outputs=["reference"])
    return packages.Part(name=drawing_name, revisions={1: document}, sources={asset_id: source})


def convert(path, filename, directory):
    document = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    reader.SetSHUOMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise ValueError("STEP 文件无法解析为产品结构。")
    sequence = Sequence_TDF_Label()
    tool.GetFreeShapes(sequence)
    roots = list(_labels(sequence))
    if not roots or (len(roots) == 1 and not tool.IsAssembly_s(roots[0]) and not tool.IsReference_s(roots[0])):
        raise ValueError("STEP 文件未包含装配结构。请使用零件 STEP 导入入口。")
    if len(roots) > assembly.MAX_DIRECT_INSTANCES:
        raise ValueError(f"STEP 装配包含超过 {assembly.MAX_DIRECT_INSTANCES} 个独立根。")

    project = uuid4()
    name = Path(filename).stem[:120].strip() or "STEP 装配"
    parts = {project: _native_part(project, filename, name, path, directory)}
    assemblies, definitions = {}, {}
    visits = 0

    def product(label, parents):
        marker = _entry(label)
        if marker in parents:
            raise ValueError("STEP 装配包含循环产品定义。")
        if marker in definitions:
            return definitions[marker]
        if len(parts) >= packages.MAX_PROJECTS or len(parts) + len(assemblies) > packages.MAX_SNAPSHOTS // 2:
            raise ValueError("STEP 装配包含超过允许数量的组件定义。")
        identifier = uuid4()
        title = _name(label)
        if tool.IsAssembly_s(label):
            children = Sequence_TDF_Label()
            tool.GetComponents_s(label, children)
            if not 0 < children.Length() <= assembly.MAX_DIRECT_INSTANCES:
                raise ValueError(f"STEP 子装配需要 1 到 {assembly.MAX_DIRECT_INSTANCES} 个直接组件。")
            model_document = assembly.Assembly(instances=[occurrence(child, index, (*parents, marker))
                                                           for index, child in enumerate(_labels(children), 1)])
            title = title or f"装配 {len(assemblies) + 1}"
            assemblies[identifier] = packages.History[assembly.Assembly](name=title, revisions={1: model_document})
            source = assembly.AssemblySource(kind="assembly", assembly_id=identifier, revision=1)
        else:
            shape = tool.GetShape_s(label)
            if shape.IsNull():
                raise ValueError("STEP 产品定义缺少几何。")
            local = bd.Shape.cast(shape)
            if not local.is_valid or not local.edges():
                raise ValueError("STEP 零件定义缺少有效的实体、曲面或线框。")
            title = title or f"零件 {len(parts)}"
            local.label = title
            color = _color(label)
            if color:
                local.color = bd.Color(*color)
            leaf = directory / f"part-{len(parts)}.step"
            if not bd.export_step(local, leaf):
                raise ValueError(f"无法保存 STEP 零件 · {title}")
            clean = "".join(char if char not in "/\\" else "-" for char in title)
            parts[identifier] = _native_part(identifier, clean + ".step", title, leaf, directory)
            source = assembly.PartSource(kind="part", project_id=identifier, revision=1)
        definitions[marker] = (source, title)
        return source, title

    def occurrence(label, index, parents):
        nonlocal visits
        visits += 1
        if len(parents) >= assembly.MAX_DEPTH or visits > assembly.MAX_EXPANDED_INSTANCES:
            raise ValueError("STEP 装配层级或组件数量超过可导入范围。")
        if tool.IsReference_s(label):
            referred = TDF_Label()
            if not tool.GetReferredShape_s(label, referred):
                raise ValueError("STEP 装配存在未解析的外部组件。")
            translation, rotation = _placement(tool.GetLocation_s(label))
            instance_name = _name(label)
        else:
            referred = label
            translation, rotation = (0, 0, 0), (0, 0, 0)
            instance_name = ""
        source, title = product(referred, parents)
        instance_name = instance_name if instance_name and not instance_name.startswith("=>") else title
        return assembly.Instance(id=f"item{index}", name=instance_name, source=source, translation=translation,
                                 rotation=rotation, fixed=True, color=_color(label, (colors, tool.GetShape_s(label))))

    if len(roots) == 1 and tool.IsAssembly_s(roots[0]):
        main, _ = product(roots[0], ())
    else:
        identifier = uuid4()
        main = assembly.AssemblySource(kind="assembly", assembly_id=identifier, revision=1)
        group = assembly.Assembly(instances=[occurrence(root, index, ()) for index, root in enumerate(roots, 1)])
        assemblies[identifier] = packages.History[assembly.Assembly](name=name, revisions={1: group})
    return packages.Package(root=project, parts=parts, assemblies=assemblies), main.assembly_id


def main():
    filename, source, destination = sys.argv[1:]
    try:
        package, assembly_id = convert(Path(source), filename, Path(destination).parent)
        payload = {"package": package.model_dump(mode="json"), "assembly_id": str(assembly_id)}
    except (RuntimeError, ValueError) as error:
        payload = {"error": str(error)}
    Path(destination).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
