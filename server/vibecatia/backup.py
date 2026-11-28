"""Joint PostgreSQL and S3 archive for a dedicated VibeCATIA environment."""

import argparse
import json
import os
import re
from contextlib import closing
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import which
from subprocess import DEVNULL, run
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from pydantic import Field, StringConstraints

from .artifacts import ArtifactSettings, ArtifactStore
from .model import Record


CHUNK = 1024 * 1024
RESTORE_LOCK = 729228123617340108
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class File(Record):
    sha256: Digest
    size: Annotated[int, Field(gt=0)]


class Object(File):
    key: Annotated[str, StringConstraints(min_length=20, max_length=1024)]
    format: Literal["step", "iges", "stl", "glb", "dxf", "xyz", "json", "pdf", "zip"]


class Manifest(Record):
    schema_version: Literal["vibecatia-backup-1"] = "vibecatia-backup-1"
    created_at: datetime
    migration: str
    database: File
    objects: list[Object]


def _file(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"缺少归档文件 {path.name}。")
    with path.open("rb") as source:
        return File(size=path.stat().st_size, sha256=file_digest(source, "sha256").hexdigest())


def _valid_object(artifact):
    raw = artifact["key"]
    if not re.fullmatch(r"projects/[a-f0-9-]{36}/[A-Za-z0-9_./-]+", raw) or ".." in raw.split("/"):
        raise ValueError("归档对象必须位于 VibeCATIA 项目路径下。")
    extension = artifact.get("format") or raw.rsplit(".", 1)[-1]
    return Object(key=raw, size=artifact["size"], sha256=artifact["sha256"], format=extension)


def _objects(connection):
    rows = connection.execute("""
        SELECT artifact FROM project_assets
        UNION ALL
        SELECT artifact FROM export_jobs WHERE status = 'succeeded' AND artifact IS NOT NULL
    """).fetchall()
    values = {}
    for row in rows:
        item = _valid_object(row["artifact"])
        previous = values.setdefault(item.key, item)
        if item != previous:
            raise ValueError("同一对象键存在相互冲突的校验记录。")
    return [values[key] for key in sorted(values)]


def _client(tool, database, arguments, *, stdout=DEVNULL):
    executable = which(tool)
    if not executable:
        raise ValueError(f"找不到 PostgreSQL 客户端 {tool}。")
    options = conninfo_to_dict(database)
    if any("\n" in value or "\r" in value for value in options.values()):
        raise ValueError("数据库连接参数不得包含换行。")
    with TemporaryDirectory(prefix="vibecatia-pg-service-") as directory:
        service = Path(directory) / "pg-service.conf"
        text = "[vibecatia_archive]\n" + "".join(f"{key}={value}\n" for key, value in options.items())
        service.write_text(text, encoding="utf-8")
        service.chmod(0o600)
        environment = {**os.environ, "PGSERVICEFILE": str(service), "PGSERVICE": "vibecatia_archive"}
        child = run([executable, "--no-password", *arguments], env=environment, stdout=stdout, stderr=DEVNULL, check=False)
        if child.returncode != 0:
            raise ValueError(f"{tool} 执行失败，退出码 {child.returncode}。")


def create(database, store, destination):
    destination = destination.resolve()
    if destination.exists():
        raise ValueError("备份目录已存在，请指定新目录。")
    with TemporaryDirectory(prefix=".vibecatia-backup-", dir=destination.parent) as directory:
        archive = Path(directory)
        (archive / "objects").mkdir()
        dump = archive / "database.dump"
        with psycopg.connect(database, row_factory=dict_row) as connection:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            migration = connection.execute("SELECT version_num FROM alembic_version").fetchone()["version_num"]
            items = _objects(connection)
            snapshot = connection.execute("SELECT pg_export_snapshot() AS token").fetchone()["token"]
            _client("pg_dump", database, ["--format=custom", "--schema=public", "--no-owner", "--no-privileges",
                                          "--snapshot=" + snapshot, "--file=" + str(dump)])
        for item in items:
            path = archive / "objects" / item.sha256
            if path.exists():
                if path.stat().st_size != item.size:
                    raise ValueError("重复对象的字节长度不一致。")
                continue
            digest, size = sha256(), 0
            with closing(store.get(item.model_dump())) as source, path.open("xb") as target:
                for chunk in source.iter_chunks(CHUNK):
                    target.write(chunk)
                    size += len(chunk)
                    digest.update(chunk)
                target.flush()
                os.fsync(target.fileno())
            if digest.hexdigest() != item.sha256 or size != item.size:
                raise ValueError("S3 对象内容未通过备份校验。")
        manifest = Manifest(created_at=datetime.now(UTC), migration=migration, database=_file(dump), objects=items)
        with (archive / "manifest.json").open("x", encoding="utf-8") as index:
            index.write(manifest.model_dump_json(indent=2) + "\n")
            index.flush()
            os.fsync(index.fileno())
        if destination.exists():
            raise ValueError("备份目录已存在，请指定新目录。")
        archive.rename(destination)
        return manifest


def verify(archive):
    manifest = Manifest.model_validate_json((archive / "manifest.json").read_bytes())
    if _file(archive / "database.dump") != manifest.database:
        raise ValueError("PostgreSQL 备份文件校验失败。")
    seen = {}
    keys = set()
    for item in manifest.objects:
        _valid_object(item.model_dump())
        if item.key in keys:
            raise ValueError("备份包含重复的对象键。")
        keys.add(item.key)
        if item.sha256 not in seen:
            seen[item.sha256] = _file(archive / "objects" / item.sha256)
        if seen[item.sha256] != File(size=item.size, sha256=item.sha256):
            raise ValueError(f"归档对象 {item.sha256} 校验失败。")
    return manifest


def _restore_database(database, dump):
    with TemporaryDirectory(prefix="vibecatia-restore-index-") as directory:
        index = Path(directory) / "toc.list"
        with index.open("wb") as output:
            _client("pg_restore", database, ["--list", str(dump)], stdout=output)
        public_schema = re.compile(rb"^\d+;\s+\d+\s+\d+\s+SCHEMA - public(?:\s|$)")
        entries = index.read_bytes().splitlines(keepends=True)
        index.write_bytes(b"".join(entry for entry in entries if not public_schema.match(entry)))
        _client("pg_restore", database, ["--dbname=service=vibecatia_archive", "--single-transaction",
                                         "--no-owner", "--no-privileges", "--use-list=" + str(index), str(dump)])


def restore(database, store, archive):
    manifest = verify(archive)
    with psycopg.connect(database, row_factory=dict_row, autocommit=True) as connection:
        connection.execute("SELECT pg_advisory_lock(%s)", (RESTORE_LOCK,))
        if connection.execute("SELECT 1 FROM pg_tables WHERE schemaname = 'public' LIMIT 1").fetchone():
            raise ValueError("恢复目标必须是空的 VibeCATIA 数据库。")
        if store.client.list_objects_v2(Bucket=store.bucket, MaxKeys=1).get("KeyCount", 0):
            raise ValueError("恢复目标必须是空的 VibeCATIA 存储桶。")
        copied = []
        try:
            for item in manifest.objects:
                uploaded = store.put(item.key, archive / "objects" / item.sha256, item.format)
                copied.append(item.key)
                if (uploaded["sha256"], uploaded["size"]) != (item.sha256, item.size):
                    raise ValueError("恢复的对象与清单不一致。")
            _restore_database(database, archive / "database.dump")
        except Exception:
            for key in copied:
                store.delete(key)
            raise
        with connection.transaction():
            if _objects(connection) != sorted(manifest.objects, key=lambda item: item.key):
                raise ValueError("恢复数据库中的对象引用与备份清单不同。")
            connection.execute("""
                UPDATE export_jobs SET status='queued', attempt_id=NULL, lease_until=NULL, updated_at=now()
                WHERE status='running'
            """)
    return manifest


def _configuration():
    database = os.environ.get("VIBECATIA_DATABASE_URL")
    names = ("ENDPOINT", "BUCKET", "ACCESS_KEY", "SECRET_KEY")
    settings = [os.environ.get("VIBECATIA_S3_" + name) for name in names]
    if not database or not all(settings):
        raise ValueError("配置 VibeCATIA 的数据库和 S3 环境变量后再执行。")
    return database, ArtifactStore(ArtifactSettings(*settings))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "verify", "restore"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            manifest = verify(args.directory)
        else:
            database, store = _configuration()
            action = create if args.command == "create" else restore
            manifest = action(database, store, args.directory)
    except (BotoCoreError, ClientError, psycopg.Error) as error:
        parser.exit(1, f"备份或恢复失败 · {type(error).__name__}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"备份或恢复失败 · {error}\n")
    print(f"{args.command} · {manifest.migration} · {len(manifest.objects)} objects")


if __name__ == "__main__":
    main()
