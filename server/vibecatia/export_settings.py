"""Settings shared by the HTTP dispatcher and the ARQ worker."""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from arq.connections import RedisSettings

from .artifacts import ArtifactSettings


@dataclass(frozen=True)
class ExportSettings:
    redis_url: str = field(repr=False)
    queue: str
    artifacts: ArtifactSettings

    @classmethod
    def from_environment(cls) -> "ExportSettings | None":
        redis = os.environ.get("VIBECATIA_REDIS_URL", "").strip()
        endpoint = os.environ.get("VIBECATIA_S3_ENDPOINT", "").strip()
        bucket = os.environ.get("VIBECATIA_S3_BUCKET", "").strip()
        access = os.environ.get("VIBECATIA_S3_ACCESS_KEY", "")
        secret = os.environ.get("VIBECATIA_S3_SECRET_KEY", "")
        if not any((redis, endpoint, bucket, access, secret)):
            return None
        if not all((redis, endpoint, bucket, access, secret)):
            raise RuntimeError("Configure VIBECATIA_REDIS_URL together with the VIBECATIA_S3 settings")
        if urlsplit(endpoint).scheme not in {"http", "https"}:
            raise RuntimeError("VIBECATIA_S3_ENDPOINT must be an HTTP(S) endpoint")
        queue = os.environ.get("VIBECATIA_EXPORT_QUEUE", "vibecatia:exports").strip()
        if not queue:
            raise RuntimeError("VIBECATIA_EXPORT_QUEUE must have a name")
        return cls(redis, queue, ArtifactSettings(endpoint, bucket, access, secret))

    def redis_settings(self) -> RedisSettings:
        settings = RedisSettings.from_dsn(self.redis_url)
        settings.conn_timeout = 3
        settings.conn_retries = 1
        return settings
