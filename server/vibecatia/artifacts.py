"""Store and stream immutable CAD sources and exports through an S3-compatible API."""

from contextlib import closing
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
from pathlib import Path
from uuid import UUID

import boto3
from botocore.config import Config


MEDIA_TYPES = {"step": "application/step", "iges": "model/iges", "dxf": "image/vnd.dxf", "xyz": "text/plain",
               "stl": "model/stl", "glb": "model/gltf-binary", "json": "application/json", "pdf": "application/pdf",
               "zip": "application/zip"}


@dataclass(frozen=True)
class ArtifactSettings:
    endpoint: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)


class ArtifactStore:
    def __init__(self, settings: ArtifactSettings):
        self.bucket = settings.bucket
        self.client = boto3.client(
            "s3", endpoint_url=settings.endpoint,
            aws_access_key_id=settings.access_key, aws_secret_access_key=settings.secret_key,
            region_name="us-east-1",
            config=Config(
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                connect_timeout=5, read_timeout=20,
                retries={"max_attempts": 1},
            ),
        )

    def put(self, key: str, path: Path, format: str) -> dict:
        size = path.stat().st_size
        if size == 0:
            raise ValueError("Cannot store an empty file")
        with path.open("rb") as source:
            checksum = file_digest(source, "sha256").hexdigest()
            source.seek(0)
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=source, ContentLength=size,
                ContentType=MEDIA_TYPES[format], Metadata={"sha256": checksum},
            )
        stored = self.client.head_object(Bucket=self.bucket, Key=key)
        if stored["ContentLength"] != size or stored.get("Metadata", {}).get("sha256") != checksum:
            raise ValueError("The stored artifact does not match the file")
        return {"key": key, "size": size, "sha256": checksum}

    def get(self, artifact: dict):
        data = self.client.get_object(Bucket=self.bucket, Key=artifact["key"])
        if data["ContentLength"] != artifact["size"] or data.get("Metadata", {}).get("sha256") != artifact["sha256"]:
            data["Body"].close()
            raise ValueError("The stored artifact does not match its recorded metadata")
        return data["Body"]

    def materialize_sources(self, directory: Path, artifacts: dict[UUID, dict]) -> dict[UUID, Path]:
        paths = source_paths(directory, artifacts)
        for identifier, artifact in artifacts.items():
            digest = sha256()
            with closing(self.get(artifact)) as body, paths[identifier].open("wb") as file:
                for chunk in body.iter_chunks(1024 * 1024):
                    digest.update(chunk)
                    file.write(chunk)
            if digest.hexdigest() != artifact["sha256"]:
                raise ValueError("The geometry source failed its content checksum")
        return paths

    def delete(self, key: str):
        self.client.delete_object(Bucket=self.bucket, Key=key)


def source_paths(directory: Path, identifiers) -> dict[UUID, Path]:
    return {identifier: directory / f"{identifier}.cad" for identifier in identifiers}
