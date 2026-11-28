"""Bundle a fixed assembly and drawing with a checksummed delivery manifest."""

import json
from hashlib import file_digest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


def write(contents, destination, render):
    folder = destination.parent
    record = contents["release"]
    assembly = folder / "assembly.step"
    result = render({**contents["assembly"], "delivery": "step"}, assembly)
    if "error" in result:
        return result
    drawings = [folder / "drawing.pdf", folder / "drawing.dxf"]
    for path in drawings:
        chart = render({**contents["drawing"], "delivery": path.suffix[1:]}, path)
        if "error" in chart:
            return chart

    material = folder / "bom.json"
    rows = result["measurements"]["bom"]
    material.write_text(json.dumps({"assembly": record["assembly"],
                                    "rows": [{"item": index, **row} for index, row in enumerate(rows, 1)]},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    files = {}
    with ZipFile(destination, "w", compression=ZIP_DEFLATED) as archive:
        for path in [assembly, *drawings, material, folder / "project.vibecatia"]:
            with path.open("rb") as stream:
                files[path.name] = {"sha256": file_digest(stream, "sha256").hexdigest(), "size": path.stat().st_size}
            archive.write(path, path.name, compress_type=ZIP_STORED if path.suffix == ".vibecatia" else ZIP_DEFLATED)
        archive.writestr("manifest.json", json.dumps({"format": "vibecatia-delivery-1", **record, "files": files},
                                                     ensure_ascii=False, indent=2))
    return {"measurements": {"files": len(files)}}
