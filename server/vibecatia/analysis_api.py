"""Submit, recover and retrieve revision-pinned linear static solves."""

import asyncio
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import StringConstraints

from .analysis_model import StaticAnalysis
from .model import Record


class NewRun(Record):
    command_id: UUID
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    analysis: StaticAnalysis


def public_run(job):
    return {**{name: job[name] for name in ("id", "status", "error", "created_at", "updated_at")},
            **job["task_input"], "measurements": (job["artifact"] or {}).get("summary")}


def router(repository, authenticate, task_config, dispatch, stream_artifact):
    api = APIRouter(prefix="/api/projects/{project_id}/analysis-runs")

    @api.get("")
    def history(project_id: UUID, owner: str = Depends(authenticate)):
        return [public_run(job) for job in repository().export_jobs(owner, project_id, analysis=True)]

    @api.post("", status_code=202)
    async def start(project_id: UUID, request: NewRun, owner: str = Depends(authenticate)):
        settings = task_config()
        spec = request.analysis
        repo = repository()
        source = await asyncio.to_thread(repo.revision, owner, project_id, spec.part_revision)
        if spec.body not in source["document"]["outputs"]:
            raise HTTPException(422, "请选择该修订已有的实体输出。")
        job = await asyncio.to_thread(repo.create_export, owner, project_id, spec.part_revision,
                                      request.command_id, "static", uuid4(),
                                      task_input=request.model_dump(mode="json", exclude={"command_id"}))
        await dispatch(settings, job)
        return public_run(job)

    @api.get("/{run_id}")
    def read(project_id: UUID, run_id: UUID, owner: str = Depends(authenticate)):
        return public_run(repository().export_job(owner, project_id, run_id, analysis=True))

    @api.post("/{run_id}/cancel")
    def cancel(project_id: UUID, run_id: UUID, owner: str = Depends(authenticate)):
        return public_run(repository().cancel_export(owner, project_id, run_id, analysis=True))

    @api.get("/{run_id}/result")
    def result(project_id: UUID, run_id: UUID, owner: str = Depends(authenticate)):
        job = repository().export_job(owner, project_id, run_id, analysis=True)
        if job["status"] != "succeeded":
            raise HTTPException(409, "求解结果尚未生成。")
        return stream_artifact(job["artifact"], f"static-r{job['revision']}-{run_id}.json", "json")

    return api
