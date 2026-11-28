"""Bind part-to-part datum links to server-verified, immutable revision geometry."""

from collections import defaultdict, deque

from . import assembly_model, model
from .repository import MissingProject, MissingRevision


MAX_DEPTH = 16
MAX_VISITS = 256
TYPES = {
    model.LinkedPlane: ("plane", "平面", model.PlaneFrame),
    model.LinkedPoint: ("point", "点", model.PointFrame),
    model.LinkedAxis: ("axis", "轴", model.AxisFrame),
}


class InvalidLink(ValueError):
    def __init__(self, feature, message):
        super().__init__(message)
        self.feature = feature


def links(document):
    for feature in document.features:
        support = getattr(feature, "support", None)
        if isinstance(support, model.LinkedPlane):
            yield feature.id, support
        attached = getattr(feature, "link", None)
        if isinstance(attached, (model.LinkedPoint, model.LinkedAxis)):
            yield feature.id, attached


class PublicationEdge(model.Record):
    consumer: assembly_model.PartSource
    source: assembly_model.PartSource
    feature: model.Identifier
    publication: model.PublicationName


class PartTrace(model.Record):
    target: assembly_model.PartSource
    roots: tuple[assembly_model.PartSource, ...]
    links: tuple[PublicationEdge, ...]

    @property
    def sources(self):
        return set(self.roots) | {edge.source for edge in self.links}

    @property
    def revisions(self):
        return sorted({source.revision for source in self.sources if source.project_id == self.target.project_id})


def trace_part(definitions, target, read_part):
    """Keep only revision edges connecting an assembly part to the selected upstream part."""
    roots = {source for source in definitions if isinstance(source, assembly_model.PartSource)}
    pending = deque(roots)
    seen = roots.copy()
    consumers = defaultdict(list)
    reached = set()
    while pending:
        consumer = pending.popleft()
        if consumer in definitions:
            _, document = definitions[consumer]
        else:
            _, document = read_part(consumer)
        if consumer.project_id == target.project_id:
            reached.add(consumer)
            continue
        for feature, link in links(document):
            source = assembly_model.PartSource(kind="part", project_id=link.project_id, revision=link.revision)
            consumers[source].append(PublicationEdge(consumer=consumer, source=source, feature=feature, publication=link.publication))
            if source not in seen:
                seen.add(source)
                pending.append(source)
    pending = deque(reached)
    edges = []
    while pending:
        for edge in consumers[pending.popleft()]:
            edges.append(edge)
            if edge.consumer not in reached:
                reached.add(edge.consumer)
                pending.append(edge.consumer)

    def order(source):
        return source.project_id, source.revision

    return PartTrace(target=target, roots=tuple(sorted(roots & reached, key=order)),
                     links=tuple(sorted(edges, key=lambda edge: (order(edge.consumer), edge.feature))))


def replace_links(document, replacements):
    if not replacements:
        return document
    def replace(feature):
        reference = replacements.get(feature.id)
        if reference is None:
            return feature
        key = "support" if isinstance(reference, model.LinkedPlane) else "link"
        return feature.model_copy(update={key: reference})

    return document.model_copy(update={"features": [replace(feature) for feature in document.features]})


def reference_frame(measurements, reference, feature):
    kind, label, frame_type = TYPES[type(reference)]
    entry = measurements.get("publications", {}).get(reference.publication)
    if entry is None or entry["kind"] != kind:
        raise InvalidLink(feature, f"源修订缺少发布{label}「{reference.publication}」，请选择可用的发布{label}。")
    return frame_type.model_validate({key: entry[key] for key in frame_type.model_fields})


def bind(project_id, document, read_revision):
    """Resolve the revision graph, using the same reader for API requests and package checks."""
    revisions = {}
    visits = 0

    def visit(reference, ancestors, feature):
        nonlocal visits
        visits += 1
        if reference.project_id in ancestors:
            raise InvalidLink(feature, f"发布基准「{reference.publication}」形成循环零件引用。")
        if len(ancestors) > MAX_DEPTH or visits > MAX_VISITS:
            raise InvalidLink(feature, "发布基准依赖超过可解析的深度或数量。")
        key = reference.project_id, reference.revision
        if key not in revisions:
            try:
                revisions[key] = read_revision(*key)
            except (MissingProject, MissingRevision) as error:
                raise InvalidLink(feature, f"发布基准「{reference.publication}」的源修订不可读取。") from error
        upstream, report = revisions[key]
        for _, parent in links(upstream):
            visit(parent, (*ancestors, reference.project_id), feature)
        return reference_frame(report, reference, feature)

    replacements = {feature: reference.model_copy(update={"frame": visit(reference, (project_id,), feature)})
                    for feature, reference in links(document)}
    return replace_links(document, replacements)


def impact(project_id, edges):
    by_source = defaultdict(list)
    for item in edges:
        source = item["source"]
        key = (source, None if source == project_id else item["source_revision"])
        by_source[key].append(item)
    pending = deque([((project_id, None), 1)])
    seen = {(project_id, None)}
    result = []
    while pending:
        source, depth = pending.popleft()
        for edge in by_source[source]:
            if edge["id"] == project_id:
                continue
            if edge["active"]:
                result.append({key: value for key, value in {**edge, "depth": depth}.items() if key != "active"})
            target = edge["id"], edge["revision"]
            if target not in seen:
                pending.append((target, depth + 1))
                seen.add(target)
    return result


def status(document, read_project, read_revision):
    projects, revisions = {}, {}

    def read(reference, number):
        key = reference.project_id, number
        if key not in revisions:
            revisions[key] = read_revision(*key)["measurements"]
        return revisions[key]

    output = []
    for feature, link in links(document):
        entry = {"feature": feature, "kind": TYPES[type(link)][0], "project_id": link.project_id, "publication": link.publication,
                 "revision": link.revision}
        try:
            if link.project_id not in projects:
                projects[link.project_id] = read_project(link.project_id)
            source = projects[link.project_id]
            latest = source["current_revision"]
            entry.update(name=source["name"], latest_revision=latest)
            reference_frame(read(link, link.revision), link, feature)
        except (MissingProject, MissingRevision, InvalidLink):
            output.append({**entry, "state": "missing"})
            continue
        if latest <= link.revision:
            output.append({**entry, "state": "pinned"})
            continue
        try:
            reference_frame(read(link, latest), link, feature)
        except (MissingRevision, InvalidLink):
            output.append({**entry, "state": "repair"})
        else:
            output.append({**entry, "state": "update"})
    return output
