"""Design conversation endpoints and the recoverable planning loop."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from . import agent, model
from .conversation_store import SupersededTurn
from .repository import CommandConflict, MissingDocument, MissingProject, MissingRevision, ProjectAccessDenied, RevisionConflict, StaleSelection

logger = logging.getLogger(__name__)
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Point = tuple[FiniteFloat, FiniteFloat, FiniteFloat]


class NewThread(model.Record):
    id: UUID
    title: Title = "新设计任务"
    project_id: UUID | None = None


class FeatureSelection(model.Record):
    kind: Literal["feature"]
    source: model.Identifier


class CageEdgeSelection(model.Record):
    kind: Literal["cage_edge"]
    source: model.Identifier
    vertices: tuple[int, int]


class ComponentSelection(model.Record):
    kind: Literal["component"]
    source: model.Identifier
    path: Annotated[tuple[model.Identifier, ...], Field(min_length=1, max_length=8)] | None = None


class FaceSelection(model.Record):
    kind: Literal["face"]
    source: model.Identifier | None = None
    point: Point
    normal: Point


class BoundarySelection(model.Record):
    kind: Literal["edge", "vertex"]
    source: model.Identifier | None = None
    point: Point
    tolerance: Annotated[FiniteFloat, Field(ge=0.01, le=5)] = 1


class PartBoundarySelection(BoundarySelection):
    opening_edge: model.EdgeReference | None = None

    @model_validator(mode="after")
    def matching_opening(self):
        if self.opening_edge and (self.kind != "edge" or self.source != self.opening_edge.source):
            raise ValueError("开口边必须属于选中的零件曲面。")
        return self


Selection = Annotated[FeatureSelection | FaceSelection | PartBoundarySelection | CageEdgeSelection, Field(discriminator="kind")]
AssemblySelection = Annotated[ComponentSelection | FaceSelection | BoundarySelection, Field(discriminator="kind")]


class PartContext(model.Record):
    project_id: UUID
    revision: Annotated[int, Field(ge=1)]
    selections: Annotated[list[Selection], Field(max_length=12)] = Field(default_factory=list)


class AssemblyContext(model.Record):
    id: UUID
    revision: Annotated[int, Field(ge=1)]
    selections: Annotated[list[AssemblySelection], Field(max_length=12)] = Field(default_factory=list)


class DrawingSelection(model.Record):
    kind: Literal["dimension"]
    page: Annotated[int, Field(ge=1, le=16)]
    annotation: model.Identifier


class DrawingContext(model.Record):
    id: UUID
    revision: Annotated[int, Field(ge=1)]
    selections: Annotated[list[DrawingSelection], Field(min_length=1, max_length=12)]


class PartReference(PartContext):
    kind: Literal["part"]


class AssemblyReference(AssemblyContext):
    kind: Literal["assembly"]


class DrawingReference(DrawingContext):
    kind: Literal["drawing"]


DocumentReference = Annotated[PartReference | AssemblyReference | DrawingReference, Field(discriminator="kind")]


class EditingTarget(model.Record):
    kind: Literal["part", "assembly", "drawing"]
    id: UUID


class NewTurn(model.Record):
    id: UUID
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    part: PartContext | None = None
    assembly: AssemblyContext | None = None
    drawing: DrawingContext | None = None
    references: Annotated[list[DocumentReference], Field(max_length=12)] = Field(default_factory=list)
    edit_target: EditingTarget | None = None
    save_when_valid: bool = False
    draft_version: UUID | None = None

    @model_validator(mode="after")
    def distinct_context(self):
        keys = [(kind, ref.project_id if kind == "part" else ref.id) for kind, ref in self.documents()]
        if len(keys) > 12:
            raise ValueError("每轮最多引用 12 份文档。")
        if len(set(keys)) != len(keys):
            raise ValueError("请将同一文档的选区合并到同一份修订引用。")
        if self.edit_target and (self.edit_target.kind, self.edit_target.id) not in keys:
            raise ValueError("本轮编辑目标须来自随消息发送的文档。")
        return self

    def documents(self):
        legacy = [(kind, value) for kind in ("part", "assembly", "drawing") if (value := getattr(self, kind)) is not None]
        return legacy + [(ref.kind, ref) for ref in self.references]

    def matches_snapshot(self, turn):
        context = turn["context"]
        request = [(kind, str(ref.project_id if kind == "part" else ref.id), ref.revision,
                    [pick.model_dump(mode="json", exclude_none=True) for pick in ref.selections])
                   for kind, ref in self.documents()]
        saved = [(ref["kind"], ref["id"], ref["revision"], ref["picks"]) for ref in context.get("references", [])]
        target = self.edit_target.model_dump(mode="json") if self.edit_target else None
        return (request == saved and self.prompt == turn["prompt"] and target == context.get("edit_target")
                and self.save_when_valid == context.get("save_when_valid", False))


class ComposerWrite(model.Record):
    base_version: UUID | None
    version: UUID
    content: dict | None


class ConfirmTurn(model.Record):
    candidate: UUID


class ReferencePreview(model.Record):
    historical: bool = False
    project_id: UUID
    references: Annotated[list[DocumentReference], Field(min_length=1, max_length=12)]


class ReferenceRepair(model.Record):
    project_id: UUID
    reference: DocumentReference


def router(store, authenticate, snapshot, snapshot_assembly, confirm, confirm_group, render, snapshot_references=None, repair=None):
    routes = APIRouter(prefix="/api/design/threads")

    @routes.get("")
    def listing(owner: str = Depends(authenticate)):
        return store().list(owner)

    @routes.post("/references/preview")
    def preview(request: ReferencePreview, owner: str = Depends(authenticate)):
        return snapshot_references(owner, request.project_id, [(ref.kind, ref) for ref in request.references], None,
                                   current_only=not request.historical)["references"]

    @routes.post("/references/repair")
    def repair_reference(request: ReferenceRepair, owner: str = Depends(authenticate)):
        return repair(owner, request.project_id, request.reference)

    @routes.post("", status_code=201)
    def create(request: NewThread, owner: str = Depends(authenticate)):
        return store().create(owner, request.id, request.title, request.project_id)

    @routes.get("/{thread_id}")
    def detail(thread_id: UUID, owner: str = Depends(authenticate)):
        return store().detail(owner, thread_id)

    @routes.get("/{thread_id}/draft")
    def read_draft(thread_id: UUID, owner: str = Depends(authenticate)):
        return store().composer(owner, thread_id)

    @routes.post("/{thread_id}/draft")
    def write_draft(thread_id: UUID, request: ComposerWrite, owner: str = Depends(authenticate)):
        return store().composer(owner, thread_id, request)

    @routes.post("/{thread_id}/turns", status_code=202)
    def send(thread_id: UUID, request: NewTurn, owner: str = Depends(authenticate)):
        current = store().detail(owner, thread_id)
        context = {}
        if request.references or request.drawing or request.edit_target or (request.part and request.assembly):
            previous = next((turn for turn in current["turns"] if turn["id"] == request.id), None)
            if previous is not None:
                if request.matches_snapshot(previous):
                    return previous
                raise CommandConflict("消息编号已用于另一条要求。")
            context = snapshot_references(owner, current["project_id"], request.documents(), request.edit_target)
        elif (request.part or request.assembly) and (request.part or request.assembly).selections and not any(
            turn["id"] == request.id for turn in current["turns"]
        ):
            kind, ref = request.documents()[0]
            context[kind] = snapshot_references(owner, current["project_id"], [(kind, ref)], None)[kind]
        elif request.part is not None:
            context = snapshot(owner, current["project_id"], request.part)
        elif request.assembly is not None:
            context = snapshot_assembly(owner, current["project_id"], request.assembly)
        if request.save_when_valid:
            context["save_when_valid"] = True
        return store().append(owner, thread_id, request.id, request.prompt, context, request.draft_version)

    @routes.post("/{thread_id}/turns/{turn_id}/cancel")
    def cancel(thread_id: UUID, turn_id: UUID, owner: str = Depends(authenticate)):
        return store().cancel(owner, thread_id, turn_id)

    @routes.post("/{thread_id}/turns/{turn_id}/confirm")
    def save(thread_id: UUID, turn_id: UUID, request: ConfirmTurn, owner: str = Depends(authenticate)):
        return store().confirm(owner, thread_id, turn_id, request.candidate, confirm, confirm_group)

    @routes.get("/{thread_id}/turns/{turn_id}/candidates/{candidate_id}/view")
    def candidate_view(thread_id: UUID, turn_id: UUID, candidate_id: UUID, owner: str = Depends(authenticate)):
        project_id, target = store().candidate(owner, thread_id, turn_id, candidate_id)
        return render(owner, project_id, target, candidate_id)

    return routes


def _failure(error):
    if isinstance(error, StaleSelection):
        return {"message": error.message, "code": "stale_revision", "document_name": error.document_name}
    if isinstance(error, RevisionConflict):
        return {"message": f"模型已更新到修订 {error.current_revision}。请重新选择几何后发送。", "code": "stale_revision"}
    if isinstance(error, (MissingProject, MissingRevision, MissingDocument, ProjectAccessDenied)):
        return {"message": "项目或修订已不可访问，请检查项目权限。", "code": "unavailable_scope"}
    if isinstance(error, (agent.ModelUnavailable, agent.InvalidPlan)):
        return {"message": str(error), "code": "model_unavailable" if isinstance(error, agent.ModelUnavailable) else "invalid_plan"}
    if isinstance(error, HTTPException):
        detail = error.detail if isinstance(error.detail, dict) else {"message": str(error.detail)}
        return {"message": detail.get("message", "当前要求未能处理。"),
                "code": detail.get("code", "planning_failed"), "diagnostic": detail.get("diagnostic", detail.get("reason"))}
    logger.error("Design conversation planning failed", exc_info=error)
    return {"message": "提交失败。可重新发送当前要求。", "code": "planning_failed"}


async def _process(store, plan, publish, turn):
    operation = asyncio.create_task(asyncio.to_thread(plan, turn))
    try:
        while not operation.done():
            await asyncio.wait({operation}, timeout=5)
            if not operation.done():
                await asyncio.to_thread(store.renew, turn)
        result = operation.result()
        if result is not None:
            await asyncio.to_thread(store.finish, turn, result, publish=publish)
    except SupersededTurn:
        return
    except asyncio.CancelledError:
        operation.cancel()
        raise
    except Exception as error:
        if not operation.done():
            operation.cancel()
        await asyncio.to_thread(store.finish, turn, _failure(error), "failed")


async def _dispatch(store, plan, publish, stop):
    running = set()
    try:
        while not stop.is_set():
            completed = {job for job in running if job.done()}
            for job in completed:
                if error := job.exception():
                    logger.error("Could not record design conversation result", exc_info=error)
            running -= completed
            try:
                while len(running) < 3 and not stop.is_set():
                    turn = await asyncio.to_thread(store.claim)
                    if turn is None:
                        break
                    running.add(asyncio.create_task(_process(store, plan, publish, turn)))
            except Exception:
                logger.exception("Could not check pending design turns")
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except TimeoutError:
                pass
    finally:
        await asyncio.gather(*running, return_exceptions=True)


@asynccontextmanager
async def run_planner(store, plan, publish):
    stop = asyncio.Event()
    dispatcher = asyncio.create_task(_dispatch(store, plan, publish, stop))
    try:
        yield
    finally:
        stop.set()
        await dispatcher
