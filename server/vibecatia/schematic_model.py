"""Logical line declarations checked against the saved physical assembly."""

from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from . import model


class Terminal(model.Record):
    instance: model.Identifier
    publication: model.PublicationName
    connector: model.PublicationName


class ElectricalTerminal(Terminal):
    pin: model.PortPin


class Line(model.Record):
    id: model.Identifier
    route: model.Identifier
    minimum_bend_mm: Annotated[FiniteFloat, Field(gt=0, le=100000)]
    minimum_clearance_mm: Annotated[FiniteFloat, Field(ge=0, le=10000)]


class PipeLine(Line):
    kind: Literal["pipe"]
    first: Terminal
    second: Terminal
    nominal_mm: Annotated[FiniteFloat, Field(gt=0, le=10000)]
    outside_mm: Annotated[FiniteFloat, Field(gt=0, le=10000)]


class WireLine(Line):
    kind: Literal["wire"]
    first: ElectricalTerminal
    second: ElectricalTerminal
    wire: model.Identifier
    minimum_area_mm2: Annotated[FiniteFloat, Field(gt=0, le=5000)]


class Schematic(model.Record):
    id: model.Identifier
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    lines: Annotated[list[Annotated[PipeLine | WireLine, Field(discriminator="kind")]], Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def unique_lines(self):
        if len({line.id for line in self.lines}) != len(self.lines):
            raise ValueError("同一张连接示意图的线号须各不相同。")
        if len({(line.route, getattr(line, "wire", None)) for line in self.lines}) != len(self.lines):
            raise ValueError("同一管段或线芯只能在连接示意图绑定一次。")
        return self
