"""Authored operator dimensions, joint ranges and inspection targets."""

from math import hypot
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from .model import Identifier, Record

Vec = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
Angle = Annotated[FiniteFloat, Field(ge=-180, le=180)]
Flex = Annotated[FiniteFloat, Field(ge=0, le=180)]
Length = Annotated[FiniteFloat, Field(gt=0, le=5000)]


class ArmPosture(Record):
    yaw_deg: Angle = 0
    elevation_deg: Angle = -55
    flexion_deg: Flex = 80


class Operator(Record):
    id: Identifier
    shoulder: Vec
    eye: Vec
    upper_mm: Length
    forearm_mm: Length
    radius_mm: Length = 24
    yaw_limits: tuple[Angle, Angle] = (-95, 95)
    elevation_limits: tuple[Angle, Angle] = (-100, 135)
    flexion_limits: tuple[Flex, Flex] = (0, 145)
    rest: ArmPosture = Field(default_factory=ArmPosture)
    elbow_side: Literal["down", "up"] = "down"
    gaze: Vec = (1, 0, 0)
    horizontal_fov_deg: Annotated[FiniteFloat, Field(gt=0, le=180)] = 120
    vertical_fov_deg: Annotated[FiniteFloat, Field(gt=0, le=180)] = 100

    @model_validator(mode="after")
    def ranges(self):
        for value, (low, high) in zip(
            (self.rest.yaw_deg, self.rest.elevation_deg, self.rest.flexion_deg),
            (self.yaw_limits, self.elevation_limits, self.flexion_limits),
        ):
            if not low <= value <= high:
                raise ValueError(f"人体 {self.id} 的起始姿态须在关节限位内。")
        if hypot(*self.gaze) < 1e-8 or self.radius_mm >= min(self.upper_mm, self.forearm_mm):
            raise ValueError("视线须有方向，手臂包络半径须小于臂段长度。")
        return self


class ReachStudy(Record):
    id: Identifier
    target_instance: Identifier
    target_local: Vec
    obstacles: Annotated[list[Identifier], Field(max_length=20)] = Field(default_factory=list)
    operators: Annotated[list[Operator], Field(min_length=1, max_length=8)]
    forward: Vec = (1, 0, 0)
    up: Vec = (0, 0, 1)

    @model_validator(mode="after")
    def basis(self):
        a, b, c = self.forward
        x, y, z = self.up
        if hypot(b * z - c * y, c * x - a * z, a * y - b * x) <= 1e-8 * hypot(a, b, c) * hypot(x, y, z):
            raise ValueError("身体前向与上向须构成有效的局部坐标系。")
        if len({o.id for o in self.operators}) != len(self.operators):
            raise ValueError("人体尺寸样件编号须唯一。")
        if self.target_instance in self.obstacles or len(set(self.obstacles)) != len(self.obstacles):
            raise ValueError("请为障碍物指定不同于操作目标且互不重复的组件。")
        return self
