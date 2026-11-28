"""Validate portable package geometry in a disposable process."""

import json
from math import isclose
import sys
from pathlib import Path
from uuid import UUID

from . import assembly_model as assembly, model, publication_links
from .project_package import Package
from .worker import evaluate, evaluate_assembly, evaluate_drawing


def _sources(package, root, visited=()):
    definitions = {}
    count = 0

    def visit(document, parents):
        nonlocal count
        if len(parents) > 8:
            raise ValueError("项目包中的装配层级超过 8 层。")
        for instance in document.instances:
            count += 1
            if count > 256:
                raise ValueError("项目包中的展开装配组件超过 256 个。")
            source = instance.source
            if isinstance(source, assembly.PartSource):
                if source not in definitions:
                    part = package.parts[source.project_id]
                    definitions[source] = (part.name, part.revisions[source.revision])
            else:
                if source.assembly_id in parents:
                    raise ValueError("项目包中的装配引用形成循环。")
                entry = package.assemblies.get(source.assembly_id)
                if entry is None or source.revision not in entry.revisions:
                    raise ValueError("项目包缺少引用的子装配修订。")
                subassembly = entry.revisions[source.revision]
                definitions[source] = (entry.name, subassembly)
                visit(subassembly, (*parents, source.assembly_id))

    visit(root, visited)
    return definitions


def calculate(package: Package, directory: Path):
    assets = {}
    measurements = {"assets": {}, "parts": {}, "assembly": {}, "drawing": {}}

    def report(result):
        if "error" in result:
            reason = result["error"]
            raise ValueError(reason["feature"] + " · " + reason["message"])
        return result["measurements"]

    for project_id, part in package.parts.items():
        for identifier, source in part.sources.items():
            assets[identifier] = directory / source.sha256
            document = model.Document(
                features=[model.AssetImport(kind=source.format + "_import", id="source", asset_id=identifier, name=source.name)],
                outputs=["source"],
            )
            measurements["assets"][str(identifier)] = report(evaluate(document, assets=assets))
    for project_id, part in package.parts.items():
        measurements["parts"][str(project_id)] = {
            str(number): report(evaluate(part_revision, assets=assets))
            for number, part_revision in part.revisions.items()
        }

    def read(identifier, number):
        return package.parts[identifier].revisions[number], measurements["parts"][str(identifier)][str(number)]

    for project_id, part in package.parts.items():
        for document in part.revisions.values():
            expected = dict(publication_links.links(publication_links.bind(project_id, document, read)))
            for feature, link in publication_links.links(document):
                if link.frame is None:
                    raise ValueError(f"{feature} · 发布基准「{link.publication}」缺少坐标系。")
                actual = link.frame.model_dump()
                derived = expected[feature].frame.model_dump()
                if any(not isclose(a, b, rel_tol=1e-10, abs_tol=1e-7)
                       for field in actual for a, b in zip(actual[field], derived[field])):
                    raise ValueError(f"{feature} · 发布基准「{link.publication}」的坐标系与源修订不符。")
    for identifier, entry in package.assemblies.items():
        measurements["assembly"][str(identifier)] = {
            str(number): report(evaluate_assembly(revision, _sources(package, revision, (identifier,)), assets))
            for number, revision in entry.revisions.items()
        }
    for identifier, entry in package.drawings.items():
        summaries = {}
        for number, revision in entry.revisions.items():
            root = assembly.Assembly(instances=[assembly.Instance(id="model", name=revision.title, source=revision.source, fixed=True)])
            summaries[str(number)] = report(evaluate_drawing(revision, root, _sources(package, root), assets))
        measurements["drawing"][str(identifier)] = summaries
    return measurements


def main():
    manifest, summary = map(Path, sys.argv[1:])
    try:
        result = calculate(Package.model_validate_json(manifest.read_bytes()), manifest.parent)
    except (ValueError, RuntimeError) as error:
        result = {"error": str(error)}
    summary.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
