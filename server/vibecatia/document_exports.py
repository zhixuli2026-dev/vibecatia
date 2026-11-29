"""Read and deliver independently versioned assembly and drawing documents."""

from datetime import date, datetime
from re import IGNORECASE, compile
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter, model_validator

from . import assembly_model, drawing_model, model, preview_model, product_variants, project_package, publication_links
from .documents import DocumentStore
from .nonlinear_contact_model import NonlinearContact
from .preview_api import sources
from .repository import CommandConflict
from .sheet_forming_model import SheetFormingStudy


EXPLICIT_EXPORT = compile(
    r"(?:请(?:帮我)?\s*)?(?:下载|导出)\s*(.+?)\s*(STEP|IGES|STL|GLB|PDF|DXF)(?:\s*文件)?[。.!！]?", IGNORECASE
)
EXPORT_REVISION = compile(r"(.+?)(?:的)?\s*修订\s*([0-9]{1,10})")
EXPLICIT_RELEASE = compile(r"(?:使用|用|按)\s*(.+?)\s*(?:的\s*)?修订\s*([1-9][0-9]{0,9})\s*统一交付.*\bZIP\b[。.!！]?", IGNORECASE)
DRAWING_DELIVERY = compile(r"(?:交付|导出|下载)\s*(PDF|DXF)", IGNORECASE)
PART_DELIVERY_AFTER_SAVE = compile(
    r"(?:确认(?:并)?保存|确认|保存)\s*(?:"
    r"(?:之后|以后|后)\s*[，,]?\s*(?:(?:然后|随后|接着|再(?:次)?)\s*)?|"
    r"[，,]\s*(?:然后|随后|接着|再(?:次)?)\s*)[，,]?\s*"
    r"(?:交付|导出|下载)\s*((?:STEP|IGES|STL|GLB)(?:\s*[、，,和及]\s*(?:STEP|IGES|STL|GLB))*)"
    r"(?![A-Za-z0-9_])", IGNORECASE,
)
PART_FORMAT = compile(r"STEP|IGES|STL|GLB", IGNORECASE)


def mentioned_drawing_formats(prompt):
    return [item.lower() for item in DRAWING_DELIVERY.findall(prompt)]


def part_formats_after_save(prompt):
    return [item.lower() for clause in PART_DELIVERY_AFTER_SAVE.findall(prompt) for item in PART_FORMAT.findall(clause)]


def named_export(prompt, catalogue):
    request = EXPLICIT_EXPORT.fullmatch(prompt.strip())
    if request is None:
        return None
    name, format = request[1].strip().removesuffix("的").strip(), request[2].lower()
    kinds = {"drawing"} if format in ("pdf", "dxf") else {"part", "assembly"}
    saved = [entry for entry in catalogue if entry["kind"] in kinds and entry["revision"] > 0]
    matches = [entry for entry in saved if entry["name"] == name]
    revision = None
    if not matches:
        name = name.removeprefix("刚保存的").removeprefix("已保存的").strip()
        if requested := EXPORT_REVISION.fullmatch(name):
            name, revision = requested[1].strip(), int(requested[2])
        matches = [entry for entry in saved if entry["name"] == name]
    if not matches and name == "总装":
        matches = [entry for entry in saved if entry["kind"] == "assembly" and entry["name"].endswith("总装")]
    if len(matches) != 1:
        return None
    entry = matches[0]
    return entry, format, entry["revision"] if revision is None else revision


def named_release(prompt, catalogue):
    request = EXPLICIT_RELEASE.fullmatch(prompt.strip())
    if request is None:
        return None
    name, revision = request[1].strip(), int(request[2])
    drawings = [entry for entry in catalogue if entry["kind"] == "drawing" and entry["name"] == name]
    if len(drawings) != 1 or drawings[0]["revision"] < revision:
        return None
    return drawings[0]["id"], revision


class Delivery(model.Record):
    document_id: UUID
    revision: Annotated[int, Field(ge=1, le=2147483647)]


class AssemblyDelivery(Delivery):
    kind: Literal["assembly"]
    format: model.Format


class DrawingDelivery(Delivery):
    kind: Literal["drawing"]
    format: drawing_model.Format


class ContactDelivery(Delivery):
    kind: Literal["contact-fe"]
    format: Literal["json"]
    study: NonlinearContact


class SheetFormingDelivery(Delivery):
    kind: Literal["sheet-forming"]
    format: Literal["zip"]
    study: SheetFormingStudy


class ReleaseVote(model.Record):
    reviewer: str
    decision: Literal["approve", "reject"]
    note: str
    decided_at: datetime


class ReleaseRules(model.Record):
    minimum_reviewers: Annotated[int, Field(ge=1, le=5)] = 1
    minimum_editing_reviewers: Annotated[int, Field(ge=0, le=5)] = 0
    require_passing_tolerance_stacks: bool = False

class ReleasePolicy(model.Record):
    version: Annotated[int, Field(ge=0)] = 0
    rules: ReleaseRules = Field(default_factory=ReleaseRules)


SerialNumber = Annotated[int, Field(ge=1, le=999_999_999)]


class ReleaseEffectivity(model.Record):
    configuration: model.Identifier
    starts_on: date
    ends_on: date
    first_serial: SerialNumber
    last_serial: SerialNumber

    @model_validator(mode="after")
    def ordered(self):
        if self.starts_on > self.ends_on or self.first_serial > self.last_serial:
            raise ValueError("生效日期和序列范围需要从小到大。")
        return self

    def contains(self, day, serial):
        return self.starts_on <= day <= self.ends_on and self.first_serial <= serial <= self.last_serial

    def overlaps(self, other):
        return (max(self.starts_on, other.starts_on) <= min(self.ends_on, other.ends_on)
                and max(self.first_serial, other.first_serial) <= min(self.last_serial, other.last_serial))


class ReleaseApproval(model.Record):
    id: UUID
    supersedes: UUID | None
    requester: str
    frozen_by: str
    frozen_at: datetime
    reviews: list[ReleaseVote]
    policy: ReleasePolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    group_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


class ReleaseDelivery(Delivery):
    kind: Literal["release"] = "release"
    format: Literal["zip"] = "zip"
    assembly_id: UUID
    assembly_revision: project_package.Revision
    heads: project_package.Heads
    approval: ReleaseApproval | None = Field(default=None, exclude_if=lambda value: value is None)
    effectivity: ReleaseEffectivity | None = Field(default=None, exclude_if=lambda value: value is None)
    part_trace: publication_links.PartTrace | None = Field(default=None, exclude_if=lambda value: value is None)
    configuration: product_variants.Evidence | None = Field(default=None, exclude_if=lambda value: value is None)


Request = Annotated[AssemblyDelivery | DrawingDelivery | ContactDelivery | SheetFormingDelivery | ReleaseDelivery,
                    Field(discriminator="kind")]
schema = TypeAdapter(Request)


class Submission(model.Record):
    command_id: UUID
    delivery: Annotated[AssemblyDelivery | DrawingDelivery | ContactDelivery | SheetFormingDelivery,
                        Field(discriminator="kind")]


def filename(task):
    return f"{task['kind']}-{task['revision']}.{task['format']}"


def pin_release(repository, actor, project, selection):
    row = DocumentStore(repository, "drawing").revision(actor, project, selection.drawing_id, selection.drawing_revision)
    source = drawing_model.Drawing.model_validate(row["document"]).source
    if not isinstance(source, assembly_model.AssemblySource):
        raise ValueError("请先选择关联总装的已保存工程图。")
    assembly = DocumentStore(repository, "assembly").revision(actor, project, source.assembly_id, source.revision)
    configured = product_variants.Evidence.model_validate(assembly["configuration"]) if assembly["configuration"] else None
    if configured:
        product_variants.authorize(repository, actor, project, configured.selection)
        effectivity = getattr(selection, "effectivity", None)
        if effectivity is None or effectivity.configuration != configured.selection.code:
            raise CommandConflict(f"图纸使用已解析配置 {configured.selection.code}，请为该编码指定发布生效范围。")
    return ReleaseDelivery(document_id=selection.drawing_id, revision=selection.drawing_revision,
                           assembly_id=source.assembly_id, assembly_revision=source.revision,
                           heads=project_package.heads(repository, actor, project), configuration=configured)


def trace_part(definitions, target, package):
    def read_part(source):
        part = package.parts[source.project_id]
        return part.name, part.revisions[source.revision]

    return publication_links.trace_part(definitions, target, read_part)


def inputs(repository, actor, project, request):
    if request.kind == "release":
        drawing = DrawingDelivery(kind="drawing", document_id=request.document_id, revision=request.revision, format="pdf")
        assembly = AssemblyDelivery(kind="assembly", document_id=request.assembly_id, revision=request.assembly_revision, format="step")
        sheet = inputs(repository, actor, project, drawing)
        if sheet[0].document.source != assembly_model.AssemblySource(kind="assembly", assembly_id=request.assembly_id,
                                                                     revision=request.assembly_revision):
            raise ValueError("所选图纸修订不引用此装配修订。")
        structure = inputs(repository, actor, project, assembly)
        if request.configuration:
            stored = DocumentStore(repository, "assembly").revision(actor, project, request.assembly_id, request.assembly_revision)
            if stored["configuration"] != request.configuration.model_dump(mode="json"):
                raise ValueError("装配配置的固定证据与发布记录不同。")
            product_variants.authorize(repository, actor, project, request.configuration.selection)
        package, artifacts = project_package.snapshot(repository, actor, project, request.heads)
        drawing_history = package.drawings.get(request.document_id)
        assembly_history = package.assemblies.get(request.assembly_id)
        if not (drawing_history and request.revision in drawing_history.revisions and
                assembly_history and request.assembly_revision in assembly_history.revisions):
            raise ValueError("原生项目包缺少交付要求的固定修订。")
        if request.part_trace and trace_part(structure[1], request.part_trace.target, package) != request.part_trace:
            raise ValueError("原生项目包的共用件引用与提审时不一致。")
        return structure, sheet, package, artifacts
    if request.kind == "sheet-forming":
        if request.document_id != project:
            raise ValueError("成形毛坯须为当前零件项目的已保存输出。")
        row = repository.revision(actor, project, request.revision)
        document = model.Document.model_validate(row["document"])
        if request.study.blank not in document.outputs:
            raise ValueError("所选修订中没有该毛坯输出。")
        identifiers = document.assets()
        artifacts = repository.asset_artifacts(project, identifiers) if identifiers else {}
        return preview_model.Part(kind="part", base_revision=request.revision, document=document), {}, artifacts
    assembly_kind = request.kind in {"assembly", "contact-fe"}
    store = DocumentStore(repository, "assembly" if assembly_kind else "drawing")
    row = store.revision(actor, project, request.document_id, request.revision)
    if assembly_kind:
        document = assembly_model.Assembly.model_validate(row["document"])
        preview = preview_model.Assembly(kind="assembly", base_revision=request.revision,
                                         document_id=request.document_id, document=document)
    else:
        document = drawing_model.Drawing.model_validate(row["document"])
        preview = preview_model.Drawing(kind=request.kind, base_revision=request.revision,
                                        document_id=request.document_id, document=document)
    _, definitions, artifacts = sources(repository, actor, project, preview)
    return preview, definitions, artifacts
