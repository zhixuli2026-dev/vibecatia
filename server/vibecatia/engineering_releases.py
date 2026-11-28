"""Lock the project's saved design before requesting approval from named members."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, model_validator

from . import document_exports, model
from .agent import ReleaseSelection
from .documents import DocumentStore
from .repository import CommandConflict, MissingDocument, ProjectAccessDenied


UserName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Submission(ReleaseSelection):
    command_id: UUID
    reviewers: Annotated[list[UserName], Field(min_length=1, max_length=5)]
    supersedes: UUID | None = None
    effectivity: document_exports.ReleaseEffectivity | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def distinct_reviewers(self):
        if len(set(self.reviewers)) != len(self.reviewers):
            raise ValueError("审核人必须各不相同。")
        return self


class Vote(model.Record):
    command_id: UUID
    decision: Literal["approve", "reject"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""

    @model_validator(mode="after")
    def reject_with_reason(self):
        if self.decision == "reject" and not self.note:
            raise ValueError("驳回时请填写需要修改的内容。")
        return self


class PolicyChange(model.Record):
    base_version: Annotated[int, Field(ge=0)]
    rules: document_exports.ReleaseRules


class Releases:
    def __init__(self, repository):
        self.repository = repository

    def _root(self, connection, actor, project, *, lock=False, write=False):
        row = self.repository._project(connection, actor, project, lock=lock, write=write)
        if row["parent_project_id"] is not None:
            raise ValueError("请从根项目的工程图进入发布会签。")
        return row

    @staticmethod
    def _members(connection, project):
        rows = connection.execute("""
            SELECT owner AS member, 'owner' AS role FROM projects WHERE id = %s
            UNION SELECT member, role FROM project_members WHERE project_id = %s
        """, (project, project)).fetchall()
        return {row["member"]: row["role"] for row in rows}

    @staticmethod
    def _policy(connection, project):
        row = connection.execute("SELECT version, rules FROM project_release_policies WHERE project_id = %s", (project,)).fetchone()
        return document_exports.ReleasePolicy.model_validate(row) if row else document_exports.ReleasePolicy()

    def set_policy(self, actor, project, request):
        with self.repository._connect() as connection:
            root = self._root(connection, actor, project, lock=True, write=True)
            if root["role"] != "owner":
                raise ProjectAccessDenied("仅项目所有者可更新发布规则。")
            current = self._policy(connection, project)
            if request.rules == current.rules:
                return current
            if request.base_version != current.version:
                raise CommandConflict("发布规则已经变更，请刷新后再编辑。")
            version = current.version + 1
            connection.execute("""INSERT INTO project_release_policies (project_id, version, rules) VALUES (%s, %s, %s)
                  ON CONFLICT (project_id) DO UPDATE SET version = EXCLUDED.version, rules = EXCLUDED.rules""",
                (project, version, Jsonb(request.rules.model_dump(mode="json"))))
            return document_exports.ReleasePolicy(version=version, rules=request.rules)

    @staticmethod
    def _check_reviewers(rules, roles, reviewers):
        if len(reviewers) < rules.minimum_reviewers:
            raise CommandConflict(f"此项目至少需要 {rules.minimum_reviewers} 位审核人。")
        if sum(roles[person] in ("owner", "editor") for person in reviewers) < rules.minimum_editing_reviewers:
            raise CommandConflict(f"此项目至少需要 {rules.minimum_editing_reviewers} 位具有编辑权限的审核人。")

    def _check_rules(self, policy, actor, project, delivery):
        if policy.rules.require_passing_tolerance_stacks:
            row = DocumentStore(self.repository, "assembly").revision(actor, project, delivery.assembly_id, delivery.assembly_revision)
            results = row["measurements"].get("tolerance_stacks", {})
            if not results or any(not value["within_limits"] for value in results.values()):
                raise CommandConflict("图纸引用的装配修订必须有公差链，且所有公差链均通过。")

    @staticmethod
    def _select(connection, where, arguments):
        return connection.execute(f"""
            SELECT r.*, j.status AS export_status, j.error AS export_error,
                COALESCE(v.reviews, '[]'::jsonb) AS reviews
            FROM engineering_releases r
            LEFT JOIN export_jobs j ON j.id = r.export_job
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('reviewer', reviewer, 'decided_at', decided_at) || decision
                    ORDER BY decided_at, reviewer) AS reviews
                FROM engineering_release_reviews WHERE release_id = r.id
            ) v ON true
            WHERE {where}
        """, arguments)

    def _row(self, connection, project, identifier):
        row = self._select(connection, "r.project_id = %s AND r.id = %s", (project, identifier)).fetchone()
        if row is None:
            raise MissingDocument("Engineering release not found")
        return row

    @staticmethod
    def _public(row):
        delivery = row["delivery"]
        result = {key: row[key] for key in ("id", "requester", "state", "created_at", "supersedes", "reviews",
                                            "export_job", "export_status", "export_error", "frozen_at", "frozen_by")}
        configured = delivery.get("configuration")
        return {**result, "reviewers": row["submission"]["reviewers"], "drawing_id": delivery["document_id"],
                "drawing_revision": delivery["revision"], "assembly_id": delivery["assembly_id"],
                "assembly_revision": delivery["assembly_revision"], "heads": delivery["heads"],
                "policy": row["policy"] or document_exports.ReleasePolicy(), "effectivity": delivery.get("effectivity"),
                "group_id": row["group_id"],
                "configuration": {"code": configured["selection"]["code"], "resolved": configured["resolved"]} if configured else None}

    def _effective_rows(self, connection, project, assembly, configuration):
        return self._select(connection, """r.project_id = %s AND r.state = 'frozen'
            AND r.delivery->>'assembly_id' = %s AND r.delivery->'effectivity'->>'configuration' = %s""",
            (project, str(assembly), configuration)).fetchall()

    def effective(self, actor, project, assembly, configuration, day, serial):
        with self.repository._connect() as connection:
            self._root(connection, actor, project)
            for row in self._effective_rows(connection, project, assembly, configuration):
                effectivity = document_exports.ReleaseEffectivity.model_validate(row["delivery"]["effectivity"])
                if effectivity.contains(day, serial):
                    return self._public(row)
        raise MissingDocument("没有匹配日期与序列号的已冻结发布。")

    def listing(self, actor, project, drawing):
        with self.repository._connect() as connection:
            root = self._root(connection, actor, project)
            rows = self._select(connection, """r.project_id = %s AND r.delivery->>'document_id' = %s
                ORDER BY r.created_at DESC, r.id DESC LIMIT 100""", (project, str(drawing))).fetchall()
            members = sorted(self._members(connection, project).keys() - {actor}) if root["role"] != "viewer" else []
            return {"actor": actor, "role": root["role"], "eligible_reviewers": members,
                    "policy": self._policy(connection, project),
                    "releases": [self._public(row) for row in rows]}

    def submit(self, actor, project, request):
        submission = request.model_dump(mode="json", exclude={"command_id"})
        with self.repository._connect() as connection:
            self._root(connection, actor, project, lock=True, write=True)
            prior = connection.execute("""SELECT id, submission FROM engineering_releases
                    WHERE project_id = %s AND requester = %s AND command_id = %s""",
                (project, actor, request.command_id)).fetchone()
            if prior:
                if prior["submission"] != submission:
                    raise CommandConflict("该提审命令已用于另一组图纸或审核人。")
                return self._public(self._row(connection, project, prior["id"]))
            return self._create(connection, actor, project, request, submission)

    def _create(self, connection, actor, project, request, submission, *, group_id=None, delivery=None, required_part=None):
        roles = self._members(connection, project)
        if not set(request.reviewers) <= roles.keys() - {actor}:
            raise ProjectAccessDenied("请选择当前项目中除提交人之外的成员会签。")
        policy = self._policy(connection, project)
        self._check_reviewers(policy.rules, roles, request.reviewers)
        if request.supersedes:
            previous = self._row(connection, project, request.supersedes)
            if previous["state"] not in ("rejected", "withdrawn") or previous["delivery"]["document_id"] != str(request.drawing_id):
                raise CommandConflict("只能从同一图纸的已驳回或已撤回记录重新提审。")
            if previous["state"] == "rejected" and previous["delivery"]["revision"] >= request.drawing_revision:
                raise CommandConflict("请保存修改后的图纸修订，再重新提审。")
        delivery = delivery or document_exports.pin_release(self.repository, actor, project, request)
        delivery = delivery.model_copy(update={"effectivity": request.effectivity})
        structure, _, package, _ = document_exports.inputs(self.repository, actor, project, delivery)
        if required_part:
            trace = document_exports.trace_part(structure[1], required_part, package)
            if trace.revisions != [required_part.revision]:
                raise CommandConflict("此装配的共用件实例及衍生引用均须采用变更指定的零件修订。")
            delivery = delivery.model_copy(update={"part_trace": trace})
        self._check_rules(policy, actor, project, delivery)
        identifier = uuid4()
        connection.execute("""INSERT INTO engineering_releases
                (id, project_id, requester, command_id, submission, delivery, supersedes, policy, group_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (identifier, project, actor, request.command_id, Jsonb(submission),
             Jsonb(delivery.model_dump(mode="json")), request.supersedes, Jsonb(policy.model_dump(mode="json")), group_id))
        return self._public(self._row(connection, project, identifier))

    def vote(self, actor, project, identifier, request):
        decision = request.model_dump(exclude={"command_id"})
        with self.repository._connect() as connection:
            self._root(connection, actor, project, lock=True)
            row = self._row(connection, project, identifier)
            reviewers = row["submission"]["reviewers"]
            if actor not in reviewers:
                raise ProjectAccessDenied("只有指定审核人可以提交会签意见。")
            prior = connection.execute("""SELECT command_id, decision FROM engineering_release_reviews
                WHERE release_id = %s AND reviewer = %s""", (identifier, actor)).fetchone()
            if prior:
                if prior["command_id"] == request.command_id and prior["decision"] == decision:
                    return self._public(row)
                raise CommandConflict("此审核人已提交会签结果。")
            if row["state"] != "in_review":
                raise CommandConflict("该发布单已结束会签。")
            connection.execute("""INSERT INTO engineering_release_reviews (release_id, reviewer, command_id, decision)
                VALUES (%s, %s, %s, %s)""", (identifier, actor, request.command_id, Jsonb(decision)))
            if request.decision == "reject" or len(row["reviews"]) + 1 == len(reviewers):
                state = "rejected" if request.decision == "reject" else "approved"
                connection.execute("UPDATE engineering_releases SET state = %s WHERE id = %s", (state, identifier))
            return self._public(self._row(connection, project, identifier))

    def withdraw(self, actor, project, identifier):
        with self.repository._connect() as connection:
            root = self._root(connection, actor, project, lock=True, write=True)
            row = self._row(connection, project, identifier)
            if actor != row["requester"] and root["role"] != "owner":
                raise ProjectAccessDenied("只有提交人或项目所有者可以撤回发布单。")
            if row["group_id"]:
                raise CommandConflict("请在联合发布单中撤回整组。")
            if row["state"] == "withdrawn":
                return self._public(row)
            if row["state"] not in ("in_review", "approved"):
                raise CommandConflict("只能撤回尚未冻结的会签单。")
            connection.execute("UPDATE engineering_releases SET state = 'withdrawn' WHERE id = %s", (identifier,))
            return self._public(self._row(connection, project, identifier))

    def freeze(self, actor, project, identifier):
        with self.repository._connect() as connection:
            root = self._root(connection, actor, project, lock=True, write=True)
            row = self._row(connection, project, identifier)
            if row["group_id"]:
                raise CommandConflict("请在联合发布单中冻结整组。")
            return self._freeze(connection, actor, project, root, row)

    def _freeze(self, connection, actor, project, root, row, *, when=None):
        identifier = row["id"]
        if actor != row["requester"] and root["role"] != "owner":
            raise ProjectAccessDenied("只有提交人或项目所有者可以冻结发布。")
        if row["state"] == "frozen":
            job = self.repository._export_job(connection, actor, project, row["export_job"], False)
            if job["status"] == "failed":
                job = connection.execute("""UPDATE export_jobs SET status = 'queued', error = NULL,
                    updated_at = now() WHERE id = %s AND status = 'failed' RETURNING *""", (job["id"],)).fetchone()
                row = self._row(connection, project, identifier)
            return self._public(row), job
        if row["state"] != "approved":
            raise CommandConflict("全部指定审核人通过后才能冻结发布。")
        roles = self._members(connection, project)
        reviewers = row["submission"]["reviewers"]
        if not set(reviewers) <= roles.keys():
            raise CommandConflict("有审核人的项目权限已撤销。请撤回后重新选择审核人。")
        policy = self._policy(connection, project)
        pinned_policy = document_exports.ReleasePolicy.model_validate(row["policy"]) if row["policy"] else document_exports.ReleasePolicy()
        if policy.version != pinned_policy.version:
            raise CommandConflict("提审后发布规则已变更。请撤回后按最新规则重新提审。")
        self._check_reviewers(policy.rules, roles, reviewers)
        project_owner = connection.execute("SELECT owner FROM projects WHERE id = %s", (project,)).fetchone()["owner"]
        delivery = document_exports.ReleaseDelivery.model_validate(row["delivery"])
        if effectivity := delivery.effectivity:
            rows = self._effective_rows(connection, project, delivery.assembly_id, effectivity.configuration)
            if any(effectivity.overlaps(document_exports.ReleaseEffectivity.model_validate(item["delivery"]["effectivity"]))
                   for item in rows):
                raise CommandConflict("同一装配配置已有日期和序列范围重叠的冻结发布。请重新设置生效范围并提审。")
        document_exports.inputs(self.repository, project_owner, project, delivery)
        frozen = when or connection.execute("SELECT now() AS time").fetchone()["time"]
        approval = document_exports.ReleaseApproval(id=identifier, requester=row["requester"], frozen_by=actor,
            frozen_at=frozen, supersedes=row["supersedes"], reviews=row["reviews"], policy=policy, group_id=row["group_id"])
        task = {**delivery.model_copy(update={"approval": approval}).model_dump(mode="json"), "actor": project_owner}
        job = self.repository._insert_task(connection, project, None, uuid4(), "document_export", uuid4(), task)
        connection.execute("""UPDATE engineering_releases SET state = 'frozen', export_job = %s,
            frozen_at = %s, frozen_by = %s WHERE id = %s""", (job["id"], frozen, actor, identifier))
        return self._public(self._row(connection, project, identifier)), job
