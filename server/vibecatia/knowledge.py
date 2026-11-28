"""Resolve configuration families and evaluate dimensioned design checks."""

from math import isclose
from operator import ge, gt, le, lt

from .parameters import Expression, report, resolve


RELATIONS = {"lt": lt, "le": le, "eq": lambda a, b: isclose(a, b, rel_tol=1e-10, abs_tol=1e-9), "ge": ge, "gt": gt}


class KnowledgeError(ValueError):
    def __init__(self, item, reason):
        super().__init__(str(reason))
        self.item = item


def parameter_sets(document):
    try:
        base = resolve(document.parameters)
    except ValueError as error:
        raise KnowledgeError("parameters", error) from error
    active = base
    for name, overrides in document.configurations.items():
        try:
            resolved = resolve({**document.parameters, **overrides}) if overrides else base
            for key, value in resolved.items():
                if value.dimensions != base[key].dimensions:
                    raise ValueError(f"参数 {key} 的量纲必须与基础配置一致。")
        except ValueError as error:
            raise KnowledgeError("configurations", f"{name} · {error}") from error
        if name == document.active_configuration:
            active = resolved
    return active


def evaluations(checks, values):
    def lookup(name):
        if name not in values:
            raise ValueError(f"未定义参数 {name}。")
        return values[name]

    results = []
    for item in checks:
        try:
            left = Expression.parse(item.left).evaluate(lookup)
            right = Expression.parse(item.right).evaluate(lookup)
            dimensions = report({"left": left, "right": right})
            if left.dimensions != right.dimensions:
                raise ValueError(f"检查两侧必须使用相同量纲。左侧 {item.left} 为 {dimensions['left']['unit']}，"
                                 f"右侧 {item.right} 为 {dimensions['right']['unit']}。")
        except ValueError as error:
            raise KnowledgeError(item.id, error) from error
        passed = RELATIONS[item.relation](left.value, right.value)
        if not passed and item.severity == "error":
            raise KnowledgeError(item.id, f"设计规则不通过 · {item.left} {item.relation} {item.right}")
        results.append({"id": item.id, "passed": passed, "severity": item.severity,
                        **dimensions})
    return results
