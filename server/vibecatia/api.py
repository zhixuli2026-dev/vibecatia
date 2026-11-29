"""HTTP entry points for CAD projects, revisions and geometric exchange."""

import asyncio
import logging
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager, nullcontext
from datetime import date
from functools import partial
from hashlib import sha256
from hmac import compare_digest
from math import isclose
import os
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4, uuid5

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import Field, FiniteFloat, StringConstraints, ValidationError
from redis.exceptions import RedisError

from . import (agent, analysis_api, assembly_agent, assembly_api, change_branches, conversation, document_exports, drafts,
               drawing_agent, drawing_api, drawing_model, engineering_releases, feature_templates, inspection_model, knowledge, model,
               package_api, preview_api, publication_links, release_groups, standard_parts, enterprise_catalog)
from .artifacts import ArtifactStore, MEDIA_TYPES
from .conversation_store import ConversationStore
from .documents import DocumentStore
from .export_queue import signal_export
from .repository import (
    CommandConflict, MissingAsset, MissingDocument, MissingExport, MissingProject, MissingProposal, MissingRevision,
    NavigationConflict, ProjectAccessDenied, Repository, RevisionConflict, StaleSelection,
)
from .settings import Settings
from .source_import import EXTENSIONS, MAX_SOURCE_BYTES, check_source
from .worker import (evaluate, evaluate_difference, evaluate_inspections, evaluate_measurement, evaluate_section, evaluate_surface_continuity,
                     evaluate_short_edges, evaluate_surface_curvature, export_flat_pattern, pick_edge, pick_face, pick_opening_edge, pick_vertex, recognize_step, sketch_with_history)
from . import geometry_sets, opening_conversation

RevisionNumber = Annotated[int, ApiPath(ge=1)]
logger = logging.getLogger(__name__)


class NewExport(model.Record):
    format: model.Format
    command_id: UUID


def describe_intersections(plan_trace, report):
    pairs = (report or {}).get("step_recognition", {}).get("intersections", [])
    if pairs:
        detail = "、".join(" / ".join(pair) for pair in pairs)
        note = f"识别到相交的切除区域（{detail}），请核对重建顺序后确认保存。"
        plan_trace["confirmation_note"] = note
        plan_trace["message"] += " " + note


def public_export(job: dict) -> dict:
    result = {key: job[key] for key in ("id", "revision", "format", "status", "error", "created_at", "updated_at")}
    if job["format"] == "document_export":
        task = job["task_input"]
        result.update(revision=task["revision"], format=task["format"], document_id=task["document_id"], document_kind=task["kind"])
        if task.get("approval"):
            result["approval_id"] = task["approval"]["id"]
    return result


class NewProject(model.Record):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class NewPart(NewProject):
    id: UUID


class MemberChange(model.Record):
    member: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    role: Literal["editor", "viewer"] | None


class Candidate(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    document: model.Document


class ApplyCandidate(Candidate):
    command_id: UUID


class ExtrudeCage(model.Record):
    feature: model.BranchedCage
    quad: Annotated[int, Field(ge=0)]
    distance: Annotated[float, Field(gt=0,allow_inf_nan=False)]
    interface: model.Identifier | None = None


class SolveSketch(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    feature: model.ConstrainedSketch
    parameters: dict[model.Identifier, model.ParameterValue] = Field(default_factory=dict)
    context: agent.Draft | None = None


class EditSketch(SolveSketch):
    operation: model.SketchOperation


class PickFace(model.Record):
    include_curved: bool = False
    point: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    normal: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    source: model.Identifier | None = None


class PickEdge(model.Record):
    point: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    tolerance: Annotated[FiniteFloat, Field(ge=0.01, le=5)] = 1
    source: model.Identifier | None = None


class RestoreRevision(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    command_id: UUID


class NewProposal(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    selected_feature: model.Identifier | None = None
    selected_face: model.PlanarFaceReference | None = None
    selected_edge: model.EdgeReference | None = None
    draft: agent.Draft | None = None
    reply_to: UUID | None = None


class ConfirmProposal(model.Record):
    command_id: UUID


class DesignDelivery(model.Record):
    retry_from: UUID | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        actual = settings or Settings.from_environment()
        app.state.settings = actual
        app.state.artifact_store = ArtifactStore(actual.exports.artifacts) if actual.exports else None
        app.state.import_slots = asyncio.Semaphore(2)
        app.state.repository = Repository(actual.database_url)
        app.state.repository.readiness()
        with ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn")) as workers:
            app.state.workers = workers
            async with conversation.run_planner(ConversationStore(app.state.repository), plan_turn, confirm_group):
                yield

    app = FastAPI(title="VibeCATIA", lifespan=lifespan)
    security = HTTPBearer(auto_error=False)
    document_planners = {}

    def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(security)) -> str:
        if credentials:
            supplied = credentials.credentials.encode()
            for owner, token in app.state.settings.access_tokens.items():
                if compare_digest(supplied, token.encode()):
                    return owner
        raise HTTPException(401, "Access token required", headers={"WWW-Authenticate": "Bearer"})

    def repository() -> Repository:
        return app.state.repository

    def geometry_request(project_id: UUID, document: model.Document, operation, *arguments, additional_sources=()):
        identifiers = document.assets().union(*(item.assets() for item in additional_sources))
        if identifiers:
            artifacts = repository().asset_artifacts(project_id, identifiers)
            store = artifact_store()
            with TemporaryDirectory(prefix="vibecatia-sources-") as directory:
                try:
                    sources = store.materialize_sources(Path(directory), artifacts)
                except (BotoCoreError, ClientError, ValueError) as error:
                    raise HTTPException(503, "无法完整读取几何源文件。") from error
                result = app.state.workers.submit(operation, document, *arguments, assets=sources).result()
        else:
            result = app.state.workers.submit(operation, document, *arguments).result()
        if "error" in result:
            raise HTTPException(422, result["error"])
        return result

    def calculate(project_id: UUID, document: model.Document, path=None, format="step"):
        return geometry_request(project_id, document, evaluate, path, format)["measurements"]

    def resolve_draft_links(owner, project_id, document):
        if not any(publication_links.links(document)):
            return document
        repository().project(owner, project_id)

        def read(identifier, number):
            row = repository().revision(owner, identifier, number)
            return model.Document.model_validate(row["document"]), row["measurements"]

        try:
            return publication_links.bind(project_id, document, read)
        except publication_links.InvalidLink as error:
            raise HTTPException(422, {"feature": error.feature, "message": str(error)}) from error

    def calculate_sketch(owner, project_id, request, operation=None):
        replaced = operation.entity if isinstance(operation, model.SketchProject) else None
        referenced = [item.reference.source for item in request.feature.projections if item.entity != replaced]
        if isinstance(operation, model.SketchProject):
            referenced.append(operation.reference.source)
        if not referenced:
            result = app.state.workers.submit(sketch_with_history, None, request.feature, request.parameters, operation).result()
            if "error" in result:
                raise HTTPException(422, result["error"])
            return result

        context = request.context
        if context is None and request.base_revision:
            row = repository().revision(owner, project_id, request.base_revision)
            context = agent.Draft.model_validate(row["document"])
        prior = []
        for feature in context.features if context else ():
            if feature.id == request.feature.id:
                break
            prior.append(feature)
        ids = {feature.id for feature in prior}
        if not set(referenced) <= ids:
            raise HTTPException(422, {"feature": request.feature.id, "message": "投影边必须来自当前草图之前的特征。"})
        try:
            history = model.Document(features=[*prior, request.feature], outputs=list(dict.fromkeys(referenced)),
                                     parameters=request.parameters, suppressed=[item for item in context.suppressed if item in ids])
        except ValidationError as error:
            raise HTTPException(422, {"feature": request.feature.id, "message": agent._validation_message(error)}) from error
        history = resolve_draft_links(owner, project_id, history)
        prepared = history.features[-1]
        prefix = history.model_copy(update={"features": history.features[:-1]})
        return geometry_request(project_id, prefix, sketch_with_history, prepared, request.parameters, operation)

    def artifact_store() -> ArtifactStore:
        store = app.state.artifact_store
        if store is None:
            raise HTTPException(503, "尚未配置 CAD 文件存储。")
        return store

    @app.exception_handler(MissingProject)
    @app.exception_handler(MissingRevision)
    @app.exception_handler(MissingProposal)
    @app.exception_handler(MissingExport)
    @app.exception_handler(MissingAsset)
    @app.exception_handler(MissingDocument)
    async def missing(request, error):
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @app.exception_handler(ProjectAccessDenied)
    async def denied(request, error):
        return JSONResponse(status_code=403, content={"detail": str(error)})

    @app.exception_handler(RevisionConflict)
    async def stale(request, error):
        detail = {"code": "stale_revision", "current_revision": error.current_revision}
        if error.document_name is not None:
            detail["document_name"] = error.document_name
        if isinstance(error, StaleSelection):
            detail["message"] = error.message
        return JSONResponse(status_code=409, content={"detail": detail})

    @app.exception_handler(CommandConflict)
    async def reused_command(request, error):
        return JSONResponse(status_code=409, content={
            "detail": {"code": "command_conflict", "message": str(error)}
        })

    @app.exception_handler(NavigationConflict)
    async def unavailable_history_step(request, error):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.get("/api/health")
    def health():
        repository().readiness()
        imports = app.state.artifact_store is not None
        return {"status": "ok", "queued_exports": app.state.settings.exports is not None,
                "step_import": imports, "source_formats": list(EXTENSIONS) if imports else []}

    @app.post("/api/projects", status_code=201)
    def create_project(request: NewProject, owner: str = Depends(authenticate)):
        return repository().create_project(uuid4(), owner, request.name)

    @app.get("/api/catalog/standard-parts")
    def standard_catalogue(owner: str = Depends(authenticate)):
        return standard_parts.catalogue()

    @app.post("/api/catalog/standard-parts", status_code=201)
    def standard_part(request: standard_parts.Selection, owner: str = Depends(authenticate)):
        identifier = standard_parts.part_id(owner, request)
        try:
            project = repository().project(owner, identifier)
        except MissingProject:
            name, document = standard_parts.build(request)
            measurements = calculate(identifier, document)
            project = repository().seed_part(identifier, owner, name, uuid4(), document.model_dump(mode="json"), measurements)
        return {**project, "source_revision": 1}

    @app.get("/api/projects")
    def list_projects(owner: str = Depends(authenticate)):
        return repository().list_projects(owner)

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: UUID, owner: str = Depends(authenticate)):
        return repository().project(owner, project_id)

    @app.get("/api/projects/{project_id}/revisions/{revision}/installation-bores")
    def installation_bores(project_id:UUID,revision:RevisionNumber,owner:str=Depends(authenticate)):
        saved=repository().revision(owner,project_id,revision)
        return geometry_request(project_id,model.Document.model_validate(saved["document"]),enterprise_catalog.measure_bores)["bores"]

    @app.post("/api/projects/{project_id}/geometry-sets/preview")
    def preview_geometry_set(project_id: UUID, request: geometry_sets.Preview, owner: str = Depends(authenticate)):
        repository().project(owner, project_id)
        try:
            return geometry_sets.preview(request.document, request.edit)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/projects/{project_id}/parts")
    def project_parts(project_id: UUID, owner: str = Depends(authenticate)):
        return repository().parts(owner, project_id)

    @app.post("/api/projects/{project_id}/parts", status_code=201)
    def create_part(project_id: UUID, request: NewPart, owner: str = Depends(authenticate)):
        return repository().create_part(owner, project_id, request.id, request.name)

    @app.get("/api/projects/{project_id}/part-sources")
    def part_sources(project_id: UUID, owner: str = Depends(authenticate)):
        return repository().parts(owner, project_id, include_external=True)

    @app.get("/api/projects/{project_id}/members")
    def project_members(project_id: UUID, owner: str = Depends(authenticate)):
        return repository().members(owner, project_id)

    @app.post("/api/projects/{project_id}/members")
    def change_project_member(project_id: UUID, request: MemberChange, owner: str = Depends(authenticate)):
        repository().members(owner, project_id)
        if request.role is not None and request.member not in app.state.settings.access_tokens:
            raise HTTPException(422, "该成员身份尚未配置。")
        repository().set_member(owner, project_id, request.member, request.role)
        return repository().members(owner, project_id)

    @app.get("/api/projects/{project_id}/revisions")
    def get_history(project_id: UUID, owner: str = Depends(authenticate)):
        return repository().revisions(owner, project_id)

    @app.get("/api/projects/{project_id}/revisions/{revision}")
    def get_revision(project_id: UUID, revision: RevisionNumber, owner: str = Depends(authenticate)):
        return repository().revision(owner, project_id, revision)

    @app.post("/api/projects/{project_id}/revisions/{revision}/experiments/{identifier}/winner")
    def experiment_winner(project_id: UUID, revision: RevisionNumber, identifier: model.Identifier,
                          owner: str = Depends(authenticate)):
        saved = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(saved["document"])
        try:
            candidate = knowledge.adopt_winner(document, identifier, saved["measurements"].get("experiments", {}))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {"base_revision": revision, "document": candidate.model_dump(mode="json")}

    @app.get("/api/projects/{project_id}/links/impact")
    def link_impact(project_id: UUID, owner: str = Depends(authenticate)):
        return publication_links.impact(project_id, repository().dependency_edges(owner, project_id))

    @app.post("/api/projects/{project_id}/links/status")
    def link_status(project_id: UUID, request: Candidate, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        return publication_links.status(request.document, lambda identifier: repository().project(owner, identifier),
                                        lambda identifier, revision: repository().revision(owner, identifier, revision))

    @app.post("/api/projects/{project_id}/templates/instantiate")
    def instantiate_template(project_id: UUID, request: feature_templates.Instantiate, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        row = repository().revision(owner, request.template_project_id, request.template_revision)
        try:
            candidate = feature_templates.instantiate(model.Document.model_validate(row["document"]), request)
        except ValueError as error:
            raise HTTPException(422, {"feature": request.template, "message": str(error)}) from error
        resolved = resolve_draft_links(owner, project_id, candidate)
        return {"document": resolved.model_dump(mode="json"), "measurements": calculate(project_id, resolved)}

    @app.post("/api/projects/{project_id}/history/{action}", status_code=201)
    def navigate_revision(project_id: UUID, action: Literal["undo", "redo"], request: RestoreRevision,
                          owner: str = Depends(authenticate)):
        return repository().navigate(owner, project_id, request.command_id, request.base_revision, action)

    @app.get("/api/projects/{project_id}/revisions/{revision}/recognition/{source}")
    def recognize_import(project_id: UUID, revision: RevisionNumber, source: model.Identifier, owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        return geometry_request(project_id, document, recognize_step, source)

    @app.post("/api/projects/{project_id}/revisions/{revision}/selection/face")
    def select_face(project_id: UUID, revision: RevisionNumber, request: PickFace,
                    owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = resolve_draft_links(owner, project_id, model.Document.model_validate(source["document"]))
        operation = partial(pick_face, contextual=True, highlight=True) if request.include_curved else pick_face
        return geometry_request(project_id, document, operation, request.point, request.normal, request.source)

    @app.post("/api/projects/{project_id}/revisions/{revision}/selection/edge")
    def select_edge(project_id: UUID, revision: RevisionNumber, request: PickEdge,
                    owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = resolve_draft_links(owner, project_id, model.Document.model_validate(source["document"]))
        return geometry_request(project_id, document, pick_edge, request.point, request.tolerance, request.source)

    @app.post("/api/projects/{project_id}/revisions/{revision}/selection/vertex")
    def select_vertex(project_id: UUID, revision: RevisionNumber, request: PickEdge,
                      owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = resolve_draft_links(owner, project_id, model.Document.model_validate(source["document"]))
        return geometry_request(project_id, document, pick_vertex, request.point, request.tolerance, request.source)

    @app.post("/api/projects/{project_id}/revisions/{revision}/measure")
    def measure_geometry(project_id: UUID, revision: RevisionNumber, request: inspection_model.GeometryMeasurement,
                         owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(source["document"])
        return geometry_request(project_id, document, evaluate_measurement, request)

    @app.post("/api/projects/{project_id}/revisions/{revision}/section")
    def get_section(project_id: UUID, revision: RevisionNumber, request: inspection_model.Section,
                    owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        return geometry_request(project_id, document, evaluate_section, request)

    @app.post("/api/projects/{project_id}/revisions/{revision}/surface-continuity")
    def get_surface_continuity(project_id: UUID, revision: RevisionNumber, request: inspection_model.SurfaceContinuity,
                               owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        result = geometry_request(project_id, document, evaluate_surface_continuity, request)
        repository().save_surface_inspection(owner, project_id, revision, request.model_dump(mode="json"), result)
        return result

    @app.post("/api/projects/{project_id}/revisions/{revision}/short-edges")
    def get_short_edges(project_id: UUID, revision: RevisionNumber, request: inspection_model.ShortEdgeInspection,
                        owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = resolve_draft_links(owner, project_id, model.Document.model_validate(row["document"]))
        return geometry_request(project_id, document, evaluate_short_edges, request)

    @app.get("/api/projects/{project_id}/revisions/{revision}/surface-continuity")
    def saved_surface_continuity(project_id: UUID, revision: RevisionNumber, owner: str = Depends(authenticate)):
        return repository().surface_inspection(owner, project_id, revision)

    @app.post("/api/projects/{project_id}/revisions/{revision}/surface-continuity/mesh")
    def surface_continuity_mesh(project_id: UUID, revision: RevisionNumber, request: inspection_model.SurfaceContinuity,
                                owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        with TemporaryDirectory(prefix="vibecatia-continuity-") as directory:
            output = Path(directory) / "surfaces.glb"
            geometry_request(project_id, document, evaluate_surface_continuity, request, output)
            return Response(output.read_bytes(), media_type=MEDIA_TYPES["glb"])

    @app.post("/api/projects/{project_id}/revisions/{revision}/surface-curvature")
    def surface_curvature(project_id: UUID, revision: RevisionNumber, request: inspection_model.SurfaceCurvature,
                          owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        result = geometry_request(project_id, document, evaluate_surface_curvature, request)
        return {"revision": revision, **result}

    @app.post("/api/projects/{project_id}/revisions/{revision}/surface-curvature/mesh")
    def surface_curvature_mesh(project_id: UUID, revision: RevisionNumber, request: inspection_model.SurfaceCurvature,
                               owner: str = Depends(authenticate)):
        row = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(row["document"])
        with TemporaryDirectory(prefix="vibecatia-curvature-") as directory:
            output = Path(directory) / "surface.glb"
            geometry_request(project_id, document, evaluate_surface_curvature, request, output)
            return Response(output.read_bytes(), media_type=MEDIA_TYPES["glb"])

    def compare_revisions(project_id, owner, revision, reference, output=None):
        selected = repository().revision(owner, project_id, revision)
        previous = repository().revision(owner, project_id, reference)
        candidate = model.Document.model_validate(selected["document"])
        baseline = model.Document.model_validate(previous["document"])
        return geometry_request(project_id, candidate, evaluate_difference, baseline, output, additional_sources=(baseline,))

    @app.post("/api/projects/{project_id}/revisions/{revision}/difference")
    def difference(project_id: UUID, revision: RevisionNumber, request: inspection_model.Comparison,
                   owner: str = Depends(authenticate)):
        return compare_revisions(project_id, owner, revision, request.reference_revision)

    @app.post("/api/projects/{project_id}/revisions/{revision}/difference/mesh")
    def difference_mesh(project_id: UUID, revision: RevisionNumber, request: inspection_model.Comparison,
                        owner: str = Depends(authenticate)):
        with TemporaryDirectory(prefix="vibecatia-difference-") as directory:
            output = Path(directory) / "difference.glb"
            compare_revisions(project_id, owner, revision, request.reference_revision, output)
            return Response(output.read_bytes(), media_type=MEDIA_TYPES["glb"])

    @app.post("/api/projects/{project_id}/assets/{format}", status_code=201)
    async def import_source(project_id: UUID, format: model.SourceFormat, request: Request,
                            filename: Annotated[str, Query(min_length=1, max_length=255)],
                            owner: str = Depends(authenticate)):
        await asyncio.to_thread(repository().project, owner, project_id, write=True)
        store = artifact_store()
        extensions = EXTENSIONS[format]
        if not filename.lower().endswith(extensions) or any(
            char in "/\\" or ord(char) < 32 for char in filename
        ):
            raise HTTPException(422, "请选择有效的 " + " 或 ".join(extensions) + " 文件。")
        length = request.headers.get("content-length")
        limit_message = f"{format.upper()} 文件须小于或等于 25 MiB。"
        if length is not None and length.isdecimal() and int(length) > MAX_SOURCE_BYTES:
            raise HTTPException(413, limit_message)

        async with app.state.import_slots:
            with TemporaryDirectory(prefix="vibecatia-upload-") as directory:
                path = Path(directory) / f"source.{format}"
                digest, size = sha256(), 0
                with path.open("wb") as source:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > MAX_SOURCE_BYTES:
                            raise HTTPException(413, limit_message)
                        digest.update(chunk)
                        source.write(chunk)
                checksum = digest.hexdigest()
                identifier = uuid5(project_id, checksum if format == "step" else f"{format}/{checksum}")
                row = await asyncio.to_thread(repository().asset, owner, project_id, identifier)
                if row is None:
                    try:
                        measurements = await asyncio.to_thread(check_source, path, format)
                    except ValueError as error:
                        raise HTTPException(422, str(error)) from error
                    key = f"projects/{project_id}/sources/{identifier}/original.{format}"
                    try:
                        artifact = await asyncio.to_thread(store.put, key, path, format)
                    except (BotoCoreError, ClientError, ValueError) as error:
                        raise HTTPException(503, f"无法保存 {format.upper()} 源文件。") from error
                    row = await asyncio.to_thread(
                        repository().save_asset, owner, project_id, identifier, filename,
                        {**artifact, "format": format}, measurements,
                    )
        return {key: row[key] for key in ("id", "name", "measurements")}

    @app.post("/api/design/threads/{thread_id}/attachments/{format}", status_code=201)
    async def attach_design_source(thread_id: UUID, format: model.SourceFormat, request: Request,
                                   filename: Annotated[str, Query(min_length=1, max_length=255)], attachment_id: UUID,
                                   owner: str = Depends(authenticate)):
        store = ConversationStore(repository())
        name = Path(filename).stem[:100] or "导入设计"
        scope = await asyncio.to_thread(store.upload_target, owner, thread_id, name)
        source = await import_source(scope, format, request, filename, owner)
        return await asyncio.to_thread(store.attach, owner, thread_id, attachment_id, scope, source["id"], filename, format)

    @app.get("/api/projects/{project_id}/assets/{asset_id}/file")
    def get_source(project_id: UUID, asset_id: UUID, owner: str = Depends(authenticate)):
        row = repository().asset(owner, project_id, asset_id)
        if row is None:
            raise MissingAsset("Geometry source not found in this project")
        return stream_artifact(row["artifact"], row["name"], row["artifact"].get("format", "step"))

    @app.post("/api/projects/{project_id}/sketch/solve")
    def solve_sketch(project_id: UUID, request: SolveSketch, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        return calculate_sketch(owner, project_id, request)

    @app.post("/api/projects/{project_id}/sketch/edit")
    def sketch_edit_action(project_id: UUID, request: EditSketch, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id, write=True)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        return calculate_sketch(owner, project_id, request, request.operation)

    @app.post("/api/projects/{project_id}/cage/extrude")
    def extrude_cage(project_id: UUID, request: ExtrudeCage, owner: str = Depends(authenticate)):
        from .branched_cage import extrude_quad
        repository().project(owner, project_id, write=True)
        try:
            return extrude_quad(request.feature, request.quad, request.distance, request.interface)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/projects/{project_id}/preview/mesh")
    def preview_mesh(project_id: UUID, request: Candidate, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        with TemporaryDirectory(prefix="vibecatia-preview-") as directory:
            path = Path(directory) / "preview.glb"
            calculate(project_id, resolve_draft_links(owner, project_id, request.document), path, "glb")
            return Response(path.read_bytes(), media_type=MEDIA_TYPES["glb"])

    @app.post("/api/projects/{project_id}/preview")
    def preview(project_id: UUID, request: Candidate, owner: str = Depends(authenticate)):
        current = repository().project(owner, project_id)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        measurements = calculate(project_id, resolve_draft_links(owner, project_id, request.document))
        return {"base_revision": request.base_revision, "measurements": measurements}

    def apply(project_id, owner, request, *, proposal_id=None):
        resolved = resolve_draft_links(owner, project_id, request.document)
        document = resolved.model_dump(mode="json")
        prior = repository().check_submission(owner, project_id, request.command_id,
                                              request.base_revision, document, proposal_id)
        if prior is not None:
            return prior
        measurements = calculate(project_id, resolved)
        return repository().commit(owner, project_id, request.command_id,
                                   request.base_revision, document, measurements, proposal_id)

    @app.post("/api/projects/{project_id}/revisions", status_code=201)
    def commit(project_id: UUID, request: ApplyCandidate, owner: str = Depends(authenticate)):
        return apply(project_id, owner, request)

    @app.post("/api/projects/{project_id}/revisions/{revision}/restore", status_code=201)
    def restore(project_id: UUID, revision: RevisionNumber, request: RestoreRevision,
                owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        return apply(project_id, owner, ApplyCandidate(
            document=model.Document.model_validate(source["document"]),
            base_revision=request.base_revision, command_id=request.command_id,
        ))

    @app.post("/api/projects/{project_id}/agent/proposals", status_code=201)
    def propose(project_id: UUID, request: NewProposal, owner: str = Depends(authenticate)):
        return plan_part(project_id, request, owner)

    def plan_part(project_id, request, owner, *, context=None, prepared=None, gate=nullcontext, expected_size=None):
        current = repository().project(owner, project_id, write=True)["current_revision"]
        if current != request.base_revision:
            raise RevisionConflict(current)
        service = app.state.settings.model_service
        if service is None:
            raise HTTPException(503, {"code": "model_unavailable", "message": "尚未配置模型服务。"})
        draft = request.draft
        if draft is None:
            previous = repository().revision(owner, project_id, current) if current else None
            draft = agent.Draft.model_validate(previous["document"]) if previous else agent.Draft()
        known = {feature.id for feature in draft.features}
        sources = {item.source for item in (request.selected_face, request.selected_edge) if item is not None}
        if request.selected_feature is not None:
            sources.add(request.selected_feature)
        if sources - known:
            raise HTTPException(422, {"code": "unknown_selection", "message": "选中的特征不在当前草稿中。"})

        clarification = None
        if request.reply_to is not None:
            prior = repository().proposal(owner, project_id, request.reply_to)
            if prior["base_revision"] != current or prior["plan"]["action"] != "clarify":
                raise HTTPException(409, "请在当前修订上重新提出需求。")
            clarification = {"request": prior["prompt"], "question": prior["plan"]["message"]}

        feedback = None
        rejected_command = None
        for attempt in range(3):
            plan = None
            try:
                if attempt == 0 and prepared is not None:
                    plan = prepared
                else:
                    extra = {"conversation": context} if context is not None else {}
                    correction = {"diagnostic": feedback, "rejected_command": rejected_command} if rejected_command else feedback
                    plan = service.generate(draft, request.prompt, request.selected_feature, correction, clarification,
                                            selected_face=request.selected_face, selected_edge=request.selected_edge,
                                            part_only=True, **extra)
                if context and context.get("group_part_request"):
                    agent.check_group_part_finishes(plan, context)
                if plan.action == "compare":
                    candidates = []
                    for option in plan.alternatives:
                        alternative = agent.Plan(action="change", message=option.label, commands=option.commands,
                                                 inspections=option.inspections)
                        alternative = agent.bind_picked_hole_support(alternative, request.selected_face, request.prompt)
                        alternative = agent.bind_repaired_output(alternative, request.prompt)
                        candidate, result = validate_plan(owner, project_id, draft, alternative, request=request)
                        if any(candidate == prior[2] for prior in candidates):
                            raise agent.InvalidPlan("备选方案应产生不同的模型。")
                        candidates.append((uuid4(), alternative.model_dump(mode="json"), candidate, result))
                    document, measurements = None, None
                else:
                    candidates = []
                    plan = agent.bind_picked_hole_support(plan, request.selected_face, request.prompt)
                    plan = agent.bind_opening_inspection(draft, plan, request.prompt, request.selected_feature)
                    plan = agent.bind_repaired_output(plan, request.prompt)
                    if context is not None and plan.action == "change":
                        requested = document_exports.part_formats_after_save(request.prompt)
                        if requested:
                            plan = plan.model_copy(update={
                                "delivery_formats": list(dict.fromkeys([*plan.delivery_formats, *requested])),
                            })
                    document, measurements = validate_plan(owner, project_id, draft, plan, expected_size, request=request)
                    plan = agent.describe_openings(plan, measurements, request.prompt)
            except agent.ModelUnavailable as error:
                raise HTTPException(503, {"code": "model_unavailable", "message": str(error)}) from error
            except agent.InvalidPlan as error:
                feedback = str(error)
                rejected_command = None
            except HTTPException as error:
                if error.status_code != 422:
                    raise
                feedback = error.detail
                failing = feedback.get("feature") if isinstance(feedback, dict) else None
                rejected_command = next((cmd.model_dump(mode="json") for cmd in (plan.commands if plan else ())
                                         if failing and getattr(getattr(cmd, "feature", None), "id", None) == failing), None)
            else:
                trace = plan.model_dump(mode="json")
                describe_intersections(trace, measurements)
                proposal_id = uuid4()
                if request.selected_face is not None:
                    trace["selected_face"] = request.selected_face.model_dump(mode="json")
                if request.selected_edge is not None:
                    trace["selected_edge"] = request.selected_edge.model_dump(mode="json")
                if request.reply_to is not None:
                    trace["reply_to"] = str(request.reply_to)
                if candidates:
                    trace["alternatives"] = []
                    for identifier, option, _, result in candidates:
                        describe_intersections(option, result)
                        option.update(variant_of=str(proposal_id))
                        for key in ("selected_face", "selected_edge"):
                            if key in trace:
                                option[key] = trace[key]
                        summary = {key: result[key] for key in ("size", "solid_count", "volume", "geometric_checks") if key in result}
                        trace["alternatives"].append({"id": str(identifier), "label": option["message"], "measurements": summary})
                with gate():
                    return repository().save_proposal(
                        owner, project_id, proposal_id, current, request.prompt, request.selected_feature,
                        trace, document, measurements, alternatives=candidates,
                    )
            if attempt == 2:
                raise HTTPException(422, {
                    "code": "agent_plan_failed",
                    "message": "模型方案未通过几何或命令校验。",
                    "diagnostic": feedback,
                })

    @app.get("/api/projects/{project_id}/agent/proposals/{proposal_id}")
    def get_proposal(project_id: UUID, proposal_id: UUID, owner: str = Depends(authenticate)):
        return repository().proposal(owner, project_id, proposal_id)

    @app.post("/api/projects/{project_id}/agent/proposals/{proposal_id}/apply", status_code=201)
    def apply_proposal(project_id: UUID, proposal_id: UUID, request: ConfirmProposal,
                       owner: str = Depends(authenticate)):
        existing = repository().proposal(owner, project_id, proposal_id)
        if existing["document"] is None:
            raise HTTPException(422, "该方案没有待提交的修改。")
        return apply(project_id, owner, ApplyCandidate(
            document=model.Document.model_validate(existing["document"]),
            base_revision=existing["base_revision"],
            command_id=request.command_id,
        ), proposal_id=proposal_id)

    def whole_document_formats(kind, formats, measurements, document=None):
        if kind != "part" or "dxf" not in formats:
            return list(dict.fromkeys(formats))
        measured = measurements or {}
        if not drawing_model.flat_profiles(measured.get("sheet_metal", {}), measured.get("coupled_blends", {}),
                                           measured.get("developed_faces")):
            skipped = [f.id for f in document.features if isinstance(f, model.CircularFlange) and
                       f.id in document.outputs and f.omit_stock_estimate] if document else []
            if skipped:
                raise agent.InvalidPlan("翻边 " + "、".join(skipped) + " 已关闭毛坯估算。成形 STEP 与下料 DXF "
                                        "可以同时交付。需要二者时使用 unfolded=false 并启用毛坯估算 "
                                        "(omit_stock_estimate=false)。")
            raise agent.InvalidPlan("这个零件修订没有可交付的下料轮廓。请生成钣金或可展面展开，工程图 DXF 则应交付图纸修订。")
        # Flat DXFs are feature-scoped. Each pattern has its own revision-pinned download.
        return list(dict.fromkeys(f for f in formats if f != "dxf"))

    def validate_plan(owner, project_id: UUID, draft: agent.Draft, plan: agent.Plan, expected_size=None, *, request=None):
        def measured(document):
            if plan.inspections:
                result = geometry_request(project_id, document, evaluate_inspections, plan.inspections)
            else:
                result = calculate(project_id, document)
            if plan.surface_checks:
                result["surface_checks"] = [
                    {"first": check.first, "second": check.second,
                     **geometry_request(project_id, document, evaluate_surface_continuity, check)}
                    for check in plan.surface_checks
                ]
            whole_document_formats("part", plan.delivery_formats, result, document)
            if "stl" in plan.delivery_formats and not result["solid_count"]:
                raise agent.InvalidPlan("STL 交付需要实体。可以使用 STEP 或 IGES 交付线框和曲面。")
            return result

        recovery = next((item for item in plan.commands if isinstance(item, agent.RecognizeStepCuts)), None)
        recognition = None
        if recovery:
            if plan.action != "change" or len(plan.commands) != 1:
                raise agent.InvalidPlan("请在一个识别命令中提交本轮切除尺寸。")
            if not any(feature.id == recovery.source and feature.kind == "step_import" for feature in draft.features):
                raise agent.InvalidPlan("请从当前模型树选择 STEP 导入实体。")
            saved = model.Document.model_validate(draft.model_dump())
            recognized = geometry_request(project_id, saved, recognize_step, recovery.source)
            candidate = agent.edit_recognized_cuts(recognized, recovery.edits)
            recognition = {key: recognized[key] for key in ("candidates", "intersections", "difference_mm3")}
        else:
            reports = None
            if any(isinstance(command, agent.AdoptExperimentWinner) for command in plan.commands):
                reports = calculate(project_id, model.Document.model_validate(draft.model_dump())).get("experiments", {})
            candidate = agent.apply_plan(draft, plan, reports)
        if candidate is not None:
            if request is not None:
                agent.check_requested_outputs(draft, candidate, request.prompt)
                agent.check_selected_hole_constraints(draft, candidate, request.selected_feature, request.prompt)
            candidate = resolve_draft_links(owner, project_id, candidate)
            report = measured(candidate)
            if recognition is not None:
                report["step_recognition"] = recognition
            expected = expected_size or plan.expected_size_mm
            if expected and any(not isclose(value, target, abs_tol=1e-5, rel_tol=1e-8)
                                for value, target in zip(report["size"], expected, strict=True)):
                raise agent.InvalidPlan(f"要求成品外形 {expected} mm，几何内核实测 {tuple(report['size'])} mm。"
                                        "请核对三个轴的尺寸以及拉伸距离和双向选项。")
            return candidate.model_dump(mode="json"), report
        if plan.action in ("inspect", "deliver"):
            try:
                current = model.Document.model_validate(draft.model_dump())
            except ValueError as error:
                raise agent.InvalidPlan("需要先生成可检查或可交付的几何。") from error
            return None, measured(resolve_draft_links(owner, project_id, current))
        return None, None

    def snapshot_part(owner, project_id, part):
        source = repository().project(owner, part.project_id)
        if (source["parent_project_id"] or source["id"]) != project_id and source["id"] != project_id:
            raise HTTPException(422, "选区不属于当前设计任务的项目。")
        row = repository().revision(owner, part.project_id, part.revision)
        document = resolve_draft_links(owner, part.project_id, model.Document.model_validate(row["document"]))
        active = {item.id for item in document.features} - set(document.suppressed)
        selections = []
        for item in part.selections:
            if item.source is not None and item.source not in active:
                raise HTTPException(422, "选中的特征在指定修订中已失效，请重新选择。")
            if item.kind == "feature":
                reference = {"source": item.source}
            elif item.kind == "cage_edge":
                cage = next((f for f in document.features if f.id == item.source),None)
                edge = tuple(sorted(item.vertices))
                if not isinstance(cage,model.BranchedCage) or edge not in cage.edges():
                    raise HTTPException(422,"所选控制棱在该零件修订中无效，请重选。")
                endpoints = [cage.vertices[i] for i in edge]
                reference = {"source":cage.id,"vertices":edge,"endpoints_mm":endpoints,
                             "point_mm":[(a+b)/2 for a,b in zip(*endpoints,strict=True)]}
            elif item.kind == "face":
                hit = geometry_request(part.project_id, document, pick_face, item.point, item.normal, item.source, True)
                reference = {key: value for key, value in hit.items() if key not in ("vertices", "triangles")}
                reference.setdefault("point_mm", item.point)
            elif item.kind == "edge":
                if item.opening_edge:
                    hit = geometry_request(part.project_id, document, pick_opening_edge, item.opening_edge, item.point, item.tolerance)
                else:
                    hit = geometry_request(part.project_id, document, pick_edge, item.point, item.tolerance, item.source)
                reference = {"reference": hit["reference"], "point_mm": item.point, "point_on_edge": hit["point_on_edge"]}
            else:
                hit = geometry_request(part.project_id, document, pick_vertex, item.point, item.tolerance, item.source)
                reference = {"source": hit["source"], "coordinates": hit["coordinates"]}
            selections.append({"kind": item.kind, **reference})
        return {"part": {"project_id": str(part.project_id), "revision": part.revision, "selections": selections,
                         "picks": [p.model_dump(mode="json", exclude_none=True) for p in part.selections]}}

    def snapshot_assembly(owner, project_id, selection):
        if project_id is None:
            raise HTTPException(422, "请先将对话关联到装配所在项目。")
        root = repository().project(owner, project_id)
        scope = root["parent_project_id"] or root["id"]
        stored = DocumentStore(repository(), "assembly").revision(owner, scope, selection.id, selection.revision)
        top_level = {item["id"]: item for item in stored["document"]["instances"]}
        resolved = []
        occurrences = None
        cache = {}
        for item in selection.selections:
            if item.source is not None and item.source not in top_level:
                raise HTTPException(422, "装配修订中找不到选中的组件。")
            if item.kind == "component":
                if item.path:
                    if item.path[0] != item.source:
                        raise HTTPException(422, "组件与实例路径不一致，请重选。")
                    if occurrences is None:
                        _, _, locate, _, _ = document_planners["assembly"]
                        occurrences = locate(owner, scope, selection.id, selection.revision)
                    leaf = occurrences.get(item.path)
                    if leaf is None:
                        raise HTTPException(422, "所选叶实例路径在当前装配修订中无效，请重选。")
                    names, source, pose = leaf
                    resolved.append({"kind": item.kind, "source": item.source, "path": item.path, "names": names,
                                     "document": source.model_dump(mode="json"), "translation_mm": pose.translation.tolist()})
                    continue
                instance = top_level[item.source]
                resolved.append({"kind": item.kind, "source": item.source, "path": [item.source],
                                 "name": instance["name"], "document": instance["source"]})
                continue
            if stored["measurements"].get("drilling"):
                document = assembly_api.spec.Assembly.model_validate(stored["document"])
                resolved.append(document_planners["assembly_selection"](owner, scope, selection.id, document, pair=item))
                continue
            if occurrences is None:
                _, _, locate, _, _ = document_planners["assembly"]
                occurrences = locate(owner, scope, selection.id, selection.revision)
            matches = []
            for path, (names, source, pose) in occurrences.items():
                if item.source is not None and path[0] != item.source:
                    continue
                if source not in cache:
                    cache[source] = repository().revision(owner, source.project_id, source.revision)
                row = cache[source]
                inverse = pose.rotation.inv()
                point = inverse.apply([value - axis for value, axis in zip(item.point, pose.translation)]).tolist()
                measured = row["measurements"]
                radius = 0.35 if item.kind == "face" else item.tolerance
                if any(value < low - radius or value > high + radius
                       for value, low, high in zip(point, measured["minimum"], measured["maximum"])):
                    continue
                document = resolve_draft_links(owner, source.project_id, model.Document.model_validate(row["document"]))
                try:
                    if item.kind == "face":
                        hit = geometry_request(source.project_id, document, pick_face, point, inverse.apply(item.normal).tolist(), None, True)
                    elif item.kind == "edge":
                        hit = geometry_request(source.project_id, document, pick_edge, point, item.tolerance)
                    else:
                        hit = geometry_request(source.project_id, document, pick_vertex, point, item.tolerance)
                except HTTPException as error:
                    if error.status_code != 422:
                        raise
                    continue
                matches.append({"kind": item.kind, "path": path, "names": names, "point_mm": item.point,
                                "document": source.model_dump(mode="json"),
                                **{key: hit[key] for key in ("reference", "source", "coordinates", "surface") if key in hit}})
            if len(matches) != 1:
                issue = "有多处几何匹配，请隔离组件或更换点击位置。" if matches else "该处未找到可引用的几何，请重选。"
                raise HTTPException(422, issue)
            resolved.append(matches[0])
        context = {"id": str(selection.id), "revision": selection.revision, "selections": resolved,
                   "picks": [p.model_dump(mode="json", exclude_none=True) for p in selection.selections]}
        if drilling := stored["measurements"].get("drilling"):
            context["drilling"] = drilling
        if marks := stored["document"].get("manufacturing_marks"):
            context["manufacturing_marks"] = marks
        if diagrams := stored["document"].get("schematics"):
            context["schematics"] = diagrams
        if scenes := stored["document"].get("render_scenes"):
            context["render_scenes"] = scenes
        if paths := stored["document"].get("service_paths"):
            context["service_paths"] = paths
        if releases := stored["document"].get("supplier_releases"):
            context["supplier_releases"] = releases
        if studies := stored["document"].get("reach_studies"):
            context["reach_studies"] = studies
            context["reach_results"] = reach_summary(stored["measurements"])
        boards = {item["id"]: item["formboard"] for item in stored["document"].get("harness_circuits", [])
                  if item.get("formboard")}
        if boards:
            context["formboards"] = boards
        return {"assembly": context}

    def reach_summary(measured):
        return {key: {name: {"status": op["status"], "visible":op["sight"]["visible"],
                             "first_collision":(op.get("first_collision") or {}).get("instance"),
                             "first_obstruction":(op["sight"].get("first_obstruction") or {}).get("instance")}
                      for name,op in report["operators"].items()}
                for key,report in measured.get("reach_studies",{}).items()}

    def snapshot_references(owner, project_id, documents, edit_target, *, current_only=True):
        if project_id is None:
            raise HTTPException(422, "请先在工程中选择要引用的文档。")
        repo = repository()
        scope = repo.project(owner, project_id)
        root = scope["parent_project_id"] or scope["id"]
        result = {"references": []}
        for kind, item in documents:
            identifier = item.project_id if kind == "part" else item.id
            if kind == "part":
                row = repo.project(owner, identifier)
                if (row["parent_project_id"] or row["id"]) != root:
                    raise HTTPException(422, "选区不属于当前设计任务的项目。")
            else:
                store = DocumentStore(repo, kind)
                row = store.get(owner, root, identifier)
            if current_only and row["current_revision"] != item.revision:
                raise StaleSelection(row["current_revision"], row["name"])
            if kind == "part":
                selected = snapshot_part(owner, root, item)["part"]
            elif kind == "assembly":
                selected = snapshot_assembly(owner, root, item)["assembly"]
            else:
                saved = store.revision(owner, root, identifier, item.revision)
                document, measured = saved["document"], saved["measurements"]
                pages = [document, *document.get("additional_pages", [])]
                reports = [measured, *measured.get("additional_pages", [])]
                selections = []
                for pick in item.selections:
                    page = pick.page - 1
                    marks = pages[page].get("annotations", []) if page < len(pages) else []
                    mark = next((m for m in marks if m["id"] == pick.annotation and m["kind"] == "dimension"), None)
                    report = next((r for r in reports[page].get("annotations", []) if r["id"] == pick.annotation), None) if page < len(reports) else None
                    if mark is None or report is None:
                        raise HTTPException(422, f"第 {pick.page} 页的尺寸 {pick.annotation} 已失效，请重新选择。")
                    selections.append({**pick.model_dump(mode="json"), "view": mark["view"], "measure": mark["measure"],
                                       "definition": mark, "measured": report})
                selected = {"id": str(identifier), "revision": item.revision, "source": document["source"], "selections": selections}
            result["references"].append({**selected, "kind": kind, "id": str(identifier), "name": row["name"],
                                         **({"current_revision": row["current_revision"]} if not current_only else {}),
                                         "picks": [pick.model_dump(mode="json", exclude_none=True) for pick in item.selections]})
            if kind not in result or (edit_target and edit_target.id == identifier and edit_target.kind == kind):
                result[kind] = selected
        if edit_target:
            result["edit_target"] = edit_target.model_dump(mode="json")
        return result

    def repair_references(owner, project_id, ref):
        from .reference_repair import repair_document
        from .worker import transfer_reference_picks

        repo = repository()
        project = repo.project(owner, project_id)
        root = project["parent_project_id"] or project["id"]
        identifier = ref.project_id if ref.kind == "part" else ref.id
        store = DocumentStore(repo, ref.kind) if ref.kind != "part" else None
        if store:
            head = store.get(owner, root, identifier)
        else:
            head = repo.project(owner, identifier)
            if (head["parent_project_id"] or head["id"]) != root:
                raise HTTPException(422, "选区不属于当前设计任务的项目。")
        def part_transfer(part_id, old_number, number, picks):
            docs = [resolve_draft_links(owner, part_id, model.Document.model_validate(repo.revision(owner, part_id, n)["document"]))
                    for n in (old_number, number)]
            return geometry_request(part_id, docs[1], transfer_reference_picks, docs[0], picks, additional_sources=docs[:1])["items"]

        def snapshot(item):
            return snapshot_references(owner, root, [(item.kind, item)], None, current_only=False)["references"][0]

        def occurrences(number):
            locate = document_planners["assembly"][2]
            return locate(owner, root, identifier, number)

        return repair_document(ref, head, part_transfer, snapshot, occurrences,
                               lambda n: store.revision(owner, root, identifier, n)["document"])

    def proposal_result(proposal, destination):
        plan = proposal["plan"]
        measured = proposal["measurements"]
        if destination["kind"] == "assembly" and measured and "measurements" in measured:
            measured = measured["measurements"]
        candidates = []
        if plan["action"] == "change":
            candidates = [{"id": str(proposal["id"]), "label": "当前方案", "measurements": measured,
                           "destination": destination}]
        if plan["action"] == "compare":
            candidates = [{**option, "destination": destination} for option in plan["alternatives"]]
        formats = plan.get("delivery_formats", []) or ([plan["format"]] if plan.get("format") else [])
        geometry_moves = [cmd for cmd in plan.get("commands", ()) if cmd.get("kind") == "move_geometry_member"]
        cage_edits = [cmd for cmd in plan.get("commands", ()) if cmd.get("kind") in
                      {"set_cage_crease", "move_cage_vertex", "extrude_cage_quad"}]
        return {
            "action": plan["action"], "message": plan["message"], "base_revision": proposal["base_revision"],
            "measurements": measured, "candidates": candidates, "destination": destination,
            "formats": whole_document_formats(destination["kind"], formats, measured), "basis": plan.get("basis", []),
            **({"geometry_moves": geometry_moves} if geometry_moves else {}),
            **({"cage_edits": cage_edits} if cage_edits else {}),
            **({"confirmation_note": plan["confirmation_note"]} if plan.get("confirmation_note") else {}),
        }

    def plan_document(turn, project_id, target, context, *, coordinated=False, saved_motion=None):
        owner = turn["owner"]
        reference = next((ref for ref in context.get("references", ())
                          if ref["kind"] == target.kind and ref["id"] == str(target.id)), None)
        if reference:
            context = {**context, "focused_" + target.kind: reference}
        inactive_id = uuid5(turn["id"], f"{target.kind}/{target.name}")
        library = []
        def gate():
            return ConversationStore(repository()).active_lease(turn)
        if target.kind == "part":
            if target.id:
                row = repository().project(owner, target.id, write=True)
                if (row["parent_project_id"] or row["id"]) != project_id:
                    raise agent.InvalidPlan("所选零件不属于当前项目。")
            else:
                row = repository().create_part(owner, project_id, inactive_id, target.name)
            planning_context = {key: value for key, value in context.items() if key != "catalog"}
            planning_context["focused_part"] = {"id": str(row["id"]), "name": row["name"], "revision": row["current_revision"]}
            if target.expected_size_mm:
                planning_context["expected_size_mm"] = target.expected_size_mm
                if coordinated and not target.id:
                    planning_context["group_part_request"] = turn["prompt"]
            selected = reference["selections"] if reference else []
            proposal = plan_part(row["id"], NewProposal(base_revision=row["current_revision"], prompt=target.instruction,
                                 selected_feature=next((r["source"] for r in selected if r["kind"] == "feature"), None),
                                 selected_face=next((r["reference"] for r in selected if r["kind"] == "face" and "reference" in r), None),
                                 selected_edge=next((r["reference"] for r in selected if r["kind"] == "edge"), None)),
                                 owner, context=planning_context, gate=gate, expected_size=target.expected_size_mm)
        else:
            documents = DocumentStore(repository(), target.kind)
            row = documents.get(owner, project_id, target.id) if target.id else (
                documents.ensure(owner, project_id, inactive_id, target.name))
            query = assembly_agent.Request if target.kind == "assembly" else drawing_agent.Request
            planner, _, _, _, _ = document_planners[target.kind]
            standard_selections = (standard_parts.mentioned(turn["prompt"]) or target.standard_parts) if target.kind == "assembly" else []
            for selection in standard_selections[:8]:
                part = standard_part(selection, owner)
                library.append({"id": str(part["id"]), "name": part["name"], "revision": part["source_revision"],
                                "specification": selection.model_dump(mode="json"),
                                "source": {"kind": "part", "project_id": str(part["id"]), "revision": part["source_revision"]}})
            for choice in target.catalog_parts:
                install=enterprise_catalog.Choose(**choice.model_dump(exclude={"catalog","edition"}),target_project=project_id)
                part=enterprise_catalog.materialize(repository(),calculate,owner,project_id,choice.catalog,choice.edition,install)
                library.append({"id":str(part["id"]),"name":part["name"],"revision":part["source_revision"],
                                "specification":{**part["catalog_origin"],"grip_mm":choice.grip_mm,"bore_mm":choice.bore_mm},
                                "source":{"kind":"part","project_id":str(part["id"]),"revision":part["source_revision"]}})
            fields = {}
            snapshot = reference if reference and target.kind == "assembly" else turn["context"].get("assembly")
            if target.kind == "assembly" and snapshot and str(row["id"]) == snapshot["id"]:
                if row["current_revision"] != snapshot["revision"]:
                    raise RevisionConflict(row["current_revision"])
                if snapshot["selections"]:
                    fields["selected_instance"] = snapshot["selections"][0]["path"][0]
            specialist_context = {key: value for key, value in context.items() if key not in ("catalog", "standard_parts")}
            specialist_context["destination"] = {"kind": target.kind, "id": str(row["id"]),
                                                "name": row["name"], "revision": row["current_revision"]}
            specialist_context["selected_standard_sources"] = library
            specialist_context[f"{target.kind}_request"] = target.instruction if coordinated and target.kind == "drawing" else turn["prompt"]
            options = {}
            if target.kind == "assembly" and not row["current_revision"]:
                requirements = target.instruction if coordinated else turn["prompt"]
                options["required_ids"] = assembly_agent.requested_instance_ids(requirements)
            if saved_motion is not None:
                options["saved_motion"] = saved_motion
            proposal = planner(project_id, row["id"], query(base_revision=row["current_revision"], prompt=target.instruction, **fields),
                               owner, conversation=specialist_context, gate=gate, **options)
        result = proposal_result(proposal, {"kind": target.kind, "id": str(row["id"]), "name": row["name"]})
        if library:
            result["standard_sources"] = library
        return result

    def describe_release(owner, project_id, selection, message=None, basis=None):
        try:
            released = document_exports.pin_release(repository(), owner, project_id, selection)
            document_exports.inputs(repository(), owner, project_id, released)
        except ValueError as error:
            raise agent.InvalidPlan(str(error)) from error
        row = DocumentStore(repository(), "drawing").get(owner, project_id, released.document_id)
        return {"action": "release", "message": message or "交付已固定以下装配与图纸修订。",
                "base_revision": released.revision,
                "destination": {"kind": "drawing", "id": str(released.document_id), "name": row["name"]},
                "formats": ["zip"], "release": released.model_dump(mode="json"), "basis": basis or []}

    def describe_picked_surface(prompt, snapshot):
        selected = snapshot.get("selections", [])
        if len(selected) != 1 or not selected[0].get("surface"):
            return None
        if not (any(word in prompt for word in ("只回答", "仅查询", "只读")) and
                any(word in prompt for word in ("面积", "面型", "面类型"))):
            return None
        surface = selected[0]["surface"]
        kind = {"cylinder": "圆柱面", "cone": "圆锥面", "sphere": "球面", "torus": "环面", "bspline": "B 样条曲面",
                "bezier": "Bézier 曲面", "revolution": "旋转面", "extrusion": "拉伸面", "offset": "偏置面",
                "other": "其他曲面"}.get(surface["type"], surface["type"])
        return {"action": "inspect", "base_revision": snapshot["revision"],
                "message": f"选中的是{kind}，内核实测面积为 {surface['area_mm2']:,.4f} mm²。"}

    def tooling_summary(measured):
        return {key: {"status":details["status"], "issues":details["issues"][:12],
                      "ejectors":list(details["ejectors"]), "circuits":list(details["circuits"]),
                      "min_opened_cavity_gap_mm":details["min_opened_cavity_gap_mm"]}
                for key, mold in measured.get("molds", {}).items() if (details := mold.get("equipment"))}

    def ply_summary(measured):
        return {key: {"tool":details["registration"]["tool"],
                      "targets":details["registration"]["targets"],
                      "plies":[{k:p[k] for k in ("sequence","zone","id","source_ply","angle_deg")} for p in details["pieces"]]}
                for key, skin in measured.get("laminates", {}).items() if (details := skin.get("placement"))}

    def turning_summary(measured):
        return {key: {"verified": item["verified"], "chuck_gap_mm": value["chuck_gap_mm"],
                      "cut_length_mm": value["cut_length_mm"], "issues": item["issues"][:8], "turrets": value["turrets"]}
                for key,item in measured.get("machining",{}).items() if (value:=item.get("turning"))}

    def plan_turn(turn):
        service = app.state.settings.model_service
        store = ConversationStore(repository())
        messages = store.history(turn)
        history = []
        for item in messages:
            result = item["result"] or {}
            verified = result.get("measurements") or {}
            motion = verified.get("motion") or {}
            entry = {"prompt": item["prompt"], "selection": item["context"], "state": item["state"], "action": result.get("action"),
                     "assistant": result.get("message"), "document": result.get("destination"),
                     "confirmed_revision": (result.get("commit") or {}).get("revision")}
            if result.get("action") == "inspect" and (openings := opening_conversation.facts(result)):
                entry["checked_revision"] = result.get("base_revision")
                entry["shell_openings"] = openings
            if entry["confirmed_revision"] and result.get("geometry_moves"):
                entry["geometry_moves"] = result["geometry_moves"]
            if entry["confirmed_revision"] and result.get("cage_edits"):
                entry["cage_edits"] = result["cage_edits"]
            if run_id := result.get("analysis_run"):
                run = analysis_api.public_run(repository().export_job(turn["owner"], UUID(result["destination"]["id"]),
                                                                      UUID(run_id), analysis=True))
                entry["analysis_run"] = {k: run[k] for k in ("analysis", "status", "error")}
                if summary := run["measurements"]:
                    entry["analysis_run"].update({k: summary[k] for k in ("modes", "resonances", "deck_sha256")})
            if motion:
                entry["checked_revision"] = result.get("base_revision")
                keys = ("axis", "unit", "moving_path", "obstacle_path", "first_collision", "minimum")
                entry["motion"] = {key: motion[key] for key in keys if key in motion}
            if mechanism := verified.get("mechanism"):
                entry["checked_revision"] = result.get("base_revision")
                entry["mechanism"] = {key: mechanism[key] for key in ("status", "evaluated_poses", "collision", "minimum_sample")}
                if mechanism.get("method") == "transmission":
                    entry["mechanism"]["end_positions"] = mechanism["samples"][-1]["joint_values"]
                    entry["mechanism"]["joint_units"] = mechanism["joint_units"]
            if paths := verified.get("service_paths"):
                entry["service_paths"] = {key: {field: report[field] for field in
                    ("status", "interfering_steps", "minimum_gap_mm", "first_impact", "gap_lower_bound_mm")
                    if field in report} for key, report in paths.items()}
            if reach := reach_summary(verified):
                entry["reach_studies"] = reach
            if tooling := tooling_summary(verified):
                entry["mold_equipment"] = tooling
            if placement := ply_summary(verified):
                entry["ply_placement"] = placement
            if lathes := turning_summary(verified):
                entry["turning"] = lathes
            if circuit_boards := {key:{"status":board["status"],"issues":board["issues"][:12]}
                                  for key,c in verified.get("harness_circuits",{}).items() if (board:=c.get("formboard"))}:
                entry["formboards"] = circuit_boards
            if contact := verified.get("contact"):
                entry["checked_revision"] = result.get("base_revision")
                entry["contact"] = contact
            history.append(entry)
        snapshot = turn["context"].get("part") or {}
        selections = snapshot.get("selections", [])
        context = {"history": history, "selected": selections, "selected_part_id": snapshot.get("project_id"),
                   "catalog": [], "standard_parts": standard_parts.catalogue(),
                   "focused_assembly": turn["context"].get("assembly")}
        if len(selections) == 1 and len(picks := snapshot.get("picks", [])) == 1 and picks[0].get("opening_edge"):
            context["selected_opening"] = True
        if references := turn["context"].get("references"):
            context.update(references=references, focused_drawing=turn["context"].get("drawing"), edit_target=turn["context"].get("edit_target"))
        owner = turn["owner"]
        project_id = turn["project_id"]
        feature = next((item["source"] for item in selections if item["kind"] in ("feature","cage_edge")), None)
        face = next((item["reference"] for item in selections if item["kind"] == "face" and "reference" in item), None)
        edge = next((item["reference"] for item in selections if item["kind"] == "edge"), None)
        focused = None
        revision = 0
        draft = agent.Draft()
        if project_id:
            root = repository().project(owner, project_id, write=True)
            project_id = root["parent_project_id"] or root["id"]
            focused = repository().project(owner, UUID(snapshot["project_id"])) if snapshot else root
            revision = snapshot.get("revision", focused["current_revision"])
            if revision != focused["current_revision"]:
                if references:
                    raise StaleSelection(focused["current_revision"], focused["name"])
                raise RevisionConflict(focused["current_revision"])
            has_part_focus = bool(snapshot) or not (context.get("focused_assembly") or context.get("focused_drawing"))
            if has_part_focus:
                context["focused_part"] = {"id": str(focused["id"]), "name": focused["name"], "revision": revision}
            if has_part_focus and revision:
                document = repository().revision(owner, focused["id"], revision)
                draft = agent.Draft.model_validate(document["document"])
                measured = document["measurements"] or {}
                if tool_reports := tooling_summary(measured):
                    context["focused_part"]["mold_equipment"] = tool_reports
                if placement := ply_summary(measured):
                    context["focused_part"]["ply_placement"] = placement
                if lathes := turning_summary(measured):
                    context["focused_part"]["turning"] = lathes
                if studies := measured.get("experiments"):
                    context["focused_part"]["experiments"] = studies
                if clouds := measured.get("point_clouds"):
                    context["focused_part"]["point_clouds"] = clouds
                if patches := measured.get("scan_patches"):
                    context["focused_part"]["scan_patches"] = {
                        key: {**patch, "worst": patch["worst"][:1]} for key, patch in patches.items()
                    }
                if surfaces := measured.get("scan_surfaces"):
                    selected_sources = {item.get("source") for item in selections}
                    keys = [key for key in surfaces if key in selected_sources]
                    if not keys and len(surfaces) == 1:
                        keys = list(surfaces)
                    context["focused_part"]["scan_surfaces"] = {
                        key: {**surfaces[key], "worst": surfaces[key]["worst"][:1]} for key in keys
                    }
            if enterprise := enterprise_catalog.planning_catalog(repository(),turn["owner"],project_id):
                context["enterprise_catalogs"] = enterprise
            for kind in ("part", "assembly", "drawing"):
                entries = repository().parts(owner, project_id) if kind == "part" else (
                    DocumentStore(repository(), kind).listing(owner, project_id))
                context["catalog"].extend({"kind": kind, "id": str(row["id"]), "name": row["name"],
                                           "revision": row["current_revision"]} for row in entries[:60])
            context["attachments"] = [{"name": item["name"], "part_id": str(item["part_id"]), "revision": item["revision"]}
                                      for item in store.detail(owner, turn["thread_id"])["attachments"][-12:]]
            for ref in turn["context"].get("references", []):
                record = (repository().project(owner, UUID(ref["id"])) if ref["kind"] == "part"
                          else DocumentStore(repository(), ref["kind"]).get(owner, project_id, UUID(ref["id"])))
                if record["current_revision"] != ref["revision"]:
                    raise StaleSelection(record["current_revision"], ref["name"])

        target = turn["context"].get("edit_target")
        question = opening_conversation.question(turn["prompt"])
        interpret = getattr(service, "opening_followup", None)
        referential = question is None and interpret and opening_conversation.contextual_wording(turn["prompt"])
        if project_id and (question or referential):
            earlier = question.revisions[-1] if question and question.compare and question.revisions else revision
            records = store.opening_topic(turn, earlier)
            if records and referential:
                try:
                    question = interpret(turn["prompt"], records)
                except agent.InvalidPlan:
                    question = None
            if records and question:
                focus = context.get("focused_part")
                mismatched_target = target and (not focus or target["kind"] != "part" or target.get("id") != focus["id"])
                if mismatched_target or len(references or ()) > 1:
                    return {"action":"clarify", "message":"请指定这次要检查开口的零件和片体。", "opening_topic":records[0]["destination"]}
                def document_at(number):
                    row = repository().revision(owner, focused["id"], number)
                    return resolve_draft_links(owner, focused["id"], model.Document.model_validate(row["document"]))
                def measure(doc, source):
                    check = inspection_model.SurfaceContinuity(first=source)
                    return {"first":source, "second":None, **geometry_request(focused["id"], doc, evaluate_surface_continuity, check)}
                picked_sources = {name for pick in selections if (name := pick.get("source") or (pick.get("reference") or {}).get("source"))}
                return opening_conversation.answer(question, records, focus, picked_sources, document_at, measure)
        if target:
            if service is None:
                raise agent.ModelUnavailable("模型服务尚未配置。")
            return plan_document(turn, project_id, agent.DocumentTarget(**target, instruction=turn["prompt"]), context)
        named_export = document_exports.named_export(turn["prompt"], context["catalog"])
        if named_export:
            selected, format, number = named_export
            name = selected["name"]
            if not 1 <= number <= selected["revision"]:
                return {"action": "clarify", "message": f"{name} 的已保存修订为 1 至 {selected['revision']}。请选择要导出的修订。"}
            return {"action": "deliver", "message": f"{name} · 修订 {number}", "base_revision": number,
                    "formats": [format], "destination": {key: selected[key] for key in ("kind", "id", "name")}}
        named_release = document_exports.named_release(turn["prompt"], context["catalog"])
        if named_release:
            identifier, number = named_release
            return describe_release(owner, project_id, agent.ReleaseSelection(drawing_id=identifier, drawing_revision=number))
        surface_report = describe_picked_surface(turn["prompt"], snapshot or (turn["context"].get("assembly") or {})) if (
            len(turn["context"].get("references", [])) <= 1) else None
        if surface_report is not None:
            return surface_report
        assembly_context = turn["context"].get("assembly")
        if assembly_context and (motion := assembly_agent.saved_motion(turn["prompt"])):
            target = agent.DocumentTarget(kind="assembly", id=assembly_context["id"], instruction=turn["prompt"])
            return plan_document(turn, project_id, target, context, saved_motion=motion)
        if service is None:
            raise agent.ModelUnavailable("模型服务尚未配置。")
        if assembly_context and assembly_agent.manufacturing_edit(turn["prompt"]):
            target = agent.DocumentTarget(kind="assembly", id=assembly_context["id"], instruction=turn["prompt"])
            return plan_document(turn, project_id, target, context)

        request = NewProposal(base_revision=revision, prompt=turn["prompt"], selected_feature=feature,
                              selected_face=face, selected_edge=edge)
        available = {(item["kind"], item["id"]) for item in context["catalog"]}
        grouped = any(term in request.prompt for term in ("个独立零件", "个独立文档")) and (
            "同一项目" in request.prompt or "一起" in request.prompt)
        feedback = None
        for _ in range(2):
            try:
                if grouped:
                    group = service.complete(agent.GROUP_INSTRUCTIONS, agent.GroupPlan, {
                        "request": request.prompt, "conversation": context, "previous_plan_error": feedback,
                    })
                    initial = agent.Plan.model_validate(group.model_dump())
                else:
                    initial = service.generate(draft, request.prompt, feature, feedback=feedback, selected_face=request.selected_face,
                                               selected_edge=request.selected_edge, conversation=context)
                    if initial.action == "clarify":
                        initial = agent.bind_opening_inspection(draft, initial, request.prompt, feature)
            except agent.InvalidPlan as error:
                feedback = str(error)
                continue
            targets = [initial.target] if initial.target else initial.targets
            if not targets and initial.action in ("change", "deliver") and project_id and "focused_part" not in context:
                feedback = "当前工作文档在 focused_assembly 或 focused_drawing 中。修改或交付请以 delegate 指定目标文档 ID。其他文档请从 catalog 选择。"
                continue
            if all(item.id is None or (item.kind, str(item.id)) in available for item in targets):
                break
            feedback = "指定的目标文档不在当前工程目录。现有对象请精确选择 catalog 的 kind 和 id，新建文档请只提供名称。"
        else:
            raise agent.InvalidPlan(feedback)
        basis = [item.model_dump(mode="json") for item in initial.basis]
        if initial.action == "clarify":
            return {"action": "clarify", "message": initial.message, "basis": basis}
        if initial.shell_study:
            if not context.get("focused_part") or not revision or initial.shell_study.part_revision != revision:
                return {"action":"clarify","message":"请选定要分析的已保存零件修订。"}
            settings = task_config()
            identifier = uuid5(turn["id"], "shell_frequency")
            with store.active_lease(turn):
                try:
                    job = repository().export_job(owner, focused["id"], identifier, analysis=True)
                except MissingExport:
                    request = analysis_api.NewRun(command_id=identifier, name=turn["prompt"][:100], analysis=initial.shell_study)
                    job = analysis_api.create_run(repository(), owner, focused["id"], request, identifier)
            asyncio.run(dispatch(settings,job))
            return {"action":"analyze","message":"已提交薄梁壳模态与扫频计算。","analysis_run":str(job["id"]),
                    "base_revision":revision,"basis":basis,
                    "destination":{"kind":"part","id":str(focused["id"]),"name":focused["name"]}}
        if project_id is None and initial.action in ("inspect", "deliver", "release"):
            return {"action": "clarify", "message": "请先打开已有项目或生成可检查的几何。"}
        if project_id is None:
            focused = store.ensure_project(turn, " ".join(turn["prompt"].split())[:60])
            if focused is None:
                return None
            project_id = focused["id"]
        if not store.renew(turn):
            return None
        if initial.release:
            return describe_release(owner, project_id, initial.release, initial.message, basis)
        if initial.target:
            result = plan_document(turn, project_id, initial.target, context)
            if result["action"] in ("change", "deliver"):
                formats = initial.delivery_formats
                if initial.target.kind == "drawing":
                    formats = [*formats, *document_exports.mentioned_drawing_formats(turn["prompt"])]
                result["formats"] = whole_document_formats(initial.target.kind, [*result["formats"], *formats], result.get("measurements"))
            return {**result, "basis": result["basis"] or basis}
        if initial.targets:
            options = []
            for target in initial.targets:
                if not store.renew(turn):
                    return None
                result = plan_document(turn, project_id, target, context, coordinated=True)
                if result["action"] != "change" or len(result["candidates"]) != 1:
                    return {"action": "clarify", "message": result["destination"]["name"] + " · " + result["message"]}
                options.extend({**option, "label": option["destination"]["name"] +
                                (" · " + result["confirmation_note"] if result.get("confirmation_note") else "")}
                               for option in result["candidates"])
            return {"action": "change", "message": initial.message, "destination": options[-1]["destination"],
                    "candidates": options, "group": str(uuid5(turn["id"], "group")), "basis": basis}
        proposal = plan_part(focused["id"], request, owner, context=context, prepared=initial,
                             gate=lambda: store.active_lease(turn))
        return proposal_result(proposal, {"kind": "part", "id": str(focused["id"]), "name": focused["name"]})

    def sample_document():
        return model.Document.model_validate({
            "features": [
                {"kind": "sketch", "id": "outline", "profiles": [{"kind": "rectangle", "width": 80, "height": 50}]},
                {"kind": "extrude", "id": "plate", "sketch": "outline", "distance": 6},
                {"kind": "holes", "id": "mounting_holes", "body": "plate", "diameter": 6,
                 "centers": [[-30, -15], [-30, 15], [30, -15], [30, 15]]},
            ],
            "outputs": ["mounting_holes"],
        })

    @app.get("/api/design/sample/mesh")
    def design_sample(owner: str = Depends(authenticate)):
        document = sample_document()
        with TemporaryDirectory(prefix="vibecatia-design-sample-") as directory:
            path = Path(directory) / "sample.glb"
            geometry_request(None, document, evaluate, path, "glb")
            return Response(path.read_bytes(), media_type=MEDIA_TYPES["glb"], headers={"Cache-Control": "private, max-age=300"})

    @app.post("/api/design/sample", status_code=201)
    def copy_design_sample(request: ConfirmProposal, owner: str = Depends(authenticate)):
        identifier = uuid5(request.command_id, "installation-plate/" + owner)
        document = sample_document()
        return repository().seed_part(identifier, owner, "安装板样件", request.command_id,
                                      document.model_dump(mode="json"), calculate(identifier, document))

    def confirm_turn(project_id, destination, candidate, command_id, owner):
        if destination is None or destination["kind"] == "part":
            identifier = UUID(destination["id"]) if destination else project_id
            return apply_proposal(identifier, candidate, ConfirmProposal(command_id=command_id), owner)
        _, confirm, _, _, _ = document_planners[destination["kind"]]
        root = repository().project(owner, project_id)
        return confirm(root["parent_project_id"] or root["id"], UUID(destination["id"]), candidate,
                       assembly_api.ConfirmProposal(command_id=command_id), owner)

    def confirm_group(connection, turn_id, project_id, options, owner, references=()):
        repo = repository()
        scope = repo._project(connection, owner, project_id, lock=True, write=True)
        root = scope["parent_project_id"] or scope["id"]
        for ref in sorted(references, key=lambda value: (value["kind"], value["id"])):
            identifier = UUID(ref["id"])
            current = (repo._project(connection, owner, identifier, lock=True) if ref["kind"] == "part"
                       else DocumentStore(repo, ref["kind"])._get(connection, owner, root, identifier, lock=True))
            if current["current_revision"] != ref["revision"]:
                raise StaleSelection(current["current_revision"], ref["name"])
        revisions = []
        for option in sorted(options, key=lambda item: item["destination"]["id"]):
            target = option["destination"]
            identifier, proposal_id = UUID(target["id"]), UUID(option["id"])
            command_id = uuid5(turn_id, option["id"])
            is_part = target["kind"] == "part"
            try:
                if is_part:
                    candidate = repo.proposal(owner, identifier, proposal_id)
                    resolved = resolve_draft_links(owner, identifier, model.Document.model_validate(candidate["document"]))
                    document = resolved.model_dump(mode="json")
                    base = candidate["base_revision"]
                    current = repo._project(connection, owner, identifier, lock=True, write=True)
                    if (current["parent_project_id"] or current["id"]) != root:
                        raise CommandConflict("方案零件不属于当前项目。")
                    if current["current_revision"] != base:
                        raise RevisionConflict(current["current_revision"])
                    measurements = calculate(identifier, resolved)
                    published = repo._publish(connection, identifier, base, command_id, document, measurements,
                                              undo=base or None, proposal_id=proposal_id)
                else:
                    store = DocumentStore(repo, target["kind"])
                    candidate = store.proposal(owner, root, identifier, proposal_id)
                    document, base = candidate["document"], candidate["base_revision"]
                    store._check(connection, owner, root, identifier, command_id, base, document, proposal_id)
                    _, _, _, measure, _ = document_planners[target["kind"]]
                    measurements = measure(owner, root, identifier, document)
                    published = store._publish(connection, identifier, command_id, base, document, measurements,
                                               undo=base or None, proposal_id=proposal_id)
            except RevisionConflict as error:
                raise RevisionConflict(error.current_revision, target["name"]) from error
            revisions.append({"destination": target, "revision": published["revision"]})
        return revisions

    def render_candidate(owner, project_id, target, candidate_id):
        if target is None or target["kind"] == "part":
            identifier = UUID(target["id"]) if target else project_id
            row = repository().proposal(owner, identifier, candidate_id)
            with TemporaryDirectory(prefix="vibecatia-design-preview-") as directory:
                path = Path(directory) / "preview.glb"
                document = resolve_draft_links(owner, identifier, model.Document.model_validate(row["document"]))
                calculate(identifier, document, path, "glb")
                return Response(path.read_bytes(), media_type=MEDIA_TYPES["glb"])
        project = repository().project(owner, project_id)
        root = project["parent_project_id"] or project["id"]
        identifier = UUID(target["id"])
        row = DocumentStore(repository(), target["kind"]).proposal(owner, root, identifier, candidate_id)
        _, _, _, _, present = document_planners[target["kind"]]
        return present(owner, root, identifier, row["document"])

    app.include_router(conversation.router(lambda: ConversationStore(repository()), authenticate, snapshot_part,
                                           snapshot_assembly, confirm_turn, confirm_group, render_candidate, snapshot_references, repair_references))

    def task_config():
        config = app.state.settings.exports
        if config is None:
            raise HTTPException(503, "尚未配置后台任务服务。")
        return config

    async def dispatch(config, job):
        if job["status"] == "queued":
            try:
                await signal_export(config, job["id"])
            except (RedisError, OSError):
                logger.warning("Task %s is pending dispatch", job["id"])

    @app.post("/api/projects/{project_id}/revisions/{revision}/export-jobs", status_code=202)
    async def create_export_job(project_id: UUID, revision: RevisionNumber, request: NewExport,
                                owner: str = Depends(authenticate)):
        config = task_config()
        job = await asyncio.to_thread(
            repository().create_export, owner, project_id, revision, request.command_id, request.format, uuid4()
        )
        await dispatch(config, job)
        return public_export(job)

    @app.get("/api/projects/{project_id}/export-jobs")
    def list_export_jobs(project_id: UUID, owner: str = Depends(authenticate)):
        return [public_export(job) for job in repository().export_jobs(owner, project_id)]

    @app.post("/api/projects/{project_id}/document-export-jobs", status_code=202)
    async def create_document_export(project_id: UUID, request: document_exports.Submission,
                                     owner: str = Depends(authenticate)):
        config = task_config()
        repo = repository()
        await asyncio.to_thread(repo.project, owner, project_id, write=True)
        await asyncio.to_thread(document_exports.inputs, repo, owner, project_id, request.delivery)
        task = {**request.delivery.model_dump(mode="json"), "actor": owner}
        row = await asyncio.to_thread(repo.create_document_export, owner, project_id, request.command_id, uuid4(), task)
        await dispatch(config, row)
        return public_export(row)

    @app.get("/api/projects/{project_id}/engineering-releases")
    def list_engineering_releases(project_id: UUID, drawing: UUID, owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).listing(owner, project_id, drawing)

    @app.get("/api/projects/{project_id}/engineering-releases/effective")
    def find_effective_release(project_id: UUID, assembly: UUID, configuration: model.Identifier, on: date,
                               serial: Annotated[int, Query(ge=1, le=999_999_999)], owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).effective(owner, project_id, assembly, configuration, on, serial)

    @app.post("/api/projects/{project_id}/release-policy")
    def set_release_policy(project_id: UUID, request: engineering_releases.PolicyChange, owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).set_policy(owner, project_id, request)

    @app.post("/api/projects/{project_id}/engineering-releases", status_code=201)
    def submit_engineering_release(project_id: UUID, request: engineering_releases.Submission,
                                   owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).submit(owner, project_id, request)

    @app.post("/api/projects/{project_id}/engineering-releases/{release_id}/vote")
    def vote_engineering_release(project_id: UUID, release_id: UUID, request: engineering_releases.Vote,
                                 owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).vote(owner, project_id, release_id, request)

    @app.post("/api/projects/{project_id}/engineering-releases/{release_id}/withdraw")
    def withdraw_engineering_release(project_id: UUID, release_id: UUID, owner: str = Depends(authenticate)):
        return engineering_releases.Releases(repository()).withdraw(owner, project_id, release_id)

    @app.post("/api/projects/{project_id}/engineering-releases/{release_id}/freeze", status_code=202)
    async def freeze_engineering_release(project_id: UUID, release_id: UUID, owner: str = Depends(authenticate)):
        config = task_config()
        release, job = await asyncio.to_thread(engineering_releases.Releases(repository()).freeze,
                                                owner, project_id, release_id)
        await dispatch(config, job)
        return release

    @app.get("/api/release-groups/impact")
    def release_impact(part: UUID, revision: Annotated[int, Query(ge=1)], owner: str = Depends(authenticate)):
        return release_groups.Groups(repository()).impact(owner, part, revision)

    @app.get("/api/projects/{project_id}/release-groups")
    def list_release_groups(project_id: UUID, owner: str = Depends(authenticate)):
        return release_groups.Groups(repository()).listing(owner, project_id)

    @app.post("/api/release-groups", status_code=201)
    def submit_release_group(request: release_groups.Submission, owner: str = Depends(authenticate)):
        return release_groups.Groups(repository()).submit(owner, request)

    @app.post("/api/release-groups/{group_id}/freeze", status_code=202)
    async def freeze_release_group(group_id: UUID, owner: str = Depends(authenticate)):
        config = task_config()
        group, jobs = await asyncio.to_thread(release_groups.Groups(repository()).freeze, owner, group_id)
        await asyncio.gather(*(dispatch(config, job) for job in jobs))
        return group

    @app.post("/api/release-groups/{group_id}/withdraw")
    def withdraw_release_group(group_id: UUID, owner: str = Depends(authenticate)):
        return release_groups.Groups(repository()).withdraw(owner, group_id)

    @app.get("/api/release-groups/{group_id}/manifest")
    def release_group_manifest(group_id: UUID, owner: str = Depends(authenticate)):
        result = release_groups.Groups(repository()).manifest(owner, group_id)
        return JSONResponse(content=jsonable_encoder(result), headers={
            "Content-Disposition": f'attachment; filename="joint-release-{group_id}.json"',
        })

    def requested_delivery(owner, thread_id, turn_id, format, replace=None):
        store = ConversationStore(repository())
        scope, target, revision, job = store.delivery(owner, thread_id, turn_id, format, replace)
        if target and target["kind"] == "part":
            scope = UUID(target["id"])
        elif target:
            project = repository().project(owner, scope)
            scope = project["parent_project_id"] or project["id"]
        return scope, target, revision, UUID(job)

    @app.post("/api/design/threads/{thread_id}/turns/{turn_id}/delivery/{format}", status_code=202)
    async def prepare_design_delivery(thread_id: UUID, turn_id: UUID, format: str, request: DesignDelivery,
                                      owner: str = Depends(authenticate)):
        config = task_config()
        repo = repository()
        scope, target, revision, job = await asyncio.to_thread(requested_delivery, owner, thread_id, turn_id, format)
        if request.retry_from == job:
            previous = await asyncio.to_thread(repo.export_job, owner, scope, job)
            if previous["status"] not in ("failed", "cancelled"):
                raise CommandConflict("文件任务仍可使用。")
            scope, target, revision, job = await asyncio.to_thread(requested_delivery, owner, thread_id, turn_id, format, job)
        if not target or target["kind"] == "part":
            row = await asyncio.to_thread(repo.create_export, owner, scope, revision, job, format, job)
        else:
            delivery = document_exports.schema.validate_python(target if target["kind"] == "release" else
                {"kind": target["kind"], "document_id": target["id"], "revision": revision, "format": format})
            await asyncio.to_thread(document_exports.inputs, repo, owner, scope, delivery)
            data = {**delivery.model_dump(mode="json"), "actor": owner}
            row = await asyncio.to_thread(repo.create_document_export, owner, scope, job, job, data)
        await dispatch(config, row)
        return public_export(row)

    @app.get("/api/design/threads/{thread_id}/turns/{turn_id}/delivery/{format}")
    def design_delivery_status(thread_id: UUID, turn_id: UUID, format: str, owner: str = Depends(authenticate)):
        scope, _, _, job = requested_delivery(owner, thread_id, turn_id, format)
        try:
            return public_export(repository().export_job(owner, scope, job))
        except MissingExport:
            return None

    @app.post("/api/design/threads/{thread_id}/turns/{turn_id}/delivery/{format}/cancel")
    def cancel_design_delivery(thread_id: UUID, turn_id: UUID, format: str, owner: str = Depends(authenticate)):
        scope, _, _, job = requested_delivery(owner, thread_id, turn_id, format)
        return public_export(repository().cancel_export(owner, scope, job))

    @app.get("/api/design/threads/{thread_id}/turns/{turn_id}/delivery/{format}/file")
    def design_delivery_file(thread_id: UUID, turn_id: UUID, format: str, owner: str = Depends(authenticate)):
        scope, _, _, job = requested_delivery(owner, thread_id, turn_id, format)
        return export_job_file(scope, job, owner)

    @app.get("/api/projects/{project_id}/export-jobs/{job_id}")
    def get_export_job(project_id: UUID, job_id: UUID, owner: str = Depends(authenticate)):
        return public_export(repository().export_job(owner, project_id, job_id))

    @app.post("/api/projects/{project_id}/export-jobs/{job_id}/cancel")
    def cancel_export_job(project_id: UUID, job_id: UUID, owner: str = Depends(authenticate)):
        return public_export(repository().cancel_export(owner, project_id, job_id))

    @app.get("/api/projects/{project_id}/export-jobs/{job_id}/file")
    def export_job_file(project_id: UUID, job_id: UUID, owner: str = Depends(authenticate)):
        job = repository().export_job(owner, project_id, job_id)
        if job["status"] != "succeeded":
            raise HTTPException(409, "The export file is not ready.")
        format = job["format"]
        if format == "document_export":
            task = {key: value for key, value in job["task_input"].items() if key != "actor"}
            request = document_exports.schema.validate_python(task)
            document_exports.inputs(repository(), owner, project_id, request)
            return stream_artifact(job["artifact"], document_exports.filename(task), request.format)
        return stream_artifact(job["artifact"], f"revision-{job['revision']}.{format}", format)

    def stream_artifact(artifact, name, format):
        store = artifact_store()
        try:
            body = store.get(artifact)
        except (BotoCoreError, ClientError, ValueError) as error:
            raise HTTPException(503, "无法读取文件。") from error

        def chunks():
            try:
                yield from body.iter_chunks(1024 * 1024)
            finally:
                body.close()

        return StreamingResponse(chunks(), media_type=MEDIA_TYPES[format], headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
            "Content-Length": str(artifact["size"]),
            "X-Content-SHA256": artifact["sha256"],
        })

    @app.get("/api/projects/{project_id}/revisions/{revision}/export/{format}")
    def export(project_id: UUID, revision: RevisionNumber, format: model.Format,
               owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(source["document"])
        with TemporaryDirectory(prefix="vibecatia-export-") as directory:
            path = Path(directory) / f"revision-{revision}.{format}"
            calculate(project_id, document, path, format)
            return Response(path.read_bytes(), media_type=MEDIA_TYPES[format], headers={
                "Content-Disposition": f'attachment; filename="{path.name}"',
            })

    @app.get("/api/projects/{project_id}/revisions/{revision}/sheet-metal/{feature_id}/flat.dxf")
    def flat_pattern(project_id: UUID, revision: RevisionNumber, feature_id: model.Identifier,
                     owner: str = Depends(authenticate)):
        source = repository().revision(owner, project_id, revision)
        document = model.Document.model_validate(source["document"])
        with TemporaryDirectory(prefix="vibecatia-flat-pattern-") as directory:
            path = Path(directory) / f"{feature_id}-r{revision}.dxf"
            geometry_request(project_id, document, export_flat_pattern, path, feature_id)
            return Response(path.read_bytes(), media_type="image/vnd.dxf", headers={
                "Content-Disposition": f'attachment; filename="{path.name}"',
            })

    @app.get("/api/projects/{project_id}/revisions/{revision}/developable/{feature_id}/flat.dxf")
    def developed_pattern(project_id: UUID, revision: RevisionNumber, feature_id: model.Identifier,
                          owner: str = Depends(authenticate)):
        from .sheet_metal import export_flat

        source = repository().revision(owner, project_id, revision)
        measured = source["measurements"]
        profile = measured.get("developed_faces", {}).get(feature_id) or measured.get("coupled_blends", {}).get(feature_id, {}).get("flat_pattern")
        if profile is None:
            raise HTTPException(404, "此修订没有为该可展板生成展开轮廓。")
        with TemporaryDirectory(prefix="vibecatia-developed-") as directory:
            path = Path(directory) / f"{feature_id}-r{revision}.dxf"
            export_flat(profile, path)
            return Response(path.read_bytes(), media_type="image/vnd.dxf", headers={
                "Content-Disposition": f'attachment; filename="{path.name}"',
            })

    @app.get("/api/projects/{project_id}/revisions/{revision}/laminates/{feature_id}/flat.dxf")
    def ply_patterns(project_id: UUID, revision: RevisionNumber, feature_id: model.Identifier,
                     owner: str = Depends(authenticate)):
        from .laminate import flat_dxf

        source = repository().revision(owner, project_id, revision)
        report = source["measurements"].get("laminates", {}).get(feature_id)
        if report is None:
            raise HTTPException(404, "此修订没有该铺层特征的展开数据。")
        if report.get("drape", {}).get("status") == "exceeds_limits":
            raise HTTPException(409, "该修订的球面铺放超过剪切或纱线应变限值。请按报告调整后重新保存。")
        return Response(flat_dxf(report), media_type="image/vnd.dxf", headers={
            "Content-Disposition": f'attachment; filename="{feature_id}-r{revision}-plies.dxf"',
        })

    @app.get("/api/projects/{project_id}/revisions/{revision}/laminates/{feature_id}/placement/{artifact}")
    def layup_artifact(project_id: UUID, revision: RevisionNumber, feature_id: model.Identifier,
                       artifact: Literal["placement.json","projection.dxf","book.pdf"], owner: str = Depends(authenticate)):
        from . import ply_delivery
        source = repository().revision(owner, project_id, revision)
        report = source["measurements"].get("laminates", {}).get(feature_id, {})
        if not report.get("placement"):
            raise HTTPException(404, "此修订没有为该铺层设置工装靶标。")
        if report.get("drape", {}).get("status") == "exceeds_limits":
            raise HTTPException(409, "铺放超出材料限值，请修正后再发放铺贴数据。")
        manifest = ply_delivery.release(project_id, revision, feature_id, report)
        headers = {"Content-Disposition":f'attachment; filename="{feature_id}-r{revision}-{artifact}"'}
        if artifact == "placement.json":
            return JSONResponse(manifest, headers=headers)
        if artifact == "projection.dxf":
            return Response(ply_delivery.projection_dxf(manifest), media_type="image/vnd.dxf", headers=headers)
        return Response(ply_delivery.ply_book(manifest), media_type="application/pdf", headers=headers)

    @app.post("/api/projects/{project_id}/laminates/{feature_id}/placement/check")
    def check_layup_file(project_id: UUID, feature_id: model.Identifier, manifest: dict, owner: str = Depends(authenticate)):
        from . import ply_delivery
        repo = repository()
        current = repo.project(owner, project_id)["current_revision"]
        revision = manifest.get("revision")
        if (type(revision) is not int or not 1 <= revision <= current or
                manifest.get("project_id") != str(project_id) or manifest.get("feature") != feature_id):
            raise HTTPException(422, "投影文件与所选零件、铺层或修订不匹配。")
        original = repo.revision(owner, project_id, revision)["measurements"].get("laminates", {}).get(feature_id, {})
        if not original.get("placement") or original.get("drape", {}).get("status") == "exceeds_limits":
            raise HTTPException(422, "该修订没有可发放的铺贴数据。")
        return ply_delivery.check_release(manifest, project_id, feature_id, original, current,
            repo.revision(owner, project_id, current)["measurements"].get("laminates", {}).get(feature_id, {}))

    @app.get("/api/projects/{project_id}/revisions/{revision}/layouts/{view_id}.dxf")
    def layout_sheet(
        project_id: UUID,
        revision: RevisionNumber,
        view_id: model.Identifier,
        owner: str = Depends(authenticate),
    ):
        from . import layout_view

        stored = repository().revision(owner, project_id, revision)
        view = stored["measurements"].get("layouts", {}).get(view_id)
        if not view:
            raise HTTPException(404, "此修订没有指定的二维布局视图。")
        return Response(
            layout_view.drawing(view, project_id, revision, view_id),
            media_type="application/dxf",
            headers={"Content-Disposition": f'attachment; filename="{view_id}-r{revision}.dxf"'},
        )

    @app.get("/api/projects/{project_id}/revisions/{revision}/machining/{plan_id}.nc")
    def machining_program(project_id: UUID, revision: RevisionNumber, plan_id: model.Identifier,
                          owner: str = Depends(authenticate)):
        from .machining import POSTPROCESSORS, nc

        source = repository().revision(owner, project_id, revision)
        report = source["measurements"].get("machining", {}).get(plan_id)
        if report is None:
            raise HTTPException(404, "此修订没有指定的加工方案。")
        if not report.get("verified") or report.get("postprocessor") not in POSTPROCESSORS:
            raise HTTPException(409, "方案需要通过此版本的刀路验证后才能导出。")
        return Response(nc(report, project_id, revision, plan_id), media_type="text/plain", headers={
            "Content-Disposition": f'attachment; filename="{plan_id}-r{revision}.nc"',
        })

    app.include_router(enterprise_catalog.router(repository, authenticate, calculate))
    app.include_router(drafts.router(repository, authenticate))
    app.include_router(change_branches.router(repository, authenticate, resolve_draft_links, calculate))
    app.include_router(assembly_api.router(repository, authenticate, lambda: app.state.workers, artifact_store,
                                          lambda: app.state.settings.model_service, document_planners))
    app.include_router(drawing_api.router(repository, authenticate, lambda: app.state.workers, artifact_store,
                                         lambda: app.state.settings.model_service, document_planners))
    app.include_router(analysis_api.router(repository, authenticate, task_config, dispatch, stream_artifact))
    app.include_router(preview_api.router(repository, authenticate, task_config, dispatch, stream_artifact, resolve_draft_links))
    app.include_router(package_api.router(repository, authenticate, lambda: app.state.artifact_store,
                                         lambda: app.state.import_slots))
    web_root = os.environ.get("VIBECATIA_WEB_ROOT")
    if web_root:
        app.mount("/", StaticFiles(directory=web_root, html=True), name="workbench")

    return app
