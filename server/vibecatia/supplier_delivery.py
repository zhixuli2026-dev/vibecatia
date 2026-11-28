"""Construct a new recipient project solely from the approved exterior solids and fields."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid5
from zipfile import ZIP_DEFLATED, ZipFile

import build123d as bd
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
from OCP.BRepClass3d import BRepClass3d

from . import assembly_model as spec
from . import model
from . import project_package as packages
from .geometry import rebuild
from .topology import resolve_face


def resolve_path(assembly, definitions, parts, placements, path):
    source = None
    pose = None
    for index, identifier in enumerate(path):
        item = next((i for i in assembly.instances if i.id == identifier), None)
        if item is None:
            raise ValueError("已批准的组件路径无法解析。")
        local = placements[source][identifier]
        pose = local if pose is None else pose.compose(local)
        source = item.source
        if isinstance(source, spec.PartSource):
            if index != len(path) - 1:
                raise ValueError("交付路径通过了零件末端。")
            doc = definitions[source][1]
            if not isinstance(doc, model.Document):
                raise ValueError("此实例的上下文加工缺少可验证的外形特征，请选择具有原生外形的零件。")  # noqa: TRY004 -- invalid release selection
            return doc, parts[source], pose
        assembly = definitions[source][1]
    raise ValueError("请选择具体叶零件，并明确要交付的外形特征。")


def exterior_shape(result, feature):
    shape = result.features.get(feature)
    if shape is None or len(shape.solids()) != 1:
        raise ValueError("已批准的外形特征须能重建为一个实体。")
    shell = BRepClass3d.OuterShell_s(shape.solids()[0].wrapped)
    exterior = bd.Solid(BRepBuilderAPI_MakeSolid(shell).Solid(), label="Exterior")
    if not exterior.is_valid or exterior.volume <= 0:
        raise ValueError("无法从选定特征生成完整外壳。")
    return exterior


def filtered_document(rule, original, result, exterior, asset):
    features = [{"id": "skin", "kind": "step_import", "asset_id": asset, "name": "exterior.step"}]
    publications, marks = {}, []
    for i, (alias, source) in enumerate(rule.publications.items(), 1):
        frame = result.publications.get(source)
        if not frame:
            raise ValueError("指定的公开接口不存在。")
        key = f"interface{i}"
        pos = frame["origin"]
        if frame["kind"] == "point":
            feature = {"kind": "datum_point", "position": pos}
        elif frame["kind"] == "axis":
            feature = {
                "kind": "datum_axis",
                "start": pos,
                "end": [p + d for p, d in zip(pos, frame["direction"])],
            }
        elif frame["kind"] == "plane":
            feature = {
                "kind": "datum_plane",
                "support": {
                    "kind": "fixed_plane",
                    "frame": {field: frame[field] for field in ("origin", "direction", "x_direction")},
                },
            }
        else:
            raise ValueError("接口需要明确的点、轴或平面。")
        features.append({"id": key, **feature})
        publications[alias] = {"kind": "datum", "source": key}
    for alias, identifier in rule.marks.items():
        mark = next((m for m in original.manufacturing_marks if m.id == identifier), None)
        if not isinstance(mark, (model.SurfaceToleranceMark, model.DatumMark)) or not isinstance(
            mark.reference, model.PlanarFaceReference
        ):
            raise ValueError("指定标注须为独立的平面基准、平面度或面轮廓度。")  # noqa: TRY004 -- invalid release selection
        face = resolve_face(result.features[mark.reference.source], mark.reference)
        n = face.normal_at()
        _, point, _ = face.distance_to_with_closest_points(bd.Vertex(face.center()))
        ref = model.PlanarFaceReference(
            source="skin", normal=tuple(n), plane_distance=float(point.dot(n)), region_point=tuple(point)
        )
        external_face = resolve_face(exterior, ref)
        if external_face.distance_to(bd.Vertex(point)) > 1e-5:
            raise ValueError("选定的制造标注位于未交付的几何上。")
        data = {"id": alias, "kind": mark.kind, "reference": ref}
        if isinstance(mark, model.DatumMark):
            data["letter"] = mark.letter
        else:
            data["value_mm"] = mark.value_mm
        marks.append(data)
    return model.Document.model_validate(
        {"features": features, "outputs": ["skin"], "publications": publications, "manufacturing_marks": marks}
    )


def generate(release, assembly, definitions, exported, request=None, destination=None):
    parts, placements = exported
    records = []
    for rule in release.components:
        original, result, pose = resolve_path(assembly, definitions, parts, placements, rule.path)
        exterior = exterior_shape(result, rule.exterior)
        records.append((rule, original, result, pose, exterior))
    if destination is None:
        from uuid import UUID

        for rule, original, result, _, exterior in records:
            filtered_document(rule, original, result, exterior, UUID(int=0))
        return {
            "components": len(records),
            "interfaces": sum(len(r.publications) for r in release.components),
            "marks": sum(len(r.marks) for r in release.components),
        }
    root = uuid5(request.assembly_id, f"supplier/{request.revision}/{release.id}")
    recipient_parts = {root: packages.Part(name=release.title, revisions={})}
    instances = []
    with TemporaryDirectory(prefix="vibecatia-supplier-") as folder:
        payloads = {}
        for rule, original, result, pose, exterior in records:
            public_id = uuid5(root, "component/" + rule.alias)
            step = Path(folder) / (rule.alias + ".step")
            if not bd.export_step(exterior, step, timestamp="2000-01-01T00:00:00"):
                raise ValueError("无法写入交付外形。")
            digest = sha256(step.read_bytes()).hexdigest()
            asset = uuid5(public_id, digest)
            doc = filtered_document(rule, original, result, exterior, asset)
            verified = rebuild(doc, {asset: step})
            if abs(verified.shape.volume - exterior.volume) > max(1e-5, 1e-8 * exterior.volume):
                raise ValueError("中性交付体积回读不一致。")
            recipient_parts[public_id] = packages.Part(
                name=rule.alias,
                project_part=True,
                revisions={1: doc},
                sources={
                    asset: packages.Source(
                        name="exterior.step", format="step", size=step.stat().st_size, sha256=digest
                    )
                },
            )
            payloads[digest] = step
            instances.append(
                spec.Instance(
                    id=rule.alias,
                    name=rule.alias,
                    fixed=True,
                    source=spec.PartSource(kind="part", project_id=public_id, revision=1),
                    translation=tuple(pose.translation),
                    rotation=tuple(pose.rotation.as_euler("xyz", degrees=True, suppress_warnings=True)),
                )
            )
        package = packages.Package(
            root=root,
            parts=recipient_parts,
            assemblies={
                uuid5(root, "assembly"): packages.History[spec.Assembly](
                    name=release.title, revisions={1: spec.Assembly(instances=instances)}
                )
            },
        )
        with ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            archive.writestr("manifest.json", package.model_dump_json().encode())
            for digest, path in payloads.items():
                archive.write(path, "objects/" + digest)
    return {"components": len(instances), "objects": len(payloads)}
