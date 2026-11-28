"""Resolve named product options to immutable CAD assembly occurrences."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, ValidationError, model_validator

from . import assembly_model, change_branches, model, publication_links
from .documents import DocumentStore


class Option(model.Record):
    id: model.Identifier
    name: assembly_model.Name
    sources: dict[model.Identifier, assembly_model.Source] = Field(default_factory=dict, max_length=32)
    remove: list[model.Identifier] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def compatible_changes(self):
        if len(set(self.remove)) != len(self.remove) or self.sources.keys() & set(self.remove):
            raise ValueError("配置选项中的实例替换和移除须互不重复。")
        return self


class Factor(model.Record):
    id: model.Identifier
    name: assembly_model.Name
    options: Annotated[list[Option], Field(min_length=2, max_length=12)]

    @model_validator(mode="after")
    def unique_options(self):
        if len({option.id for option in self.options}) != len(self.options):
            raise ValueError("同组配置选项编号须唯一。")
        return self


class Choice(model.Record):
    group: model.Identifier
    option: model.Identifier


class Rule(model.Record):
    when: Choice
    relation: Literal["requires", "excludes"]
    then: Choice


class ChangeMerge(model.Record):
    scope_id: UUID
    id: UUID


class Selection(model.Record):
    code: model.Identifier
    basis_revision: assembly_model.Revision
    groups: Annotated[list[Factor], Field(min_length=1, max_length=12)]
    rules: Annotated[list[Rule], Field(max_length=48)] = Field(default_factory=list)
    selected: dict[model.Identifier, model.Identifier] = Field(default_factory=dict, max_length=12)
    merge: ChangeMerge | None = None

    @model_validator(mode="after")
    def choice_definitions(self):
        groups = {group.id: {option.id for option in group.options} for group in self.groups}
        if len(groups) != len(self.groups):
            raise ValueError("配置选项组编号须唯一。")
        terms = [term for rule in self.rules for term in (rule.when, rule.then)]
        terms.extend(Choice(group=group, option=option) for group, option in self.selected.items())
        for term in terms:
            if term.option not in groups.get(term.group, ()):
                raise ValueError(f"配置规则引用不存在的选项 {term.group}/{term.option}。")
        if any(rule.when.group == rule.then.group for rule in self.rules):
            raise ValueError("同组已经互斥，请为两组之间定义配置规则。")
        return self


class Candidate(model.Record):
    base_revision: assembly_model.Revision
    selection: Selection


class Submission(Candidate):
    command_id: UUID


class Evidence(model.Record):
    selection: Selection
    resolved: dict[model.Identifier, model.Identifier]
    changed: list[model.Identifier] = Field(default_factory=list)
    removed: list[model.Identifier] = Field(default_factory=list)
    merged_parts: list[assembly_model.PartSource] = Field(default_factory=list)
    merge_branches: list[tuple[UUID, int]] = Field(default_factory=list)


class ConfigurationError(ValueError):
    def __init__(self, message, **context):
        super().__init__(message)
        self.detail = {"message": message, **context}


def resolve(basis, selection):
    options = {group.id: {option.id: option for option in group.options} for group in selection.groups}
    chosen = dict(selection.selected)
    blocked = {group: set() for group in options}
    while True:
        previous = chosen.copy()
        for rule in selection.rules:
            if chosen.get(rule.when.group) != rule.when.option:
                continue
            group, option = rule.then.group, rule.then.option
            if rule.relation == "requires":
                if group in chosen and chosen[group] != option:
                    raise ConfigurationError(f"{rule.when.group}/{rule.when.option} 必须搭配 {group}/{option}。",
                                             group=group, option=option, rule=rule.model_dump(mode="json"))
                chosen[group] = option
            else:
                blocked[group].add(option)
                if chosen.get(group) == option:
                    raise ConfigurationError(f"{rule.when.group}/{rule.when.option} 与 {group}/{option} 互斥。",
                                             group=group, option=option, rule=rule.model_dump(mode="json"))
        for group, choices in options.items():
            viable = set(choices) - blocked[group]
            if not viable or (group in chosen and chosen[group] not in viable):
                raise ConfigurationError(f"配置组 {group} 的可用选项与现有规则冲突。", group=group)
            if group not in chosen and len(viable) == 1:
                chosen[group] = next(iter(viable))
        if previous == chosen:
            break
    missing = [group for group in options if group not in chosen]
    if missing:
        raise ConfigurationError("还需选择这些配置组的选项：" + "、".join(missing), groups=missing)

    known = {item.id for item in basis.instances}
    for group in selection.groups:
        for option in group.options:
            unknown = (option.sources.keys() | set(option.remove)) - known
            if unknown:
                raise ConfigurationError(f"配置选项 {group.id}/{option.id} 含已失效的组件。", group=group.id,
                                         option=option.id, instances=sorted(unknown))
    changes = {}
    removed = set()
    for group, value in chosen.items():
        option = options[group][value]
        for instance, source in option.sources.items():
            if instance in removed or (instance in changes and source != changes[instance]):
                raise ConfigurationError(f"配置规则对组件 {instance} 给出冲突的处理。", instance=instance, group=group)
            changes[instance] = source
        for instance in option.remove:
            if instance in changes:
                raise ConfigurationError(f"配置规则同时移除和替换组件 {instance}。", instance=instance, group=group)
            removed.add(instance)
    payload = basis.model_dump()
    payload["instances"] = [item.model_copy(update={"source": changes.get(item.id, item.source)})
                            for item in basis.instances if item.id not in removed]
    try:
        document = assembly_model.Assembly.model_validate(payload)
    except ValidationError as error:
        raise ConfigurationError("配置改变了仍被装配定义引用的组件，请修订变体基线。",
                                 issues=error.errors(include_input=False, include_context=False, include_url=False)) from error
    evidence = Evidence(selection=selection, resolved=chosen, changed=sorted(changes), removed=sorted(removed))
    return document, evidence


def authorize(repository, actor, project, selection):
    alternatives = {source for group in selection.groups for option in group.options for source in option.sources.values()}
    for source in alternatives:
        if isinstance(source, assembly_model.PartSource):
            repository.revision(actor, source.project_id, source.revision)
        else:
            DocumentStore(repository, "assembly").revision(actor, project, source.assembly_id, source.revision)
    if selection.merge:
        with repository._connect() as connection:
            return change_branches.receipt(repository, connection, actor, selection.merge.scope_id, selection.merge.id)
    return None


def bind_merge(evidence, merge, definitions, read_part):
    if not merge:
        return evidence
    pinned = []
    for item in merge["targets"]:
        target = assembly_model.PartSource(kind="part", project_id=item["project_id"], revision=item["revision"])
        trace = publication_links.trace_part(definitions, target, read_part)
        if not trace.revisions:
            continue
        if trace.revisions != [target.revision]:
            raise ConfigurationError(f"配置中的零件或派生件仍引用 {item['name']} 的修订 {trace.revisions}。合并要求修订 {target.revision}。",
                                     project_id=str(target.project_id), expected_revision=target.revision, trace=trace.model_dump(mode="json"))
        pinned.append(target)
    if not pinned:
        raise ConfigurationError("所选配置未采用合并记录中的任何零件修订。")
    return evidence.model_copy(update={"merged_parts": pinned, "merge_branches": [
        (UUID(branch["id"]), branch["version"]) for branch in merge["selection"]["branches"]]})
