"""Download and import portable native project packages."""

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask

from . import project_package as packages
from .model import Record
from .repository import MissingProject
from .source_import import EXTENSIONS, MAX_SOURCE_BYTES, check_step_header


logger = logging.getLogger(__name__)
STORAGE_ERRORS = (BotoCoreError, ClientError, OSError, ValueError)


class TemplateStatus(Record):
    enabled: bool


class NewFromTemplate(Record):
    name: packages.Name


def _detail(error):
    if isinstance(error, ValidationError):
        return error.errors(include_input=False)[0]["msg"]
    return str(error)


def _calculate(package, directory):
    manifest, summary = directory / "remapped.json", directory / "measurements.json"
    manifest.write_text(package.model_dump_json(), encoding="utf-8")
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "vibecatia.package_process", str(manifest), str(summary)],
            cwd=Path(__file__).resolve().parent.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("项目包几何重建超过 120 秒。") from error
    if completed.returncode or not summary.is_file():
        raise ValueError("无法重建项目包内的几何。")
    result = json.loads(summary.read_bytes())
    if "error" in result:
        raise ValueError(result["error"])
    return result


def _ingest(path, directory, repository, owner, store):
    try:
        package = packages.reidentify(packages.unpack(path, directory))
    except (ValueError, OSError) as error:
        raise HTTPException(422, _detail(error)) from error
    return _store_and_commit(package, directory, repository, owner, store)


def _instantiate_template(project_id, name, directory, repository, actor, store):
    try:
        package, artifacts = packages.snapshot(repository, actor, project_id)
        if artifacts and store is None:
            raise HTTPException(503, "实例化此模板需要已配置的对象存储。")
        path = directory / "template.vibecatia"
        packages.write(path, package, artifacts, store)
        instance = packages.reidentify(packages.unpack(path, directory))
        parts = {**instance.parts, instance.root: instance.parts[instance.root].model_copy(update={"name": name})}
        instance = instance.model_copy(update={"parts": parts})
    except (ValueError, OSError) as error:
        raise HTTPException(422, _detail(error)) from error
    except (BotoCoreError, ClientError) as error:
        raise HTTPException(503, "无法读取模板所需的源文件。") from error
    return _store_and_commit(instance, directory, repository, actor, store)


def _ingest_step(path, filename, directory, repository, owner, store):
    try:
        check_step_header(path)
        summary = directory / "product-structure.json"
        finished = subprocess.run(
            [sys.executable, "-m", "vibecatia.step_assembly", filename, str(path), str(summary)],
            cwd=Path(__file__).resolve().parent.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=90, check=False,
        )
        if finished.returncode or not summary.is_file():
            raise ValueError("无法解析 STEP 装配的产品结构。")
        payload = json.loads(summary.read_bytes())
        if "error" in payload:
            raise ValueError(payload["error"])
        package = packages.Package.model_validate(payload["package"])
        assembly_id = UUID(payload["assembly_id"])
        if assembly_id not in package.assemblies:
            raise ValueError("STEP 装配缺少可打开的根装配。")
    except subprocess.TimeoutExpired as error:
        raise HTTPException(422, "STEP 装配的结构解析超过 90 秒。") from error
    except (ValueError, OSError) as error:
        raise HTTPException(422, _detail(error)) from error
    project = _store_and_commit(package, directory, repository, owner, store)
    return {**project, "assembly_id": assembly_id}


def _store_and_commit(package, directory, repository, owner, store):
    try:
        measurements = _calculate(package, directory)
    except (ValueError, OSError) as error:
        raise HTTPException(422, _detail(error)) from error
    stored = {}
    keys = []

    def cleanup():
        if not store:
            return
        for key in keys:
            try:
                store.delete(key)
            except STORAGE_ERRORS:
                logger.warning("A temporary package import object remains for project %s", package.root)

    if any(part.sources for part in package.parts.values()):
        if not store:
            raise HTTPException(503, "导入这些源文件需要已配置的对象存储。")
        try:
            for identifier, part in package.parts.items():
                for asset_id, source in part.sources.items():
                    key = f"projects/{identifier}/sources/{asset_id}/original.{source.format}"
                    keys.append(key)
                    artifact = store.put(key, directory / source.sha256, source.format)
                    stored[asset_id] = {**artifact, "format": source.format}
        except STORAGE_ERRORS as error:
            cleanup()
            raise HTTPException(503, "无法保存项目包的源文件。") from error
    try:
        return packages.commit(repository, owner, package, measurements, stored)
    except psycopg.Error as error:
        # A connection failure can happen after PostgreSQL has accepted the commit.
        try:
            return repository.project(owner, package.root)
        except MissingProject:
            cleanup()
        except psycopg.Error:
            logger.warning("Could not determine the import commit state for project %s", package.root)
        raise HTTPException(503, "无法确认项目包已保存。") from error


async def _receive(request, path, maximum, message):
    size = 0
    with path.open("wb") as file:
        async for chunk in request.stream():
            size += len(chunk)
            if size > maximum:
                raise HTTPException(413, message)
            file.write(chunk)


def _check_length(request, maximum, message):
    length = request.headers.get("content-length")
    if length and length.isdecimal() and int(length) > maximum:
        raise HTTPException(413, message)


def router(repository, authenticate, optional_store, import_slots):
    api = APIRouter(prefix="/api/projects")

    @api.post("/{project_id}/template")
    def set_template(project_id: UUID, request: TemplateStatus, actor: str = Depends(authenticate)):
        try:
            return repository().set_project_template(actor, project_id, request.enabled)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @api.post("/{project_id}/from-template", status_code=201)
    async def instantiate(project_id: UUID, request: NewFromTemplate, actor: str = Depends(authenticate)):
        repo = repository()
        project = await asyncio.to_thread(repo.project, actor, project_id)
        if not project["is_template"]:
            raise HTTPException(422, "该项目当前未登记为模板。")
        async with import_slots():
            with TemporaryDirectory(prefix="vibecatia-template-") as folder:
                return await asyncio.to_thread(_instantiate_template, project_id, request.name, Path(folder), repo, actor, optional_store())

    @api.get("/{project_id}/package")
    def download(project_id: UUID, owner: str = Depends(authenticate)):
        folder = TemporaryDirectory(prefix="vibecatia-package-")
        path = Path(folder.name) / "project.vibecatia"
        try:
            package, artifacts = packages.snapshot(repository(), owner, project_id)
            store = optional_store()
            if artifacts and store is None:
                raise HTTPException(503, "下载这些源文件需要已配置的对象存储。")
            packages.write(path, package, artifacts, store)
            return FileResponse(path, media_type="application/zip", filename=f"project-{project_id}.vibecatia",
                                background=BackgroundTask(folder.cleanup))
        except (ValidationError, ValueError) as error:
            folder.cleanup()
            raise HTTPException(422, _detail(error)) from error
        except (BotoCoreError, ClientError, OSError) as error:
            folder.cleanup()
            raise HTTPException(503, "无法完整读取项目包的源文件。") from error
        except Exception:
            folder.cleanup()
            raise

    @api.post("/import-package", status_code=201)
    async def upload(request: Request, owner: str = Depends(authenticate)):
        limit = "项目包须小于或等于 256 MiB。"
        _check_length(request, packages.MAX_PACKAGE, limit)
        async with import_slots():
            with TemporaryDirectory(prefix="vibecatia-package-import-") as folder:
                directory = Path(folder)
                path = directory / "project.vibecatia"
                await _receive(request, path, packages.MAX_PACKAGE, limit)
                return await asyncio.to_thread(_ingest, path, directory, repository(), owner, optional_store())

    @api.post("/import-step-assembly", status_code=201)
    async def step_assembly(request: Request, filename: Annotated[str, Query(min_length=1, max_length=255)],
                            owner: str = Depends(authenticate)):
        if not filename.lower().endswith(EXTENSIONS["step"]) or any(char in "/\\" or ord(char) < 32 for char in filename):
            raise HTTPException(422, "请选择有效的 STEP 装配文件。")
        store = optional_store()
        if store is None:
            raise HTTPException(503, "导入 STEP 装配需要对象存储。")
        limit = "STEP 文件须小于或等于 25 MiB。"
        _check_length(request, MAX_SOURCE_BYTES, limit)
        async with import_slots():
            with TemporaryDirectory(prefix="vibecatia-step-assembly-") as folder:
                directory = Path(folder)
                path = directory / "source.step"
                await _receive(request, path, MAX_SOURCE_BYTES, limit)
                return await asyncio.to_thread(_ingest_step, path, filename, directory, repository(), owner, store)

    return api
