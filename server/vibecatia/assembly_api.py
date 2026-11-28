"""Browser and CAD worker endpoints for project-owned assembly documents."""

from collections import defaultdict
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Path as ApiPath, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from . import agent, assembly_agent, assembly_context, assembly_envelope, assembly_model as spec, assembly_revision_update, inspection_model, model, product_variants, schematic
from .artifacts import MEDIA_TYPES
from .appearance_model import RenderRequest
from .supplier_model import SupplierRequest
from .documents import DocumentStore
from .repository import MissingDocument, MissingProject, MissingRevision, ProjectAccessDenied, RevisionConflict
from .worker import evaluate_assembly, export_part_occurrence


Revision = Annotated[int, ApiPath(ge=1)]


class NewDocument(model.Record):
    name: spec.Name


class RestoreDocument(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    command_id: UUID


class ConfirmProposal(model.Record):
    command_id: UUID


class AdvanceOccurrence(inspection_model.Occurrence):
    command_id: UUID
    part_id: UUID
    from_revision: spec.Revision
    to_revision: spec.Revision


def source_catalogue(repository, owner, project_id, exclude=None):
    parts = [
        {"kind": "part", "name": item["name"], "project_id": str(item["id"]), "revision": item["current_revision"]}
        for item in repository.parts(owner, project_id, include_external=True) if item["current_revision"] > 0
    ]
    assemblies = [
        {"kind": "assembly", "name": item["name"], "assembly_id": str(item["id"]), "revision": item["current_revision"]}
        for item in DocumentStore(repository, "assembly").listing(owner, project_id)
        if item["current_revision"] > 0 and item["id"] != exclude
    ]
    return {"parts": parts[:100], "assemblies": assemblies[:50]}


def published_geometry(repository, owner, instances):
    by_source = defaultdict(list)
    for instance in instances:
        if isinstance(instance.source, spec.PartSource):
            by_source[instance.source].append(instance.id)
    available = []
    for source, identifiers in by_source.items():
        try:
            row = repository.revision(owner, source.project_id, source.revision)
        except (MissingProject, MissingRevision):
            continue
        frames = row["measurements"].get("publications", {})
        if frames:
            available.append({"instances": identifiers, "frames": frames})
    return available


def available_drives(store, owner, project_id, instances):
    sources = {}
    drives = {}
    for item in instances:
        source = item.source
        if not isinstance(source, spec.AssemblySource):
            continue
        if source not in sources:
            row = store.revision(owner, project_id, source.assembly_id, source.revision)
            sources[source] = {mate["id"]: {"kind": mate["kind"], "value": mate.get("gap", 0) if mate["kind"] == "plane" else mate["angle"]}
                               for mate in row["document"].get("mates", []) if mate["kind"] in {"plane", "angle"}}
        if sources[source]:
            drives[item.id] = sources[source]
    return drives


def load_source_models(repository, owner, project_id, assembly_id, document: spec.Assembly, staged=None):
    definitions = dict(staged or {})
    requirements = defaultdict(set)
    stored_assemblies = DocumentStore(repository, "assembly")
    count = 0

    def visit(item: spec.Assembly, ancestors: tuple[UUID, ...]):
        nonlocal count
        if len(ancestors) > spec.MAX_DEPTH:
            raise HTTPException(422, "装配层级超过 8 层。")
        for instance in item.instances:
            count += 1
            if count > spec.MAX_EXPANDED_INSTANCES:
                raise HTTPException(422, f"展开后的装配组件超过 {spec.MAX_EXPANDED_INSTANCES} 个。")
            source = instance.source
            if isinstance(source, spec.PartSource):
                if source not in definitions:
                    project = repository.project(owner, source.project_id)
                    row = repository.revision(owner, source.project_id, source.revision)
                    part = model.Document.model_validate(row["document"])
                    definitions[source] = (project["name"], part)
                    requirements[source.project_id].update(part.assets())
                continue
            if source.assembly_id in ancestors:
                raise HTTPException(422, {"feature": instance.id, "message": "装配引用形成循环。"})
            if source not in definitions:
                entry = stored_assemblies.get(owner, project_id, source.assembly_id)
                row = stored_assemblies.revision(owner, project_id, source.assembly_id, source.revision)
                definitions[source] = (entry["name"], spec.Assembly.model_validate(row["document"]))
            visit(definitions[source][1], (*ancestors, source.assembly_id))

    visit(document, (assembly_id,))
    artifacts = {}
    for identifier, names in requirements.items():
        if names:
            artifacts.update(repository.asset_artifacts(identifier, names))
    return definitions, artifacts


def router(repository, authenticate, workers, artifact_store, model_service, planners=None) -> APIRouter:
    api = APIRouter(prefix="/api/projects/{project_id}/assemblies")

    def store():
        return DocumentStore(repository(), "assembly")

    def public_revision(row):
        row["assembly_id"] = row.pop("document_id")
        row.pop("configuration", None)
        return row

    def materialize(directory, artifacts):
        try:
            return artifact_store().materialize_sources(Path(directory), artifacts) if artifacts else {}
        except (BotoCoreError, ClientError, ValueError) as error:
            raise HTTPException(503, "无法完整读取装配中的源文件。") from error

    def calculate(owner, project_id, assembly_id, document, output=None, format="step", pair=None, *, staged=None):
        definitions, artifacts = load_source_models(repository(), owner, project_id, assembly_id, document, staged)
        with TemporaryDirectory(prefix="vibecatia-assembly-sources-") as directory:
            sources = materialize(directory, artifacts)
            label = store().get(owner, project_id, assembly_id)["name"] if output and format == "step" else "VibeCATIA Assembly"
            result = workers().submit(evaluate_assembly, document, definitions, sources, output, format, pair, label).result()
        if "error" in result:
            raise HTTPException(422, result["error"])
        return result

    def current(owner, project_id, assembly_id, expected):
        revision = store().get(owner, project_id, assembly_id)["current_revision"]
        if revision != expected:
            raise RevisionConflict(revision)

    def revision_document(owner, project_id, assembly_id, revision):
        stored = store().revision(owner, project_id, assembly_id, revision)
        return spec.Assembly.model_validate(stored["document"])

    def context(owner, project_id, assembly_id, revision, routed=None, *, only=(), details=None):
        cache = {}
        root_drives = {}

        def read(identifier, number):
            key = identifier, number
            if key not in cache:
                row = store().revision(owner, project_id, identifier, number)
                document = spec.Assembly.model_validate(row["document"])
                if routed is not None and document.routes:
                    routed.add(key)
                positions = row["measurements"].get("placements")
                if positions is None:
                    positions = calculate(owner, project_id, identifier, document)["measurements"]["placements"]
                if key == (assembly_id, revision):
                    root_drives.update(row["measurements"].get("driven_placements", {}))
                cache[key] = document, positions
            return cache[key]

        try:
            return assembly_context.occurrences(assembly_id, revision, read, root_drives, only=only, details=details)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    def apply(owner, project_id, assembly_id, request, proposal_id=None, configuration=None):
        document = request.document.model_dump(mode="json")
        parameters = (owner, project_id, assembly_id, request.command_id, request.base_revision, document)
        previous = store().check(*parameters, proposal_id=proposal_id, configuration=configuration)
        if previous is not None:
            return public_revision(previous)
        measurements = calculate(owner, project_id, assembly_id, request.document)["measurements"]
        return public_revision(store().commit(*parameters, measurements, proposal_id=proposal_id, configuration=configuration))

    def select_configuration(owner, project_id, assembly_id, request):
        if request.selection.basis_revision > request.base_revision:
            raise HTTPException(422, "配置基线须为当前或更早的已保存装配修订。")
        basis = revision_document(owner, project_id, assembly_id, request.selection.basis_revision)
        receipt = product_variants.authorize(repository(), owner, project_id, request.selection)

        def read_part(source):
            row = repository().revision(owner, source.project_id, source.revision)
            return "", model.Document.model_validate(row["document"])

        try:
            document, evidence = product_variants.resolve(basis, request.selection)
            if receipt:
                definitions, _ = load_source_models(repository(), owner, project_id, assembly_id, document)
                evidence = product_variants.bind_merge(evidence, receipt, definitions, read_part)
            return document, evidence
        except product_variants.ConfigurationError as error:
            raise HTTPException(422, error.detail) from error

    def file(owner, project_id, assembly_id, document, name, format, pair=None):
        with TemporaryDirectory(prefix="vibecatia-assembly-file-") as directory:
            output = Path(directory) / f"{name}.{format}"
            calculate(owner, project_id, assembly_id, document, output, format, pair)
            return Response(output.read_bytes(), media_type=MEDIA_TYPES[format], headers={
                "Content-Disposition": f'attachment; filename="{output.name}"',
            })

    @api.get("")
    def list_assemblies(project_id: UUID, owner: str = Depends(authenticate)):
        return store().listing(owner, project_id)

    @api.post("", status_code=201)
    def create(project_id: UUID, request: NewDocument, owner: str = Depends(authenticate)):
        return store().create(owner, project_id, uuid4(), request.name)

    @api.get("/{assembly_id}")
    def read(project_id: UUID, assembly_id: UUID, owner: str = Depends(authenticate)):
        return store().get(owner, project_id, assembly_id)

    @api.get("/{assembly_id}/revisions")
    def history(project_id: UUID, assembly_id: UUID, owner: str = Depends(authenticate)):
        return store().history(owner, project_id, assembly_id)

    @api.get("/{assembly_id}/revisions/{revision}")
    def revision(project_id: UUID, assembly_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        return public_revision(store().revision(owner, project_id, assembly_id, revision))

    @api.get("/{assembly_id}/revisions/{revision}/configuration")
    def read_configuration(project_id: UUID, assembly_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        row = store().revision(owner, project_id, assembly_id, revision)
        if row["configuration"] is None:
            return None
        evidence = product_variants.Evidence.model_validate(row["configuration"])
        product_variants.authorize(repository(), owner, project_id, evidence.selection)
        return evidence

    @api.post("/{assembly_id}/configuration/preview")
    def preview_configuration(project_id: UUID, assembly_id: UUID, request: product_variants.Candidate,
                              owner: str = Depends(authenticate)):
        repository().project(owner, project_id, write=True)
        current(owner, project_id, assembly_id, request.base_revision)
        document, evidence = select_configuration(owner, project_id, assembly_id, request)
        evaluation = calculate(owner, project_id, assembly_id, document)
        return {"configuration": evidence, "document": document, "measurements": evaluation["measurements"]}

    @api.post("/{assembly_id}/configuration", status_code=201)
    def save_configuration(project_id: UUID, assembly_id: UUID, request: product_variants.Submission,
                           owner: str = Depends(authenticate)):
        repository().project(owner, project_id, write=True)
        document, evidence = select_configuration(owner, project_id, assembly_id, request)
        submission = spec.Submission(command_id=request.command_id, base_revision=request.base_revision, document=document)
        row = apply(owner, project_id, assembly_id, submission, configuration=evidence.model_dump(mode="json"))
        return {**row, "configuration": evidence}

    @api.get("/{assembly_id}/revisions/{revision}/occurrences")
    def occurrences(project_id: UUID, assembly_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        output = context(owner, project_id, assembly_id, revision)
        return [{"path": path, "names": names, "project_id": source.project_id, "revision": source.revision,
                 "translation": pose.translation.tolist(), "rotation": pose.rotation.as_euler("xyz", degrees=True, suppress_warnings=True).tolist()}
                for path, (names, source, pose) in output.items()]

    def envelope(owner, project_id, assembly_id, revision):
        routed = set()
        leaves = context(owner, project_id, assembly_id, revision, routed)
        summary = store().revision(owner, project_id, assembly_id, revision)["measurements"]
        return assembly_envelope.describe(leaves, lambda source: repository().revision(
            owner, source.project_id, source.revision)["measurements"], summary, bool(routed))

    @api.get("/{assembly_id}/revisions/{revision}/envelope")
    def envelope_report(project_id: UUID, assembly_id: UUID, revision: Revision, owner: str = Depends(authenticate)):
        return envelope(owner, project_id, assembly_id, revision)

    @api.get("/{assembly_id}/revisions/{revision}/envelope/{format}")
    def envelope_file(project_id: UUID, assembly_id: UUID, revision: Revision, format: Literal["step", "glb"],
                      owner: str = Depends(authenticate)):
        data = envelope(owner, project_id, assembly_id, revision)
        with TemporaryDirectory(prefix="vibecatia-envelope-") as directory:
            name = f"assembly-envelope-r{revision}.{format}"
            output = Path(directory) / name
            workers().submit(assembly_envelope.write, data["boxes"], output, format).result()
            return Response(output.read_bytes(), media_type=MEDIA_TYPES[format],
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api.post("/{assembly_id}/revisions/{revision}/occurrence/mesh")
    def occurrence_mesh(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.Occurrence,
                        owner: str = Depends(authenticate)):
        details = {}
        leaf = context(owner, project_id, assembly_id, revision, only=request.path, details=details).get(request.path)
        if leaf is None:
            raise HTTPException(422, "当前装配修订没有这个叶实例。")
        if details.get("machined"):
            subject = revision_document(owner, project_id, assembly_id, revision)
            return file(owner, project_id, assembly_id, subject, "occurrence", "glb", request)
        names, source, pose = leaf
        repo = repository()
        document = model.Document.model_validate(repo.revision(owner, source.project_id, source.revision)["document"])
        with TemporaryDirectory(prefix="vibecatia-occurrence-") as directory:
            assets = document.assets()
            sources = materialize(directory, repo.asset_artifacts(source.project_id, assets) if assets else {})
            output = Path(directory) / "occurrence.glb"
            result = workers().submit(export_part_occurrence, document, sources, pose, "/".join(request.path),
                                      names[-1], details.get("color"), output).result()
            if "error" in result:
                raise HTTPException(422, result["error"])
            return Response(output.read_bytes(), media_type=MEDIA_TYPES["glb"], headers={"X-Vibe-Geometry-Source": "part-occurrence"})

    @api.post("/{assembly_id}/revisions/{revision}/occurrence/advance", status_code=201)
    def advance_occurrence(project_id: UUID, assembly_id: UUID, revision: Revision, request: AdvanceOccurrence,
                           owner: str = Depends(authenticate)):
        return public_revision(assembly_revision_update.advance(repository(), calculate, owner, project_id, assembly_id, revision, request))

    @api.post("/{assembly_id}/revisions/{revision}/context-transform")
    def transform(project_id: UUID, assembly_id: UUID, revision: Revision, request: assembly_context.Pair,
                  owner: str = Depends(authenticate)):
        output = context(owner, project_id, assembly_id, revision)
        try:
            return assembly_context.relative(output, request)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @api.post("/{assembly_id}/preview")
    def preview(project_id: UUID, assembly_id: UUID, request: spec.Candidate, owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        return calculate(owner, project_id, assembly_id, request.document)

    @api.post("/{assembly_id}/preview/mesh")
    def mesh(project_id: UUID, assembly_id: UUID, request: spec.Candidate, owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        return file(owner, project_id, assembly_id, request.document, "preview", "glb")

    @api.post("/{assembly_id}/preview/manufacturing/occurrences")
    def manufacturing_occurrences(project_id: UUID, assembly_id: UUID, request: spec.Candidate,
                                  owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        definitions, _ = load_source_models(repository(), owner, project_id, assembly_id, request.document)
        return assembly_context.catalogue(request.document, definitions, include_outputs=True)

    @api.post("/{assembly_id}/preview/manufacturing/mesh")
    def manufacturing_mesh(project_id: UUID, assembly_id: UUID, request: spec.ManufacturingOccurrence,
                           owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        document = request.document.model_copy(update={"manufacturing_marks": [], "annotation_views": []})
        return file(owner, project_id, assembly_id, document, "manufacturing", "glb", inspection_model.Occurrence(path=request.path))

    @api.post("/{assembly_id}/preview/manufacturing/pick")
    def manufacturing_pick(project_id: UUID, assembly_id: UUID, request: spec.ManufacturingPick,
                           owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        document = request.document.model_copy(update={"manufacturing_marks": [], "annotation_views": []})
        return calculate(owner, project_id, assembly_id, document, pair=request.pick)

    @api.post("/{assembly_id}/preview/drag")
    def drag(project_id: UUID, assembly_id: UUID, request: spec.Drag, owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        return calculate(owner, project_id, assembly_id, request.document, pair=request.drag)

    @api.post("/{assembly_id}/preview/exploded")
    def exploded(project_id: UUID, assembly_id: UUID, request: spec.ExplodedCandidate, owner: str = Depends(authenticate)):
        current(owner, project_id, assembly_id, request.base_revision)
        return file(owner, project_id, assembly_id, request.document, "assembly-exploded", "glb", request.explosion)

    @api.post("/{assembly_id}/revisions", status_code=201)
    def submit(project_id: UUID, assembly_id: UUID, request: spec.Submission, owner: str = Depends(authenticate)):
        return apply(owner, project_id, assembly_id, request)

    @api.post("/{assembly_id}/revisions/{revision}/restore", status_code=201)
    def restore(project_id: UUID, assembly_id: UUID, revision: Revision, request: RestoreDocument,
                owner: str = Depends(authenticate)):
        row = store().revision(owner, project_id, assembly_id, revision)
        configuration = row["configuration"]
        if configuration:
            product_variants.authorize(repository(), owner, project_id, product_variants.Evidence.model_validate(configuration).selection)
        return apply(owner, project_id, assembly_id, spec.Submission(
            document=spec.Assembly.model_validate(row["document"]), **request.model_dump(),
        ), configuration=configuration)

    @api.post("/{assembly_id}/history/{action}", status_code=201)
    def navigate(project_id: UUID, assembly_id: UUID, action: Literal["undo", "redo"], request: RestoreDocument,
                 owner: str = Depends(authenticate)):
        def measure(document):
            return calculate(owner, project_id, assembly_id, spec.Assembly.model_validate(document))["measurements"]

        return public_revision(store().navigate(owner, project_id, assembly_id, request.command_id,
                                                request.base_revision, action, measure))

    @api.get("/{assembly_id}/revisions/{revision}/export/{format}")
    def export(project_id: UUID, assembly_id: UUID, revision: Revision, format: model.Format,
               owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return file(owner, project_id, assembly_id, document, f"assembly-{revision}", format)

    @api.get("/{assembly_id}/revisions/{revision}/schematics/{diagram_id}/export/{format}")
    def export_schematic(project_id: UUID, assembly_id: UUID, revision: Revision, diagram_id: model.Identifier,
                         format: Literal["svg", "json"], owner: str = Depends(authenticate)):
        row = store().revision(owner, project_id, assembly_id, revision)
        document = spec.Assembly.model_validate(row["document"])
        diagram = next((item for item in document.schematics if item.id == diagram_id), None)
        report = row["measurements"].get("schematics", {}).get(diagram_id)
        if diagram is None or report is None:
            raise MissingDocument("此装配修订中没有该连接示意图。")
        load_source_models(repository(), owner, project_id, assembly_id, document)
        headers = {"Content-Disposition": f'attachment; filename="{diagram_id}-r{revision}.{format}"'}
        if format == "json":
            return JSONResponse({"assembly_id": str(assembly_id), "revision": revision,
                                 "diagram": diagram.model_dump(mode="json"), "measurements": report}, headers=headers)
        return Response(schematic.svg(report, revision), media_type="image/svg+xml", headers=headers)

    @api.get("/{assembly_id}/revisions/{revision}/supplier/{release_id}.vibecatia")
    def download_supplier_release(project_id:UUID, assembly_id:UUID, revision:Revision, release_id:model.Identifier,
                                  owner:str=Depends(authenticate)):
        document=revision_document(owner,project_id,assembly_id,revision)
        if not any(r.id==release_id for r in document.supplier_releases):
            raise HTTPException(404,"此修订没有指定的供应商交付清单。")
        with TemporaryDirectory(prefix="vibecatia-outer-package-") as directory:
            path=Path(directory)/"delivery.vibecatia"
            calculate(owner,project_id,assembly_id,document,path,"supplier",
                      SupplierRequest(assembly_id=assembly_id,revision=revision,release=release_id))
            return Response(path.read_bytes(),media_type="application/zip",
                            headers={"Content-Disposition":'attachment; filename="delivery.vibecatia"'})

    @api.get("/{assembly_id}/revisions/{revision}/reach/{study_id}.json")
    def ergonomic_report(project_id: UUID, assembly_id: UUID, revision: Revision, study_id: model.Identifier,
                         owner: str = Depends(authenticate)):
        row = store().revision(owner, project_id, assembly_id, revision)
        document = spec.Assembly.model_validate(row["document"])
        load_source_models(repository(), owner, project_id, assembly_id, document)
        study = next((s for s in document.reach_studies if s.id == study_id), None)
        report = row["measurements"].get("reach_studies", {}).get(study_id)
        if not study or not report:
            raise HTTPException(404, "此装配修订没有相应的人因检查报告。")
        return JSONResponse({"assembly":str(assembly_id), "revision":revision, "study":study.model_dump(mode="json"),
                             "measurements":report},headers={"Content-Disposition":f'attachment; filename="{study_id}-r{revision}.json"'})

    @api.get("/{assembly_id}/revisions/{revision}/scenes/{scene_id}.png")
    def render_scene(project_id: UUID, assembly_id: UUID, revision: Revision, scene_id: model.Identifier,
                     owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        if not any(s.id == scene_id for s in document.render_scenes):
            raise HTTPException(404, "此装配修订没有指定的外观场景。")
        with TemporaryDirectory(prefix="vibecatia-scene-") as directory:
            path = Path(directory) / "scene.png"
            calculate(owner, project_id, assembly_id, document, path, "png",
                      RenderRequest(scene=scene_id, assembly_id=assembly_id, revision=revision))
            return Response(path.read_bytes(), media_type="image/png", headers={
                "Content-Disposition": f'inline; filename="{scene_id}-r{revision}.png"',
            })

    @api.get("/{assembly_id}/revisions/{revision}/harness/{circuit_id}/formboard.dxf")
    def export_formboard(project_id: UUID, assembly_id: UUID, revision: Revision, circuit_id: model.Identifier,
                         owner: str = Depends(authenticate)):
        from .formboard import board_dxf
        row = store().revision(owner, project_id, assembly_id, revision)
        report = (row["measurements"] or {}).get("harness_circuits", {}).get(circuit_id, {}).get("formboard")
        if not report:
            raise HTTPException(404, "此修订没有该回路的钉板。")
        load_source_models(repository(), owner, project_id, assembly_id, spec.Assembly.model_validate(row["document"]))
        if report["status"] == "overlap":
            raise HTTPException(409, "分支在钉板上重叠，请调整朝向后再发放。")
        return Response(board_dxf(report,assembly_id,revision,circuit_id),media_type="image/vnd.dxf",
                        headers={"Content-Disposition":f'attachment; filename="{circuit_id}-r{revision}-formboard.dxf"'})

    @api.post("/{assembly_id}/revisions/{revision}/proximity")
    def proximity(project_id: UUID, assembly_id: UUID, revision: Revision, request: spec.InterferencePair,
                  owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return calculate(owner, project_id, assembly_id, document, pair=request)["proximity"]

    @api.post("/{assembly_id}/revisions/{revision}/contact")
    def contact(project_id: UUID, assembly_id: UUID, revision: Revision, request: spec.ContactRun,
                owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        result = calculate(owner, project_id, assembly_id, document, pair=request)
        return {**result, "assembly_id": assembly_id, "revision": revision, "input": request.model_dump(mode="json")}

    @api.post("/{assembly_id}/revisions/{revision}/section")
    def section(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.Section,
                owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return calculate(owner, project_id, assembly_id, document, pair=request)

    @api.post("/{assembly_id}/revisions/{revision}/motion")
    def motion(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.Motion,
               owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return calculate(owner, project_id, assembly_id, document, pair=request)

    @api.post("/{assembly_id}/revisions/{revision}/motion/mesh")
    def motion_mesh(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.MotionPose,
                    owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return file(owner, project_id, assembly_id, document, "assembly-motion", "glb", request)

    @api.post("/{assembly_id}/revisions/{revision}/mechanism")
    def mechanism(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.Mechanism,
                  owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return calculate(owner, project_id, assembly_id, document, pair=request)

    @api.post("/{assembly_id}/revisions/{revision}/service-paths/check")
    def check_service_path(project_id: UUID, assembly_id: UUID, revision: Revision, request: spec.ServicePath,
                           owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        identifiers = {item.id for item in document.instances}
        if {request.moving, *request.obstacles} - identifiers:
            raise HTTPException(422, "请重新选择该装配修订中的运动件与障碍件。")
        return calculate(owner, project_id, assembly_id, document, pair=request)

    @api.get("/{assembly_id}/revisions/{revision}/service-paths/{identifier}/export/{format}")
    def export_service_path(project_id: UUID, assembly_id: UUID, revision: Revision, identifier: str,
                            format: Literal["step", "glb"], owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        path = next((item for item in document.service_paths if item.id == identifier), None)
        if path is None:
            raise HTTPException(404, "该修订没有指定的拆装轨迹。")
        return file(owner, project_id, assembly_id, document, f"{path.id}-r{revision}-sweep", format, path)

    @api.post("/{assembly_id}/revisions/{revision}/mechanism/mesh")
    def mechanism_mesh(project_id: UUID, assembly_id: UUID, revision: Revision, request: inspection_model.MechanismPose,
                       owner: str = Depends(authenticate)):
        document = revision_document(owner, project_id, assembly_id, revision)
        return file(owner, project_id, assembly_id, document, "assembly-mechanism", "glb", request)

    @api.get("/{assembly_id}/agent/proposals")
    def list_proposals(project_id: UUID, assembly_id: UUID, owner: str = Depends(authenticate)):
        return store().proposals(owner, project_id, assembly_id)

    @api.post("/{assembly_id}/agent/proposals", status_code=201)
    def offer_plan(project_id: UUID, assembly_id: UUID, request: assembly_agent.Request,
                   owner: str = Depends(authenticate)):
        return plan_assembly(project_id, assembly_id, request, owner)

    def plan_assembly(project_id, assembly_id, request, owner, *, conversation=None, gate=nullcontext, required_ids=(),
                      saved_motion=None):
        repository().project(owner, project_id, write=True)
        current(owner, project_id, assembly_id, request.base_revision)
        service = model_service()
        if service is None and saved_motion is None:
            raise HTTPException(503, {"code": "model_unavailable", "message": "尚未配置模型服务。"})
        draft = request.draft
        if draft is None:
            saved = revision_document(owner, project_id, assembly_id, request.base_revision) if request.base_revision else None
            draft = assembly_agent.Draft.model_validate(saved.model_dump()) if saved else assembly_agent.Draft()
        if request.selected_instance and request.selected_instance not in {item.id for item in draft.instances}:
            raise HTTPException(422, "选中组件已不在当前草稿中。")
        planning = {"request": request.prompt, "selected_instance": request.selected_instance,
                    "base_revision": request.base_revision, "draft": draft.model_dump(mode="json"),
                    "published_geometry": published_geometry(repository(), owner, draft.instances),
                    "drivable_mates": available_drives(store(), owner, project_id, draft.instances),
                    "catalog": source_catalogue(repository(), owner, project_id, exclude=assembly_id)}
        if conversation is not None:
            planning["conversation"] = conversation
        if required_ids:
            planning["required_instance_ids"] = required_ids
        if request.base_revision and request.draft is None and conversation is not None:
            entries = context(owner, project_id, assembly_id, request.base_revision)
            planning["occurrences"] = [{"path": list(path), "names": list(names), "part": part.model_dump(mode="json")}
                                       for path, (names, part, _) in entries.items()]
        if request.reply_to:
            previous = store().proposal(owner, project_id, assembly_id, request.reply_to)
            if previous["base_revision"] != request.base_revision or previous["plan"]["action"] != "clarify":
                raise HTTPException(409, "请在当前装配修订重新提出需求。")
            planning["previous_clarification"] = {"request": previous["prompt"], "question": previous["plan"]["message"]}
        for _ in range(2):
            try:
                plan = (assembly_agent.Plan(action="inspect", message="基于当前已保存位姿检查指定行程。", motion=saved_motion)
                        if saved_motion is not None else service.complete(assembly_agent.INSTRUCTIONS, assembly_agent.Plan, planning))
                plan = assembly_agent.saved_path_inspection(draft, plan)
                candidate = assembly_agent.apply(draft, plan)
                resolved = None
                if candidate:
                    if conversation is not None:
                        from .document_exports import part_formats_after_save

                        prompted = part_formats_after_save(conversation.get("assembly_request", request.prompt))
                        if prompted:
                            plan = plan.model_copy(update={"delivery_formats": list(dict.fromkeys([*plan.delivery_formats, *prompted]))})
                        snapshot = conversation.get("focused_assembly") or {}
                        if snapshot.get("id") == str(assembly_id):
                            selected = [{"path": row["path"], "part": row["document"], "geometry": row["reference"]}
                                        for row in snapshot.get("selections", [])
                                        if row.get("kind") in ("face", "edge") and row.get("reference")]
                            def references(mark):
                                return (mark.reference, *getattr(mark, "other_targets", ()))

                            prior = {mark.id: references(mark) for mark in draft.manufacturing_marks}
                            for command in plan.commands:
                                if selected and isinstance(command, assembly_agent.SetDrilling):
                                    previous = next((hole.guide for hole in draft.drilling if hole.id == command.hole.id), None)
                                    if command.hole.guide != previous and command.hole.guide.model_dump(mode="json") not in selected:
                                        raise agent.InvalidPlan("装配孔定位面须绑定到本轮拾取的几何。")
                                if not selected or not isinstance(command, assembly_agent.SetManufacturingMark):
                                    continue
                                mark = command.mark
                                if any(item not in prior.get(mark.id, ()) and item.model_dump(mode="json") not in selected
                                       for item in references(mark)):
                                    raise agent.InvalidPlan("总装标注必须绑定到本轮拾取的精确几何。")
                    missing = set(required_ids) - {item.id for item in candidate.instances}
                    if missing:
                        raise agent.InvalidPlan("请保留请求中明确给出的实例 ID · " + ", ".join(sorted(missing)))
                    resolved = calculate(owner, project_id, assembly_id, candidate)
                elif plan.action == "inspect":
                    if not draft.instances:
                        raise agent.InvalidPlan("检查需要已添加组件的装配。")
                    subject = spec.Assembly.model_validate(draft.model_dump())
                    if plan.mechanism or plan.contact or plan.service_path:
                        if not request.base_revision or (request.draft is not None and subject != revision_document(
                            owner, project_id, assembly_id, request.base_revision
                        )):
                            raise agent.InvalidPlan("机构位姿和接触分析需要已保存的装配。请保存当前草稿后继续检查。")
                    if plan.contact:
                        check = calculate(owner, project_id, assembly_id, subject, pair=plan.contact)
                        summary = {key: check[key] for key in (
                            "gap_mm", "area_mm2", "stiffness_n_mm", "impact_times_s", "sampled_peak_reaction_n",
                        )}
                        last = check["samples"][-1]
                        summary.update({key: last[key] for key in ("moving_surface_c", "stop_surface_c")})
                        resolved = {"contact": {**summary, "input": plan.contact.model_dump(mode="json"),
                                                "revision": request.base_revision}}
                    elif plan.mechanism:
                        check = calculate(owner, project_id, assembly_id, subject, pair=plan.mechanism)
                        resolved = {"mechanism": {**check, "request": plan.mechanism.model_dump(mode="json")}}
                    elif plan.service_path:
                        path = next((item for item in subject.service_paths if item.id == plan.service_path), None)
                        if path is None:
                            raise agent.InvalidPlan("当前装配修订没有这个拆装轨迹。")
                        resolved = {"service_paths": {path.id: calculate(owner, project_id, assembly_id, subject, pair=path)}}
                    else:
                        resolved = calculate(owner, project_id, assembly_id, subject, pair=plan.motion or plan.pair)
                    if plan.motion:
                        resolved = {"motion": resolved}
                        if plan.pair:
                            resolved.update(calculate(owner, project_id, assembly_id, subject, pair=plan.pair))
                elif plan.action == "deliver":
                    if not request.base_revision:
                        raise agent.InvalidPlan("导出前需要保存装配修订。")
                    resolved = {"delivery": {"revision": request.base_revision, "format": plan.format}}
            except agent.ModelUnavailable as error:
                raise HTTPException(503, {"code": "model_unavailable", "message": str(error)}) from error
            except (agent.InvalidPlan, ValueError) as error:
                planning["previous_plan_error"] = str(error)
            except (MissingProject, MissingRevision, MissingDocument, ProjectAccessDenied):
                planning["previous_plan_error"] = ("组件指定的来源或修订不可用。请逐项从 catalog.parts 或 catalog.assemblies "
                                                  "复制准确的 source 对象，保留 kind、对应的 ID 字段和 revision。")
            except HTTPException as error:
                if error.status_code not in (404, 422):
                    raise
                planning["previous_plan_error"] = error.detail
            else:
                trace = plan.model_dump(mode="json")
                if request.reply_to:
                    trace["reply_to"] = str(request.reply_to)
                with gate():
                    return store().propose(owner, project_id, assembly_id, uuid4(), request.base_revision, request.prompt,
                                           request.selected_instance, trace,
                                           candidate.model_dump(mode="json") if candidate else None, resolved)
        raise HTTPException(422, {"code": "planning_failed", "message": "装配方案无法执行。",
                                  "reason": planning["previous_plan_error"]})

    @api.get("/{assembly_id}/agent/proposals/{proposal_id}")
    def get_proposal(project_id: UUID, assembly_id: UUID, proposal_id: UUID, owner: str = Depends(authenticate)):
        return store().proposal(owner, project_id, assembly_id, proposal_id)

    @api.post("/{assembly_id}/agent/proposals/{proposal_id}/apply", status_code=201)
    def confirm(project_id: UUID, assembly_id: UUID, proposal_id: UUID, request: ConfirmProposal,
                owner: str = Depends(authenticate)):
        proposal = store().proposal(owner, project_id, assembly_id, proposal_id)
        if proposal["document"] is None:
            raise HTTPException(422, "该方案没有待提交的修改。")
        submission = spec.Submission(document=spec.Assembly.model_validate(proposal["document"]),
                                     base_revision=proposal["base_revision"], command_id=request.command_id)
        return apply(owner, project_id, assembly_id, submission, proposal_id)

    if planners is not None:
        def revalidate(owner, project_id, identifier, document):
            return calculate(owner, project_id, identifier, spec.Assembly.model_validate(document))["measurements"]

        def candidate_view(owner, project_id, identifier, document):
            return file(owner, project_id, identifier, spec.Assembly.model_validate(document), "preview", "glb")

        planners["assembly"] = plan_assembly, confirm, context, revalidate, candidate_view
        planners["assembly_selection"] = calculate
    return api
