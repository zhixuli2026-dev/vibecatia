"""Revision-bound sheet stretch forming inputs."""

from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from .model import Identifier, Record


Dimension = Annotated[FiniteFloat, Field(gt=0, le=10000)]


class RolledSheet(Record):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    rolling_direction: Literal["X", "Y"]
    young_mpa: Annotated[FiniteFloat, Field(gt=0, le=2e6)]
    poisson: Annotated[FiniteFloat, Field(ge=0, lt=0.49)]
    yield_mpa: Annotated[FiniteFloat, Field(gt=0, le=10000)]
    hardening_mpa: Annotated[FiniteFloat, Field(ge=0, le=100000)]
    plastic_strain_ratios: tuple[
        Annotated[FiniteFloat, Field(ge=0.05, le=10)],
        Annotated[FiniteFloat, Field(ge=0.05, le=10)],
        Annotated[FiniteFloat, Field(ge=0.05, le=10)],
    ]
    forming_limit: Annotated[list[tuple[Annotated[FiniteFloat, Field(ge=-0.9, le=0.9)],
                                       Annotated[FiniteFloat, Field(gt=0, le=1.5)]]], Field(min_length=3, max_length=12)]

    @model_validator(mode="after")
    def material_valid(self):
        if self.yield_mpa >= self.young_mpa or self.hardening_mpa >= self.young_mpa:
            raise ValueError("Yield and hardening must be below the elastic modulus")
        limits = [sample[0] for sample in self.forming_limit]
        if limits != sorted(set(limits)) or not limits[0] < 0 < limits[-1]:
            raise ValueError("Forming-limit points must have increasing minor strain and span zero")
        return self


class StretchTool(Record):
    punch_width_mm: Dimension
    punch_radius_mm: Dimension
    die_opening_mm: Dimension
    die_radius_mm: Dimension
    stroke_mm: Dimension
    clamp_length_mm: Dimension
    friction: Annotated[FiniteFloat, Field(ge=0, le=0.8)] = 0.08

    @model_validator(mode="after")
    def tool_clearance(self):
        if 2 * self.punch_radius_mm >= self.punch_width_mm or self.punch_width_mm >= self.die_opening_mm:
            raise ValueError("Use a punch with a flat bottom and room to enter the die opening")
        return self


class SheetFormingStudy(Record):
    blank: Identifier
    material: RolledSheet
    tool: StretchTool
    in_plane_size_mm: Dimension = 0.75
    through_thickness_elements: Annotated[int, Field(ge=3, le=8)] = 4
