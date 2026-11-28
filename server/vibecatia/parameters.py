"""Evaluate named engineering quantities with a restricted arithmetic grammar."""

import ast
import math
import re
from dataclasses import dataclass


SCALAR = (0, 0)
LENGTH = (1, 0)
ANGLE = (0, 1)
PARAMETER_TOKEN = re.compile(r"\[([A-Za-z][A-Za-z0-9_-]{0,63})\]")


def referenced_names(value):
    if isinstance(value, dict):
        if set(value) == {"parameter"}:
            yield value["parameter"]
        else:
            for nested in value.values():
                yield from referenced_names(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from referenced_names(nested)


@dataclass(frozen=True)
class Quantity:
    value: float
    dimensions: tuple[int, int] = SCALAR

    def __post_init__(self):
        if not math.isfinite(self.value):
            raise ValueError("参数计算结果超出有效范围。")

    def scaled(self, factor: float):
        return Quantity(self.value * factor, self.dimensions)


UNITS = {
    "mm": Quantity(1, LENGTH), "cm": Quantity(10, LENGTH), "m": Quantity(1000, LENGTH),
    "inch": Quantity(25.4, LENGTH), "deg": Quantity(1, ANGLE),
    "rad": Quantity(180 / math.pi, ANGLE), "scalar": Quantity(1),
}


@dataclass(frozen=True)
class Expression:
    body: ast.expr
    references: dict[str, str]

    @classmethod
    def parse(cls, formula: str):
        bracketed = {}

        def replace(match):
            alias = f"__parameter_{len(bracketed)}"
            bracketed[alias] = match[1]
            return alias

        try:
            body = ast.parse(PARAMETER_TOKEN.sub(replace, formula), mode="eval").body
        except SyntaxError as error:
            raise ValueError("公式语法错误。请检查括号、参数名称和运算符。") from error
        names = {node.id for node in ast.walk(body) if isinstance(node, ast.Name)}
        references = {name: bracketed.get(name, name) for name in names if name not in UNITS}
        return cls(body, references)

    def evaluate(self, lookup):
        def visit(node):
            if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
                return Quantity(float(node.value))
            if isinstance(node, ast.Name):
                if node.id in UNITS:
                    return UNITS[node.id]
                return lookup(self.references[node.id])
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return visit(node.operand).scaled(-1 if isinstance(node.op, ast.USub) else 1)
            if isinstance(node, ast.BinOp):
                return calculate(node.op, visit(node.left), visit(node.right))
            raise ValueError("公式仅支持数值、单元、参数引用和四则运算。")

        return visit(self.body)


def calculate(operator, left: Quantity, right: Quantity) -> Quantity:
    if isinstance(operator, (ast.Add, ast.Sub)):
        if left.dimensions != right.dimensions:
            raise ValueError("加减两侧必须使用相同量纲。")
        sign = 1 if isinstance(operator, ast.Add) else -1
        return Quantity(left.value + sign * right.value, left.dimensions)
    if isinstance(operator, ast.Mult):
        dimensions = (left.dimensions[0] + right.dimensions[0], left.dimensions[1] + right.dimensions[1])
        return Quantity(left.value * right.value, dimensions)
    if isinstance(operator, ast.Div):
        if right.value == 0:
            raise ValueError("公式不能除以零。")
        dimensions = (left.dimensions[0] - right.dimensions[0], left.dimensions[1] - right.dimensions[1])
        return Quantity(left.value / right.value, dimensions)
    raise ValueError("公式仅支持加、减、乘、除。")


def resolve(parameters) -> dict[str, Quantity]:
    from .model import FormulaValue, UnitValue

    results = {}
    visiting = []

    def lookup(name: str) -> Quantity:
        if name in results:
            return results[name]
        if name in visiting:
            cycle = " → ".join([*visiting[visiting.index(name):], name])
            raise ValueError(f"参数依赖形成循环 · {cycle}")
        if name not in parameters:
            raise ValueError(f"未定义参数 {name}。")
        if len(visiting) >= 64:
            raise ValueError("参数依赖超过 64 层。")

        visiting.append(name)
        value = parameters[name]
        try:
            if isinstance(value, UnitValue):
                quantity = UNITS[value.unit].scaled(value.value)
            elif isinstance(value, FormulaValue):
                quantity = Expression.parse(value.expression).evaluate(lookup)
            else:
                quantity = Quantity(value)
        except ValueError as error:
            raise ValueError(f"{name} · {error}") from error
        finally:
            visiting.pop()
        results[name] = quantity
        return quantity

    for name in parameters:
        lookup(name)
    return results


def report(values: dict[str, Quantity]) -> dict:
    def unit(dimensions):
        items = [name if exponent == 1 else f"{name}^{exponent}"
                 for name, exponent in zip(("mm", "deg"), dimensions) if exponent]
        return "·".join(items) or "scalar"

    return {name: {"value": quantity.value, "unit": unit(quantity.dimensions)} for name, quantity in values.items()}
