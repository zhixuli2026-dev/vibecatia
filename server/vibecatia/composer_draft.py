"""Validate private design drafts without running the geometry kernel or creating a revision."""

from json import dumps
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, StrictBool, StringConstraints, ValidationError, model_validator

from . import conversation as chat
from .documents import DocumentStore
from .model import Record

Revision = Annotated[int, Field(ge=1)]
DocKind = Literal["part", "assembly", "drawing"]
PickKind = Literal["feature", "component", "face", "edge", "vertex", "dimension", "cage_edge"]
Pick = Annotated[
    chat.FeatureSelection | chat.ComponentSelection | chat.FaceSelection | chat.PartBoundarySelection
    | chat.DrawingSelection | chat.CageEdgeSelection, Field(discriminator="kind")
]
Picks = Annotated[list[Pick], Field(max_length=12)]
PICK_TYPES = {
    "part": {"feature", "face", "edge", "vertex", "cage_edge"},
    "assembly": {"component", "face", "edge", "vertex"},
    "drawing": {"dimension"},
}


class Document(Record):
    kind: DocKind
    id: UUID
    name: Annotated[str, StringConstraints(max_length=256)]
    revision: Revision


class Pin(Document):
    picks: Picks

    @model_validator(mode="after")
    def compatible(self):
        if self.kind != "part" and any(getattr(p, "opening_edge", None) for p in self.picks):
            raise ValueError("只有零件曲面可使用开口边引用。")
        if (self.kind == "drawing" and not self.picks) or any(p.kind not in PICK_TYPES[self.kind] for p in self.picks):
            raise ValueError("请检查文档类型和选区。")
        return self


class PickType(Record):
    kind: PickKind


class RepairSource(Document):
    picks: Picks | None = None
    selections: Annotated[list[PickType], Field(max_length=12)] | None = None


class RepairItem(PickType):
    pick: Pick | None = None
    reason: Annotated[str, StringConstraints(max_length=4096)] | None = None
    replaced: StrictBool = False


class RepairReport(Document):
    from_revision: Revision
    items: Annotated[list[RepairItem], Field(max_length=12)]


class Repair(Record):
    source: RepairSource
    report: RepairReport
    index: Annotated[int, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def coherent(self):
        src, report = self.source, self.report
        if (src.kind, src.id, src.revision) != (report.kind, report.id, report.from_revision):
            raise ValueError("修订核对的原始文档和目标不匹配。")
        if self.index is not None and self.index >= len(report.items):
            raise ValueError("正在核对的选区超出范围。")
        source_picks = src.picks if src.picks is not None else src.selections or []
        if [p.kind for p in source_picks] != [item.kind for item in report.items]:
            raise ValueError("核对清单与原始选区不一致。")
        for item in report.items:
            if (item.kind not in PICK_TYPES[src.kind] or (item.pick and item.kind != item.pick.kind)
                    or bool(item.pick) == bool(item.reason)):
                raise ValueError("选区核对结果无效。")
        return self


class Composer(Record):
    schema_version: Literal[1] = Field(alias="schema")
    prompt: Annotated[str, StringConstraints(max_length=12000)]
    pins: Annotated[list[Pin], Field(max_length=12)]
    loose: Pin | None = None
    focus: Document | None = None
    editTarget: Annotated[str, StringConstraints(max_length=50)] = ""
    saveWhenValid: StrictBool = False
    page: Annotated[int, Field(ge=1, le=16)] = 1
    repair: Repair | None = None
    stale: Pin | None = None

    @model_validator(mode="after")
    def unique_documents(self):
        targets = {f"{p.kind}/{p.id}" for p in self.pins}
        if len(targets) != len(self.pins) or (self.editTarget and self.editTarget not in targets):
            raise ValueError("文档引用或编辑目标无效。")
        return self


def validate(value, repository, connection, owner, project_id):
    try:
        if len(dumps(value, ensure_ascii=False, allow_nan=False).encode()) > 256 * 1024:
            raise HTTPException(413, "对话草稿超过 256 KiB。")
        draft = Composer.model_validate(value)
    except (ValidationError, ValueError, RecursionError, UnicodeError) as error:
        raise HTTPException(422, "对话草稿的内容或引用格式无效。") from error

    docs = [*draft.pins, draft.loose, draft.focus, draft.stale]
    if draft.repair:
        docs.extend([draft.repair.source, draft.repair.report])
    refs = {(doc.kind, doc.id, doc.revision) for doc in docs if doc}
    if not refs:
        return
    if project_id is None:
        raise HTTPException(422, "请先在工程中选择文档。")
    project = repository._project(connection, owner, project_id)
    root = project["parent_project_id"] or project["id"]
    for kind, identifier, revision in refs:
        if kind == "part":
            row = repository._project(connection, owner, identifier)
            if (row["parent_project_id"] or row["id"]) != root:
                raise HTTPException(422, "草稿文档不属于当前工程。")
        else:
            row = DocumentStore(repository, kind)._get(connection, owner, root, identifier)
        if revision > row["current_revision"]:
            raise HTTPException(422, "草稿引用的修订尚未创建。")
