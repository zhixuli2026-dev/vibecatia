"""Execute one validated export in an isolated process."""

from argparse import ArgumentParser
from pathlib import Path
from typing import get_args

from .model import Document, Format
from .artifacts import source_paths
from .worker import evaluate


def main():
    parser = ArgumentParser()
    parser.add_argument("document", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("format", choices=get_args(Format))
    args = parser.parse_args()
    document = Document.model_validate_json(args.document.read_bytes())
    result = evaluate(document, args.destination, args.format, source_paths(args.document.parent, document.assets()))
    return 1 if "error" in result else 0


if __name__ == "__main__":
    raise SystemExit(main())
