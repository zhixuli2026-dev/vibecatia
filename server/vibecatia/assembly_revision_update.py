"""Publish the enclosing assembly revisions for one edited occurrence in a single transaction."""

from uuid import uuid5

from fastapi import HTTPException

from . import assembly_model as spec
from .documents import DocumentStore
from .repository import CommandConflict, RevisionConflict


def advance(repo, calculate, owner, project, root, revision, request):
    documents = DocumentStore(repo, "assembly")
    receipt = request.model_dump(mode="json", exclude={"command_id"})

    def replay(connection):
        head = documents._get(connection, owner, project, root, lock=True)["current_revision"]
        previous = connection.execute("SELECT * FROM document_revisions WHERE document_id=%s AND command_id=%s",
                                      (root, request.command_id)).fetchone()
        if previous:
            if previous["base_revision"] != revision or previous["measurements"].get("occurrence_update") != receipt:
                raise CommandConflict("此命令编号已用于另一项装配修改。")
        elif head != revision:
            raise RevisionConflict(head)
        return previous

    with repo._connect() as connection:
        previous = replay(connection)
        if previous:
            return previous
    if request.to_revision <= request.from_revision:
        raise HTTPException(422, "请选择较新的零件修订。")
    ancestors = []
    identifier, base = root, revision
    for index, key in enumerate(request.path):
        row = documents.get(owner, project, identifier)
        saved = documents.revision(owner, project, identifier, base)
        source_doc = spec.Assembly.model_validate(saved["document"])
        item = next((instance for instance in source_doc.instances if instance.id == key), None)
        if item is None or (index == len(request.path) - 1) != isinstance(item.source, spec.PartSource):
            raise HTTPException(422, "该修订中没有所选的叶实例路径。")
        ancestors.append((row, base, source_doc, key))
        if isinstance(item.source, spec.AssemblySource):
            identifier, base = item.source.assembly_id, item.source.revision
        elif item.source.project_id != request.part_id or item.source.revision != request.from_revision:
            raise HTTPException(409, "叶实例来源已改变，请重新选择。")
    repo.revision(owner, request.part_id, request.to_revision)
    replacement = spec.PartSource(kind="part", project_id=request.part_id, revision=request.to_revision)
    staged, publications = {}, []
    for row, base, source_doc, key in reversed(ancestors):
        identifier, name = row["id"], row["name"]
        instances = [instance.model_copy(update={"source": replacement}) if instance.id == key else instance
                     for instance in source_doc.instances]
        candidate = source_doc.model_copy(update={"instances": instances})
        # A sibling can pin an older definition after an earlier edit. Preserve the independently advanced head.
        fork = identifier != root and row["current_revision"] != base
        if fork:
            identifier = uuid5(request.command_id, "fork/" + str(identifier))
            name = (name[:80] + " · " + key)[:120]
            base = 0
        command = request.command_id if identifier == root else uuid5(request.command_id, str(identifier))
        measured = calculate(owner, project, identifier, candidate, staged=staged)["measurements"]
        if identifier == root:
            measured["occurrence_update"] = receipt
        publications.append((identifier, name, fork, command, base, candidate.model_dump(mode="json"), measured))
        replacement = spec.AssemblySource(kind="assembly", assembly_id=identifier, revision=base + 1)
        staged[replacement] = name, candidate
    with repo._connect() as connection:
        previous = replay(connection)
        if previous:
            return previous
        for identifier, name, fork, command, base, document, measured in publications:
            if fork:
                connection.execute("INSERT INTO project_documents (id, project_id, name, kind) VALUES (%s,%s,%s,'assembly')",
                                   (identifier, project, name))
            documents._check(connection, owner, project, identifier, command, base, document)
            published = documents._publish(connection, identifier, command, base, document, measured, undo=base or None)
    return published
