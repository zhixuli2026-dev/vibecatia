"""Impact discovery and coordinated, transactional engineering releases."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, model_validator

from . import assembly_model, document_exports, engineering_releases, model, publication_links
from .agent import ReleaseSelection
from .documents import DocumentStore
from .repository import CommandConflict, MissingAsset, MissingDocument, MissingProject, MissingRevision, ProjectAccessDenied


class Member(ReleaseSelection):
    project_id: UUID
    reviewers: list[engineering_releases.UserName] = Field(min_length=1, max_length=5)
    effectivity: document_exports.ReleaseEffectivity | None = None

    @model_validator(mode="after")
    def distinct_reviewers(self):
        if len(set(self.reviewers)) != len(self.reviewers):
            raise ValueError("审核人必须各不相同。")
        return self


class Submission(model.Record):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    command_id: UUID
    part: assembly_model.PartSource
    members: list[Member] = Field(min_length=2, max_length=12)

    @model_validator(mode="after")
    def distinct_projects(self):
        if len({member.project_id for member in self.members}) != len(self.members):
            raise ValueError("联合发布的每个项目应指定一份工程图。")
        return self


class Groups:
    def __init__(self, repository):
        self.repository = repository
        self.releases = engineering_releases.Releases(repository)

    def impact(self, actor, part_id, revision):
        self.repository.revision(actor, part_id, revision)
        target = assembly_model.PartSource(kind="part", project_id=part_id, revision=revision)
        cache = {}
        names = {}

        def read_part(source):
            if source not in cache:
                if source.project_id not in names:
                    names[source.project_id] = self.repository.project(actor, source.project_id)["name"]
                row = self.repository.revision(actor, source.project_id, source.revision)
                cache[source] = names[source.project_id], model.Document.model_validate(row["document"])
            return cache[source]

        affected = []
        with self.repository._connect() as connection:
            for project in self.repository.list_projects(actor):
                project_id = project["id"]
                choices = []
                for drawing in DocumentStore(self.repository, "drawing").listing(actor, project_id):
                    number = drawing["current_revision"]
                    if not number:
                        continue
                    delivery = document_exports.DrawingDelivery(kind="drawing", document_id=drawing["id"], revision=number, format="pdf")
                    try:
                        preview, definitions, _ = document_exports.inputs(self.repository, actor, project_id, delivery)
                        source = preview.document.source
                        if not isinstance(source, assembly_model.AssemblySource):
                            continue
                        trace = publication_links.trace_part(definitions, target, read_part)
                    except (MissingProject, MissingDocument, MissingRevision, MissingAsset, ProjectAccessDenied):
                        continue
                    except HTTPException as error:
                        if error.status_code not in (404, 422):
                            raise
                        continue
                    revisions = trace.revisions
                    if revisions:
                        related_names = {item.project_id: (definitions[item] if item in definitions else cache[item])[0]
                                         for item in trace.sources}
                        choices.append({"id": drawing["id"], "name": drawing["name"], "revision": number,
                                        "assembly_id": source.assembly_id, "assembly_revision": source.revision,
                                        "part_revisions": revisions, "adopted": revisions == [revision],
                                        "part_trace": trace, "part_names": related_names,
                                        "assembly_current": DocumentStore(self.repository, "assembly")._get(
                                            connection, actor, project_id, source.assembly_id)["current_revision"]})
                if choices:
                    roles = self.releases._members(connection, project_id)
                    policy = self.releases._policy(connection, project_id)
                    editable = project["role"] != "viewer"
                    affected.append({"id": project_id, "name": project["name"], "editable": editable, "drawings": choices,
                                     "reviewers": sorted(roles.keys() - {actor}) if editable else [], "policy": policy})
        return affected

    def _target(self, connection, actor, part):
        self.repository._project(connection, actor, part.project_id)
        row = connection.execute("SELECT 1 FROM revisions WHERE project_id = %s AND revision = %s",
                                 (part.project_id, part.revision)).fetchone()
        if row is None:
            raise MissingRevision("共用件修订不存在。")

    @staticmethod
    def _group(connection, identifier, *, lock=False):
        row = connection.execute("SELECT * FROM engineering_release_groups WHERE id = %s" + (" FOR UPDATE" if lock else ""),
                                 (identifier,)).fetchone()
        if row is None:
            raise MissingDocument("未找到联合发布单。")
        return row

    def _members(self, connection, identifier):
        return self.releases._select(connection, "r.group_id = %s ORDER BY r.project_id", (identifier,)).fetchall()

    def _permissions(self, connection, actor, group, *, write=False):
        selection = group["submission"]
        self._target(connection, actor, assembly_model.PartSource.model_validate(selection["part"]))
        projects = sorted(UUID(member["project_id"]) for member in selection["members"])
        roots = {project: self.releases._root(connection, actor, project, lock=write, write=write) for project in projects}
        manager = all(row["role"] != "viewer" for row in roots.values()) and (
            actor == group["requester"] or all(row["role"] == "owner" for row in roots.values()))
        if write and not manager:
            raise ProjectAccessDenied("仅提交人或所有参与项目的所有者可管理联合发布。")
        return roots, manager

    def _public(self, group, members, roots, manager):
        state = group["state"]
        if state == "in_review":
            statuses = {row["state"] for row in members}
            state = "rejected" if "rejected" in statuses else "approved" if statuses == {"approved"} else "in_review"
        return {"id": group["id"], "title": group["submission"]["title"], "part": group["submission"]["part"],
                "requester": group["requester"], "state": state, "created_at": group["created_at"],
                "frozen_at": group["frozen_at"], "frozen_by": group["frozen_by"], "can_manage": manager,
                "members": [{"project_id": row["project_id"], "project_name": roots[row["project_id"]]["name"],
                             **self.releases._public(row)} for row in members]}

    def listing(self, actor, project):
        with self.repository._connect() as connection:
            self.releases._root(connection, actor, project)
            rows = connection.execute("""SELECT g.* FROM engineering_release_groups g
                JOIN engineering_releases r ON r.group_id = g.id AND r.project_id = %s
                ORDER BY g.created_at DESC, g.id DESC LIMIT 100""", (project,)).fetchall()
            results = []
            for group in rows:
                try:
                    roots, manager = self._permissions(connection, actor, group)
                except (MissingProject, MissingRevision, ProjectAccessDenied):
                    continue
                results.append(self._public(group, self._members(connection, group["id"]), roots, manager))
            return results

    def _current(self, connection, actor, project, delivery):
        for kind, identifier, number in (("drawing", delivery.document_id, delivery.revision),
                                         ("assembly", delivery.assembly_id, delivery.assembly_revision)):
            row = DocumentStore(self.repository, kind)._get(connection, actor, project, identifier)
            if row["current_revision"] != number:
                raise CommandConflict(f"{row['name']} 的基线已推进至修订 {row['current_revision']}，请按最新基线提审。")

    def submit(self, actor, request):
        with self.repository._connect() as connection:
            self._target(connection, actor, request.part)
            roots = {member.project_id: self.releases._root(connection, actor, member.project_id, lock=True, write=True)
                     for member in sorted(request.members, key=lambda member: member.project_id)}
            submission = request.model_dump(mode="json", exclude={"command_id"})
            submission["members"].sort(key=lambda member: member["project_id"])
            identifier = uuid4()
            group = connection.execute("""INSERT INTO engineering_release_groups (id, requester, command_id, submission)
                VALUES (%s, %s, %s, %s) ON CONFLICT (requester, command_id) DO NOTHING RETURNING *""",
                (identifier, actor, request.command_id, Jsonb(submission))).fetchone()
            if group is None:
                group = connection.execute("""SELECT * FROM engineering_release_groups WHERE requester = %s AND command_id = %s""",
                                           (actor, request.command_id)).fetchone()
                if group["submission"] != submission:
                    raise CommandConflict("该命令已经用于另一份联合发布。")
                return self._public(group, self._members(connection, group["id"]), roots, True)
            for member in request.members:
                item = engineering_releases.Submission(drawing_id=member.drawing_id, drawing_revision=member.drawing_revision,
                    reviewers=member.reviewers, effectivity=member.effectivity, command_id=uuid4())
                delivery = document_exports.pin_release(self.repository, actor, member.project_id, item)
                self._current(connection, actor, member.project_id, delivery)
                self.releases._create(connection, actor, member.project_id, item, item.model_dump(mode="json", exclude={"command_id"}),
                                      group_id=identifier, delivery=delivery, required_part=request.part)
            return self._public(group, self._members(connection, identifier), roots, True)

    def freeze(self, actor, identifier):
        with self.repository._connect() as connection:
            group = self._group(connection, identifier, lock=True)
            roots, _ = self._permissions(connection, actor, group, write=True)
            members = self._members(connection, identifier)
            if group["state"] == "withdrawn":
                raise CommandConflict("已撤回的联合发布单无法冻结。")
            retry = group["state"] == "frozen"
            if not retry and any(row["state"] != "approved" for row in members):
                raise CommandConflict("每个项目均通过会签后才能冻结整组。")
            when = connection.execute("SELECT now() AS time").fetchone()["time"]
            jobs = []
            for row in members:
                project = row["project_id"]
                if not retry:
                    self._current(connection, actor, project, document_exports.ReleaseDelivery.model_validate(row["delivery"]))
                _, job = self.releases._freeze(connection, actor, project, roots[project], row, when=when)
                jobs.append(job)
            if not retry:
                group = connection.execute("""UPDATE engineering_release_groups SET state = 'frozen', frozen_at = %s, frozen_by = %s
                    WHERE id = %s RETURNING *""", (when, actor, identifier)).fetchone()
            return self._public(group, self._members(connection, identifier), roots, True), jobs

    def withdraw(self, actor, identifier):
        with self.repository._connect() as connection:
            group = self._group(connection, identifier, lock=True)
            roots, _ = self._permissions(connection, actor, group, write=True)
            if group["state"] == "frozen":
                raise CommandConflict("已冻结的联合发布不可撤回。")
            if group["state"] != "withdrawn":
                connection.execute("""UPDATE engineering_releases SET state = 'withdrawn'
                    WHERE group_id = %s AND state IN ('in_review', 'approved')""", (identifier,))
                group = connection.execute("UPDATE engineering_release_groups SET state = 'withdrawn' WHERE id = %s RETURNING *",
                                           (identifier,)).fetchone()
            return self._public(group, self._members(connection, identifier), roots, True)

    def manifest(self, actor, identifier):
        with self.repository._connect() as connection:
            group = self._group(connection, identifier)
            self._permissions(connection, actor, group)
            members = self._members(connection, identifier)
            if group["state"] != "frozen" or any(row["export_status"] != "succeeded" for row in members):
                raise CommandConflict("全部项目的交付包生成后才能下载联合清单。")
            result = []
            checked_parts = set()
            for row in members:
                project = row["project_id"]
                file = self.repository._export_job(connection, actor, project, row["export_job"], False)["artifact"]
                delivery = document_exports.ReleaseDelivery.model_validate(row["delivery"])
                entry = {"project_id": project, "release_id": row["id"],
                         "drawing": {"id": delivery.document_id, "revision": delivery.revision},
                         "assembly": {"id": delivery.assembly_id, "revision": delivery.assembly_revision},
                         "effectivity": delivery.effectivity,
                         "file": {"job_id": row["export_job"], "size": file["size"], "sha256": file["sha256"]}}
                if trace := delivery.part_trace:
                    for source in trace.sources - checked_parts:
                        self._target(connection, actor, source)
                    checked_parts.update(trace.sources)
                    entry["part_trace"] = trace
                result.append(entry)
            return {"format": "vibecatia-joint-release-1", "id": identifier, "title": group["submission"]["title"],
                    "part": group["submission"]["part"], "frozen_at": group["frozen_at"], "frozen_by": group["frozen_by"],
                    "deliveries": result}
