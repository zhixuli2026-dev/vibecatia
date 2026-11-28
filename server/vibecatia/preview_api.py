"""Persist individual preview jobs and serve their authorized results."""

import asyncio
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException

from . import preview_model as spec
from .assembly_api import load_source_models


def sources(repository, actor, project, candidate):
    root = spec.drawing_root(candidate.document) if candidate.kind == "drawing" else candidate.document
    definitions, artifacts = load_source_models(repository, actor, project, candidate.document_id, root)
    return root, definitions, artifacts


def public_job(row, *, summary=False):
    task = row["task_input"]
    result = {key: row[key] for key in ("id", "status", "error", "created_at", "updated_at")}
    result.update(kind=task["kind"], base_revision=task["base_revision"], document_id=task.get("document_id"))
    if summary and row["artifact"]:
        result["measurements"] = row["artifact"].get("summary")
    return result


def router(repository, authenticate, task_config, dispatch, stream_artifact, resolve_links):
    api = APIRouter(prefix="/api/projects/{project_id}/preview-jobs")

    def check_sources(repo, actor, project, candidate):
        if candidate.kind == "part":
            resolved = resolve_links(actor, project, candidate.document)
            return candidate.model_copy(update={"document": resolved})
        sources(repo, actor, project, candidate)
        return candidate

    def validate_result(repo, actor, project, row):
        data = {key: value for key, value in row["task_input"].items() if key != "actor"}
        candidate = spec.candidate_schema.validate_python(data)
        check_sources(repo, actor, project, candidate)

    @api.post("", status_code=202)
    async def start(project_id: UUID, request: spec.Request, actor: str = Depends(authenticate)):
        settings = task_config()
        repo = repository()
        await asyncio.to_thread(repo.project, actor, project_id, write=True)
        preview = await asyncio.to_thread(check_sources, repo, actor, project_id, request.preview)
        payload = {**preview.model_dump(mode="json"), "actor": actor}
        row = await asyncio.to_thread(repo.create_preview, actor, project_id, request.command_id, uuid4(), payload)
        await dispatch(settings, row)
        return public_job(row)

    @api.get("")
    def history(project_id: UUID, actor: str = Depends(authenticate)):
        return [public_job(row) for row in repository().previews(actor, project_id)]

    @api.get("/{job_id}")
    def get(project_id: UUID, job_id: UUID, actor: str = Depends(authenticate)):
        repo = repository()
        row = repo.preview_job(actor, project_id, job_id)
        if row["status"] == "succeeded":
            validate_result(repo, actor, project_id, row)
        return public_job(row, summary=True)

    @api.post("/{job_id}/cancel")
    def cancel(project_id: UUID, job_id: UUID, actor: str = Depends(authenticate)):
        return public_job(repository().preview_job(actor, project_id, job_id, cancel=True))

    @api.get("/{job_id}/artifact")
    def result(project_id: UUID, job_id: UUID, actor: str = Depends(authenticate)):
        repo = repository()
        row = repo.preview_job(actor, project_id, job_id)
        if row["status"] != "succeeded":
            raise HTTPException(409, "预览任务尚未生成结果。")
        validate_result(repo, actor, project_id, row)
        name, format = ("sheet.json", "json") if row["task_input"]["kind"] == "drawing" else ("preview.glb", "glb")
        return stream_artifact(row["artifact"], name, format)

    return api
