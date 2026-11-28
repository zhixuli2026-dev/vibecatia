"""Typed measurements on saved exact geometry."""

from math import hypot
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from .model import AxisName, EdgeReference, Identifier, PlanarFaceReference, PlaneName, Record


class Section(Record):
    plane: PlaneName
    offset: FiniteFloat = 0
    component: Identifier | None = None


class Comparison(Record):
    reference_revision: Annotated[int, Field(ge=1)]


Coordinates = tuple[FiniteFloat, FiniteFloat, FiniteFloat]


class FaceProbe(Record):
    kind: Literal["face"]
    reference: PlanarFaceReference


class EdgeProbe(Record):
    kind: Literal["edge"]
    reference: EdgeReference


class VertexProbe(Record):
    kind: Literal["vertex"]
    source: Identifier
    coordinates: Coordinates


Probe = Annotated[FaceProbe | EdgeProbe | VertexProbe, Field(discriminator="kind")]


class GeometryMeasurement(Record):
    kind: Literal["distance", "angle", "length", "radius", "diameter", "area", "thickness", "hole_clearance", "curvature_comb"]
    first: Probe
    second: Probe | None = None
    witness: Coordinates | None = None

    @model_validator(mode="after")
    def check_operation(self):
        if (self.kind in ("distance", "angle")) != (self.second is not None):
            raise ValueError("Distance and angle require two geometry selections")
        if (self.kind == "thickness") != (self.witness is not None):
            raise ValueError("Thickness requires a starting location picked on the face")
        if self.kind in ("area", "thickness", "hole_clearance") and not isinstance(self.first, FaceProbe):
            raise ValueError("Select a planar face for area, thickness or hole clearance")
        if self.kind in ("length", "radius", "diameter", "curvature_comb") and not isinstance(self.first, EdgeProbe):
            raise ValueError("Select an edge for length, radius or diameter")
        if self.kind == "angle" and any(isinstance(item, VertexProbe) for item in (self.first, self.second)):
            raise ValueError("Select straight edges or planar faces for an angle")
        return self


class SurfaceContinuity(Record):
    first: Identifier
    second: Identifier | None = None
    position_tolerance: Annotated[FiniteFloat, Field(ge=1e-7, le=10)] = 0.001
    angle_tolerance: Annotated[FiniteFloat, Field(gt=0, le=30)] = 0.1
    curvature_tolerance: Annotated[FiniteFloat, Field(gt=0, le=10)] | None = None
    curvature_gradient_tolerance: Annotated[FiniteFloat, Field(ge=1e-9, le=10)] | None = None

    @model_validator(mode="after")
    def distinct(self):
        if self.first == self.second:
            raise ValueError("Select different surfaces for continuity measurement")
        if self.curvature_gradient_tolerance is not None and self.curvature_tolerance is None:
            raise ValueError("G3 measurement requires the G2 curvature tolerance")
        return self


class SurfaceCurvature(Record):
    feature: Identifier
    samples: Annotated[int, Field(ge=7, le=33)] = 17


OccurrencePath = Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=8)]


class Occurrence(Record):
    path: OccurrencePath


class Motion(Record):
    moving: Identifier
    obstacle: Identifier
    joint: Literal["prismatic", "revolute"]
    axis: AxisName
    origin: tuple[FiniteFloat, FiniteFloat, FiniteFloat] = (0, 0, 0)
    start: Annotated[FiniteFloat, Field(ge=-100000, le=100000)] = 0
    stop: Annotated[FiniteFloat, Field(ge=-100000, le=100000)]
    samples: Annotated[int, Field(ge=2, le=21)] = 7
    moving_path: OccurrencePath | None = None
    obstacle_path: OccurrencePath | None = None

    @model_validator(mode="after")
    def usable_range(self):
        if self.moving == self.obstacle or self.start == self.stop:
            raise ValueError("Select distinct components and two distinct travel limits")
        if (self.moving_path and self.moving_path[0] != self.moving) or (
            self.obstacle_path and self.obstacle_path[0] != self.obstacle
        ):
            raise ValueError("Each leaf path must start at the selected top-level occurrence")
        if self.joint == "revolute" and max(abs(self.start), abs(self.stop)) > 3600:
            raise ValueError("Rotation travel limits must be within ±3600 degrees")
        return self


class MotionPose(Record):
    motion: Motion
    sample: Annotated[int, Field(ge=0, le=20)]

    @model_validator(mode="after")
    def sample_in_report(self):
        if self.sample >= self.motion.samples:
            raise ValueError("Select a sample in the motion report")
        return self


class KinematicJoint(Record):
    component: Identifier
    parent: Identifier | None = None
    joint: Literal["prismatic", "revolute"]
    axis: AxisName
    axis_direction: Coordinates | None = Field(default=None, exclude_if=lambda value: value is None)
    origin: Coordinates = (0, 0, 0)

    @model_validator(mode="after")
    def nonzero_axis(self):
        if self.axis_direction is not None and hypot(*self.axis_direction) < 1e-9:
            raise ValueError("A joint axis direction must be nonzero")
        return self


class DriveKnot(Record):
    time: Annotated[FiniteFloat, Field(ge=0.000001, le=0.999999)]
    value: Annotated[FiniteFloat, Field(ge=-100000, le=100000)]


class Drive(KinematicJoint):
    start: Annotated[FiniteFloat, Field(ge=-100000, le=100000)] = 0
    stop: Annotated[FiniteFloat, Field(ge=-100000, le=100000)]
    knots: Annotated[list[DriveKnot], Field(max_length=16, exclude_if=lambda value: not value)] = Field(default_factory=list)

    def profile(self):
        return [(0.0, self.start), *((knot.time, knot.value) for knot in self.knots), (1.0, self.stop)]

    @model_validator(mode="after")
    def rotation_limits(self):
        profile = self.profile()
        if any(right[0] - left[0] < 0.000001 - 1e-12 for left, right in zip(profile, profile[1:])):
            raise ValueError("Drive knots must be strictly ordered with time gaps of at least 0.000001")
        if self.joint == "revolute" and any(abs(value) > 3600 for _, value in profile):
            raise ValueError("Rotation travel limits must be within ±3600 degrees")
        return self


class Follower(KinematicJoint):
    minimum: Annotated[FiniteFloat, Field(ge=-100000, le=0)]
    maximum: Annotated[FiniteFloat, Field(ge=0, le=100000)]
    reference: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def ordered_limits(self):
        if self.minimum >= self.maximum or self.joint == "revolute" and max(abs(self.minimum), self.maximum) > 3600:
            raise ValueError("Set distinct follower limits containing zero and rotations within ±3600 degrees")
        if self.reference is not None and not self.minimum <= self.reference <= self.maximum:
            raise ValueError("The reference branch value must be within the follower limits")
        return self


class ClosureJoint(Record):
    first: Identifier
    second: Identifier | None = None
    joint: Literal["spherical", "revolute", "prismatic", "fixed"]
    anchor: Coordinates
    axis_direction: Coordinates = (0, 0, 1)

    @model_validator(mode="after")
    def distinct_links(self):
        if self.first == self.second or hypot(*self.axis_direction) < 1e-9:
            raise ValueError("A closure requires two distinct links or ground and a nonzero axis")
        return self


class FourBar(Record):
    input: Identifier
    coupler: Identifier
    rocker: Identifier
    input_pivot: Coordinates
    input_end: Coordinates
    output_end: Coordinates
    output_pivot: Coordinates


class Mechanism(Record):
    drives: Annotated[list[Drive], Field(min_length=1, max_length=8)]
    four_bar: FourBar | None = None
    followers: Annotated[list[Follower], Field(max_length=12, exclude_if=lambda value: not value)] = Field(default_factory=list)
    closures: Annotated[list[ClosureJoint], Field(max_length=12, exclude_if=lambda value: not value)] = Field(default_factory=list)
    first: Identifier
    second: Identifier
    travel_resolution: Annotated[FiniteFloat, Field(ge=0.0001, le=0.1)] = 0.001
    gap_tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=1)] = 0.001

    @model_validator(mode="after")
    def drive_tree(self):
        previous = set()
        for drive in self.drives:
            if drive.component in previous or drive.parent is not None and drive.parent not in previous:
                raise ValueError("Each driven component must be unique and its parent must precede it")
            previous.add(drive.component)
        if self.followers or self.closures:
            if self.four_bar or not self.followers or not self.closures:
                raise ValueError("A general closure needs follower joints and closure joints")
            for follower in self.followers:
                if follower.component in previous or follower.parent is not None and follower.parent not in previous:
                    raise ValueError("Each follower must be unique and its parent must precede it")
                previous.add(follower.component)
            if any(not previous.intersection((item.first, item.second)) for item in self.closures):
                raise ValueError("A closure must connect at least one moving link")
        elif self.four_bar:
            closure = self.four_bar
            drive = next((item for item in self.drives if item.component == closure.input), None)
            if (drive is None or drive.joint != "revolute" or drive.parent is not None or drive.origin != closure.input_pivot
                    or closure.coupler == closure.rocker or previous.intersection((closure.coupler, closure.rocker))):
                raise ValueError("The four-bar requires an independent input rotation and two distinct undriven links")
            previous.update((closure.coupler, closure.rocker))
        elif len(self.drives) < 2:
            raise ValueError("An open chain needs at least two drives")
        if self.first == self.second or not previous.intersection((self.first, self.second)):
            raise ValueError("Select two distinct components including at least one driven component")
        if all(all(value == drive.start for _, value in drive.profile()) for drive in self.drives):
            raise ValueError("At least one drive needs a varying position")
        return self

    def components(self):
        names = {self.first, self.second, *(joint.component for joint in (*self.drives, *self.followers))}
        if self.four_bar:
            names.update((self.four_bar.coupler, self.four_bar.rocker))
        names.update(name for joint in self.closures for name in (joint.first, joint.second) if name is not None)
        return names


class MechanismPose(Record):
    mechanism: Mechanism
    position: Annotated[FiniteFloat, Field(ge=0, le=1)]
