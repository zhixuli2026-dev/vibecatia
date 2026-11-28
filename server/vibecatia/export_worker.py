"""ARQ worker for revision exports on the shared infrastructure."""

import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from arq import cron
from arq.worker import Worker

from . import model
from .artifacts import ArtifactStore
from .export_queue import deserialize_job, enqueue, serialize_job
from .export_settings import ExportSettings
from .repository import Repository

logger = logging.getLogger(__name__)
GEOMETRY_DEADLINE = 180
TASK_DEADLINE = 270
LEASE_SECONDS = 300


async def reconcile(ctx):
    repository = ctx["repository"]
    candidates = await asyncio.to_thread(repository.pending_exports)
    for job_id in candidates:
        await enqueue(ctx["redis"], ctx["export_settings"].queue, job_id)


async def _generate(repository, job_id, attempt_id, source, destination, format, deadline=GEOMETRY_DEADLINE):
    module = {"static": "analysis_process", "shell_frequency": "analysis_process",
              "preview": "preview_process", "document_export": "preview_process"}.get(format, "export_process")
    arguments = ["-m", "vibecatia." + module, str(source), str(destination)]
    if module == "export_process":
        arguments.append(format)
    process_group = os.name == "posix"
    process = await asyncio.create_subprocess_exec(
        sys.executable, *arguments, start_new_session=process_group,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    completed = asyncio.create_task(process.wait())
    try:
        async with asyncio.timeout(deadline):
            while not completed.done():
                if not await asyncio.to_thread(repository.owns_export_attempt, job_id, attempt_id):
                    return False
                await asyncio.wait({completed}, timeout=1)
            return completed.result() == 0
    finally:
        if not completed.done():
            try:
                if process_group:
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            await completed


def _preview_input(repository, claimed):
    from . import preview_model as spec
    from .preview_api import sources

    task = claimed["task_input"]
    project = claimed["project_id"]
    actor = task["actor"]
    repository.project(actor, project, write=True)
    raw = {key: value for key, value in task.items() if key != "actor"}
    output = {}
    if claimed["format"] == "document_export":
        from . import document_exports

        delivery = document_exports.schema.validate_python(raw)
        candidate, definitions, artifacts = document_exports.inputs(repository, actor, project, delivery)
        output["delivery"] = delivery.format
        if isinstance(delivery, document_exports.ContactDelivery):
            output["contact_fe"] = delivery.model_dump(mode="json")
        elif isinstance(delivery, document_exports.SheetFormingDelivery):
            output["sheet_forming"] = delivery.model_dump(mode="json")
    else:
        candidate = spec.candidate_schema.validate_python(raw)
        if candidate.kind == "part":
            identifiers = candidate.document.assets()
            return {"preview": raw}, repository.asset_artifacts(project, identifiers) if identifiers else {}
        _, definitions, artifacts = sources(repository, actor, project, candidate)
    output.update(_preview_payload(candidate, definitions))
    return output, artifacts


def _preview_payload(candidate, definitions):
    return {"preview": candidate.model_dump(mode="json"),
            "definitions": [(key.model_dump(mode="json"), name, document.model_dump(mode="json"))
                            for key, (name, document) in definitions.items()]}


def _release_input(repository, store, claimed, directory):
    from . import document_exports, project_package

    raw = claimed["task_input"]
    project, actor = claimed["project_id"], raw["actor"]
    repository.project(actor, project, write=True)
    delivery = document_exports.ReleaseDelivery.model_validate({key: value for key, value in raw.items() if key != "actor"})
    (assembly, assembly_definitions, assembly_assets), (drawing, drawing_definitions, drawing_assets), package, artifacts = (
        document_exports.inputs(repository, actor, project, delivery))
    project_package.write(directory / "project.vibecatia", package, artifacts, store)
    release = {"project_id": str(project),
               "assembly": {"id": str(delivery.assembly_id), "revision": delivery.assembly_revision},
               "drawing": {"id": str(delivery.document_id), "revision": delivery.revision}}
    if delivery.approval is not None:
        release["approval"] = delivery.approval.model_dump(mode="json")
        release["heads"] = delivery.heads.model_dump(mode="json")
    if delivery.effectivity is not None:
        release["effectivity"] = delivery.effectivity.model_dump(mode="json")
    if delivery.part_trace is not None:
        release["part_trace"] = delivery.part_trace.model_dump(mode="json")
    if delivery.configuration is not None:
        release["configuration"] = delivery.configuration.model_dump(mode="json")
    return {"release": release,
            "assembly": _preview_payload(assembly, assembly_definitions),
            "drawing": _preview_payload(drawing, drawing_definitions)}, {**assembly_assets, **drawing_assets}


async def export_revision(ctx, identifier):
    repository = ctx["repository"]
    store = ctx["artifact_store"]
    job_id, attempt_id = UUID(identifier), uuid4()
    claimed = await asyncio.to_thread(repository.claim_export, job_id, attempt_id, LEASE_SECONDS)
    if claimed is None:
        return
    format = claimed["format"]
    analysis = format in ("static", "shell_frequency")
    preview = format == "preview"
    delivery = format == "document_export"
    engineering_label = {"contact-fe": "有限形变接触", "sheet-forming": "板材成形"}.get(
        claimed["task_input"]["kind"]) if delivery else None
    folder = "analysis" if analysis else "preview" if preview else "exports"
    try:
        if preview:
            filename = "sheet.json" if claimed["task_input"]["kind"] == "drawing" else "preview.glb"
        elif delivery:
            from .document_exports import filename as document_filename

            filename = document_filename(claimed["task_input"])
        else:
            filename = "result.json" if analysis else f"revision-{claimed['revision']}.{format}"
        key = f"projects/{claimed['project_id']}/{folder}/{job_id}/{attempt_id}/{filename}"
        with TemporaryDirectory(prefix="vibecatia-export-worker-") as directory:
            source = Path(directory) / "document.json"
            destination = Path(directory) / filename
            if delivery and claimed["task_input"]["kind"] == "release":
                contents, artifacts = await asyncio.to_thread(_release_input, repository, store, claimed, Path(directory))
            elif preview or delivery:
                contents, artifacts = await asyncio.to_thread(_preview_input, repository, claimed)
            else:
                contents = claimed["document"]
                identifiers = model.Document.model_validate(contents).assets()
                artifacts = await asyncio.to_thread(repository.asset_artifacts, claimed["project_id"], identifiers) if identifiers else {}
                if analysis:
                    contents = {"document": contents, "analysis": claimed["task_input"]}
            if artifacts:
                await asyncio.to_thread(store.materialize_sources, Path(directory), artifacts)
            source.write_text(json.dumps(contents), encoding="utf-8")
            completed = await _generate(repository, job_id, attempt_id, source, destination, format,
                                        240 if engineering_label else GEOMETRY_DEADLINE)
            if not await asyncio.to_thread(repository.owns_export_attempt, job_id, attempt_id):
                return
            report_path = destination.with_name("preview-report.json") if preview or delivery else destination
            if not completed or not report_path.is_file():
                await asyncio.to_thread(
                    repository.finish_export, job_id, attempt_id, "failed",
                    error=f"{engineering_label}求解进程失败。" if engineering_label else "结构求解进程失败。" if analysis
                          else "CAD 预览进程失败。" if preview else "CAD export failed."
                )
                return
            if analysis or preview or delivery:
                result = json.loads(await asyncio.to_thread(report_path.read_bytes))
                if "error" in result:
                    message = result["error"]["message"]
                    if (preview or delivery) and result["error"].get("feature"):
                        message = f"{result['error']['feature']} · {message}"
                    await asyncio.to_thread(repository.finish_export, job_id, attempt_id, "failed",
                                            error=message)
                    return
            artifact = await asyncio.to_thread(store.put, key, destination, destination.suffix[1:])
            if analysis or preview:
                artifact["summary"] = {name: value for name, value in result["measurements"].items() if name != "field"}
        committed = await asyncio.to_thread(
            repository.finish_export, job_id, attempt_id, "succeeded", artifact=artifact
        )
        if not committed:
            await asyncio.to_thread(store.delete, key)
    except asyncio.CancelledError:
        await asyncio.to_thread(repository.finish_export, job_id, attempt_id, "queued")
        raise
    except TimeoutError:
        await asyncio.to_thread(
            repository.finish_export, job_id, attempt_id, "failed",
            error=f"{engineering_label}求解超时。" if engineering_label else "结构求解超时。" if analysis
                  else "CAD 预览超时。" if preview else "CAD export timed out."
        )
    except Exception as error:
        logger.warning("Export %s failed (%s)", job_id, type(error).__name__)
        await asyncio.to_thread(
            repository.finish_export, job_id, attempt_id, "failed", error="Export storage or execution failed."
        )


def create_worker(database_url: str, settings: ExportSettings) -> Worker:
    repository = Repository(database_url)
    repository.readiness()
    return Worker(
        functions=[export_revision],
        queue_name=settings.queue,
        redis_settings=settings.redis_settings(),
        cron_jobs=[cron(reconcile, name=f"{settings.queue}:reconcile", second={0, 15, 30, 45},
                        run_at_startup=True, keep_result=0)],
        ctx={"repository": repository, "export_settings": settings,
             "artifact_store": ArtifactStore(settings.artifacts)},
        job_timeout=TASK_DEADLINE, keep_result=0, max_jobs=2,
        job_serializer=serialize_job, job_deserializer=deserialize_job,
    )


def main():
    settings = ExportSettings.from_environment()
    if settings is None:
        raise RuntimeError("Configure Redis and S3 before starting the export worker")
    create_worker(os.environ["VIBECATIA_DATABASE_URL"], settings).run()


if __name__ == "__main__":
    main()
