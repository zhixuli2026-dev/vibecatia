"""Instantiate an editable feature subtree with explicit parameter and plane bindings."""

import re
from hashlib import sha256
from typing import Annotated
from uuid import UUID

from pydantic import Field, FiniteFloat

from . import agent, knowledge, model
from .parameters import Expression, UNITS, referenced_names


REFERENCE_KEYS = {"source", "sketch", "body", "base", "tool", "first", "second", "curve", "target", "path", "surface"}
REFERENCE_LISTS = {"sections", "surfaces"}
FORMULA_NAMES = re.compile(r"\[([A-Za-z][A-Za-z0-9_-]{0,63})\]|\b([A-Za-z][A-Za-z0-9_]*)\b")


class Instantiate(model.Record):
    base_revision: Annotated[int, Field(ge=0)]
    template_project_id: UUID
    template_revision: Annotated[int, Field(ge=1)]
    template: model.Identifier
    prefix: model.Identifier
    draft: agent.Draft
    parameters: dict[model.Identifier, model.Parameter | FiniteFloat | model.UnitValue] = Field(default_factory=dict)
    planes: dict[model.Identifier, model.PlaneSupport] = Field(default_factory=dict)


def _identifier(prefix, name):
    value = f"{prefix}-{name}"
    return value if len(value) <= 64 else value[:55] + "-" + sha256(value.encode()).hexdigest()[:8]


def _definitions(names, values, bindings):
    required = set()
    pending = list(names)
    while pending:
        name = pending.pop()
        if name in required:
            continue
        if name not in values:
            raise ValueError(f"模板参数 {name} 未定义。")
        required.add(name)
        if name not in bindings and isinstance(values[name], model.FormulaValue):
            pending.extend(Expression.parse(values[name].expression).references.values())
    return required


def _renamed_formula(value, parameters):
    def replace(match):
        bracket, bare = match.groups()
        key = bracket if bracket is not None else bare
        if (bracket is None and key in UNITS) or key not in parameters:
            return match[0]
        return f"[{parameters[key]}]"

    return model.FormulaValue(expression=FORMULA_NAMES.sub(replace, value.expression))


def _rewrite(value, features, parameters):
    if isinstance(value, list):
        return [_rewrite(item, features, parameters) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == "parameter" and isinstance(item, str):
            result[key] = parameters[item]
        elif key in REFERENCE_KEYS and isinstance(item, str):
            result[key] = features.get(item, item)
        elif key in REFERENCE_LISTS and isinstance(item, list):
            result[key] = [features[name] for name in item]
        else:
            result[key] = _rewrite(item, features, parameters)
    return result


def instantiate(source, request):
    template = source.templates.get(request.template)
    if template is None:
        raise ValueError("该修订缺少所选模板。")
    if not request.parameters.keys() <= template.parameters.keys() or not request.planes.keys() <= template.planes.keys():
        raise ValueError("存在模板未声明的输入。")
    features = model.feature_closure(source.features, template.outputs)
    rows = [feature.model_dump(mode="json") for feature in features]
    selected = {name for row in rows for name in referenced_names(row)}
    source_values = source.effective_parameters()
    declared = _definitions(selected, source_values, {})
    if not set(template.parameters.values()) <= declared:
        raise ValueError("模板的参数输入须参与所选特征。")
    params = {template.parameters[name]: binding for name, binding in request.parameters.items()}
    planes = {template.planes[name]: value for name, value in request.planes.items()}
    needed = _definitions(selected, source_values, params)
    feature_names = {item.id: _identifier(request.prefix, item.id) for item in features}
    parameter_names = {name: _identifier(request.prefix, name) for name in sorted(needed)}
    draft = request.draft
    if set(feature_names.values()) & {feature.id for feature in draft.features} or set(parameter_names.values()) & draft.parameters.keys():
        raise ValueError("模板前缀对应的特征或参数已存在。请更改前缀。")
    parameters = dict(draft.parameters)
    for name, identifier in parameter_names.items():
        bound = params.get(name)
        if isinstance(bound, model.Parameter):
            if bound.parameter not in draft.parameters:
                raise ValueError(f"未定义目标参数 {bound.parameter}。")
            parameters[identifier] = model.FormulaValue(expression=f"[{bound.parameter}]")
        elif bound is not None:
            parameters[identifier] = bound
        else:
            definition = source_values[name]
            parameters[identifier] = _renamed_formula(definition, parameter_names) if isinstance(definition, model.FormulaValue) else definition
    added = []
    for row in rows:
        original = row["id"]
        feature = _rewrite(row, feature_names, parameter_names)
        feature["id"] = feature_names[original]
        if original in planes:
            feature["support"] = planes[original].model_dump(mode="json")
            if feature["kind"] == "datum_plane":
                feature.pop("through", None)
        added.append(feature)
    state = draft.model_dump(mode="json")
    state.update(parameters=parameters, features=[*state["features"], *added], outputs=[
        *draft.outputs, *(feature_names[name] for name in template.outputs),
    ], suppressed=[*draft.suppressed, *(feature_names[name] for name in source.suppressed if name in feature_names)])
    document = model.Document.model_validate(state)
    before, after = knowledge.parameter_sets(source), knowledge.parameter_sets(document)
    for name in params.keys() & parameter_names.keys():
        if before[name].dimensions != after[parameter_names[name]].dimensions:
            raise ValueError(f"模板输入 {name} 的量纲与原定义不一致。")
    return document
