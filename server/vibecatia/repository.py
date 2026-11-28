"""PostgreSQL storage for owned projects and immutable revisions."""

from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


PART_REVISION = (
    "revision, base_revision, command_id, agent_proposal_id, undo_revision, redo_revision, navigation_action, "
    "measurements, created_at"
)


class MissingProject(LookupError):
    pass


class MissingRevision(LookupError):
    pass


class MissingProposal(LookupError):
    pass


class MissingExport(LookupError):
    pass


class MissingAsset(LookupError):
    pass


class MissingDocument(LookupError):
    pass


class ProjectAccessDenied(PermissionError):
    pass


class RevisionConflict(ValueError):
    def __init__(self, current_revision: int, document_name: str | None = None):
        super().__init__("Project revision has changed")
        self.current_revision = current_revision
        self.document_name = document_name


class StaleSelection(RevisionConflict):
    @property
    def message(self):
        return f"{self.document_name}已更新到修订 {self.current_revision}。请重新选择该文档中的参考元素。"


class CommandConflict(ValueError):
    pass


class NavigationConflict(ValueError):
    pass


class Repository:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row)

    def readiness(self):
        with self._connect() as connection:
            connection.execute("SELECT is_template, parent_project_id FROM projects LIMIT 1")
            connection.execute("SELECT agent_proposal_id, undo_revision FROM revisions LIMIT 1")
            connection.execute("SELECT undo_revision FROM document_revisions LIMIT 1")
            connection.execute("SELECT 1 FROM agent_proposals LIMIT 1")
            connection.execute("SELECT task_input FROM export_jobs LIMIT 1")
            connection.execute("SELECT 1 FROM project_assets LIMIT 1")
            connection.execute("SELECT 1 FROM project_documents LIMIT 1")
            connection.execute("SELECT 1 FROM document_revisions LIMIT 1")
            connection.execute("SELECT 1 FROM document_proposals LIMIT 1")
            connection.execute("SELECT 1 FROM project_members LIMIT 1")
            connection.execute("SELECT 1 FROM personal_drafts LIMIT 1")
            connection.execute("SELECT lease_until FROM design_turns LIMIT 1")
            connection.execute("SELECT 1 FROM surface_inspections LIMIT 1")
            connection.execute("SELECT 1 FROM design_attachments LIMIT 1")
            connection.execute("SELECT 1 FROM engineering_releases LIMIT 1")
            connection.execute("SELECT 1 FROM project_release_policies LIMIT 1")
            connection.execute("SELECT 1 FROM engineering_release_groups LIMIT 1")
            connection.execute("SELECT 1 FROM change_branches LIMIT 1")
            connection.execute("SELECT configuration FROM document_revisions LIMIT 1")

    def _project(self, connection, owner: str, project_id: UUID, *, lock: bool = False, write=False, manage=False):
        query = """
            SELECT p.id, p.name, p.current_revision, p.created_at, p.is_template, p.parent_project_id,
                CASE WHEN scope.owner = %(actor)s THEN 'owner' ELSE m.role END AS role
            FROM projects p
            JOIN projects scope ON scope.id = COALESCE(p.parent_project_id, p.id)
            LEFT JOIN project_members m ON m.project_id = scope.id AND m.member = %(actor)s
            WHERE p.id = %(id)s AND (scope.owner = %(actor)s OR m.member IS NOT NULL)
        """
        parameters = {"id": project_id, "actor": owner}
        row = connection.execute(query + (" FOR UPDATE OF scope, p" if lock else ""), parameters).fetchone()
        if lock and row is not None:
            # A membership change can commit while this request waits for the project lock.
            row = connection.execute(query, parameters).fetchone()
        if row is None:
            raise MissingProject("Project not found")
        if manage and row["role"] != "owner":
            raise ProjectAccessDenied("仅项目所有者可管理成员。")
        if write and row["role"] == "viewer":
            raise ProjectAccessDenied("当前成员具有查看权限。")
        return row

    def create_project(self, project_id: UUID, owner: str, name: str) -> dict:
        with self._connect() as connection:
            return connection.execute(
                """INSERT INTO projects (id, owner, name) VALUES (%s, %s, %s)
                   RETURNING id, name, current_revision, created_at, is_template, 'owner' AS role""",
                (project_id, owner, name),
            ).fetchone()

    def seed_part(self, project_id, owner, name, command, document, measurements, *, parent=None):
        with self._connect() as connection:
            if parent is None:
                inserted = connection.execute(
                    """INSERT INTO projects (id, owner, name, current_revision) VALUES (%s, %s, %s, 1)
                       ON CONFLICT (id) DO NOTHING RETURNING id, name, current_revision, created_at, is_template, 'owner' AS role""",
                    (project_id, owner, name),
                ).fetchone()
            else:
                root = self._project(connection,owner,parent,lock=True,write=True)
                if root["parent_project_id"] is not None:
                    raise CommandConflict("目录零件须直接属于接收工程。")
                inserted = connection.execute(
                    """INSERT INTO projects(id,owner,name,parent_project_id,current_revision)
                       SELECT %s,owner,%s,id,1 FROM projects WHERE id=%s
                       ON CONFLICT(id) DO NOTHING RETURNING id""",(project_id,name,parent),
                ).fetchone()
            if inserted is None:
                existing = self._project(connection, owner, project_id)
                if parent is not None:
                    pinned = connection.execute("SELECT document FROM revisions WHERE project_id=%s AND revision=1",
                                                (project_id,)).fetchone()
                    if existing["parent_project_id"] != parent or pinned is None or pinned["document"]!=document:
                        raise CommandConflict("目录件标识已属于不同的源修订。")
                return existing
            connection.execute(
                """INSERT INTO revisions (project_id, revision, base_revision, command_id, document, measurements)
                   VALUES (%s, 1, 0, %s, %s, %s)""",
                (project_id, command, Jsonb(document), Jsonb(measurements)),
            )
            return inserted if parent is None else self._project(connection,owner,project_id)

    def list_projects(self, owner: str) -> list[dict]:
        with self._connect() as connection:
            return connection.execute(
                """SELECT p.id, p.name, p.current_revision, p.created_at, p.is_template,
                      CASE WHEN p.owner = %(actor)s THEN 'owner' ELSE m.role END AS role
                   FROM projects p
                   LEFT JOIN project_members m ON m.project_id = p.id AND m.member = %(actor)s
                   WHERE p.parent_project_id IS NULL AND (p.owner = %(actor)s OR m.member IS NOT NULL)
                   ORDER BY p.created_at DESC, p.id""",
                {"actor": owner},
            ).fetchall()

    def project(self, owner: str, project_id: UUID, *, write=False) -> dict:
        with self._connect() as connection:
            return self._project(connection, owner, project_id, write=write)

    def create_part(self, owner, project_id, part_id, name):
        with self._connect() as connection:
            root = self._project(connection, owner, project_id, lock=True, write=True)
            if root["parent_project_id"] is not None:
                raise CommandConflict("请在项目根目录中新建零件。")
            connection.execute("""
                INSERT INTO projects (id, owner, name, parent_project_id)
                SELECT %s, owner, %s, id FROM projects WHERE id = %s ON CONFLICT (id) DO NOTHING
            """, (part_id, name, project_id))
            part = self._project(connection, owner, part_id)
            if part["parent_project_id"] != project_id or part["name"] != name:
                raise CommandConflict("零件编号已用于另一项创建命令。")
            return part

    def parts(self, owner, project_id, *, include_external=False):
        with self._connect() as connection:
            root = self._project(connection, owner, project_id)
            scope = root["parent_project_id"] or root["id"]
            return connection.execute("""
                SELECT p.id, p.name, p.current_revision, p.created_at, p.is_template, p.parent_project_id,
                    CASE WHEN root.owner = %(actor)s THEN 'owner' ELSE m.role END AS role
                FROM projects p
                JOIN projects root ON root.id = COALESCE(p.parent_project_id, p.id)
                LEFT JOIN project_members m ON m.project_id = root.id AND m.member = %(actor)s
                WHERE (root.owner = %(actor)s OR m.member IS NOT NULL) AND (
                    root.id = %(scope)s OR (%(external)s AND p.parent_project_id IS NULL)
                )
                ORDER BY root.id <> %(scope)s, p.parent_project_id IS NOT NULL, p.created_at DESC, p.id
            """, {"actor": owner, "scope": scope, "external": include_external}).fetchall()

    def set_project_template(self, owner, project_id, enabled):
        with self._connect() as connection:
            row = self._project(connection, owner, project_id, lock=True, write=True)
            if row["role"] != "owner":
                raise ProjectAccessDenied("仅项目所有者可登记模板。")
            if enabled and not row["current_revision"] and not connection.execute(
                """SELECT 1 FROM project_documents WHERE project_id = %s AND current_revision > 0
                   UNION ALL SELECT 1 FROM projects WHERE parent_project_id = %s AND current_revision > 0 LIMIT 1""",
                (project_id, project_id),
            ).fetchone():
                raise ValueError("请至少保存一个零件、装配或图纸修订后登记模板。")
            connection.execute("UPDATE projects SET is_template = %s WHERE id = %s", (enabled, project_id))
            return {**row, "is_template": enabled}

    def members(self, owner, project_id):
        with self._connect() as connection:
            scope = self._project(connection, owner, project_id, manage=True)
            project_id = scope["parent_project_id"] or scope["id"]
            return connection.execute("SELECT member, role FROM project_members WHERE project_id = %s ORDER BY member",
                                      (project_id,)).fetchall()

    def set_member(self, owner, project_id, member, role):
        with self._connect() as connection:
            scope = self._project(connection, owner, project_id, lock=True, manage=True)
            project_id = scope["parent_project_id"] or scope["id"]
            if member == owner:
                raise ProjectAccessDenied("项目所有者的身份固定在项目记录中。")
            if role is None:
                connection.execute("DELETE FROM project_members WHERE project_id = %s AND member = %s", (project_id, member))
            else:
                connection.execute(
                    """INSERT INTO project_members (project_id, member, role) VALUES (%s, %s, %s)
                       ON CONFLICT (project_id, member) DO UPDATE SET role = EXCLUDED.role""",
                    (project_id, member, role),
                )

    def revision(self, owner: str, project_id: UUID, revision: int) -> dict:
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            row = connection.execute(
                f"""SELECT {PART_REVISION}, document
                   FROM revisions WHERE project_id = %s AND revision = %s""",
                (project_id, revision),
            ).fetchone()
            if row is None:
                raise MissingRevision("Revision not found")
            return row

    def revisions(self, owner: str, project_id: UUID) -> list[dict]:
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            return connection.execute(
                f"""SELECT {PART_REVISION}
                   FROM revisions WHERE project_id = %s ORDER BY revision DESC""",
                (project_id,),
            ).fetchall()

    def surface_inspection(self, owner, project_id, revision):
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            return connection.execute("""
                SELECT revision, selection, report, updated_at FROM surface_inspections
                WHERE project_id = %s AND revision = %s AND actor = %s
            """, (project_id, revision, owner)).fetchone()

    def save_surface_inspection(self, owner, project_id, revision, selection, report):
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            connection.execute("""
                INSERT INTO surface_inspections (project_id, revision, actor, selection, report)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (project_id, revision, actor) DO UPDATE
                SET selection = EXCLUDED.selection, report = EXCLUDED.report, updated_at = now()
            """, (project_id, revision, owner, Jsonb(selection), Jsonb(report)))

    def dependency_edges(self, owner, project_id):
        """Read exact revision dependencies, including those pinned by newer documents."""
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            return connection.execute(
                """
                WITH visible_projects AS (
                    SELECT p.* FROM projects p
                    JOIN projects root ON root.id = COALESCE(p.parent_project_id, p.id)
                    LEFT JOIN project_members m ON root.id = m.project_id AND m.member = %(owner)s
                    WHERE root.owner = %(owner)s OR m.member IS NOT NULL
                ), native_documents AS (
                    SELECT p.id, p.name, 'part' AS kind, r.revision, p.current_revision, p.id AS project_id, r.document
                    FROM visible_projects p JOIN revisions r ON r.project_id = p.id
                    UNION ALL
                    SELECT d.id, d.name, d.kind, r.revision, d.current_revision, d.project_id, r.document
                    FROM project_documents d
                    JOIN visible_projects p ON p.id = d.project_id
                    JOIN document_revisions r ON r.document_id = d.id
                )
                SELECT d.id, d.name, d.kind, d.revision, d.project_id, d.revision = d.current_revision AS active,
                    (edge.target->>(CASE edge.target->>'kind' WHEN 'assembly' THEN 'assembly_id' ELSE 'project_id' END))::uuid AS source,
                    (edge.target->>'revision')::integer AS source_revision, edge.feature
                FROM native_documents d
                CROSS JOIN LATERAL (
                    SELECT COALESCE(item->'link', item->'support') AS target, item->>'id' AS feature
                    FROM jsonb_array_elements(d.document->'features') AS item
                    WHERE item->'support'->>'kind' = 'publication' OR item->'link'->>'kind' IN ('point_publication', 'axis_publication')
                    UNION ALL
                    SELECT item->'source', item->>'id' FROM jsonb_array_elements(d.document->'instances') AS item
                    UNION ALL
                    SELECT d.document->'source', NULL WHERE d.kind = 'drawing'
                ) AS edge
                ORDER BY d.name, d.id, edge.feature
                """, {"owner": owner},
            ).fetchall()

    def save_proposal(self, owner, project_id, proposal_id, base_revision, prompt,
                      selected_feature, plan, document, measurements, *, alternatives=()):
        with self._connect() as connection:
            current = self._project(connection, owner, project_id, lock=True, write=True)["current_revision"]
            if current != base_revision:
                raise RevisionConflict(current)

            def store(identifier, trace, candidate, result):
                return connection.execute(
                    """INSERT INTO agent_proposals
                       (id, project_id, base_revision, prompt, selected_feature, plan, document, measurements)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       RETURNING id, base_revision, prompt, selected_feature, plan,
                                 document, measurements, created_at""",
                    (identifier, project_id, base_revision, prompt, selected_feature, Jsonb(trace),
                     Jsonb(candidate) if candidate is not None else None, Jsonb(result) if result is not None else None),
                ).fetchone()

            root = store(proposal_id, plan, document, measurements)
            for identifier, trace, candidate, result in alternatives:
                store(identifier, trace, candidate, result)
            return root

    def proposal(self, owner, project_id, proposal_id):
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            row = connection.execute(
                """SELECT id, base_revision, prompt, selected_feature, plan,
                          document, measurements, created_at
                   FROM agent_proposals WHERE project_id = %s AND id = %s""",
                (project_id, proposal_id),
            ).fetchone()
            if row is None:
                raise MissingProposal("Agent proposal not found")
            return row

    def asset(self, owner, project_id, asset_id):
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            return connection.execute(
                "SELECT * FROM project_assets WHERE project_id = %s AND id = %s",
                (project_id, asset_id),
            ).fetchone()

    def save_asset(self, owner, project_id, asset_id, name, artifact, measurements):
        with self._connect() as connection:
            self._project(connection, owner, project_id, lock=True, write=True)
            row = connection.execute(
                """INSERT INTO project_assets (project_id, id, name, artifact, measurements)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (project_id, id) DO NOTHING RETURNING *""",
                (project_id, asset_id, name, Jsonb(artifact), Jsonb(measurements)),
            ).fetchone()
            return row or connection.execute(
                "SELECT * FROM project_assets WHERE project_id = %s AND id = %s",
                (project_id, asset_id),
            ).fetchone()

    def asset_artifacts(self, project_id, identifiers):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, artifact FROM project_assets WHERE project_id = %s AND id = ANY(%s::uuid[])",
                (project_id, list(identifiers)),
            ).fetchall()
        if len(rows) != len(identifiers):
            raise MissingAsset("Geometry source not found in this project")
        return {row["id"]: row["artifact"] for row in rows}

    def create_export(self, owner, project_id, revision, command_id, format, job_id, *, task_input=None):
        with self._connect() as connection:
            self._project(connection, owner, project_id, lock=True, write=True)
            found = connection.execute(
                "SELECT 1 FROM revisions WHERE project_id = %s AND revision = %s",
                (project_id, revision),
            ).fetchone()
            if found is None:
                raise MissingRevision("Revision not found")
            prior = self._find_task(connection, project_id, revision, command_id, format, task_input)
            return prior or self._insert_task(connection, project_id, revision, command_id, format, job_id, task_input)

    @staticmethod
    def _find_task(connection, project_id, revision, command_id, format, task_input):
        row = connection.execute(
            "SELECT * FROM export_jobs WHERE project_id = %s AND command_id = %s", (project_id, command_id),
        ).fetchone()
        if row and (row["revision"] != revision or row["format"] != format or row["task_input"] != task_input):
            raise CommandConflict("This command ID is already associated with another task")
        return row

    @staticmethod
    def _insert_task(connection, project_id, revision, command_id, format, job_id, task_input):
        return connection.execute(
            """INSERT INTO export_jobs (id, project_id, revision, command_id, format, task_input)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
            (job_id, project_id, revision, command_id, format, Jsonb(task_input) if task_input is not None else None),
        ).fetchone()

    def create_preview(self, owner, project_id, command_id, job_id, task_input):
        with self._connect() as connection:
            project = self._project(connection, owner, project_id, lock=True, write=True)
            prior = self._find_task(connection, project_id, None, command_id, "preview", task_input)
            if prior:
                return prior
            kind = task_input["kind"]
            if kind == "part":
                current = project["current_revision"]
            else:
                document = connection.execute(
                    "SELECT current_revision FROM project_documents WHERE project_id = %s AND kind = %s AND id = %s",
                    (project_id, kind, task_input["document_id"]),
                ).fetchone()
                if document is None:
                    raise MissingDocument("Document not found")
                current = document["current_revision"]
            if current != task_input["base_revision"]:
                raise RevisionConflict(current)
            return self._insert_task(connection, project_id, None, command_id, "preview", job_id, task_input)

    def create_document_export(self, owner, project_id, command_id, job_id, task_input):
        with self._connect() as connection:
            self._project(connection, owner, project_id, lock=True, write=True)
            prior = self._find_task(connection, project_id, None, command_id, "document_export", task_input)
            return prior or self._insert_task(connection, project_id, None, command_id, "document_export", job_id, task_input)

    def previews(self, owner, project_id):
        with self._connect() as connection:
            self._project(connection, owner, project_id, write=True)
            return connection.execute(
                """SELECT * FROM export_jobs WHERE project_id = %s AND format = 'preview' AND task_input->>'actor' = %s
                   ORDER BY created_at DESC, id DESC LIMIT 50""", (project_id, owner),
            ).fetchall()

    @staticmethod
    def _preview(connection, owner, project_id, job_id):
        row = connection.execute(
            """SELECT * FROM export_jobs WHERE project_id = %s AND id = %s AND format = 'preview'
               AND task_input->>'actor' = %s""", (project_id, job_id, owner),
        ).fetchone()
        if row is None:
            raise MissingExport("Task not found")
        return row

    def preview_job(self, owner, project_id, job_id, cancel=False):
        with self._connect() as connection:
            self._project(connection, owner, project_id, lock=cancel, write=True)
            row = self._preview(connection, owner, project_id, job_id)
            if cancel:
                return self._cancel_job(connection, row) or self._preview(connection, owner, project_id, job_id)
            return row

    def export_job(self, owner, project_id, job_id, *, analysis=False):
        with self._connect() as connection:
            return self._export_job(connection, owner, project_id, job_id, analysis)

    def _export_job(self, connection, owner, project_id, job_id, analysis):
        self._project(connection, owner, project_id)
        row = connection.execute(
            """SELECT * FROM export_jobs WHERE project_id = %s AND id = %s AND format <> 'preview'
               AND (format IN ('static', 'shell_frequency')) = %s""",
            (project_id, job_id, analysis),
        ).fetchone()
        if row is None:
            raise MissingExport("Task not found")
        return row

    def export_jobs(self, owner, project_id, *, analysis=False):
        with self._connect() as connection:
            self._project(connection, owner, project_id)
            return connection.execute(
                """SELECT * FROM export_jobs WHERE project_id = %s AND format <> 'preview' AND (format IN ('static', 'shell_frequency')) = %s
                   ORDER BY created_at DESC, id DESC""",
                (project_id, analysis),
            ).fetchall()

    def cancel_export(self, owner, project_id, job_id, *, analysis=False):
        with self._connect() as connection:
            self._project(connection, owner, project_id, lock=True, write=True)
            row = self._export_job(connection, owner, project_id, job_id, analysis)
            if (row["task_input"] or {}).get("approval"):
                raise CommandConflict("已冻结发布的交付任务由会签流程维护。")
            return self._cancel_job(connection, row) or self._export_job(connection, owner, project_id, job_id, analysis)

    @staticmethod
    def _cancel_job(connection, row):
        if row["status"] not in {"queued", "running"}:
            return row
        return connection.execute(
            """UPDATE export_jobs SET status = 'cancelled', attempt_id = NULL, lease_until = NULL, updated_at = now()
               WHERE id = %s AND status IN ('queued', 'running') RETURNING *""", (row["id"],),
        ).fetchone()

    def pending_exports(self):
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT id FROM export_jobs
                   WHERE status = 'queued' OR (status = 'running' AND lease_until <= now())
                   ORDER BY created_at, id LIMIT 100"""
            ).fetchall()
            return [row["id"] for row in rows]

    def claim_export(self, job_id, attempt_id, seconds):
        with self._connect() as connection:
            row = connection.execute(
                """UPDATE export_jobs SET status = 'running', attempt_id = %s,
                          lease_until = now() + make_interval(secs => %s), updated_at = now()
                   WHERE id = %s AND (status = 'queued' OR (status = 'running' AND lease_until <= now()))
                   RETURNING *""",
                (attempt_id, seconds, job_id),
            ).fetchone()
            if row is not None and row["revision"] is not None:
                row["document"] = connection.execute(
                    "SELECT document FROM revisions WHERE project_id = %s AND revision = %s",
                    (row["project_id"], row["revision"]),
                ).fetchone()["document"]
            return row

    def owns_export_attempt(self, job_id, attempt_id):
        with self._connect() as connection:
            return connection.execute(
                """SELECT 1 FROM export_jobs
                   WHERE id = %s AND status = 'running' AND attempt_id = %s AND lease_until > now()""",
                (job_id, attempt_id),
            ).fetchone() is not None

    def finish_export(self, job_id, attempt_id, status, *, artifact=None, error=None):
        with self._connect() as connection:
            result = connection.execute(
                """UPDATE export_jobs SET status = %s, attempt_id = NULL, lease_until = NULL,
                          artifact = %s, error = %s, updated_at = now()
                   WHERE id = %s AND status = 'running' AND attempt_id = %s AND lease_until > now()
                   RETURNING id""",
                (status, Jsonb(artifact) if artifact else None, error, job_id, attempt_id),
            ).fetchone()
            return result is not None

    def _replayed(self, connection, project_id, command_id, base_revision, document, proposal_id):
        prior = connection.execute(
            f"""SELECT {PART_REVISION}, document
               FROM revisions WHERE project_id = %s AND command_id = %s""",
            (project_id, command_id),
        ).fetchone()
        if prior and (prior["navigation_action"] or prior["base_revision"] != base_revision or prior["document"] != document
                      or prior["agent_proposal_id"] != proposal_id):
            raise CommandConflict("This command ID is already associated with another input")
        return prior

    def check_submission(self, owner, project_id, command_id, base_revision, document, proposal_id=None):
        with self._connect() as connection:
            current = self._project(connection, owner, project_id, lock=True, write=True)["current_revision"]
            prior = self._replayed(connection, project_id, command_id, base_revision, document, proposal_id)
            if prior:
                return prior
            if current != base_revision:
                raise RevisionConflict(current)
            return None

    def commit(self, owner, project_id, command_id, base_revision, document, measurements, proposal_id=None):
        with self._connect() as connection:
            current = self._project(connection, owner, project_id, lock=True, write=True)["current_revision"]
            prior = self._replayed(connection, project_id, command_id, base_revision, document, proposal_id)
            if prior:
                return prior
            if current != base_revision:
                raise RevisionConflict(current)
            return self._publish(connection, project_id, current, command_id, document, measurements,
                                 undo=current or None, proposal_id=proposal_id)

    def navigate(self, owner, project_id, command_id, base_revision, direction):
        with self._connect() as connection:
            current = self._project(connection, owner, project_id, lock=True, write=True)["current_revision"]
            existing = connection.execute(
                f"SELECT {PART_REVISION}, document FROM revisions WHERE project_id = %s AND command_id = %s",
                (project_id, command_id),
            ).fetchone()
            if existing is not None:
                if existing["base_revision"] != base_revision or existing["navigation_action"] != direction:
                    raise CommandConflict("This command ID is already associated with another input")
                return existing
            if current != base_revision:
                raise RevisionConflict(current)
            active = connection.execute(
                "SELECT undo_revision, redo_revision FROM revisions WHERE project_id = %s AND revision = %s",
                (project_id, current),
            ).fetchone()
            target = active and active["undo_revision" if direction == "undo" else "redo_revision"]
            if target is None:
                raise NavigationConflict("当前修订没有可撤销的操作。" if direction == "undo" else "当前修订没有可重做的操作。")
            snapshot = connection.execute(
                f"SELECT {PART_REVISION}, document FROM revisions WHERE project_id = %s AND revision = %s",
                (project_id, target),
            ).fetchone()
            undo = snapshot["undo_revision"] if direction == "undo" else current
            redo = current if direction == "undo" else snapshot["redo_revision"]
            return self._publish(connection, project_id, current, command_id, snapshot["document"], snapshot["measurements"],
                                 undo=undo, redo=redo, action=direction)

    @staticmethod
    def _publish(connection, project_id, base, command_id, document, measurements, *,
                 undo=None, redo=None, action=None, proposal_id=None):
        revision = base + 1
        row = connection.execute(
            f"""INSERT INTO revisions
               (project_id, revision, base_revision, command_id, agent_proposal_id,
                document, measurements, undo_revision, redo_revision, navigation_action)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING {PART_REVISION}, document""",
            (project_id, revision, base, command_id, proposal_id, Jsonb(document), Jsonb(measurements), undo, redo, action),
        ).fetchone()
        connection.execute("UPDATE projects SET current_revision = %s WHERE id = %s", (revision, project_id))
        return row
