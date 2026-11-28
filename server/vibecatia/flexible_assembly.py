"""Resolve parent-owned mate values into occurrence-specific assembly definitions."""

import json
from collections import Counter
from uuid import uuid5

from . import assembly_model as spec


def materialize(root, definitions):
    """Keep authoring sources intact and give STEP, PMI and the solver identical working definitions."""
    if not any(item.mate_drives for doc in (root, *(doc for _, doc in definitions.values() if isinstance(doc, spec.Assembly)))
               for item in doc.instances):
        return root, definitions, {}, []
    effective = dict(definitions)
    driven_paths = {}
    quantities = Counter()

    def visit(document, path):
        instances = []
        for item in document.instances:
            source = item.source
            if isinstance(source, spec.AssemblySource):
                quantities[source] += 1
                title, original = definitions[source]
                chain = (*path, item.id)
                resolved = visit(original, chain)
                if item.mate_drives:
                    drives = item.mate_drives.copy()
                    mates = []
                    for mate in resolved.mates:
                        if mate.id in drives:
                            value = drives.pop(mate.id)
                            if isinstance(mate, spec.PlaneMate):
                                mate = mate.model_copy(update={"gap": value})
                            elif isinstance(mate, spec.AngleMate) and 0 <= value <= 180:
                                mate = mate.model_copy(update={"angle": value})
                            else:
                                raise ValueError(f"{'/'.join(chain)} 的 {mate.id} 需要可驱动的距离或有效角度。")
                        mates.append(mate)
                    if drives:
                        raise ValueError(f"{'/'.join(chain)} 的来源缺少配合 {', '.join(drives)}，请重新绑定。")
                    resolved = resolved.model_copy(update={"mates": mates})
                    key = json.dumps([source.revision, item.mate_drives], sort_keys=True, separators=(",", ":"))
                    source = source.model_copy(update={"assembly_id": uuid5(source.assembly_id, key)})
                    driven_paths["/".join(chain)] = source
                effective[source] = (title, resolved)
                item = item.model_copy(update={"source": source, "mate_drives": {}})
            instances.append(item)
        return document.model_copy(update={"instances": instances})

    document = visit(root, ())
    bom = [{"assembly_id": str(source.assembly_id), "revision": source.revision, "name": definitions[source][0],
            "quantity": count} for source, count in quantities.items()]
    return document, effective, driven_paths, bom
