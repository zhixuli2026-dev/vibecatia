"""Inputs for a revision-bound finite-deformation contact study."""

from typing import Annotated

from pydantic import Field, FiniteFloat, model_validator

from .model import FaceSide, Identifier, PlanarFaceReference, Record


Positive = Annotated[FiniteFloat, Field(gt=0, le=1e7)]
Temperature = Annotated[FiniteFloat, Field(ge=-273.15, le=2000)]
Plane = FaceSide | PlanarFaceReference


class ContactBody(Record):
    instance: Identifier
    contact: Plane
    platen: Plane
    conductivity_w_m_k: Positive = 1
    density_kg_m3: Positive = 1000
    specific_heat_j_kg_k: Positive = 1000
    platen_temperature_c: Temperature = 20

    @model_validator(mode="after")
    def planes(self):
        if self.contact == self.platen or any(isinstance(face, PlanarFaceReference) and face.source != self.instance
                                              for face in (self.contact, self.platen)):
            raise ValueError("Select distinct contact and platen faces on the chosen occurrence")
        return self


class SlidingBody(ContactBody):
    mooney_rivlin_c10_mpa: Positive = 10
    compressibility_mpa_inv: Annotated[FiniteFloat, Field(gt=0, le=500)] = 0.02


class StopBody(ContactBody):
    young_modulus_mpa: Positive = 3000
    poisson_ratio: Annotated[FiniteFloat, Field(ge=0, lt=0.499)] = 0.3


class NonlinearContact(Record):
    moving: SlidingBody
    stop: StopBody
    clamp_force_n: Positive = 50
    slide_mm: tuple[Annotated[FiniteFloat, Field(ge=-1000, le=1000)],
                    Annotated[FiniteFloat, Field(ge=-1000, le=1000)]] = (0.35, 0)
    seating_overtravel_mm: Annotated[FiniteFloat, Field(gt=0, le=10)] = 0.04
    seat_s: Annotated[FiniteFloat, Field(ge=0.05, le=60)] = 1
    clamp_s: Annotated[FiniteFloat, Field(ge=0.05, le=60)] = 1
    slide_s: Annotated[FiniteFloat, Field(ge=0.05, le=60)] = 1
    mesh_sizes_mm: tuple[Positive, Positive] = (1.25, 0.85)
    friction_coefficient: Annotated[FiniteFloat, Field(ge=0, le=2)] = 0.22
    normal_penalty_mpa_mm: Positive = 1000
    tangential_penalty_mpa_mm: Positive = 200
    interface_conductance_w_m2_k: Annotated[FiniteFloat, Field(ge=0, le=1e7)] = 500
    initial_temperature_c: Temperature = 20
    moving_heat_partition: Annotated[FiniteFloat, Field(ge=0, le=1)] = 0.5
    max_principal_log_strain: Annotated[FiniteFloat, Field(gt=0, le=10)] = 0.5

    @model_validator(mode="after")
    def setup(self):
        if self.moving.instance == self.stop.instance:
            raise ValueError("Choose two different solid occurrences")
        if not 0.01 <= self.mesh_sizes_mm[1] < self.mesh_sizes_mm[0]:
            raise ValueError("Supply coarse and fine mesh sizes in descending order")
        if not any(self.slide_mm):
            raise ValueError("Supply a nonzero sliding stroke")
        return self
