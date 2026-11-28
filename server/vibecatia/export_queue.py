"""Dispatch durable export records to the configured Redis queue."""

import json
from uuid import UUID

from arq import create_pool
from arq.connections import ArqRedis

from .export_settings import ExportSettings


def serialize_job(data: dict) -> bytes:
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def deserialize_job(data: bytes) -> dict:
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON job object")
    return result


async def enqueue(redis: ArqRedis, queue: str, job_id: UUID):
    await redis.enqueue_job(
        "export_revision", str(job_id), _queue_name=queue,
        _job_id=f"{queue}:{job_id}", _expires=3600,
    )


async def signal_export(settings: ExportSettings, job_id: UUID):
    redis = await create_pool(
        settings.redis_settings(), default_queue_name=settings.queue,
        job_serializer=serialize_job, job_deserializer=deserialize_job,
    )
    try:
        await enqueue(redis, settings.queue, job_id)
    finally:
        await redis.aclose(close_connection_pool=True)
