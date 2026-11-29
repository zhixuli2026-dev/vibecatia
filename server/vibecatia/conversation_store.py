"""Store private design conversations and their leased planning turns."""

from contextlib import contextmanager
from json import dumps, loads
from uuid import uuid4, uuid5

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from . import model
from .repository import CommandConflict, MissingAsset, MissingDocument


TURN_FIELDS = "id, thread_id, sequence, prompt, context, state, result, created_at, updated_at"
ATTACHMENT_FIELDS = "id, part_id, revision, asset_id, name, format, created_at"


class SupersededTurn(Exception):
    pass


class ConversationStore:
    def __init__(self, repository):
        self.repository = repository

    def _thread(self, connection, owner, identifier, *, lock=False):
        row = connection.execute(
            "SELECT * FROM design_threads WHERE id = %s AND owner = %s" + (" FOR UPDATE" if lock else ""),
            (identifier, owner),
        ).fetchone()
        if row is None:
            raise MissingDocument("设计任务未找到。")
        if row["project_id"] is not None:
            self.repository._project(connection, owner, row["project_id"], write=lock)
        return row

    @staticmethod
    def _public_thread(row):
        return {key:value for key,value in row.items() if key not in ("owner","composer_version","composer_content")}

    @staticmethod
    def _check_composer(row, expected):
        if row["composer_version"] != expected:
            raise HTTPException(409, {"code":"composer_conflict","message":"另一窗口已更新这份对话草稿，请核对后继续。"})

    def composer(self, owner, identifier, change=None):
        with self.repository._connect() as connection:
            row = self._thread(connection, owner, identifier, lock=change is not None)
            if change is not None:
                if change.content is not None:
                    from .composer_draft import validate
                    validate(change.content, self.repository, connection, owner, row["project_id"])
                if row["composer_version"] == change.version:
                    if row["composer_content"] != change.content:
                        raise CommandConflict("草稿写入编号已用于另一次修改。")
                else:
                    self._check_composer(row, change.base_version)
                    connection.execute("""
                        UPDATE design_threads SET composer_version=%s,composer_content=%s,updated_at=now()
                        WHERE id=%s""",(change.version, Jsonb(change.content) if change.content is not None else None, identifier))
                    return {"version":change.version,"content":change.content}
            return {"version":row["composer_version"],"content":row["composer_content"]}

    def list(self, owner):
        with self.repository._connect() as connection:
            return connection.execute("""
                SELECT t.id, t.title, t.project_id, t.created_at, t.updated_at,
                       t.composer_content IS NOT NULL AS has_draft,
                       LEFT(t.composer_content->>'prompt',60) AS draft_excerpt
                FROM design_threads t
                WHERE t.owner = %(owner)s AND (
                    t.project_id IS NULL OR EXISTS (
                        SELECT 1 FROM projects p JOIN projects scope ON scope.id = COALESCE(p.parent_project_id, p.id)
                        LEFT JOIN project_members m ON m.project_id = scope.id AND m.member = %(owner)s
                        WHERE p.id = t.project_id AND (scope.owner = %(owner)s OR m.member IS NOT NULL)
                    )
                )
                ORDER BY t.updated_at DESC, t.id LIMIT 100
            """, {"owner": owner}).fetchall()

    def create(self, owner, identifier, title, project_id):
        with self.repository._connect() as connection:
            if project_id is not None:
                self.repository._project(connection, owner, project_id)
            connection.execute("""
                INSERT INTO design_threads (id, owner, title, project_id) VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
            """, (identifier, owner, title, project_id))
            row = self._thread(connection, owner, identifier)
            return self._public_thread(row)

    def detail(self, owner, identifier):
        with self.repository._connect() as connection:
            row = self._thread(connection, owner, identifier)
            turns = connection.execute(
                f"SELECT {TURN_FIELDS} FROM design_turns WHERE thread_id = %s ORDER BY sequence", (identifier,),
            ).fetchall()
            attachments = connection.execute(f"""
                SELECT {ATTACHMENT_FIELDS} FROM design_attachments WHERE thread_id = %s ORDER BY created_at, id
            """, (identifier,)).fetchall()
            return {**self._public_thread(row), "turns": turns, "attachments": attachments}

    def _bind(self, connection, owner, thread, name):
        project_id = thread["project_id"]
        if project_id is None:
            project_id = uuid5(thread["id"], "project")
            connection.execute("INSERT INTO projects (id, owner, name) VALUES (%s, %s, %s)",
                               (project_id, owner, name))
            connection.execute("UPDATE design_threads SET project_id = %s, title = %s WHERE id = %s",
                               (project_id, name, thread["id"]))
        return self.repository._project(connection, owner, project_id, write=True)

    def upload_target(self, owner, thread_id, name):
        with self.repository._connect() as connection:
            thread = self._thread(connection, owner, thread_id, lock=True)
            scope = self._bind(connection, owner, thread, name)
            return scope["parent_project_id"] or scope["id"]

    def attach(self, owner, thread_id, identifier, project_id, asset_id, name, format):
        repo = self.repository
        with repo._connect() as connection:
            thread = self._thread(connection, owner, thread_id, lock=True)
            scope = repo._project(connection, owner, thread["project_id"], lock=True, write=True)
            if (scope["parent_project_id"] or scope["id"]) != project_id:
                raise CommandConflict("设计任务的附件项目已变更。")
            existing = connection.execute(f"""
                SELECT {ATTACHMENT_FIELDS}, thread_id FROM design_attachments WHERE id = %s
            """, (identifier,)).fetchone()
            if existing:
                if existing["thread_id"] != thread_id or existing["asset_id"] != asset_id or existing["name"] != name:
                    raise CommandConflict("附件编号已用于其他文件。")
                return {key: value for key, value in existing.items() if key != "thread_id"}
            asset = connection.execute("""
                SELECT artifact, measurements FROM project_assets WHERE project_id = %s AND id = %s
            """, (project_id, asset_id)).fetchone()
            if asset is None:
                raise MissingAsset("源文件不可用。")
            part_id = uuid5(identifier, "source-part")
            document = model.Document(
                features=[model.AssetImport(kind=format + "_import", id="imported", asset_id=asset_id, name=name)],
                outputs=["imported"],
            )
            created = connection.execute("""
                INSERT INTO projects (id, owner, name, parent_project_id)
                SELECT %s, owner, %s, id FROM projects WHERE id = %s
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, (part_id, name[:120], project_id)).fetchone()
            if created is None:
                raise CommandConflict("附件的零件编号已用于其他文件。")
            connection.execute("""
                INSERT INTO project_assets (project_id, id, name, artifact, measurements) VALUES (%s, %s, %s, %s, %s)
            """, (part_id, asset_id, name, Jsonb(asset["artifact"]), Jsonb(asset["measurements"])))
            repo._publish(connection, part_id, 0, identifier, document.model_dump(mode="json"), asset["measurements"])
            result = connection.execute(f"""
                INSERT INTO design_attachments (id, thread_id, part_id, revision, asset_id, name, format)
                VALUES (%s, %s, %s, 1, %s, %s, %s) RETURNING {ATTACHMENT_FIELDS}
            """, (identifier, thread_id, part_id, asset_id, name, format)).fetchone()
            connection.execute("UPDATE design_threads SET updated_at = now() WHERE id = %s", (thread_id,))
            return result

    def append(self, owner, identifier, turn_id, prompt, context, draft_version=None):
        with self.repository._connect() as connection:
            thread = self._thread(connection, owner, identifier, lock=True)
            prior = connection.execute(
                f"SELECT {TURN_FIELDS} FROM design_turns WHERE id = %s AND thread_id = %s", (turn_id, identifier),
            ).fetchone()
            if prior is not None:
                replay = loads(dumps(context))
                for key in ("part", "assembly"):
                    if key in prior["context"] and "picks" not in prior["context"][key] and key in replay:
                        replay[key].pop("picks", None)
                if prior["prompt"] != prompt or prior["context"] != replay:
                    raise CommandConflict("消息编号已用于另一条要求。")
                return prior
            if draft_version is not None:
                self._check_composer(thread, draft_version)
                connection.execute("UPDATE design_threads SET composer_version=%s,composer_content=NULL WHERE id=%s",
                                   (turn_id, identifier))
            connection.execute("""
                UPDATE design_turns SET state = 'superseded', updated_at = now(), lease = NULL, lease_until = NULL
                WHERE thread_id = %s AND state IN ('queued', 'running')
            """, (identifier,))
            connection.execute("UPDATE design_threads SET updated_at = now() WHERE id = %s", (identifier,))
            created = connection.execute(f"""
                INSERT INTO design_turns (id, thread_id, prompt, context) VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                RETURNING {TURN_FIELDS}
            """, (turn_id, identifier, prompt, Jsonb(context))).fetchone()
            if created is None:
                raise CommandConflict("消息编号已用于另一项设计任务。")
            return created

    def cancel(self, owner, identifier, turn_id):
        with self.repository._connect() as connection:
            self._thread(connection, owner, identifier, lock=True)
            changed = connection.execute(f"""
                UPDATE design_turns SET state = 'cancelled', updated_at = now(), lease = NULL, lease_until = NULL
                WHERE id = %s AND thread_id = %s AND (state IN ('queued', 'running') OR (
                    state = 'ready' AND result->'commit' IS NULL AND jsonb_array_length(result->'candidates') > 0
                ))
                RETURNING {TURN_FIELDS}
            """, (turn_id, identifier)).fetchone()
            turn = changed or connection.execute(
                f"SELECT {TURN_FIELDS} FROM design_turns WHERE id = %s AND thread_id = %s", (turn_id, identifier),
            ).fetchone()
            if turn is None:
                raise MissingDocument("设计消息未找到。")
            return turn

    def candidate(self, owner, identifier, turn_id, candidate_id):
        with self.repository._connect() as connection:
            thread = self._thread(connection, owner, identifier)
            row = connection.execute("""
                SELECT result FROM design_turns WHERE id = %s AND thread_id = %s AND state IN ('ready', 'cancelled')
            """, (turn_id, identifier)).fetchone()
            result = (row["result"] if row else None) or {}
            for option in result.get("candidates", []):
                if option["id"] == str(candidate_id):
                    return thread["project_id"], option.get("destination") or result.get("destination")
            raise MissingDocument("这条消息没有该候选方案。")

    def delivery(self, owner, thread_id, turn_id, format, replace=None):
        with self.repository._connect() as connection:
            thread = self._thread(connection, owner, thread_id, lock=replace is not None)
            row = connection.execute("""
                SELECT result FROM design_turns WHERE id = %s AND thread_id = %s AND state = 'ready'
            """ + (" FOR UPDATE" if replace else ""), (turn_id, thread_id)).fetchone()
            result = (row["result"] if row else None) or {}
            commit = result.get("commit") or {}
            revision = commit.get("revision") if result.get("action") == "change" else result.get("base_revision")
            if format not in result.get("formats", []) or not revision:
                raise MissingDocument("这条消息没有已确认的文件交付。")
            attempts = result.get("deliveries", {})
            job = attempts.get(format, str(uuid5(turn_id, f"delivery/{format}")))
            if replace is not None and job == str(replace):
                job = str(uuid5(replace, "retry"))
                result["deliveries"] = {**attempts, format: job}
                connection.execute("UPDATE design_turns SET result = %s, updated_at = now() WHERE id = %s",
                                   (Jsonb(result), turn_id))
            return thread["project_id"], result.get("release") or result.get("destination"), revision, job

    def claim(self):
        with self.repository._connect() as connection:
            connection.execute("""
                UPDATE design_turns SET state = 'failed', lease = NULL, lease_until = NULL,
                    updated_at = now(), result = '{"message":"规划多次中断。可从当前要求重新发送。"}'::jsonb
                WHERE state = 'running' AND lease_until < now() AND attempts >= 3
            """)
            return connection.execute("""
                WITH candidate AS (
                    SELECT id FROM design_turns WHERE state = 'queued'
                       OR (state = 'running' AND lease_until < now() AND attempts < 3)
                    ORDER BY sequence LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE design_turns t SET state = 'running', lease = %s, updated_at = now(),
                       lease_until = now() + interval '30 seconds', attempts = t.attempts + 1
                FROM candidate, design_threads d WHERE t.id = candidate.id AND t.thread_id = d.id
                RETURNING t.*, d.owner, d.project_id, d.title
            """, (uuid4(),)).fetchone()

    def renew(self, turn):
        with self.repository._connect() as connection:
            return bool(connection.execute("""
                UPDATE design_turns SET lease_until = now() + interval '30 seconds'
                WHERE id = %s AND lease = %s AND state = 'running' RETURNING id
            """, (turn["id"], turn["lease"])).fetchone())

    @contextmanager
    def active_lease(self, turn):
        with self.repository._connect() as connection:
            active = connection.execute("""
                SELECT id FROM design_turns WHERE id = %s AND lease = %s AND state = 'running' FOR UPDATE
            """, (turn["id"], turn["lease"])).fetchone()
            if active is None:
                raise SupersededTurn()
            yield

    def finish(self, turn, result, state="ready", *, publish=None):
        options = result.get("candidates", [])
        direct = (publish is not None and turn["context"].get("save_when_valid") and result.get("action") == "change"
                  and len(options) == 1 and not result.get("group") and not result.get("confirmation_note"))
        with self.repository._connect() as connection:
            if direct:
                thread = self._thread(connection, turn["owner"], turn["thread_id"], lock=True)
                active = connection.execute("""
                    SELECT id FROM design_turns WHERE id = %s AND lease = %s AND state = 'running' FOR UPDATE
                """, (turn["id"], turn["lease"])).fetchone()
                if active is None:
                    return
                refs = turn["context"].get("references", [])
                committed, = publish(connection, turn["id"], thread["project_id"], options, turn["owner"],
                                     **({"references": refs} if refs else {}))
                result = {**result, "commit": {"candidate": options[0]["id"], **committed}}
            connection.execute("""
                UPDATE design_turns SET state = %s, result = %s, updated_at = now(), lease = NULL, lease_until = NULL
                WHERE id = %s AND lease = %s AND state = 'running'
            """, (state, Jsonb(result), turn["id"], turn["lease"]))

    def confirm(self, owner, identifier, turn_id, candidate, publish, publish_group):
        with self.repository._connect() as connection:
            thread = self._thread(connection, owner, identifier, lock=True)
            turn = connection.execute(f"""
                SELECT {TURN_FIELDS} FROM design_turns WHERE id = %s AND thread_id = %s FOR UPDATE
            """, (turn_id, identifier)).fetchone()
            if turn is None:
                raise MissingDocument("设计消息未找到。")
            result = turn["result"] or {}
            if result.get("commit") is not None:
                if result["commit"]["candidate"] != str(candidate):
                    raise CommandConflict("该消息已保存其他方案。")
                return turn
            editable = {option["id"]: option for option in result.get("candidates", [])}
            group = result.get("group")
            allowed = {group} if group else editable.keys()
            if turn["state"] != "ready" or str(candidate) not in allowed:
                raise CommandConflict("该方案已失效或不属于这条消息。")
            if connection.execute("""
                SELECT 1 FROM design_turns WHERE thread_id = %s AND sequence > %s AND state NOT IN ('failed', 'cancelled')
            """, (identifier, turn["sequence"])).fetchone():
                raise CommandConflict("已收到更新的要求。请从最新一轮确认设计。")
            refs = turn["context"].get("references", [])
            if group or refs:
                options = list(editable.values()) if group else [editable[str(candidate)]]
                commits = publish_group(connection, turn_id, thread["project_id"], options, owner,
                                        **({"references": refs} if refs else {}))
                result["commit"] = ({"candidate": group, "documents": commits} if group
                                    else {"candidate": str(candidate), **commits[0]})
            else:
                target = editable[str(candidate)].get("destination") or result.get("destination")
                revision = publish(thread["project_id"], target, candidate, uuid5(turn_id, str(candidate)), owner)
                result["commit"] = {"candidate": str(candidate), "revision": revision["revision"], "destination": target}
            connection.execute("UPDATE design_threads SET updated_at = now() WHERE id = %s", (identifier,))
            return connection.execute(f"""
                UPDATE design_turns SET result = %s, updated_at = now() WHERE id = %s RETURNING {TURN_FIELDS}
            """, (Jsonb(result), turn_id)).fetchone()

    def opening_topic(self, turn, earlier_than=None):
        from .opening_conversation import previous_reports

        with self.repository._connect() as connection:
            self._thread(connection, turn["owner"], turn["thread_id"])
            with connection.cursor(name="thread_opening_inspections") as rows:
                rows.itersize = 4
                rows.execute("""
                    SELECT turn.state, result->>'action' AS action,
                           COALESCE(result->'destination', result->'opening_topic') AS destination,
                           (result->>'base_revision')::int AS base_revision,
                           result#>'{measurements,surface_checks}' AS checks,
                           jsonb_path_exists(result, '$.measurements.geometric_checks[0]') AS other_checks,
                           (result ? 'opening_topic' AND result->>'action' = 'clarify') AS awaiting,
                           proposal.plan->'commands' AS confirmed_commands
                    FROM design_turns AS turn
                    LEFT JOIN agent_proposals AS proposal
                      ON proposal.id = (turn.result#>>'{commit,candidate}')::uuid
                     AND proposal.project_id = (turn.result#>>'{destination,id}')::uuid
                     AND turn.result#>>'{commit,revision}' IS NOT NULL
                     AND turn.result#>>'{destination,kind}' = 'part'
                    WHERE turn.thread_id = %s AND turn.sequence < %s ORDER BY turn.sequence DESC
                """, (turn["thread_id"], turn["sequence"]))
                return previous_reports(rows, earlier_than)

    def history(self, turn):
        with self.repository._connect() as connection:
            self._thread(connection, turn["owner"], turn["thread_id"])
            entries = connection.execute("""
                WITH previous AS (
                    SELECT sequence, prompt, state, context, result FROM design_turns WHERE thread_id = %s AND sequence < %s
                    AND state IN ('ready', 'failed', 'cancelled', 'superseded')
                ), recent AS (SELECT * FROM previous ORDER BY sequence DESC LIMIT 16),
                opening AS (SELECT * FROM previous WHERE NOT EXISTS (SELECT 1 FROM recent WHERE recent.sequence = previous.sequence)
                            ORDER BY sequence LIMIT 4)
                SELECT * FROM opening UNION ALL SELECT * FROM recent ORDER BY sequence
            """, (turn["thread_id"], turn["sequence"])).fetchall()
            return entries

    def ensure_project(self, turn, name):
        with self.repository._connect() as connection:
            owner = turn["owner"]
            thread = self._thread(connection, owner, turn["thread_id"], lock=True)
            active = connection.execute("""
                SELECT 1 FROM design_turns WHERE id = %s AND lease = %s AND state = 'running' FOR UPDATE
            """, (turn["id"], turn["lease"])).fetchone()
            if active is None:
                return None
            return self._bind(connection, owner, thread, name)
