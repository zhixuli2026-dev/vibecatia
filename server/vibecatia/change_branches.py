"""Store isolated part edits and merge guarded cross-project changes."""

from collections import defaultdict
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field, ValidationError, model_validator

from . import change_merge, model, publication_links
from .assembly_model import Name, Revision
from .repository import CommandConflict, MissingDocument, MissingProject, MissingRevision, ProjectAccessDenied


PartSet = Annotated[dict[UUID, Revision], Field(min_length=1, max_length=12)]


class BranchSubmission(model.Record):
    name: Name
    command_id: UUID
    parts: PartSet


class PartEdit(model.Record):
    version: Annotated[int, Field(ge=0)]
    command_id: UUID
    document: model.Document


class SelectedBranch(model.Record):
    id: UUID
    version: Annotated[int, Field(ge=0)]


class MergeSelection(model.Record):
    branches: Annotated[list[SelectedBranch], Field(min_length=2, max_length=6)]
    heads: PartSet
    choices: dict[UUID, dict[str, str]] = Field(default_factory=dict, max_length=12)
    links: dict[UUID, dict[model.Identifier, Literal["adopt", "keep"]]] = Field(default_factory=dict, max_length=12)

    @model_validator(mode="after")
    def valid_selection(self):
        if len({branch.id for branch in self.branches}) != len(self.branches):
            raise ValueError("请选择不同的变更分支。")
        if not (self.choices.keys() | self.links.keys()) <= self.heads.keys():
            raise ValueError("冲突决议须关联本次合并的零件。")
        return self


class MergeSubmission(MergeSelection):
    command_id: UUID


def _part(connection, project, revision):
    row = connection.execute("SELECT document, measurements FROM revisions WHERE project_id = %s AND revision = %s",
                             (project, revision)).fetchone()
    if row is None:
        raise MissingRevision("零件基线修订不存在。")
    return row


def _branch(connection, scope, identifier, lock=False):
    row = connection.execute("SELECT * FROM change_branches WHERE scope_id = %s AND id = %s" + (" FOR UPDATE" if lock else ""),
                             (scope, identifier)).fetchone()
    if row is None:
        raise MissingDocument("变更分支不存在。")
    return row


def _members(connection, identifier):
    return {row["project_id"]: row["base_revision"] for row in connection.execute(
        "SELECT project_id, base_revision FROM change_branch_parts WHERE branch_id = %s ORDER BY project_id", (identifier,)).fetchall()}


def _edit(connection, identifier, project, version):
    return connection.execute("""SELECT project_id, version, actor, document, measurements FROM change_branch_edits
        WHERE branch_id = %s AND project_id = %s AND version <= %s ORDER BY version DESC LIMIT 1""",
        (identifier, project, version)).fetchone()


def receipt(repository, connection, actor, scope, identifier):
    repository._project(connection, actor, scope)
    row = connection.execute("SELECT * FROM change_branch_merges WHERE scope_id = %s AND id = %s",
                             (scope, identifier)).fetchone()
    if row is None:
        raise MissingDocument("变更合并记录不存在。")
    for project in row["submission"]["heads"]:
        repository._project(connection, actor, UUID(project))
    return {"id": row["id"], "by": row["actor"], "created_at": row["created_at"], "selection": row["submission"], **row["results"]}


class Branches:
    def __init__(self, repository, bind, calculate):
        self.repository = repository
        self.bind = bind
        self.calculate = calculate

    def _public(self, connection, actor, branch):
        members = _members(connection, branch["id"])
        parts = []
        for project, base in members.items():
            info = self.repository._project(connection, actor, project)
            parts.append({"project_id": project, "name": info["name"], "base_revision": base, "head": info["current_revision"],
                          "editable": info["role"] != "viewer"})
        return {key: branch[key] for key in ("id", "name", "actor", "version", "created_at")} | {"parts": parts}

    def list(self, actor, scope):
        with self.repository._connect() as connection:
            self.repository._project(connection, actor, scope)
            rows = connection.execute("SELECT * FROM change_branches WHERE scope_id = %s ORDER BY created_at DESC LIMIT 100", (scope,))
            result = []
            for row in rows:
                try:
                    result.append(self._public(connection, actor, row))
                except MissingProject:
                    continue
            return result

    def create(self, actor, scope, submission):
        with self.repository._connect() as connection:
            self.repository._project(connection, actor, scope, write=True)
            for project, revision in submission.parts.items():
                self.repository._project(connection, actor, project, write=True)
                _part(connection, project, revision)
            identifier = uuid4()
            row = connection.execute("""INSERT INTO change_branches (id, scope_id, name, actor, command_id)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (scope_id, actor, command_id) DO NOTHING RETURNING *""",
                (identifier, scope, submission.name, actor, submission.command_id)).fetchone()
            if row is None:
                row = connection.execute("SELECT * FROM change_branches WHERE scope_id = %s AND actor = %s AND command_id = %s",
                                         (scope, actor, submission.command_id)).fetchone()
                if row["name"] != submission.name or _members(connection, row["id"]) != submission.parts:
                    raise CommandConflict("此命令已用于另一份变更分支。")
            else:
                for project, revision in submission.parts.items():
                    connection.execute("INSERT INTO change_branch_parts VALUES (%s, %s, %s)", (identifier, project, revision))
            return self._public(connection, actor, row)

    def part(self, actor, scope, identifier, project, version=None):
        with self.repository._connect() as connection:
            self.repository._project(connection, actor, scope)
            branch = _branch(connection, scope, identifier)
            members = _members(connection, identifier)
            if project not in members:
                raise MissingProject("变更分支不含该零件。")
            self.repository._project(connection, actor, project)
            version = branch["version"] if version is None else version
            if version > branch["version"]:
                raise MissingRevision("分支版本不存在。")
            current = _edit(connection, identifier, project, version) or _part(connection, project, members[project])
            # Recheck exact upstream permissions before returning a snapshot with baked reference frames.
            self.bind(actor, project, model.Document.model_validate(current["document"]))
            return {"version": version, "base_revision": members[project], "document": current["document"],
                    "measurements": current["measurements"]}

    def stage(self, actor, scope, identifier, project, submission):
        self.repository.project(actor, scope, write=True)
        self.repository.project(actor, project, write=True)
        with self.repository._connect() as connection:
            _branch(connection, scope, identifier)
            members = _members(connection, identifier)
            if project not in members:
                raise MissingProject("变更分支不含该零件。")
        resolved = self.bind(actor, project, submission.document)
        payload = resolved.model_dump(mode="json")
        measurements = self.calculate(project, resolved)
        with self.repository._connect() as connection:
            branch = _branch(connection, scope, identifier, lock=True)
            self._lock_projects(connection, actor, {scope, project})
            prior = connection.execute("SELECT * FROM change_branch_edits WHERE branch_id = %s AND command_id = %s",
                                       (identifier, submission.command_id)).fetchone()
            if prior:
                if (prior["project_id"], prior["actor"], prior["version"], prior["document"]) != (
                        project, actor, submission.version + 1, payload):
                    raise CommandConflict("此命令已用于另一处变更。")
                return {"version": prior["version"], "base_revision": members[project], "document": payload,
                        "measurements": prior["measurements"]}
            if branch["version"] != submission.version:
                raise CommandConflict(f"分支已更新到版本 {branch['version']}，请重新打开后再保存。")
            number = submission.version + 1
            connection.execute("""INSERT INTO change_branch_edits (branch_id, project_id, version, command_id, actor, document, measurements)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""", (identifier, project, number, submission.command_id, actor, Jsonb(payload), Jsonb(measurements)))
            connection.execute("UPDATE change_branches SET version = %s WHERE id = %s", (number, identifier))
            return {"version": number, "base_revision": members[project], "document": payload, "measurements": measurements}

    def _lock_projects(self, connection, actor, projects):
        rows = [self.repository._project(connection, actor, project, write=True) for project in projects]
        return {row["id"]: self.repository._project(connection, actor, row["id"], lock=True, write=True)
                for row in sorted(rows, key=lambda row: (row["parent_project_id"] or row["id"], row["id"]))}

    @staticmethod
    def _selection(connection, scope, request):
        branches = [_branch(connection, scope, choice.id, lock=True) for choice in sorted(request.branches, key=lambda choice: choice.id)]
        members = {row["id"]: _members(connection, row["id"]) for row in branches}
        projects = set().union(*(parts.keys() for parts in members.values()))
        if request.heads.keys() != projects:
            raise CommandConflict("提交的主线修订须覆盖两条分支中的所有零件。")
        return branches, members, projects

    @staticmethod
    def _combine(connection, request, branches, members, projects):
        current = {project: _part(connection, project, request.heads[project])["document"] for project in projects}
        edits = defaultdict(dict)
        baselines = defaultdict(set)
        expected = {item.id: item.version for item in request.branches}
        for branch in branches:
            identifier = branch["id"]
            if branch["version"] != expected[identifier]:
                raise CommandConflict(f"分支「{branch['name']}」已更新到版本 {branch['version']}。请重新预览。")
            for project, baseline in members[identifier].items():
                edit = _edit(connection, identifier, project, branch["version"])
                if edit is not None:
                    edits[project][str(identifier)] = edit["document"]
                    baselines[project].add(baseline)
        candidates = {}
        conflicts = []
        for project in sorted(projects):
            if len(baselines[project]) > 1:
                raise CommandConflict(f"零件 {project} 的分支工作基线不同。请按同一零件修订重新建立变更分支。")
            if not edits[project]:
                candidates[project] = current[project]
                continue
            base = _part(connection, project, next(iter(baselines[project])))["document"]
            choices = request.choices.get(project, {})
            result, issues, used = change_merge.merge_documents(base, {"main": current[project], **edits[project]}, choices)
            if choices.keys() - used:
                raise CommandConflict("部分字段决议已失效，请根据当前的合并预览重新选择。")
            candidates[project] = result
            conflicts.extend({"project_id": project, **issue} for issue in issues)
        return current, candidates, conflicts

    @staticmethod
    def _link_changes(request, current, candidates):
        try:
            documents = {project: model.Document.model_validate(data) for project, data in candidates.items()}
        except ValidationError as error:
            raise HTTPException(422, {"message": "合并后的文档无法再生，请检查特征次序和几何引用。",
                                     "issues": error.errors(include_url=False, include_input=False, include_context=False)}) from error
        advancing = {project for project, data in candidates.items() if data != current[project]}
        edges = {project: dict(publication_links.links(document)) for project, document in documents.items()}
        requested = {(project, feature): action for project, rows in request.links.items() for feature, action in rows.items()}
        while True:
            downstream = {project for (project, feature), action in requested.items()
                          if action == "adopt" and feature in edges[project] and edges[project][feature].project_id in advancing}
            if downstream <= advancing:
                break
            advancing |= downstream
        targeted = {project: request.heads[project] + 1 for project in advancing}
        dependencies = []
        used = set()
        for project, links in edges.items():
            replacements = {}
            for feature, source in links.items():
                if source.project_id not in targeted:
                    continue
                action = requested.get((project, feature))
                next_revision = targeted[source.project_id]
                if action is None:
                    dependencies.append({"project_id": project, "feature": feature, "source_project_id": source.project_id,
                                         "publication": source.publication, "current_revision": source.revision, "proposed_revision": next_revision})
                    continue
                used.add((project, feature))
                if action == "adopt":
                    replacements[feature] = source.model_copy(update={"revision": next_revision})
            documents[project] = publication_links.replace_links(documents[project], replacements)
        if requested.keys() - used:
            raise CommandConflict("部分衍生引用决议已失效，请重新预览后再选择。")
        return documents, targeted, dependencies

    def _evaluate(self, connection, actor, documents, targets):
        pending = set(targets)
        staged = {}

        def read(project, revision):
            self.repository._project(connection, actor, project)
            if targets.get(project) == revision:
                return staged[project]
            row = _part(connection, project, revision)
            return model.Document.model_validate(row["document"]), row["measurements"]

        while pending:
            ready = sorted(project for project in pending if not any(
                source.project_id in pending and targets[source.project_id] == source.revision
                for _, source in publication_links.links(documents[project])))
            if not ready:
                raise HTTPException(422, {"message": "待合并的发布基准引用形成循环。", "project_ids": sorted(map(str, pending))})
            for project in ready:
                try:
                    resolved = publication_links.bind(project, documents[project], read)
                    staged[project] = resolved, self.calculate(project, resolved)
                except publication_links.InvalidLink as error:
                    raise HTTPException(422, {"project_id": str(project), "feature": error.feature, "message": str(error)}) from error
                except HTTPException as error:
                    if error.status_code != 422:
                        raise
                    detail = error.detail if isinstance(error.detail, dict) else {"message": error.detail}
                    raise HTTPException(422, {"project_id": str(project), **detail}) from error
                pending.remove(project)
        return staged

    def merge(self, actor, scope, request, *, write=False):
        with self.repository._connect() as connection:
            self.repository._project(connection, actor, scope, write=True)
            branches, members, projects = self._selection(connection, scope, request)
            current_heads = self._lock_projects(connection, actor, projects | {scope})
            if write:
                payload = request.model_dump(mode="json", exclude={"command_id"})
                prior = connection.execute("""SELECT * FROM change_branch_merges WHERE scope_id = %s AND actor = %s AND command_id = %s""",
                                           (scope, actor, request.command_id)).fetchone()
                if prior:
                    if prior["submission"] != payload:
                        raise CommandConflict("该命令已用于另一份分支合并。")
                    return {"id": prior["id"], **prior["results"]}
            for project, head in request.heads.items():
                if current_heads[project]["current_revision"] != head:
                    raise CommandConflict(f"「{current_heads[project]['name']}」的主线已变为修订 {current_heads[project]['current_revision']}。请重新预览。")
            current, candidates, conflicts = self._combine(connection, request, branches, members, projects)
            if conflicts:
                if write:
                    raise HTTPException(409, {"message": "请先处理所有主线与分支的字段冲突。", "conflicts": conflicts})
                return {"conflicts": conflicts, "dependencies": [], "targets": []}
            documents, targets, dependencies = self._link_changes(request, current, candidates)
            if dependencies and write:
                raise HTTPException(409, {"message": "请选择衍生引用采用新修订还是保留原修订。", "dependencies": dependencies})
            staged = self._evaluate(connection, actor, documents, targets) if not dependencies else {}
            results = {"conflicts": [], "dependencies": dependencies, "targets": [
                {"project_id": str(project), "name": current_heads[project]["name"], "revision": targets[project],
                 **({"measurements": staged[project][1]} if project in staged else {})} for project in sorted(targets)]}
            if write:
                if not staged:
                    raise CommandConflict("所选分支没有可合入主线的新变更。")
                for project, (document, measurements) in staged.items():
                    head = request.heads[project]
                    self.repository._publish(connection, project, head, uuid4(), document.model_dump(mode="json"), measurements, undo=head)
                identifier = uuid4()
                connection.execute("INSERT INTO change_branch_merges (id, scope_id, actor, command_id, submission, results) VALUES (%s, %s, %s, %s, %s, %s)",
                                   (identifier, scope, actor, request.command_id, Jsonb(payload), Jsonb(results)))
                return {"id": identifier, **results}
            return results


def router(repository, authenticate, bind, calculate):
    routes = APIRouter(prefix="/api/projects/{scope}/change-branches")

    def branches():
        return Branches(repository(), bind, calculate)

    @routes.get("")
    def listing(scope: UUID, actor: str = Depends(authenticate)):
        return branches().list(actor, scope)

    @routes.post("", status_code=201)
    def create(scope: UUID, request: BranchSubmission, actor: str = Depends(authenticate)):
        return branches().create(actor, scope, request)

    @routes.post("/merge/preview")
    def preview(scope: UUID, request: MergeSelection, actor: str = Depends(authenticate)):
        return branches().merge(actor, scope, request)

    @routes.post("/merge", status_code=201)
    def merge(scope: UUID, request: MergeSubmission, actor: str = Depends(authenticate)):
        return branches().merge(actor, scope, request, write=True)

    @routes.get("/merges")
    def merges(scope: UUID, actor: str = Depends(authenticate)):
        storage = repository()
        with storage._connect() as connection:
            storage._project(connection, actor, scope)
            identifiers = connection.execute("SELECT id FROM change_branch_merges WHERE scope_id = %s ORDER BY created_at DESC LIMIT 100",
                                             (scope,)).fetchall()
            visible = []
            for row in identifiers:
                try:
                    item = receipt(storage, connection, actor, scope, row["id"])
                except MissingProject:
                    continue
                visible.append({key: item[key] for key in ("id", "created_at")} | {"targets": [
                    {key: entry[key] for key in ("project_id", "name", "revision")} for entry in item["targets"]]})
            return visible

    @routes.get("/merge/{identifier}")
    def audit(scope: UUID, identifier: UUID, actor: str = Depends(authenticate)):
        storage = repository()
        with storage._connect() as connection:
            return receipt(storage, connection, actor, scope, identifier)

    @routes.get("/{identifier}/parts/{project}")
    def part(scope: UUID, identifier: UUID, project: UUID, version: Annotated[int | None, Field(ge=0)] = None,
             actor: str = Depends(authenticate)):
        return branches().part(actor, scope, identifier, project, version)

    @routes.post("/{identifier}/parts/{project}", status_code=201)
    def stage(scope: UUID, identifier: UUID, project: UUID, request: PartEdit, actor: str = Depends(authenticate)):
        return branches().stage(actor, scope, identifier, project, request)

    return routes
