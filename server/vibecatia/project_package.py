"""Portable, editable project history with a closed set of native dependencies."""

from contextlib import closing
from collections import deque
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, model_validator

from . import assembly_model as assembly, drawing_model as drafting, model, publication_links
from .repository import MissingRevision
from .source_import import EXTENSIONS, MAX_SOURCE_BYTES


MAX_MANIFEST = 12 * 1024 * 1024
MAX_PACKAGE = 256 * 1024 * 1024
MAX_SNAPSHOTS = 120
MAX_PROJECTS = 32
MAX_SOURCES = 256
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Revision = Annotated[int, Field(ge=1, le=2147483647)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Source(model.Record):
    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    format: model.SourceFormat
    sha256: Digest
    size: Annotated[int, Field(gt=0, le=MAX_SOURCE_BYTES)]

    @model_validator(mode="after")
    def check_name(self):
        if not self.name.lower().endswith(EXTENSIONS[self.format]) or any(
            char in "/\\" or ord(char) < 32 for char in self.name
        ):
            raise ValueError("项目包包含无效的源文件名。")
        return self


class History[T](model.Record):
    name: Name
    revisions: dict[Revision, T]


class Heads(model.Record):
    parts: Annotated[dict[UUID, Annotated[int, Field(ge=0, le=2147483647)]], Field(min_length=1, max_length=MAX_PROJECTS)]
    documents: Annotated[dict[UUID, Annotated[int, Field(ge=0, le=2147483647)]], Field(max_length=MAX_SNAPSHOTS)]


class Part(History[model.Document]):
    sources: dict[UUID, Source] = Field(default_factory=dict)
    project_part: bool = Field(default=False, exclude_if=lambda value: not value)


class Package(model.Record):
    format: Literal["vibecatia-project-1"] = "vibecatia-project-1"
    root: UUID
    parts: Annotated[dict[UUID, Part], Field(min_length=1, max_length=MAX_PROJECTS)]
    assemblies: dict[UUID, History[assembly.Assembly]] = Field(default_factory=dict)
    drawings: dict[UUID, History[drafting.Drawing]] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def read_legacy_manifest(cls, value):
        # Older archives included an auxiliary report beside the editable histories.
        if isinstance(value, dict) and "migration" in value:
            value = {key: item for key, item in value.items() if key != "migration"}
        return value

    @model_validator(mode="after")
    def validate_contents(self):
        if self.root not in self.parts:
            raise ValueError("项目包缺少主项目。")
        if self.parts[self.root].project_part:
            raise ValueError("项目包的主项目不能属于另一个项目。")
        histories = [self.parts[self.root], *(part for part in self.parts.values() if part.project_part),
                     *self.assemblies.values(), *self.drawings.values()]
        if any(sorted(history.revisions) != list(range(1, len(history.revisions) + 1)) for history in histories):
            raise ValueError("主项目或文档的修订历史不连续。")
        histories = [*self.parts.values(), *self.assemblies.values(), *self.drawings.values()]
        if sum(len(item.revisions) + 1 for item in histories) > MAX_SNAPSHOTS:
            raise ValueError(f"项目包最多支持 {MAX_SNAPSHOTS} 个文档及修订记录。")
        required = set()
        for source in external_references(self):
            if source.project_id not in self.parts or source.revision not in self.parts[source.project_id].revisions:
                raise ValueError("项目包缺少被引用的零件修订。")
            required.add((source.project_id, source.revision))
        for project_id, part in self.parts.items():
            expected = {(project_id, revision) for revision in part.revisions}
            if project_id != self.root and not part.project_part and (not expected or not expected <= required):
                raise ValueError("项目包包含未引用的外部零件修订。")
            used = set()
            for revision in part.revisions.values():
                for feature in revision.features:
                    if isinstance(feature, model.AssetImport):
                        asset = part.sources.get(feature.asset_id)
                        if asset is None or asset.format != feature.format:
                            raise ValueError("项目包缺少与特征类型相符的源文件。")
                        used.add(feature.asset_id)
            if used != part.sources.keys():
                raise ValueError("项目包包含未使用的源文件。")
        sizes = _object_sizes(self)
        if len(sizes) > MAX_SOURCES or sum(sizes.values()) > MAX_PACKAGE - MAX_MANIFEST - 1024 * 1024:
            raise ValueError("项目包源文件超过总大小上限。")
        return self


def external_references(package):
    for part in package.parts.values():
        for revision in part.revisions.values():
            yield from (reference for _, reference in publication_links.links(revision))
    for history in package.assemblies.values():
        for revision in history.revisions.values():
            for instance in revision.instances:
                if isinstance(instance.source, assembly.PartSource):
                    yield instance.source
    for history in package.drawings.values():
        for revision in history.revisions.values():
            if isinstance(revision.source, assembly.PartSource):
                yield revision.source


def _object_sizes(package):
    sizes = {}
    for part in package.parts.values():
        for source in part.sources.values():
            if sizes.setdefault(source.sha256, source.size) != source.size:
                raise ValueError("项目包的同一源文件具有不同长度。")
    return sizes


def heads(repository, owner, root):
    with repository._connect() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        repository._project(connection, owner, root)
        parts = connection.execute("SELECT id, current_revision FROM projects WHERE id = %s OR parent_project_id = %s",
                                   (root, root)).fetchall()
        documents = connection.execute("SELECT id, current_revision FROM project_documents WHERE project_id = %s",
                                       (root,)).fetchall()
    return Heads(parts={row["id"]: row["current_revision"] for row in parts},
                 documents={row["id"]: row["current_revision"] for row in documents})


def snapshot(repository, owner, root, cutoff=None):
    artifacts = {}
    with repository._connect() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

        def read_part(identifier, revisions=None, *, project_part=False, head=None):
            project = repository._project(connection, owner, identifier)
            query = "SELECT revision, document FROM revisions WHERE project_id = %s"
            arguments = (identifier,)
            if revisions is not None:
                query += " AND revision = ANY(%s::integer[])"
                arguments = (identifier, list(revisions))
            elif head is not None:
                query += " AND revision <= %s"
                arguments = (identifier, head)
            rows = connection.execute(query + " ORDER BY revision LIMIT %s", (*arguments, MAX_SNAPSHOTS + 1)).fetchall()
            documents = {row["revision"]: model.Document.model_validate(row["document"]) for row in rows}
            if revisions is not None and documents.keys() != revisions:
                raise MissingRevision("Project package dependency revision not found")
            if head is not None and len(documents) != head:
                raise MissingRevision("Project package part history not found")
            identifiers = set().union(*(document.assets() for document in documents.values()))
            sources = {}
            if identifiers:
                stored = connection.execute(
                    "SELECT id, name, artifact FROM project_assets WHERE project_id = %s AND id = ANY(%s::uuid[])",
                    (identifier, list(identifiers)),
                ).fetchall()
                for asset in stored:
                    blob = asset["artifact"]
                    sources[asset["id"]] = Source(name=asset["name"], format=blob.get("format", "step"),
                                                  size=blob["size"], sha256=blob["sha256"])
                    artifacts.setdefault(blob["sha256"], blob)
            return Part(name=project["name"], revisions=documents, sources=sources, project_part=project_part)

        if cutoff is not None and root not in cutoff.parts:
            raise MissingRevision("Project package root history not found")
        parts = {root: read_part(root, head=cutoff.parts[root] if cutoff else None)}
        children = connection.execute("""
            SELECT id FROM projects WHERE parent_project_id = %s
            AND (%s::uuid[] IS NULL OR id = ANY(%s::uuid[])) ORDER BY created_at, id LIMIT %s
        """, (root, list(cutoff.parts) if cutoff else None, list(cutoff.parts) if cutoff else None, MAX_PROJECTS)).fetchall()
        if len(children) >= MAX_PROJECTS:
            raise ValueError("项目内的零件数超过项目包上限。")
        for child in children:
            parts[child["id"]] = read_part(child["id"], project_part=True, head=cutoff.parts[child["id"]] if cutoff else None)
        if cutoff is not None and parts.keys() != cutoff.parts.keys():
            raise MissingRevision("Project package child parts not found")
        assemblies, drawings = {}, {}
        listings = connection.execute(
            """SELECT id, name, kind FROM project_documents WHERE project_id = %s
            AND (%s::uuid[] IS NULL OR id = ANY(%s::uuid[])) ORDER BY created_at, id LIMIT %s""",
            (root, list(cutoff.documents) if cutoff else None, list(cutoff.documents) if cutoff else None, MAX_SNAPSHOTS + 1),
        ).fetchall()
        if cutoff is not None and len(listings) != len(cutoff.documents):
            raise MissingRevision("Project package documents not found")
        records = sum(len(part.revisions) + 1 for part in parts.values()) + len(listings)
        if records > MAX_SNAPSHOTS:
            raise ValueError("主项目的修订记录超过项目包上限。")
        for entry in listings:
            kind = entry["kind"]
            schema = assembly.Assembly if kind == "assembly" else drafting.Drawing
            histories = assemblies if kind == "assembly" else drawings
            head = cutoff.documents[entry["id"]] if cutoff else None
            rows = connection.execute("""
                SELECT revision, document FROM document_revisions WHERE document_id = %s
                AND (%s::int IS NULL OR revision <= %s) ORDER BY revision LIMIT %s
            """, (entry["id"], head, head, MAX_SNAPSHOTS - records + 1)).fetchall()
            records += len(rows)
            if records > MAX_SNAPSHOTS:
                raise ValueError("项目的工程文档修订记录超过项目包上限。")
            if head is not None and len(rows) != head:
                raise MissingRevision("Project package document history not found")
            histories[entry["id"]] = History[schema](name=entry["name"],
                revisions={row["revision"]: schema.model_validate(row["document"]) for row in rows})
        pending = Package.model_construct(root=root, parts=parts, assemblies=assemblies, drawings=drawings)
        dependencies = deque(external_references(pending))
        while dependencies:
            reference = dependencies.popleft()
            identifier, number = reference.project_id, reference.revision
            existing = parts.get(identifier)
            if existing and number in existing.revisions:
                continue
            if identifier == root or (existing and existing.project_part):
                raise MissingRevision("Project package dependency revision not found")
            records += 1 if existing else 2
            if (not existing and len(parts) >= MAX_PROJECTS) or records > MAX_SNAPSHOTS:
                raise ValueError("外部零件的修订记录超过项目包上限。")
            resolved = read_part(identifier, {number})
            dependencies.extend(link for _, link in publication_links.links(resolved.revisions[number]))
            parts[identifier] = Part(name=resolved.name,
                revisions={**(existing.revisions if existing else {}), **resolved.revisions},
                sources={**(existing.sources if existing else {}), **resolved.sources})
    return Package(root=root, parts=parts, assemblies=assemblies, drawings=drawings), artifacts


def write(path, package, artifacts, store):
    manifest = package.model_dump_json().encode()
    if len(manifest) > MAX_MANIFEST:
        raise ValueError("项目包清单超过大小上限。")
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("manifest.json", manifest)
        for digest, artifact in artifacts.items():
            with closing(store.get(artifact)) as body, archive.open("objects/" + digest, "w") as target:
                checksum = sha256()
                for chunk in body.iter_chunks(1024 * 1024):
                    checksum.update(chunk)
                    target.write(chunk)
                if checksum.hexdigest() != digest:
                    raise ValueError("源文件的实际校验和与项目记录不一致。")


def unpack(path, directory: Path):
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            names = {item.filename for item in members}
            if len(names) != len(members) or len(members) > MAX_SOURCES + 1 or sum(item.file_size for item in members) > MAX_PACKAGE:
                raise ValueError("项目包文件重复或解压后超过大小上限。")
            manifest = archive.getinfo("manifest.json")
            if manifest.file_size > MAX_MANIFEST:
                raise ValueError("项目包清单超过大小上限。")
            package = Package.model_validate_json(archive.read(manifest))
            sizes = _object_sizes(package)
            if names != {"manifest.json", *("objects/" + digest for digest in sizes)}:
                raise ValueError("项目包的文件列表与清单不符。")
            for digest, size in sizes.items():
                member = archive.getinfo("objects/" + digest)
                if member.file_size != size:
                    raise ValueError("项目包的源文件长度与清单不符。")
                checksum = sha256()
                actual = 0
                with archive.open(member) as source, (directory / digest).open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        actual += len(chunk)
                        if actual > size:
                            raise ValueError("项目包的源文件比声明更大。")
                        checksum.update(chunk)
                        target.write(chunk)
                if actual != size or checksum.hexdigest() != digest:
                    raise ValueError("项目包的源文件校验失败。")
            return package
    except (BadZipFile, KeyError, RuntimeError, NotImplementedError) as error:
        raise ValueError("无法读取 VibeCATIA 项目包。") from error


def reidentify(incoming: Package) -> Package:
    projects = {identifier: uuid4() for identifier in incoming.parts}
    assembly_ids = {identifier: uuid4() for identifier in incoming.assemblies}
    drawing_ids = {identifier: uuid4() for identifier in incoming.drawings}
    part_revisions = {(identifier, old): new for identifier, part in incoming.parts.items()
                      for new, old in enumerate(sorted(part.revisions), 1)}

    def remap_reference(source):
        if isinstance(source, assembly.PartSource):
            return source.model_copy(update={"project_id": projects[source.project_id],
                                             "revision": part_revisions[source.project_id, source.revision]})
        if source.assembly_id not in assembly_ids:
            raise ValueError("项目包缺少引用的子装配。")
        return source.model_copy(update={"assembly_id": assembly_ids[source.assembly_id]})

    parts = {}
    for old_id, part in incoming.parts.items():
        new_id = projects[old_id]
        identifiers = {key: uuid5(new_id, source.sha256 if source.format == "step" else f"{source.format}/{source.sha256}")
                       for key, source in part.sources.items()}
        if len(set(identifiers.values())) != len(identifiers):
            raise ValueError("项目包的同一项目包含重复源文件。")
        revisions = {}
        for number, document in part.revisions.items():
            remapped = document.model_copy(update={
                "features": [item.model_copy(update={"asset_id": identifiers[item.asset_id]})
                             if isinstance(item, model.AssetImport) else item for item in document.features],
            })
            replacements = {feature: link.model_copy(update={
                "project_id": projects[link.project_id], "revision": part_revisions[link.project_id, link.revision],
            }) for feature, link in publication_links.links(document)}
            revisions[part_revisions[old_id, number]] = publication_links.replace_links(remapped, replacements)
        parts[new_id] = Part(name=part.name, revisions=revisions, project_part=part.project_part,
                             sources={identifiers[key]: source for key, source in part.sources.items()})
    def remap_assembly(document):
        instances = [item.model_copy(update={"source": remap_reference(item.source)}) for item in document.instances]
        def reference(item):
            return item.model_copy(update={"part": remap_reference(item.part)})

        marks = []
        for item in document.manufacturing_marks:
            updated = {"reference": reference(item.reference)}
            if isinstance(item, (assembly.AssemblyDatum, assembly.AssemblyPosition)):
                updated["other_targets"] = [reference(target) for target in item.other_targets]
            marks.append(item.model_copy(update=updated))
        drilling = [hole.model_copy(update={"guide": reference(hole.guide),
                        "targets": [reference(target) for target in hole.targets]}) for hole in document.drilling]
        return document.model_copy(update={"instances": instances, "manufacturing_marks": marks, "drilling": drilling})

    assemblies = {assembly_ids[identifier]: History[assembly.Assembly](name=entry.name, revisions={
        number: remap_assembly(document) for number, document in entry.revisions.items()
    }) for identifier, entry in incoming.assemblies.items()}
    drawings = {drawing_ids[identifier]: History[drafting.Drawing](name=entry.name, revisions={
        number: document.model_copy(update={"source": remap_reference(document.source)})
        for number, document in entry.revisions.items()
    }) for identifier, entry in incoming.drawings.items()}
    return Package(root=projects[incoming.root], parts=parts, assemblies=assemblies, drawings=drawings)


def commit(repository, owner, package, measurements, artifacts):
    with repository._connect() as connection:
        for identifier in (package.root, *(key for key in package.parts if key != package.root)):
            part = package.parts[identifier]
            connection.execute("""
                INSERT INTO projects (id, owner, name, current_revision, parent_project_id)
                VALUES (%s, %s, %s, %s, %s)
            """, (identifier, owner, part.name, len(part.revisions), package.root if part.project_part else None))
            for revision, document in sorted(part.revisions.items()):
                connection.execute("""
                    INSERT INTO revisions (project_id, revision, base_revision, command_id, document, measurements, undo_revision)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (identifier, revision, revision - 1, uuid4(), Jsonb(document.model_dump(mode="json")),
                      Jsonb(measurements["parts"][str(identifier)][str(revision)]), revision - 1 or None))
            for asset_id, source in part.sources.items():
                connection.execute("""
                    INSERT INTO project_assets (project_id, id, name, artifact, measurements) VALUES (%s, %s, %s, %s, %s)
                """, (identifier, asset_id, source.name, Jsonb(artifacts[asset_id]),
                      Jsonb(measurements["assets"][str(asset_id)])))
        for kind, docs in (("assembly", package.assemblies), ("drawing", package.drawings)):
            for identifier, entry in docs.items():
                connection.execute("""
                    INSERT INTO project_documents (id, project_id, name, kind, current_revision)
                    VALUES (%s, %s, %s, %s, %s)
                """, (identifier, package.root, entry.name, kind, len(entry.revisions)))
                for revision, document in sorted(entry.revisions.items()):
                    connection.execute("""
                        INSERT INTO document_revisions
                          (document_id, revision, base_revision, command_id, document, measurements, undo_revision)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, (identifier, revision, revision - 1, uuid4(), Jsonb(document.model_dump(mode="json")),
                          Jsonb(measurements[kind][str(identifier)][str(revision)]), revision - 1 or None))
        return repository._project(connection, owner, package.root)
