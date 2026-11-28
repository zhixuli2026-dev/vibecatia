"""Resolve occurrence-specific working geometry while retaining authored source identities."""

from collections import Counter
from dataclasses import dataclass, field
from uuid import uuid5

from . import assembly_model as spec


@dataclass
class WorkingAssembly:
    document: spec.Assembly
    definitions: dict
    origins: dict = field(default_factory=dict)
    driven_paths: dict = field(default_factory=dict)
    subassembly_bom: list = field(default_factory=list)
    drilling: dict = field(default_factory=dict)
    external_drives: dict = field(default_factory=dict)

    def quantities(self, counts):
        result = Counter()
        for source, count in counts.items():
            result[self.origins.get(source, source)] += count
        return result


def _driven_mates(document, settings, path):
    values = settings.copy()
    mates = []
    for mate in document.mates:
        if mate.id in values:
            value = values.pop(mate.id)
            if isinstance(mate, spec.PlaneMate):
                mate = mate.model_copy(update={"gap": value})
            elif isinstance(mate, spec.AngleMate) and 0 <= value <= 180:
                mate = mate.model_copy(update={"angle": value})
            else:
                raise ValueError(f"{'/'.join(path)} 的 {mate.id} 需要可驱动的距离或有效角度。")
        mates.append(mate)
    if values:
        raise ValueError(f"{'/'.join(path)} 的来源缺少配合 {', '.join(values)}，请重新绑定。")
    return document.model_copy(update={"mates": mates})


def variant_source(source, document):
    return source.model_copy(update={"assembly_id": uuid5(source.assembly_id, document.model_dump_json())})


def materialize(root, definitions, assets):
    from . import assembly_drilling
    from . import assembly_external_drives

    work = WorkingAssembly(root, definitions)
    sources = (doc for _, doc in definitions.values() if isinstance(doc, spec.Assembly))
    if not any(doc.drilling or any(i.mate_drives for i in doc.instances) for doc in (root, *sources)):
        return work
    work.definitions = dict(definitions)
    quantities = Counter()

    def visit(document, path):
        instances = []
        bindings = []
        for item in document.instances:
            source = item.source
            if isinstance(source, spec.AssemblySource):
                quantities[source] += 1
                title, original = definitions[source]
                chain = (*path, item.id)
                numeric = {}
                for name, drive in item.mate_drives.items():
                    if isinstance(drive, spec.ExternalPlaneDrive):
                        bindings.append((item.id, name, drive))
                    else:
                        numeric[name] = drive
                child = _driven_mates(original, numeric, chain) if numeric else original
                resolved = visit(child, chain)
                if resolved != original:
                    key = variant_source(source, resolved)
                    work.definitions[key] = title, resolved
                    item = item.model_copy(update={"source": key, "mate_drives": {}})
            instances.append(item)
        resolved = document.model_copy(update={"instances": instances})
        if bindings:
            resolved = assembly_external_drives.apply(resolved, work.definitions, assets, bindings, path, work.external_drives)
        if resolved.drilling:
            resolved = assembly_drilling.apply(resolved, work.definitions, assets, work.origins, work.drilling, path)
        return resolved

    def positions(document, authored, path):
        for item, original in zip(document.instances, authored.instances):
            if isinstance(item.source, spec.AssemblySource):
                chain = (*path, item.id)
                if item.source != original.source or original.mate_drives:
                    work.driven_paths["/".join(chain)] = item.source
                positions(work.definitions[item.source][1], definitions[original.source][1], chain)

    work.document = visit(root, ())
    positions(work.document, root, ())
    work.subassembly_bom = [{"assembly_id": str(source.assembly_id), "revision": source.revision,
                             "name": definitions[source][0], "quantity": count} for source, count in quantities.items()]
    return work
