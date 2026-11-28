"""Persistent inputs for small-deformation, linear static analysis."""

from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from .model import FaceSide, Identifier, PlanarFaceReference, Record


AnalysisFace = FaceSide | PlanarFaceReference
Displacement = Annotated[FiniteFloat, Field(ge=-100000, le=100000)]


class Material(Record):
    young_modulus_mpa: Annotated[FiniteFloat, Field(gt=0, le=1e7)] = 210000
    poisson_ratio: Annotated[FiniteFloat, Field(gt=-1, lt=0.499)] = 0.3
    density_kg_m3: Annotated[FiniteFloat, Field(gt=0, le=100000)] | None = 7850


class Force(Record):
    kind: Literal["force"]
    side: AnalysisFace
    newtons: tuple[FiniteFloat, FiniteFloat, FiniteFloat]

    @model_validator(mode="after")
    def check_force(self):
        if not any(self.newtons) or max(map(abs, self.newtons)) > 1e9:
            raise ValueError("Specify a nonzero force with each component at most 1 GN")
        return self


class Pressure(Record):
    kind: Literal["pressure"]
    side: AnalysisFace
    mpa: Annotated[FiniteFloat, Field(gt=0, le=1e5)]


Load = Annotated[Force | Pressure, Field(discriminator="kind")]


class Restraint(Record):
    face: AnalysisFace
    displacement_mm: tuple[Displacement | None, Displacement | None, Displacement | None]

    @model_validator(mode="after")
    def check_components(self):
        if all(value is None for value in self.displacement_mm):
            raise ValueError("Constrain at least one displacement component")
        return self


class StaticAnalysis(Record):
    part_revision: Annotated[int, Field(ge=1)]
    body: Identifier
    material: Material = Field(default_factory=Material)
    mesh_size_mm: Annotated[FiniteFloat, Field(ge=0.01, le=10000)]
    fixed: Annotated[list[AnalysisFace], Field(max_length=12)]
    loads: Annotated[list[Load], Field(max_length=12)]
    restraints: Annotated[list[Restraint], Field(max_length=18, exclude_if=lambda items: not items)] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_faces(self):
        if len(set(self.fixed)) != len(self.fixed):
            raise ValueError("Each fixed face must be unique")
        if set(self.fixed).intersection(load.side for load in self.loads):
            raise ValueError("Place loads on faces that are not fixed")
        if not self.fixed and not self.restraints:
            raise ValueError("Specify analysis supports")
        if not self.loads and not any(any(item.displacement_mm) for item in self.restraints):
            raise ValueError("Specify at least one load or nonzero prescribed displacement")
        for face in [*self.fixed, *(load.side for load in self.loads), *(item.face for item in self.restraints)]:
            if isinstance(face, PlanarFaceReference) and face.source != self.body:
                raise ValueError("Analysis faces must refer to the selected solid output")
        return self


class ShellDynamics(Record):
    kind: Literal["shell_frequency"]
    part_revision: Annotated[int, Field(ge=1)]
    body: Identifier
    root: AnalysisFace
    skin: AnalysisFace
    material: Material = Field(default_factory=Material)
    mesh_size_mm: Annotated[FiniteFloat, Field(ge=0.05, le=10000)]
    damping_ratio: Annotated[FiniteFloat, Field(gt=0, le=0.3)] = 0.02
    force_n: Annotated[FiniteFloat, Field(gt=0, le=1e6)] = 1
    start_hz: Annotated[FiniteFloat, Field(gt=0, le=1e7)] = 10
    end_hz: Annotated[FiniteFloat, Field(gt=0, le=1e7)] = 1000
    samples: Annotated[int, Field(ge=8, le=1000)] = 160
    modes: Annotated[int, Field(ge=4, le=24)] = 8

    @model_validator(mode="after")
    def check_plate(self):
        if not self.material.density_kg_m3 or self.root == self.skin or self.start_hz >= self.end_hz:
            raise ValueError("薄板动力学需要正密度、不同的固定端面与板面，以及递增的扫频范围。")
        for face in (self.root, self.skin):
            if isinstance(face, PlanarFaceReference) and face.source != self.body:
                raise ValueError("所选固定端面和板面必须属于当前实体。")
        return self
