"""Versioned photography settings expressed in assembly millimetres."""

from math import hypot
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from .model import Identifier, PlanarFaceReference, Record

Vector = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Unit = Annotated[FiniteFloat, Field(ge=0, le=1)]


class Camera(Record):
    eye: Vector
    target: Vector
    up: Vector = (0, 0, 1)
    projection: Literal["perspective", "orthographic"] = "perspective"
    fov_deg: Annotated[FiniteFloat, Field(ge=4, le=120)] = 36
    height_mm: Annotated[FiniteFloat, Field(gt=0)] = 90

    @model_validator(mode="after")
    def frame(self):
        x, y, z = (t - e for t, e in zip(self.target, self.eye))
        a, b, c = self.up
        if hypot(x, y, z) < 1e-6 or hypot(y * c - z * b, z * a - x * c, x * b - y * a) <= 1e-7 * hypot(
            x, y, z
        ) * hypot(a, b, c):
            raise ValueError("相机必须面向目标，上方向须与视轴独立。")
        return self


class StudioLight(Record):
    direction: Vector  # From the model towards the distant light.
    color: Color = "#ffffff"
    intensity: Annotated[FiniteFloat, Field(gt=0, le=8)] = 1

    @model_validator(mode="after")
    def direction_exists(self):
        if hypot(*self.direction) < 1e-9:
            raise ValueError("平行光方向必须非零。")
        return self


class Finish(Record):
    color: Color
    roughness: Annotated[FiniteFloat, Field(ge=0.02, le=1)] = 0.55
    metallic: Unit = 0


class AppearanceBinding(Record):
    instance: Identifier
    material: Identifier
    face: PlanarFaceReference | None = Field(default=None, exclude_if=lambda v: v is None)


class RenderScene(Record):
    id: Identifier
    camera: Camera
    background: Color = "#e8edf2"
    lights: Annotated[list[StudioLight], Field(min_length=1, max_length=8)]
    ambient: Unit = 0.22
    materials: Annotated[dict[Identifier, Finish], Field(min_length=1, max_length=32)]
    bindings: Annotated[list[AppearanceBinding], Field(min_length=1, max_length=128)]
    width: Annotated[int, Field(ge=80, le=1600)] = 640
    height: Annotated[int, Field(ge=80, le=1200)] = 480

    @model_validator(mode="after")
    def references(self):
        if any(b.material not in self.materials for b in self.bindings):
            raise ValueError("外观绑定必须引用场景中的材质。")
        if any(b.face and b.face.source != b.instance for b in self.bindings):
            raise ValueError("指定面的来源须使用装配实例 ID。")
        return self


class RenderRequest(Record):
    scene: Identifier
    assembly_id: UUID
    revision: Annotated[int, Field(ge=1)]
