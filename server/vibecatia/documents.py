"""Maintain typed project documents and immutable, optimistic revision histories."""

from psycopg.types.json import Jsonb

from .repository import (
    CommandConflict, MissingDocument, MissingProposal, MissingRevision, NavigationConflict, RevisionConflict,
)


class DocumentStore:
    def __init__(self, repository, kind):
        self.repository = repository
        self.kind = kind

    def _get(self, connection, owner, project_id, identifier, *, lock=False):
        self.repository._project(connection, owner, project_id, lock=lock, write=lock)
        sql = """SELECT id, name, current_revision, created_at FROM project_documents
                 WHERE project_id = %s AND kind = %s AND id = %s"""
        row = connection.execute(sql + (" FOR UPDATE" if lock else ""), (project_id, self.kind, identifier)).fetchone()
        if row is None:
            raise MissingDocument("Document not found")
        return row

    def create(self, owner, project_id, identifier, name):
        with self.repository._connect() as connection:
            self.repository._project(connection, owner, project_id, lock=True, write=True)
            return connection.execute(
                """INSERT INTO project_documents (id, project_id, name, kind) VALUES (%s, %s, %s, %s)
                   RETURNING id, name, current_revision, created_at""",
                (identifier, project_id, name, self.kind),
            ).fetchone()

    def ensure(self, owner, project_id, identifier, name):
        with self.repository._connect() as connection:
            self.repository._project(connection, owner, project_id, lock=True, write=True)
            connection.execute("""
                INSERT INTO project_documents (id, project_id, name, kind) VALUES (%s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
            """, (identifier, project_id, name, self.kind))
            row = self._get(connection, owner, project_id, identifier)
            if row["name"] != name:
                raise CommandConflict("文档编号已用于另一项创建命令。")
            return row

    def listing(self, owner, project_id):
        with self.repository._connect() as connection:
            self.repository._project(connection, owner, project_id)
            return connection.execute(
                """SELECT id, name, current_revision, created_at FROM project_documents
                   WHERE project_id = %s AND kind = %s ORDER BY created_at DESC, id""",
                (project_id, self.kind),
            ).fetchall()

    def get(self, owner, project_id, identifier):
        with self.repository._connect() as connection:
            return self._get(connection, owner, project_id, identifier)

    def revision(self, owner, project_id, identifier, revision):
        with self.repository._connect() as connection:
            self._get(connection, owner, project_id, identifier)
            row = connection.execute(
                "SELECT * FROM document_revisions WHERE document_id = %s AND revision = %s",
                (identifier, revision),
            ).fetchone()
            if row is None:
                raise MissingRevision("Document revision not found")
            return row

    def history(self, owner, project_id, identifier):
        with self.repository._connect() as connection:
            self._get(connection, owner, project_id, identifier)
            return connection.execute(
                """SELECT revision, base_revision, measurements, document_proposal_id, created_at,
                          undo_revision, redo_revision, navigation_action FROM document_revisions
                   WHERE document_id = %s ORDER BY revision DESC""",
                (identifier,),
            ).fetchall()

    def _check(self, connection, owner, project_id, identifier, command_id, base, document, proposal_id=None, *, configuration=None):
        current = self._get(connection, owner, project_id, identifier, lock=True)["current_revision"]
        previous = connection.execute(
            "SELECT * FROM document_revisions WHERE document_id = %s AND command_id = %s", (identifier, command_id),
        ).fetchone()
        if previous is not None:
            if (previous["base_revision"] != base or previous["document"] != document
                    or previous["document_proposal_id"] != proposal_id or previous["navigation_action"] is not None
                    or previous["configuration"] != configuration):
                raise CommandConflict("This command ID is already associated with another document input")
        elif current != base:
            raise RevisionConflict(current)
        return previous

    def check(self, owner, project_id, identifier, command_id, base, document, proposal_id=None, *, configuration=None):
        with self.repository._connect() as connection:
            return self._check(connection, owner, project_id, identifier, command_id, base, document, proposal_id,
                               configuration=configuration)

    def commit(self, owner, project_id, identifier, command_id, base, document, measurements, proposal_id=None, *, configuration=None):
        with self.repository._connect() as connection:
            previous = self._check(connection, owner, project_id, identifier, command_id, base, document, proposal_id,
                                   configuration=configuration)
            if previous is not None:
                return previous
            return self._publish(connection, identifier, command_id, base, document, measurements,
                                 proposal_id=proposal_id, undo=base or None, configuration=configuration)

    @staticmethod
    def _publish(connection, identifier, command_id, base, document, measurements, *,
                 proposal_id=None, undo=None, redo=None, action=None, configuration=None):
        revision = base + 1
        row = connection.execute(
            """INSERT INTO document_revisions (document_id, revision, base_revision, command_id,
                       document, measurements, document_proposal_id, undo_revision, redo_revision, navigation_action, configuration)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (identifier, revision, base, command_id, Jsonb(document), Jsonb(measurements), proposal_id, undo, redo, action,
             Jsonb(configuration) if configuration is not None else None),
        ).fetchone()
        connection.execute("UPDATE project_documents SET current_revision = %s WHERE id = %s", (revision, identifier))
        return row

    def _navigation(self, connection, owner, project_id, identifier, command_id, base, action):
        current = self._get(connection, owner, project_id, identifier, lock=True)["current_revision"]
        previous = connection.execute(
            "SELECT * FROM document_revisions WHERE document_id = %s AND command_id = %s", (identifier, command_id),
        ).fetchone()
        if previous is not None:
            if previous["base_revision"] != base or previous["navigation_action"] != action:
                raise CommandConflict("This command ID is already associated with another document input")
            return previous, None
        if current != base:
            raise RevisionConflict(current)
        active = connection.execute(
            "SELECT undo_revision, redo_revision FROM document_revisions WHERE document_id = %s AND revision = %s",
            (identifier, base),
        ).fetchone()
        target = active and active["undo_revision" if action == "undo" else "redo_revision"]
        if target is None:
            raise NavigationConflict("当前修订没有可撤销的操作。" if action == "undo" else "当前修订没有可重做的操作。")
        snapshot = connection.execute(
            "SELECT * FROM document_revisions WHERE document_id = %s AND revision = %s", (identifier, target),
        ).fetchone()
        return None, snapshot

    def navigate(self, owner, project_id, identifier, command_id, base, action, calculate):
        arguments = (owner, project_id, identifier, command_id, base, action)
        with self.repository._connect() as connection:
            previous, snapshot = self._navigation(connection, *arguments)
        if previous is not None:
            return previous
        measurements = calculate(snapshot["document"])
        with self.repository._connect() as connection:
            previous, snapshot = self._navigation(connection, *arguments)
            if previous is not None:
                return previous
            undo = snapshot["undo_revision"] if action == "undo" else base
            redo = base if action == "undo" else snapshot["redo_revision"]
            return self._publish(connection, identifier, command_id, base, snapshot["document"], measurements,
                                 undo=undo, redo=redo, action=action, configuration=snapshot["configuration"])

    def propose(self, owner, project_id, identifier, proposal_id, base, prompt, selected, plan, document, measurements):
        with self.repository._connect() as connection:
            current = self._get(connection, owner, project_id, identifier, lock=True)["current_revision"]
            if current != base:
                raise RevisionConflict(current)
            return connection.execute(
                """INSERT INTO document_proposals
                   (id, document_id, base_revision, prompt, selected_instance, plan, document, measurements)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                (proposal_id, identifier, base, prompt, selected, Jsonb(plan),
                 Jsonb(document) if document is not None else None, Jsonb(measurements) if measurements is not None else None),
            ).fetchone()

    def proposals(self, owner, project_id, identifier):
        with self.repository._connect() as connection:
            self._get(connection, owner, project_id, identifier)
            return connection.execute(
                """SELECT id, base_revision, prompt, plan->>'action' AS action, created_at
                   FROM document_proposals WHERE document_id = %s ORDER BY created_at DESC, id LIMIT 50""",
                (identifier,),
            ).fetchall()

    def proposal(self, owner, project_id, identifier, proposal_id):
        with self.repository._connect() as connection:
            self._get(connection, owner, project_id, identifier)
            item = connection.execute("SELECT * FROM document_proposals WHERE document_id = %s AND id = %s",
                                      (identifier, proposal_id)).fetchone()
            if item is None:
                raise MissingProposal("Document proposal not found")
            return item
