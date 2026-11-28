"""Validate uploaded geometry in a short-lived CAD process."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from . import model
from .worker import evaluate


MAX_SOURCE_BYTES = 25 * 1024 * 1024
EXTENSIONS = {"step": (".step", ".stp"), "iges": (".iges", ".igs"), "dxf": (".dxf",), "xyz": (".xyz",)}


def check_source(path: Path, format: model.SourceFormat):
    if format == "step":
        check_step_header(path)
    report = path.with_suffix(".json")
    try:
        process = subprocess.run(
            [sys.executable, "-m", "vibecatia.source_import", str(path), str(report), format],
            cwd=Path(__file__).resolve().parent.parent,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{format.upper()} 文件的几何检查超时。") from error
    if process.returncode != 0 or not report.is_file():
        raise ValueError(f"{format.upper()} 文件无法解析为有效几何。")
    result = json.loads(report.read_bytes())
    if "error" in result:
        raise ValueError(result["error"]["message"])
    return result["measurements"]


def check_step_header(path: Path):
    with path.open("rb") as file:
        header = file.read(4096).lstrip(b"\xef\xbb\xbf \t\r\n")
    if not header.startswith(b"ISO-10303-21;"):
        raise ValueError("文件缺少有效的 STEP 文件头。")


def main():
    identifier = UUID(int=0)
    source = Path(sys.argv[1])
    document = model.Document(
        features=[model.AssetImport(kind=sys.argv[3] + "_import", id="imported", asset_id=identifier, name=source.name)],
        outputs=["imported"],
    )
    result = evaluate(document, assets={identifier: source})
    Path(sys.argv[2]).write_text(json.dumps(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
