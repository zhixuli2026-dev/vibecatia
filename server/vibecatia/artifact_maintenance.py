"""Reconcile abandoned CAD task attempts with PostgreSQL and S3."""

import argparse
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from psycopg.rows import dict_row

from .document_exports import filename as document_filename
from .backup import _configuration


GUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
ATTEMPT_KEY = re.compile(rf"projects/({GUID})/(exports|preview|analysis)/({GUID})/({GUID})/([a-z0-9.-]+)")


def expected_name(row):
    if row["format"] == "preview":
        return "preview", "sheet.json" if row["task_input"]["kind"] == "drawing" else "preview.glb"
    if row["format"] in ("static", "shell_frequency"):
        return "analysis", "result.json"
    if row["format"] == "document_export":
        return "exports", document_filename(row["task_input"])
    return "exports", f"revision-{row['revision']}.{row['format']}"


def reconcile(database, store, *, older_than, apply=False):
    totals = {"examined": 0, "removable": 0, "deleted": 0}
    pages = store.client.get_paginator("list_objects_v2").paginate(Bucket=store.bucket, Prefix="projects/")
    with psycopg.connect(database, row_factory=dict_row, autocommit=True) as connection:
        for page in pages:
            for item in page.get("Contents", []):
                key = item["Key"]
                if item["LastModified"] >= older_than or not (match := ATTEMPT_KEY.fullmatch(key)):
                    continue
                project, folder, job, attempt, filename = match.groups()
                totals["examined"] += 1
                row = connection.execute("""
                    SELECT format, revision, task_input, artifact, status, attempt_id FROM export_jobs
                    WHERE project_id = %s AND id = %s
                """, (project, job)).fetchone()
                if row is None or expected_name(row) != (folder, filename):
                    continue
                if (row["artifact"] or {}).get("key") == key or (row["status"] == "running" and row["attempt_id"] == UUID(attempt)):
                    continue
                totals["removable"] += 1
                if apply:
                    store.delete(key)
                    totals["deleted"] += 1
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=48, help="minimum age, at least 24 hours")
    parser.add_argument("--apply", action="store_true", help="delete identified abandoned attempts")
    args = parser.parse_args()
    if not 24 <= args.hours <= 8760:
        parser.error("--hours 应在 24 至 8760 小时之间。")
    try:
        database, store = _configuration()
        report = reconcile(database, store, older_than=datetime.now(UTC) - timedelta(hours=args.hours), apply=args.apply)
    except (BotoCoreError, ClientError, psycopg.Error, ValueError) as error:
        parser.exit(1, f"对象对账失败 · {type(error).__name__}\n")
    print(" · ".join(f"{label} {value}" for label, value in report.items()))


if __name__ == "__main__":
    main()
