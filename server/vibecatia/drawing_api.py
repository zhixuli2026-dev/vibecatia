"""Version engineering drawing sheets and export their vector source."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Response

from . import agent, assembly_context, assembly_model as assembly, drawing_agent, drawing_model as spec, preview_model
from .assembly_api import ConfirmProposal, NewDocument, RestoreDocument, Revision, load_source_models, source_catalogue
from .documents import DocumentStore
from .repository import MissingDocument, MissingProject, MissingRevision, ProjectAccessDenied, RevisionConflict
from .worker import evaluate_drawing


MEDIA_TYPES = {"pdf": "application/pdf", "dxf": "image/vnd.dxf"}


def router(repository, authenticate, workers, artifact_store, model_service, planners=None) -> APIRouter:
    api = APIRouter(prefix="/api/projects/{project_id}/drawings")

    def store():
        return DocumentStore(repository(), "drawing")

    def read_document(owner, project_id, drawing_id, revision):
        row = store().revision(owner, project_id, drawing_id, revision)
        return spec.Drawing.model_validate(row["document"])

    def source_geometry(owner, project_id, drawing_id, source):
        root = preview_model.drawing_root(spec.Draft(title="图纸来源", source=source))
        definitions, _ = load_source_models(repository(), owner, project_id, drawing_id, root)
        if isinstance(source, assembly.PartSource):
            leaves = [((), (), source)]
            holes = []
        else:
            document = definitions[source][1]
            leaves = [(row["path"], row["names"], assembly.PartSource.model_validate(row["part"]))
                      for row in assembly_context.catalogue(document, definitions)]
            holes = [{"drilling": hole.id, "center": i + 1} for hole in document.drilling for i in range(len(hole.centers))]
        rows, saved = [], {}
        for path, names, part in leaves:
            if part not in saved:
                saved[part] = repository().revision(owner, part.project_id, part.revision)["measurements"].get("publications", {})
            rows.extend({"path": path, "names": names, "publication": name, "kind": frame["kind"]}
                        for name, frame in saved[part].items() if frame["kind"] in {"plane", "point", "axis"})
        return {"frames": rows, "hole_centers": holes}

    def calculate(owner, project_id, drawing_id, document, output=None, format=None):
        root = preview_model.drawing_root(document)
        definitions, artifacts = load_source_models(repository(), owner, project_id, drawing_id, root)
        with TemporaryDirectory(prefix="vibecatia-drawing-sources-") as directory:
            try:
                sources = artifact_store().materialize_sources(Path(directory), artifacts) if artifacts else {}
            except (BotoCoreError, ClientError, ValueError) as error:
                raise HTTPException(503, "无法完整读取图纸所需的模型源文件。") from error
            result = workers().submit(evaluate_drawing, document, root, definitions, sources, output, format).result()
        if "error" in result:
            raise HTTPException(422, result["error"])
        return result

    def current(owner, project_id, drawing_id, expected):
        row = store().get(owner, project_id, drawing_id)
        if row["current_revision"] != expected:
            raise RevisionConflict(row["current_revision"])
        return row

    def apply(owner, project_id, drawing_id, request, proposal_id=None):
        parameters = (owner, project_id, drawing_id, request.command_id, request.base_revision, request.document.model_dump(mode="json"))
        previous = store().check(*parameters, proposal_id=proposal_id)
        if previous is not None:
            return previous
        result = calculate(owner, project_id, drawing_id, request.document)
        return store().commit(*parameters, result["measurements"], proposal_id=proposal_id)

    @api.get("")
    def listing(project_id: UUID, owner: str = Depends(authenticate)):
        return store().listing(owner, project_id)

    @api.post("", status_code=201)
    def create(project_id: UUID, request: NewDocument, owner: str = Depends(authenticate)):
        return store().create(owner, project_id, uuid4(), request.name)

    @api.get("/{drawing_id}")
    def get(project_id: UUID, drawing_id: UUID, owner: str = Depends(authenticate)):
        return store().get(owner, project_id, drawing_id)

    @api.post("/{drawing_id}/source-geometry")
    def references(project_id: UUID, drawing_id: UUID, request: spec.SourceGeometry, owner: str = Depends(authenticate)):
        store().get(owner, project_id, drawing_id)
        return source_geometry(owner, project_id, drawing_id, request.source)

    @api.get("/{drawing_id}/revisions")
    def history(project_id: UUID, drawing_id: UUID, owner: str = Depends(authenticate)):
        return store().history(owner, project_id, drawing_id)

    @api.get("/{drawing_id}/revisions/{revision}")
    def revision(project_id: UUID, drawing_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        return store().revision(owner, project_id, drawing_id, revision)

    @api.post("/{drawing_id}/preview")
    def preview(project_id: UUID, drawing_id: UUID, request: spec.Candidate, owner: str = Depends(authenticate)):
        current(owner, project_id, drawing_id, request.base_revision)
        return calculate(owner, project_id, drawing_id, request.document)["sheet"]

    @api.post("/{drawing_id}/revisions", status_code=201)
    def submit(project_id: UUID, drawing_id: UUID, request: spec.Submission, owner: str = Depends(authenticate)):
        return apply(owner, project_id, drawing_id, request)

    @api.post("/{drawing_id}/revisions/{revision}/restore", status_code=201)
    def restore(project_id: UUID, drawing_id: UUID, revision: Revision, request: RestoreDocument,
                owner: str = Depends(authenticate)):
        return apply(owner, project_id, drawing_id, spec.Submission(
            document=read_document(owner, project_id, drawing_id, revision), **request.model_dump(),
        ))

    @api.post("/{drawing_id}/history/{action}", status_code=201)
    def navigate(project_id: UUID, drawing_id: UUID, action: Literal["undo", "redo"], request: RestoreDocument,
                 owner: str = Depends(authenticate)):
        def measure(document):
            return calculate(owner, project_id, drawing_id, spec.Drawing.model_validate(document))["measurements"]

        return store().navigate(owner, project_id, drawing_id, request.command_id, request.base_revision, action, measure)

    @api.get("/{drawing_id}/revisions/{revision}/sheet")
    def sheet(project_id: UUID, drawing_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        document = read_document(owner, project_id, drawing_id, revision)
        return calculate(owner, project_id, drawing_id, document)["sheet"]

    @api.get("/{drawing_id}/revisions/{revision}/export/{format}")
    def export(project_id: UUID, drawing_id: UUID, revision: Revision, format: spec.Format,
               owner: str = Depends(authenticate)):
        document = read_document(owner, project_id, drawing_id, revision)
        with TemporaryDirectory(prefix="vibecatia-drawing-export-") as directory:
            output = Path(directory) / f"drawing-{revision}.{format}"
            calculate(owner, project_id, drawing_id, document, output, format)
            return Response(output.read_bytes(), media_type=MEDIA_TYPES[format], headers={
                "Content-Disposition": f'attachment; filename="{output.name}"',
            })

    @api.get("/{drawing_id}/agent/proposals")
    def list_proposals(project_id: UUID, drawing_id: UUID, owner: str = Depends(authenticate)):
        return store().proposals(owner, project_id, drawing_id)

    @api.post("/{drawing_id}/agent/proposals", status_code=201)
    def offer_plan(project_id: UUID, drawing_id: UUID, request: drawing_agent.Request, owner: str = Depends(authenticate)):
        return plan_drawing(project_id, drawing_id, request, owner)

    def plan_drawing(project_id, drawing_id, request, owner, *, conversation=None, gate=nullcontext):
        repository().project(owner, project_id, write=True)
        row = current(owner, project_id, drawing_id, request.base_revision)
        service = model_service()
        if service is None:
            raise HTTPException(503, {"code": "model_unavailable", "message": "尚未配置模型服务。"})
        draft = request.draft
        if draft is None:
            draft = (read_document(owner, project_id, drawing_id, request.base_revision)
                     if request.base_revision else spec.Draft(title=row["name"]))
        context = {"request": request.prompt, "base_revision": request.base_revision,
                   "draft": draft.model_dump(mode="json"), "catalog": source_catalogue(repository(), owner, project_id)}
        drawing_request = request.prompt
        if conversation is not None:
            context["conversation"] = conversation
            drawing_request = conversation.get("drawing_request", drawing_request)
        if request.reply_to:
            previous = store().proposal(owner, project_id, drawing_id, request.reply_to)
            if previous["base_revision"] != request.base_revision or previous["plan"]["action"] != "clarify":
                raise HTTPException(409, "请在当前图纸修订重新提出需求。")
            context["previous_clarification"] = {"request": previous["prompt"], "question": previous["plan"]["message"]}
        if draft.source and draft.views:
            try:
                context["drawing_geometry"] = source_geometry(owner, project_id, drawing_id, draft.source)
                if isinstance(draft.source, assembly.PartSource):
                    source_row = repository().revision(owner, draft.source.project_id, draft.source.revision)
                    context["available_flat_patterns"] = list(spec.flat_profiles(
                        source_row["measurements"].get("sheet_metal", {}), source_row["measurements"].get("coupled_blends", {}),
                        source_row["measurements"].get("developed_faces", {})
                    ))
                    context["manufacturing_marks"] = source_row["measurements"].get("manufacturing_marks", [])
                include_bom = draft.source.kind == "assembly"
                additional_pages = [page.model_copy(update={"annotations": [], "notes": [], "include_bom": include_bom})
                                    for page in draft.additional_pages]
                anchored = spec.Drawing.model_validate({**draft.model_dump(), "annotations": [], "notes": [],
                                                        "include_bom": include_bom, "additional_pages": additional_pages})
                report = calculate(owner, project_id, drawing_id, anchored)["measurements"]
                context["available_anchors"] = report["views"]
                if extra := report.get("additional_pages"):
                    context["available_page_anchors"] = {index: page["views"] for index, page in enumerate(extra, 2)}
            except (MissingProject, MissingRevision, ValueError):
                pass
            except HTTPException as error:
                if error.status_code not in (404, 422):
                    raise
        for _ in range(2):
            try:
                plan = drawing_agent.unchanged_measurement(drawing_request) or service.complete(
                    drawing_agent.INSTRUCTIONS, drawing_agent.Plan, context)
                plan = drawing_agent.first_page_bom(plan, drawing_request)
                plan = drawing_agent.after_save_delivery(plan, drawing_request)
                candidate = drawing_agent.apply(draft, plan)
                result = None
                if candidate:
                    result = {"sheet_summary": calculate(owner, project_id, drawing_id, candidate)["measurements"]}
                elif plan.action == "inspect":
                    subject = drawing_agent.drawing_from(draft.model_dump())
                    result = {"sheet_summary": calculate(owner, project_id, drawing_id, subject)["measurements"]}
                elif plan.action == "deliver":
                    if not request.base_revision:
                        raise agent.InvalidPlan("导出前需要保存图纸修订。")
                    result = {"delivery": {"revision": request.base_revision, "format": plan.format}}
            except agent.ModelUnavailable as error:
                raise HTTPException(503, {"code": "model_unavailable", "message": str(error)}) from error
            except (agent.InvalidPlan, ValueError) as error:
                context["previous_plan_error"] = str(error)
            except (MissingProject, MissingRevision, MissingDocument, ProjectAccessDenied):
                context["previous_plan_error"] = "图纸来源或固定修订不可用。请选择已保存且可访问的目录源，并保留其类型和修订。"
            except HTTPException as error:
                if error.status_code not in (404, 422):
                    raise
                context["previous_plan_error"] = error.detail
            else:
                trace = plan.model_dump(mode="json", exclude_unset=True)
                if request.reply_to:
                    trace["reply_to"] = str(request.reply_to)
                with gate():
                    return store().propose(owner, project_id, drawing_id, uuid4(), request.base_revision, request.prompt, None,
                                           trace, candidate.model_dump(mode="json") if candidate else None, result)
        raise HTTPException(422, {"code": "planning_failed", "message": "工程图方案无法执行。",
                                  "reason": context["previous_plan_error"]})

    @api.get("/{drawing_id}/agent/proposals/{proposal_id}")
    def get_proposal(project_id: UUID, drawing_id: UUID, proposal_id: UUID, owner: str = Depends(authenticate)):
        return store().proposal(owner, project_id, drawing_id, proposal_id)

    @api.post("/{drawing_id}/agent/proposals/{proposal_id}/apply", status_code=201)
    def confirm(project_id: UUID, drawing_id: UUID, proposal_id: UUID, request: ConfirmProposal,
                owner: str = Depends(authenticate)):
        proposal = store().proposal(owner, project_id, drawing_id, proposal_id)
        if proposal["document"] is None:
            raise HTTPException(422, "该方案没有待提交的修改。")
        submission = spec.Submission(document=spec.Drawing.model_validate(proposal["document"]),
                                     base_revision=proposal["base_revision"], command_id=request.command_id)
        return apply(owner, project_id, drawing_id, submission, proposal_id)

    if planners is not None:
        def revalidate(owner, project_id, identifier, document):
            return calculate(owner, project_id, identifier, spec.Drawing.model_validate(document))["measurements"]

        def candidate_view(owner, project_id, identifier, document):
            return calculate(owner, project_id, identifier, spec.Drawing.model_validate(document))["sheet"]

        planners["drawing"] = plan_drawing, confirm, None, revalidate, candidate_view
    return api
