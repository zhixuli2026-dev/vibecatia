"""Isolated entry point for one static solve."""

import json
import sys
from pathlib import Path

from .analysis_model import ShellDynamics, StaticAnalysis
from .artifacts import source_paths
from .model import Document


def main():
    source, destination = map(Path, sys.argv[1:])
    request = json.loads(source.read_bytes())
    document = Document.model_validate(request["document"])
    definition = request["analysis"]["analysis"]
    if definition.get("kind") == "shell_frequency":
        from .shell_dynamics import evaluate
        spec = ShellDynamics.model_validate(definition)
    else:
        from .static_analysis import evaluate
        spec = StaticAnalysis.model_validate(definition)
    result = evaluate(spec, document, source_paths(source.parent, document.assets()), temporary_root=source.parent)
    result["input"] = request["analysis"]
    destination.write_text(json.dumps(result, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
