"""Isolated subprocess for part, assembly and drawing preview artifacts."""

import json
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import TypeAdapter

from . import assembly_model, model, preview_model as spec
from .artifacts import source_paths
from .worker import evaluate, evaluate_assembly, evaluate_drawing


source_schema = TypeAdapter(assembly_model.Source)


def render(contents, destination):
    candidate = spec.candidate_schema.validate_python(contents["preview"])
    delivery = contents.get("delivery")
    if candidate.kind == "part":
        assets = source_paths(destination.parent, candidate.document.assets())
        if "sheet_forming" in contents:
            from .document_exports import SheetFormingDelivery
            from .geometry import GeometryError
            from .sheet_forming import evaluate as solve_forming

            request = SheetFormingDelivery.model_validate(contents["sheet_forming"])
            flat = destination.with_name("blank.dxf")
            try:
                result = solve_forming(request.study, candidate.document, assets, flat)
            except GeometryError as error:
                return {"error": error.as_detail()}
            report = {**result, "project_id": str(request.document_id), "revision": request.revision,
                      "input": request.study.model_dump(mode="json")}
            with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
                archive.write(flat, "blank.dxf")
                archive.writestr("forming.json", json.dumps(report, ensure_ascii=False, allow_nan=False))
            result = {}
        else:
            result = evaluate(candidate.document, destination, "glb", assets)
    else:
        definitions = {}
        identifiers = set()
        for data, name, raw in contents["definitions"]:
            reference = source_schema.validate_python(data)
            if isinstance(reference, assembly_model.PartSource):
                document = model.Document.model_validate(raw)
                identifiers.update(document.assets())
            else:
                document = assembly_model.Assembly.model_validate(raw)
            definitions[reference] = name, document
        assets = source_paths(destination.parent, identifiers)
        if candidate.kind == "assembly":
            if "contact_fe" in contents:
                from .document_exports import ContactDelivery

                request = ContactDelivery.model_validate(contents["contact_fe"])
                result = evaluate_assembly(candidate.document, definitions, assets, inspection=request.study)
                if "error" not in result:
                    report = {**result, "assembly_id": str(request.document_id), "revision": request.revision,
                              "input": request.study.model_dump(mode="json")}
                    destination.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")), encoding="utf-8")
                    result = {}
            else:
                result = evaluate_assembly(candidate.document, definitions, assets, destination, delivery or "glb")
        else:
            result = evaluate_drawing(candidate.document, spec.drawing_root(candidate.document), definitions, assets,
                                      destination if delivery else None, delivery)
            if not delivery and "sheet" in result:
                destination.write_text(json.dumps(result.pop("sheet"), ensure_ascii=False), encoding="utf-8")
            elif delivery:
                result.pop("sheet", None)
    return result


def write_preview(source, destination):
    contents = json.loads(source.read_bytes())
    if "release" in contents:
        from .release_file import write

        result = write(contents, destination, render)
    else:
        result = render(contents, destination)
    destination.with_name("preview-report.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    write_preview(Path(sys.argv[1]), Path(sys.argv[2]))
