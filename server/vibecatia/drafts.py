"""Version a private recovery snapshot independently of engineering revisions."""

import json
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field

from .model import Record
from .repository import MissingDocument, RevisionConflict


DocumentKind = Literal["assemblies", "drawings"]
MAX_DRAFT_BYTES = 4 * 1024 * 1024
REQUIRED = {
    "part": {"features": list, "parameters": dict, "outputs": list},
    "assembly": {"instances": list},
    "drawing": {"title": str, "views": list, "notes": list},
}


class Version(Record):
    draft_version: UUID | None


class Snapshot(Version):
    base_revision: Annotated[int, Field(ge=0)]
    document: dict


class DraftConflict(ValueError):
    def __init__(self, current_version):
        super().__init__("Personal draft changed")
        self.current_version = current_version


def _target(repository, connection, actor, project, kind, identifier, *, lock=False):
    row = repository._project(connection, actor, project, lock=lock, write=True)
    if kind == "part":
        return row["current_revision"]
    row = connection.execute(
        """SELECT current_revision FROM project_documents
           WHERE project_id = %s AND id = %s AND kind = %s""",
        (project, identifier, kind),
    ).fetchone()
    if row is None:
        raise MissingDocument("Document not found")
    return row["current_revision"]


def _snapshot(connection, key):
    return connection.execute(
        """SELECT draft_version, base_revision, document, updated_at FROM personal_drafts
           WHERE project_id = %s AND document_id = %s AND kind = %s AND actor = %s""",
        key,
    ).fetchone()


def _check(existing, expected):
    current = existing["draft_version"] if existing else None
    if current != expected:
        raise DraftConflict(current)


def router(repository, authenticate):
    api = APIRouter(prefix="/api/projects/{project_id}")

    def execute(actor, project, kind, identifier, request=None):
        key = (project, identifier, kind, actor)
        repo = repository()
        try:
            with repo._connect() as connection:
                current = _target(repo, connection, actor, project, kind, identifier, lock=request is not None)
                existing = _snapshot(connection, key)
                if request is None:
                    return existing
                _check(existing, request.draft_version)
                if not isinstance(request, Snapshot):
                    connection.execute(
                        """DELETE FROM personal_drafts
                           WHERE project_id = %s AND document_id = %s AND kind = %s AND actor = %s""",
                        key,
                    )
                    return {"discarded": True}
                if request.base_revision > current:
                    raise RevisionConflict(current)
                payload = request.document
                if any(not isinstance(payload.get(field), expected) for field, expected in REQUIRED[kind].items()):
                    raise HTTPException(422, "草稿与当前文档类型不匹配。")
                try:
                    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
                except (RecursionError, ValueError, UnicodeError) as error:
                    raise HTTPException(422, "草稿中存在无效值。") from error
                if len(raw) > MAX_DRAFT_BYTES:
                    raise HTTPException(413, "单个草稿上限为 4 MiB。")
                return connection.execute(
                    """INSERT INTO personal_drafts
                       (project_id, document_id, kind, actor, draft_version, base_revision, document)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (project_id, document_id, kind, actor) DO UPDATE SET
                         draft_version = EXCLUDED.draft_version, base_revision = EXCLUDED.base_revision,
                         document = EXCLUDED.document, updated_at = now()
                       RETURNING draft_version, base_revision, document, updated_at""",
                    (*key, uuid4(), request.base_revision, Jsonb(payload)),
                ).fetchone()
        except DraftConflict as error:
            raise HTTPException(409, {"code": "draft_conflict",
                                      "current_version": str(error.current_version) if error.current_version else None,
                                      "message": "另一页面已更新个人草稿。"}) from error

    kinds = {"assemblies": "assembly", "drawings": "drawing"}

    @api.get("/draft")
    def read_part(project_id: UUID, actor: str = Depends(authenticate)):
        return execute(actor, project_id, "part", project_id)

    @api.post("/draft")
    def save_part(project_id: UUID, request: Snapshot, actor: str = Depends(authenticate)):
        return execute(actor, project_id, "part", project_id, request)

    @api.post("/draft/discard")
    def discard_part(project_id: UUID, request: Version, actor: str = Depends(authenticate)):
        return execute(actor, project_id, "part", project_id, request)

    @api.get("/{collection}/{document_id}/draft")
    def read_document(project_id: UUID, collection: DocumentKind, document_id: UUID, actor: str = Depends(authenticate)):
        return execute(actor, project_id, kinds[collection], document_id)

    @api.post("/{collection}/{document_id}/draft")
    def save_document(project_id: UUID, collection: DocumentKind, document_id: UUID, request: Snapshot,
                      actor: str = Depends(authenticate)):
        return execute(actor, project_id, kinds[collection], document_id, request)

    @api.post("/{collection}/{document_id}/draft/discard")
    def discard_document(project_id: UUID, collection: DocumentKind, document_id: UUID, request: Version,
                         actor: str = Depends(authenticate)):
        return execute(actor, project_id, kinds[collection], document_id, request)

    return api
