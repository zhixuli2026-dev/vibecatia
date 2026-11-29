"""Persisted input for deterministic CAD rebuilds."""

from math import cos, hypot, pi, prod
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, field_validator, model_validator

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
PlaneName = Literal["XY", "XZ", "YZ"]
AxisName = Literal["X", "Y", "Z"]
FaceSide = Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]
Format = Literal["step", "iges", "stl", "glb"]
SourceFormat = Literal["step", "iges", "dxf", "xyz"]
EngineeringUnit = Literal["mm", "cm", "m", "inch", "deg", "rad", "scalar"]
PublicationName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64,
                                                   pattern=r"^[\p{L}\p{N}_. -]+$")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Parameter(Record):
    parameter: Identifier


class UnitValue(Record):
    value: FiniteFloat
    unit: EngineeringUnit


class FormulaValue(Record):
    expression: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


ParameterValue = FiniteFloat | UnitValue | FormulaValue
Dimension = FiniteFloat | Parameter
Point = tuple[Dimension, Dimension]
Position = tuple[Dimension, Dimension, Dimension]
Vector = tuple[FiniteFloat, FiniteFloat, FiniteFloat]


class Rectangle(Record):
    kind: Literal["rectangle"]
    width: Dimension
    height: Dimension
    center: Point = (0, 0)


class Circle(Record):
    kind: Literal["circle"]
    diameter: Dimension
    center: Point = (0, 0)


class Polygon(Record):
    kind: Literal["polygon"]
    points: Annotated[list[Point], Field(min_length=3)]


Profile = Annotated[Rectangle | Circle | Polygon, Field(discriminator="kind")]


class PlanarFaceReference(Record):
    source: Identifier
    side: FaceSide | None = Field(default=None, exclude_if=lambda value: value is None)
    normal: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(default=None, exclude_if=lambda value: value is None)
    plane_distance: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    region_point: Vector | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def selector(self):
        if (self.side is None) == (self.normal is None) or (self.side is not None and self.plane_distance is not None):
            raise ValueError("Select a cardinal envelope face or one oriented plane")
        if self.normal is not None and abs(hypot(*self.normal) - 1) > 1e-6:
            raise ValueError("Plane normal must be a unit vector")
        if self.region_point is not None and self.plane_distance is None:
            raise ValueError("A coplanar region requires a fixed plane distance")
        return self


class PlaneFrame(Record):
    origin: Vector
    direction: Vector
    x_direction: Vector

    @model_validator(mode="after")
    def orthonormal(self):
        if (abs(hypot(*self.direction) - 1) > 1e-8 or abs(hypot(*self.x_direction) - 1) > 1e-8
                or abs(sum(a * b for a, b in zip(self.direction, self.x_direction))) > 1e-8):
            raise ValueError("Published plane axes must be orthonormal")
        return self


class FramePlacement(Record):
    translation: Vector = Field(default=(0, 0, 0), exclude_if=lambda value: not any(value))
    rotation: Vector = Field(default=(0, 0, 0), exclude_if=lambda value: not any(value))


class FixedPlane(FramePlacement):
    kind: Literal["fixed_plane"]
    frame: PlaneFrame


class PublicationLink(FramePlacement):
    project_id: UUID
    revision: Annotated[int, Field(ge=1, le=2147483647)]
    publication: PublicationName


class LinkedPlane(PublicationLink):
    kind: Literal["publication"]
    frame: PlaneFrame | None = Field(default=None, exclude_if=lambda value: value is None)


class PointFrame(Record):
    origin: Vector


class AxisFrame(PointFrame):
    direction: Vector


class LinkedPoint(PublicationLink):
    kind: Literal["point_publication"]
    frame: PointFrame | None = Field(default=None, exclude_if=lambda value: value is None)


class LinkedAxis(PublicationLink):
    kind: Literal["axis_publication"]
    frame: AxisFrame | None = Field(default=None, exclude_if=lambda value: value is None)


class DatumPlaneReference(Record):
    kind: Literal["datum_plane"]
    source: Identifier
    plane: PlaneName = "XY"


class DatumAxisReference(Record):
    kind: Literal["datum_axis"]
    source: Identifier
    axis: AxisName = "Z"


class DatumPointReference(Record):
    kind: Literal["datum_point"]
    source: Identifier


PlaneSupport = PlanarFaceReference | FixedPlane | LinkedPlane | DatumPlaneReference
AxisSelection = AxisName | DatumAxisReference
PointSelection = Position | DatumPointReference


class LayoutAnchor(Record):
    source: Identifier
    instance: Identifier
    hole: Identifier


class DatumPoint(Record):
    kind: Literal["datum_point"]
    id: Identifier
    position: Position | None = Field(default=None, exclude_if=lambda value: value is None)
    link: LinkedPoint | None = Field(default=None, exclude_if=lambda value: value is None)
    layout: LayoutAnchor | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def point_input(self):
        if sum(value is not None for value in (self.position, self.link, self.layout)) != 1:
            raise ValueError("Choose point coordinates, a linked publication or a layout hole center")
        return self


class DatumAxis(Record):
    kind: Literal["datum_axis"]
    id: Identifier
    start: PointSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    end: PointSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    link: LinkedAxis | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def axis_input(self):
        if self.link is None and (self.start is None or self.end is None):
            raise ValueError("An independent axis needs two points")
        if self.link is not None and (self.start is not None or self.end is not None):
            raise ValueError("Choose axis points or a linked publication")
        return self


class DatumPlane(Record):
    kind: Literal["datum_plane"]
    id: Identifier
    plane: PlaneName = "XY"
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    origin: PointSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    through: tuple[PointSelection, PointSelection, PointSelection] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    offset: Dimension = 0
    tilt: Dimension = 0
    about: Literal["X", "Y"] = "X"

    @model_validator(mode="after")
    def exclusive_inputs(self):
        if self.through is not None and (self.support is not None or self.origin is not None):
            raise ValueError("Choose a reference plane with optional origin or three points")
        return self


class CoordinateSystem(Record):
    kind: Literal["coordinate_system"]
    id: Identifier
    origin: PointSelection = (0, 0, 0)
    x_direction: Position = (1, 0, 0)
    z_direction: Position = (0, 0, 1)


DATUM_FEATURES = (DatumPoint, DatumAxis, DatumPlane, CoordinateSystem)


class CircularRim(Record):
    plane: PlanarFaceReference
    center: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    concentric: tuple[Annotated[int, Field(ge=1)], Annotated[int, Field(ge=2)]] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def valid_ordinal(self):
        if self.concentric and self.concentric[0] > self.concentric[1]:
            raise ValueError("圆边的半径序号超出同心圆数量。")
        return self


class EdgeReference(Record):
    source: Identifier
    adjacent: tuple[PlanarFaceReference, PlanarFaceReference] | None = Field(default=None, exclude_if=lambda value: value is None)
    samples: Annotated[list[tuple[FiniteFloat, FiniteFloat, FiniteFloat]], Field(min_length=3, max_length=5)] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    rim: CircularRim | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def selector(self):
        if sum(item is not None for item in (self.adjacent, self.samples, self.rim)) != 1:
            raise ValueError("Select an intersection edge, a circular rim or a sampled edge")
        if self.adjacent and (self.adjacent[0] == self.adjacent[1] or any(face.source != self.source for face in self.adjacent)):
            raise ValueError("An intersection edge needs two distinct faces on its source")
        if self.samples and len(set(self.samples)) < 3:
            raise ValueError("An edge needs at least three distinct exact points")
        if self.rim and self.rim.plane.source != self.source:
            raise ValueError("A circular rim needs one supporting face on its source")
        return self


class PlanePublication(Record):
    kind: Literal["plane"]
    reference: PlanarFaceReference


class PipeConnector(Record):
    kind: Literal["pipe"]
    standard: PublicationName
    nominal_mm: Annotated[FiniteFloat, Field(gt=0, le=10000)]


PortPin = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class ElectricalConnector(Record):
    kind: Literal["electrical"]
    standard: PublicationName
    pins: Annotated[tuple[PortPin, ...], Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def unique_pins(self):
        if len(set(self.pins)) != len(self.pins):
            raise ValueError("接头针脚名称须各不相同。")
        return self


PortConnector = Annotated[PipeConnector | ElectricalConnector, Field(discriminator="kind")]


class AxisPublication(Record):
    kind: Literal["axis"]
    origin: Position = (0, 0, 0)
    direction: AxisName
    connector: PortConnector | None = Field(default=None, exclude_if=lambda value: value is None)


class PointPublication(Record):
    kind: Literal["point"]
    position: Position


class DatumPublication(Record):
    kind: Literal["datum"]
    source: Identifier
    component: Literal["XY", "XZ", "YZ", "X", "Y", "Z", "origin"] | None = None


class RimPublication(Record):
    kind: Literal["circular_edge"]
    reference: EdgeReference
    component: Literal["point", "axis"] = "point"

    @model_validator(mode="after")
    def complete_rim(self):
        if self.reference.rim is None:
            raise ValueError("Circular publications require an exact complete planar rim")
        return self


class HolePublication(Record):
    kind: Literal["feature_hole"]
    source: Identifier
    center: Identifier
    component: Literal["point", "axis"] = "point"


Publication = Annotated[PlanePublication | AxisPublication | PointPublication | DatumPublication | RimPublication | HolePublication,
                        Field(discriminator="kind")]


class LayoutHole(Record):
    id: Identifier
    center: tuple[Dimension, Dimension]
    diameter: Dimension


class LayoutDetail(Record):
    id: Identifier
    holes: Annotated[list[LayoutHole], Field(min_length=1, max_length=32)]
    outline: Annotated[list[tuple[Dimension, Dimension]], Field(max_length=64, exclude_if=lambda v: not v)] = (
        Field(default_factory=list)
    )


class LayoutInstance(Record):
    id: Identifier
    detail: Identifier
    origin: tuple[Dimension, Dimension]
    angle: Dimension = 0


class LayoutView(Record):
    kind: Literal["layout_view"]
    id: Identifier
    plane: PlaneName = "XY"
    offset: Dimension = 0
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda v: v is None)
    details: Annotated[list[LayoutDetail], Field(min_length=1, max_length=16)]
    instances: Annotated[list[LayoutInstance], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def symbols(self):
        details = {detail.id: detail for detail in self.details}
        if len(details) != len(self.details) or len({i.id for i in self.instances}) != len(self.instances):
            raise ValueError("二维布局细部和放置实例应各自使用唯一名称。")
        for detail in self.details:
            if len({h.id for h in detail.holes}) != len(detail.holes) or 0 < len(detail.outline) < 3:
                raise ValueError("细部内定位孔名称应唯一，闭合外框至少需要三个角点。")
        if any(i.detail not in details for i in self.instances):
            raise ValueError("细部实例引用了不存在的定义。")
        used_details = (details[i.detail] for i in self.instances)
        if sum(len(d.holes) + len(d.outline) for d in used_details) > 768:
            raise ValueError("每个二维视图最多展开 768 个孔和边。")
        return self


class Sketch(Record):
    kind: Literal["sketch"]
    id: Identifier
    plane: PlaneName = "XY"
    offset: Dimension = 0
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    profiles: Annotated[list[Profile], Field(min_length=1)]
    openings: list[Profile] = Field(default_factory=list)


class SketchAnchor(Record):
    kind: Literal["fixed"]
    id: Identifier
    point: Identifier
    position: Point


class SketchAlignment(Record):
    kind: Literal["coincident", "horizontal", "vertical"]
    id: Identifier
    points: tuple[Identifier, Identifier]


class SketchDimension(Record):
    kind: Literal["distance", "delta_x", "delta_y"]
    id: Identifier
    points: tuple[Identifier, Identifier]
    value: Dimension
    reference: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchCoordinate(Record):
    kind: Literal["coordinate_x", "coordinate_y"]
    id: Identifier
    point: Identifier
    value: Dimension
    reference: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchLine(Record):
    kind: Literal["line"]
    id: Identifier
    points: tuple[Identifier, Identifier]
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchCircle(Record):
    kind: Literal["circle"]
    id: Identifier
    center: Identifier
    radius: Annotated[FiniteFloat, Field(gt=0)]
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchArc(Record):
    kind: Literal["arc"]
    id: Identifier
    center: Identifier
    points: tuple[Identifier, Identifier]
    clockwise: bool = False
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchSpline(Record):
    kind: Literal["spline"]
    id: Identifier
    points: Annotated[list[Identifier], Field(min_length=3, max_length=24)]
    closed: bool = Field(default=False, exclude_if=lambda value: not value)
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchSlot(Record):
    kind: Literal["slot"]
    id: Identifier
    points: tuple[Identifier, Identifier]
    radius: Annotated[FiniteFloat, Field(gt=0)]
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchEllipse(Record):
    kind: Literal["ellipse"]
    id: Identifier
    points: tuple[Identifier, Identifier]
    minor_radius: Annotated[FiniteFloat, Field(gt=0)]
    construction: bool = Field(default=False, exclude_if=lambda value: not value)


SketchEntity = Annotated[SketchLine | SketchCircle | SketchArc | SketchSpline | SketchSlot | SketchEllipse,
                         Field(discriminator="kind")]


def entity_points(entity: SketchEntity):
    if isinstance(entity, SketchCircle):
        return (entity.center,)
    if isinstance(entity, SketchArc):
        return (entity.center, *entity.points)
    return entity.points


class SketchEntityRelation(Record):
    kind: Literal["parallel", "perpendicular", "equal_length", "concentric", "equal_radius", "tangent"]
    id: Identifier
    entities: tuple[Identifier, Identifier]
    tangent_mode: Literal["external", "internal"] = Field(default="external", exclude_if=lambda value: value == "external")


class SketchRadius(Record):
    kind: Literal["radius", "diameter", "semi_major", "semi_minor"]
    id: Identifier
    entity: Identifier
    value: Dimension
    reference: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchDirection(Record):
    kind: Literal["axis_angle"]
    id: Identifier
    entity: Identifier
    value: Dimension
    reference: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchAngle(Record):
    kind: Literal["angle"]
    id: Identifier
    entities: tuple[Identifier, Identifier]
    value: Dimension
    reference: bool = Field(default=False, exclude_if=lambda value: not value)


class SketchPointOn(Record):
    kind: Literal["point_on"]
    id: Identifier
    point: Identifier
    entity: Identifier


class SketchSymmetry(Record):
    kind: Literal["symmetric"]
    id: Identifier
    points: tuple[Identifier, Identifier]
    entity: Identifier


SketchConstraint = Annotated[
    SketchAnchor | SketchCoordinate | SketchAlignment | SketchDimension | SketchEntityRelation | SketchRadius
    | SketchAngle | SketchDirection | SketchPointOn | SketchSymmetry,
    Field(discriminator="kind"),
]


def constraint_points(constraint: SketchConstraint):
    if isinstance(constraint, (SketchAnchor, SketchCoordinate, SketchPointOn)):
        return (constraint.point,)
    if isinstance(constraint, (SketchAlignment, SketchDimension, SketchSymmetry)):
        return constraint.points
    return ()


def constraint_entities(constraint: SketchConstraint):
    if isinstance(constraint, (SketchEntityRelation, SketchAngle)):
        return constraint.entities
    if isinstance(constraint, (SketchRadius, SketchDirection, SketchPointOn, SketchSymmetry)):
        return (constraint.entity,)
    return ()


class SketchProjection(Record):
    entity: Identifier
    reference: EdgeReference


class ConstrainedSketch(Record):
    kind: Literal["constrained_sketch"]
    id: Identifier
    plane: PlaneName = "XY"
    offset: Dimension = 0
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    points: Annotated[dict[Identifier, tuple[FiniteFloat, FiniteFloat]], Field(max_length=48)]
    outline: Annotated[list[Identifier], Field(max_length=48)] = Field(default_factory=list)
    constraints: Annotated[list[SketchConstraint], Field(max_length=96)] = Field(default_factory=list)
    entities: Annotated[list[SketchEntity], Field(max_length=48)] = Field(default_factory=list, exclude_if=lambda values: not values)
    projections: Annotated[list[SketchProjection], Field(max_length=24, exclude_if=lambda values: not values)] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_references(self):
        if len(set(self.outline)) != len(self.outline) or not set(self.outline) <= self.points.keys():
            raise ValueError("Outline vertices must be distinct points in the sketch")
        entities = {entity.id: entity for entity in self.entities}
        if len(entities) != len(self.entities):
            raise ValueError("Sketch entity identifiers must be unique")
        for entity in self.entities:
            points = entity_points(entity)
            if len(set(points)) != len(points) or not set(points) <= self.points.keys():
                raise ValueError(f"Entity {entity.id} needs distinct sketch points")
        projected_points = set()
        for projection in self.projections:
            entity = entities.get(projection.entity)
            if not isinstance(entity, (SketchLine, SketchCircle, SketchArc)):
                raise ValueError(f"Projection {projection.entity} requires a native line, circle or arc")
            points = set(entity_points(entity))
            if projected_points & points:
                raise ValueError(f"Projection {projection.entity} must have independent source points")
            projected_points.update(points)
        if len({constraint.id for constraint in self.constraints}) != len(self.constraints):
            raise ValueError("Sketch constraint identifiers must be unique")
        for constraint in self.constraints:
            points = constraint_points(constraint)
            if len(set(points)) != len(points) or not set(points) <= self.points.keys():
                raise ValueError(f"Constraint {constraint.id} must reference distinct points in the sketch")
            references = constraint_entities(constraint)
            if len(set(references)) != len(references) or not set(references) <= entities.keys():
                raise ValueError(f"Constraint {constraint.id} must reference distinct entities in the sketch")
            kinds = {entities[name].kind for name in references}
            lines = {"parallel", "perpendicular", "equal_length", "angle", "symmetric"}
            circles = {"concentric", "equal_radius"}
            circular = {"arc", "circle"}
            if ((constraint.kind in lines and kinds != {"line"})
                or (constraint.kind in circles and not kinds <= circular)
                or (constraint.kind in {"radius", "diameter"} and not kinds <= circular | {"slot"})
                or (constraint.kind in {"semi_minor", "semi_major"} and kinds != {"ellipse"})
                or (constraint.kind == "axis_angle" and not kinds <= {"line", "slot", "ellipse"})
                or (constraint.kind == "point_on" and not kinds <= circular | {"line"})
                or (constraint.kind == "tangent" and (not kinds <= circular | {"line"} or not kinds & circular))):
                raise ValueError(f"Constraint {constraint.id} is incompatible with its entity types")
        return self


class SketchTrim(Record):
    kind: Literal["trim"]
    entity: Identifier
    tool: Identifier
    keep: Literal["start", "end"]
    near: Point | None = None


class SketchOffset(Record):
    kind: Literal["offset"]
    entities: Annotated[list[Identifier], Field(max_length=32)] = Field(default_factory=list)
    distance: Dimension


class SketchMirror(Record):
    kind: Literal["mirror"]
    entities: Annotated[list[Identifier], Field(min_length=1, max_length=32)]
    axis: Identifier


class SketchProject(Record):
    kind: Literal["project"]
    reference: EdgeReference
    construction: bool = True
    entity: Identifier | None = None


class SketchDragPoint(Record):
    kind: Literal["drag_point"]
    point: Identifier
    position: tuple[FiniteFloat, FiniteFloat]


class SketchAutoDimension(Record):
    kind: Literal["auto_dimension"]
    entities: Annotated[list[Identifier], Field(min_length=1, max_length=48)]


SketchOperation = Annotated[SketchTrim | SketchOffset | SketchMirror | SketchProject | SketchDragPoint | SketchAutoDimension,
                            Field(discriminator="kind")]


class Extrude(Record):
    kind: Literal["extrude"]
    id: Identifier
    sketch: Identifier
    distance: Dimension | None = Field(default=None, exclude_if=lambda value: value is None)
    both: bool = False
    up_to: PlanarFaceReference | DatumPlaneReference | None = Field(default=None, exclude_if=lambda value: value is None)
    taper: Dimension = Field(default=0, exclude_if=lambda value: value == 0)

    @model_validator(mode="after")
    def choose_extent(self):
        if (self.distance is None) == (self.up_to is None):
            raise ValueError("Extrusion requires exactly one of distance or up_to")
        if self.both and self.up_to:
            raise ValueError("A face-bounded extrusion has one direction")
        return self


class Revolve(Record):
    kind: Literal["revolve"]
    id: Identifier
    sketch: Identifier
    axis: AxisSelection = "Z"
    origin: Position = (0, 0, 0)
    angle: Dimension = 360


class Loft(Record):
    kind: Literal["loft"]
    id: Identifier
    sections: Annotated[list[Identifier], Field(min_length=2, max_length=12)]
    ruled: bool = False

    @model_validator(mode="after")
    def unique_sections(self):
        if len(set(self.sections)) != len(self.sections):
            raise ValueError("Loft sections must be distinct")
        return self


class Sweep(Record):
    kind: Literal["sweep"]
    id: Identifier
    sketch: Identifier
    path: Annotated[list[Position], Field(min_length=2, max_length=64)]


class Boolean(Record):
    kind: Literal["boolean"]
    id: Identifier
    base: Identifier
    tool: Identifier
    operation: Literal["union", "cut", "intersect"]


class Transform(Record):
    kind: Literal["transform"]
    id: Identifier
    source: Identifier
    translation: Position = (0, 0, 0)
    axis: AxisSelection = "Z"
    angle: Dimension = 0


class Mirror(Record):
    kind: Literal["mirror"]
    id: Identifier
    source: Identifier
    plane: PlaneName = "YZ"
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    offset: Dimension = 0
    keep_original: bool = True


class PatternDirection(Record):
    axis: AxisName
    count: Annotated[int, Field(ge=2, le=128)]
    spacing: Dimension


class RectangularPattern(Record):
    kind: Literal["rectangular_pattern"]
    id: Identifier
    source: Identifier
    directions: Annotated[list[PatternDirection], Field(min_length=1, max_length=2)]
    merge: bool = False

    @model_validator(mode="after")
    def distinct_axes(self):
        if len(self.directions) == 2:
            first, second = self.directions
            if first.axis == second.axis or first.count * second.count > 128:
                raise ValueError("A two-direction pattern requires distinct axes and at most 128 instances")
        return self


class CircularPattern(Record):
    kind: Literal["circular_pattern"]
    id: Identifier
    source: Identifier
    axis: AxisSelection = "Z"
    origin: Position = (0, 0, 0)
    count: Annotated[int, Field(ge=2, le=128)]
    angle: Dimension = 360
    merge: bool = False


class Counterbore(Record):
    kind: Literal["counterbore"]
    diameter: Dimension
    depth: Dimension


class Countersink(Record):
    kind: Literal["countersink"]
    diameter: Dimension
    angle: Dimension = 90


HoleSeat = Annotated[Counterbore | Countersink, Field(discriminator="kind")]


class HoleCenter(Record):
    id: Identifier
    point: Point


class MetricThread(Record):
    nominal_diameter: Dimension
    pitch: Dimension
    depth: Dimension
    left_hand: bool = Field(default=False, exclude_if=lambda value: not value)


class Holes(Record):
    kind: Literal["holes"]
    id: Identifier
    body: Identifier
    diameter: Dimension
    centers: Annotated[list[Point | HoleCenter], Field(min_length=1)]
    plane: PlaneName = "XY"
    offset: Dimension = 0
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    depth: Dimension | None = None
    seat: HoleSeat | None = Field(default=None, exclude_if=lambda value: value is None)
    thread: MetricThread | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def named_centers(self):
        identifiers = [center.id for center in self.centers if isinstance(center, HoleCenter)]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Named hole centers need unique identifiers")
        return self


class FilletStation(Record):
    at: Annotated[FiniteFloat, Field(gt=0, lt=1)]
    radius: Dimension


class EdgeTreatment(Record):
    kind: Literal["fillet", "chamfer"]
    id: Identifier
    body: Identifier
    parallel_to: AxisName | None = Field(default=None, exclude_if=lambda value: value is None)
    edge_ref: EdgeReference | None = Field(default=None, exclude_if=lambda value: value is None)
    size: Dimension
    end_radius: Dimension | None = Field(default=None, exclude_if=lambda value: value is None)
    stations: Annotated[list[FilletStation], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def selection(self):
        if (self.parallel_to is None) == (self.edge_ref is None):
            raise ValueError("Specify a direction group or a selected edge")
        if self.edge_ref and self.edge_ref.source != self.body:
            raise ValueError("Selected edge must belong to the target body")
        if self.end_radius is not None and (self.kind != "fillet" or not self.edge_ref):
            raise ValueError("变半径圆角需要拾取一条实体边。")
        if self.stations and self.end_radius is None:
            raise ValueError("半径控制点需要起点和终点半径。")
        if any(a.at >= b.at for a, b in zip(self.stations, self.stations[1:])):
            raise ValueError("半径控制点须按边的位置递增。")
        return self


class Pocket(Record):
    kind: Literal["pocket"]
    id: Identifier
    body: Identifier
    sketch: Identifier
    depth: Dimension | None = None


class Groove(Record):
    kind: Literal["groove"]
    id: Identifier
    body: Identifier
    sketch: Identifier
    axis: AxisSelection = "Z"
    origin: Position = (0, 0, 0)
    angle: Dimension = 360


class Rib(Record):
    kind: Literal["rib"]
    id: Identifier
    body: Identifier
    plane: PlaneName = "XY"
    offset: Dimension = 0
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    points: tuple[Point, Point]
    thickness: Dimension
    height: Dimension


class Shell(Record):
    kind: Literal["shell"]
    id: Identifier
    body: Identifier
    opening: FaceSide = "+Z"
    thickness: Dimension


class DraftFaces(Record):
    kind: Literal["draft"]
    id: Identifier
    body: Identifier
    faces: Annotated[list[PlanarFaceReference], Field(min_length=1, max_length=16)]
    plane: PlaneName = "XY"
    support: PlaneSupport | None = Field(default=None, exclude_if=lambda value: value is None)
    offset: Dimension = 0
    angle: Dimension

    @model_validator(mode="after")
    def source_faces(self):
        if len(set(self.faces)) != len(self.faces) or any(item.source != self.body for item in self.faces):
            raise ValueError("Draft faces must be distinct faces on the target body")
        return self


class MoldSidePull(Record):
    id: Identifier
    side: FaceSide
    origin: Position
    size: Position
    stroke_mm: Dimension
    direction: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(default=None, exclude_if=lambda value: value is None)


class MoldStageMove(Record):
    component: Identifier
    target_mm: Dimension


class MoldOpeningStage(MoldStageMove):
    co_moves: Annotated[list[MoldStageMove], Field(max_length=6)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def distinct_components(self):
        if len({self.component, *(move.component for move in self.co_moves)}) != 1 + len(self.co_moves):
            raise ValueError("同一开模阶段中的联动部件须各不相同。")
        return self


class MoldOpeningInterlock(Record):
    component: Identifier
    requires: Identifier
    minimum_mm: Dimension


class EjectorPin(Record):
    id: Identifier
    center: tuple[FiniteFloat, FiniteFloat]
    diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]


class MoldPassage(Record):
    id: Identifier
    half: Literal["core", "cavity"] = "core"
    diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]
    points: Annotated[list[Vector], Field(min_length=2, max_length=12)]

    @model_validator(mode="after")
    def distinct_points(self):
        if len(set(self.points)) != len(self.points):
            raise ValueError("冷却回路需要不同的钻孔站点及独立的进出口。")
        return self


class MoldFeed(Record):
    inlet_xy: tuple[FiniteFloat, FiniteFloat]
    gate_xy: tuple[FiniteFloat, FiniteFloat]
    sprue_diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=60)] = 5
    runner_diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=40)] = 3
    gate_diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=20)] = 1.5


class MoldEquipment(Record):
    series: Literal["M80-63", "M100-80", "M125-100", "custom"] = "M80-63"
    custom_size_mm: tuple[Annotated[FiniteFloat, Field(gt=0, le=4000)], Annotated[FiniteFloat, Field(gt=0, le=4000)]] | None = None
    plate_mm: Annotated[FiniteFloat, Field(gt=0, le=200)] = 6
    guide_diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=80)] = 3
    running_clearance_mm: Annotated[FiniteFloat, Field(gt=0, le=2)] = .05
    eject_stroke_mm: Annotated[FiniteFloat, Field(gt=0, le=500)] = 6
    minimum_web_mm: Annotated[FiniteFloat, Field(gt=0, le=80)] = 1
    ejectors: Annotated[list[EjectorPin], Field(min_length=1, max_length=16)]
    circuits: Annotated[list[MoldPassage], Field(max_length=8)] = Field(default_factory=list)
    feed: MoldFeed | None = None

    @model_validator(mode="after")
    def catalogue_size(self):
        if (self.series == "custom") != (self.custom_size_mm is not None):
            raise ValueError("自定义模架需要明确的宽度和深度。")
        names = [item.id for item in [*self.ejectors, *self.circuits]]
        if len(set(names)) != len(names):
            raise ValueError("顶针和冷却回路的标识须各不相同。")
        return self


class MoldTooling(Record):
    kind: Literal["mold_tooling"]
    id: Identifier
    body: Identifier
    axis: AxisName = "Z"
    opening_direction: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    parting_offset: Dimension = 0
    parting_surface: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    stock_margin: Dimension
    equipment: MoldEquipment | None = Field(default=None, exclude_if=lambda value: value is None)
    equipment_member: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    minimum_draft_deg: Annotated[FiniteFloat, Field(ge=0, le=45)] = 1
    opening_mm: Dimension
    opening_samples: Annotated[int, Field(ge=3, le=21)] = 7
    continuous_opening: bool = Field(default=False, exclude_if=lambda enabled: not enabled)
    output: Literal["both", "core", "cavity", "inserts"] = "both"
    side_pulls: Annotated[list[MoldSidePull], Field(max_length=6)] = Field(default_factory=list, exclude_if=lambda items: not items)
    opening_sequence: Annotated[list[MoldOpeningStage], Field(max_length=24)] = Field(default_factory=list, exclude_if=lambda items: not items)
    opening_interlocks: Annotated[list[MoldOpeningInterlock], Field(max_length=24)] = Field(
        default_factory=list, exclude_if=lambda items: not items)

    @model_validator(mode="after")
    def side_action_limits(self):
        if self.equipment_member and not self.equipment:
            raise ValueError("按模架件号输出需要先定义模架。")
        slides = {item.id for item in self.side_pulls}
        if len(slides) != len(self.side_pulls):
            raise ValueError("Mold side pulls need distinct identifiers")
        if self.opening_direction is None and any(item.direction is None and item.side[1] == self.axis for item in self.side_pulls):
            raise ValueError("Mold side pulls need a direction transverse to parting")
        if self.output == "inserts" and not self.side_pulls:
            raise ValueError("Add side pulls before exporting the separate inserts")
        components = slides | {"halves"}
        if (self.opening_sequence or self.opening_interlocks or self.continuous_opening) and slides & {"halves", "core", "cavity", "product"}:
            raise ValueError("A staged insert name must differ from the mold's standard component names")
        if any(move.component not in components for step in self.opening_sequence for move in (step, *step.co_moves)):
            raise ValueError("Opening stages must refer to a known insert or the mold halves")
        requirements = {(rule.component, rule.requires) for rule in self.opening_interlocks}
        if len(requirements) != len(self.opening_interlocks) or any(
            component not in components or dependency not in components or component == dependency
            for component, dependency in requirements
        ):
            raise ValueError("Opening interlocks must refer to separate known components")
        return self


class RollDimensions(Record):
    kind: Literal["dimensions"]
    inner_radius: Dimension
    sweep_angle: Dimension
    start_angle: Dimension = 0
    plane: PlaneName = "XY"
    center: Position = (0, 0, 0)


class RollEdge(Record):
    kind: Literal["edge"]
    source: Identifier | EdgeReference
    position: Literal["inner", "middle", "outer"] = "inner"


class HopperDimensions(Record):
    kind: Literal["dimensions"]
    start_radius: Dimension
    end_radius: Dimension
    height: Dimension
    plane: PlaneName = "XY"
    center: Position = (0, 0, 0)


class HopperRims(Record):
    kind: Literal["rims"]
    start: Identifier | EdgeReference
    end: Identifier | EdgeReference


class ConicalHopper(Record):
    kind: Literal["conical_hopper"]
    id: Identifier
    profile: Annotated[HopperDimensions | HopperRims, Field(discriminator="kind")]
    thickness: Dimension
    k_factor: Dimension = 0.4
    sweep_angle: Dimension = 360
    seam_angle: Dimension | None = Field(default=None, exclude_if=lambda v: v is None)
    unfolded: bool = False


class FlangePickedRim(Record):
    kind: Literal["edge"]
    edge: EdgeReference


class FlangeFaceRim(Record):
    kind: Literal["face"]
    face: PlanarFaceReference
    boundary: Literal["outer", "inner"] = "outer"


class CircularFlange(Record):
    kind: Literal["circular_flange"]
    id: Identifier
    attachment: Annotated[FlangePickedRim | FlangeFaceRim, Field(discriminator="kind")]
    inside_radius: Dimension
    angle: Dimension = 90
    straight_length: Dimension
    unfolded: bool = False
    omit_stock_estimate: bool = Field(default=False, exclude_if=lambda value: not value)


class RollWindow(Record):
    id: Identifier
    start_angle: Dimension
    sweep_angle: Dimension
    axial_start: Dimension
    axial_end: Dimension


class RolledWall(Record):
    kind: Literal["rolled_wall"]
    id: Identifier
    profile: Annotated[RollDimensions | RollEdge, Field(discriminator="kind")]
    width: Dimension
    thickness: Dimension
    k_factor: Dimension = 0.4
    seam_angle: Dimension | None = Field(default=None, exclude_if=lambda v: v is None)
    reverse_width: bool = False
    unfolded: bool = False
    windows: Annotated[list[RollWindow], Field(max_length=32)] = Field(default_factory=list, exclude_if=lambda items: not items)

    @model_validator(mode="after")
    def distinct_windows(self):
        if len({window.id for window in self.windows}) != len(self.windows):
            raise ValueError("卷壁的窗口标识必须各不相同。")
        return self


class SheetBend(Record):
    radius: Dimension
    angle: Dimension


class SheetPanel(Record):
    id: Identifier
    length: Dimension
    bend: SheetBend | None = None


class SheetHole(Record):
    id: Identifier
    panel: Identifier
    along: Dimension
    across: Dimension
    diameter: Dimension


class BendAllowance(Record):
    id: Identifier
    thickness: Dimension
    radius: Dimension
    angle: Dimension
    allowance: Dimension


class RecognizedSheet(Record):
    kind: Literal["recognized_sheet"]
    id: Identifier
    source: Identifier
    k_factor: Dimension = 0.4
    open_bends: Annotated[list[Identifier], Field(max_length=11)] = Field(default_factory=list)
    holes: Annotated[list[SheetHole], Field(max_length=64)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_bends(self):
        if len(set(self.open_bends)) != len(self.open_bends):
            raise ValueError("同一折弯只可选择一次。")
        return self


class SheetOpening(Record):
    kind: Literal["rectangle", "slot"]
    id: Identifier
    panel: Identifier
    along: Dimension
    across: Dimension
    length: Dimension
    width: Dimension
    direction: Literal["along", "across"] = "along"


class SheetCornerRelief(Record):
    kind: Literal["corner_relief"]
    id: Identifier
    panel: Identifier
    end: Literal["start", "end"]
    side: Literal["near", "far"]
    length: Dimension
    depth: Dimension


class SheetBendRelief(Record):
    kind: Literal["bend_relief"]
    id: Identifier
    panel: Identifier
    side: Literal["near", "far"]
    before: Dimension
    after: Dimension
    depth: Dimension


SheetCut = Annotated[SheetOpening | SheetCornerRelief | SheetBendRelief, Field(discriminator="kind")]


class SheetMetal(Record):
    kind: Literal["sheet_metal"]
    id: Identifier
    width: Dimension
    thickness: Dimension
    k_factor: Dimension = 0.4
    panels: Annotated[list[SheetPanel], Field(min_length=1, max_length=12)]
    holes: Annotated[list[SheetHole], Field(max_length=64)] = Field(default_factory=list)
    cuts: Annotated[list[SheetCut], Field(max_length=64, exclude_if=lambda value: not value)] = Field(default_factory=list)
    allowance_table: Annotated[list[BendAllowance], Field(max_length=64, exclude_if=lambda value: not value)] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_folds(self):
        identifiers = {panel.id for panel in self.panels}
        openings = [*self.holes, *self.cuts]
        if len(identifiers) != len(self.panels) or len({opening.id for opening in openings}) != len(openings):
            raise ValueError("Sheet panel and cut identifiers must be unique")
        if self.panels[-1].bend is not None or any(panel.bend is None for panel in self.panels[:-1]):
            raise ValueError("Every pair of panels requires a bend, and the last panel has no bend after it")
        if any(opening.panel not in identifiers for opening in openings):
            raise ValueError("Each sheet cut must reference a panel")
        if len({row.id for row in self.allowance_table}) != len(self.allowance_table):
            raise ValueError("Bend allowance row identifiers must be unique")
        for cut in self.cuts:
            if isinstance(cut, SheetBendRelief) and cut.panel == self.panels[-1].id:
                raise ValueError(f"Cut {cut.id} requires a panel followed by a bend")
            if isinstance(cut, SheetCornerRelief) and cut.panel != self.panels[0 if cut.end == "start" else -1].id:
                raise ValueError(f"Cut {cut.id} requires an exterior sheet corner")
        return self


class SheetFlange(Record):
    id: Identifier
    side: Literal["x_min", "x_max", "y_min", "y_max"]
    length: Dimension
    bend: SheetBend
    start_setback: Dimension = 2
    end_setback: Dimension = 2


class SheetCornerJoint(Record):
    id: Identifier
    corner: Literal["x_min_y_min", "x_min_y_max", "x_max_y_min", "x_max_y_max"]
    setback: Dimension
    minimum_clearance: Dimension = 0


class SheetFormingMaterial(Record):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    modulus_mpa: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    yield_mpa: Annotated[FiniteFloat, Field(ge=0.001, le=100000)]
    rolling_direction: Literal["X", "Y"]
    parallel_strain_limit: Annotated[FiniteFloat, Field(gt=0, le=1)]
    transverse_strain_limit: Annotated[FiniteFloat, Field(gt=0, le=1)]

    @model_validator(mode="after")
    def valid_strength(self):
        if self.yield_mpa >= self.modulus_mpa:
            raise ValueError("Yield stress must be below the elastic modulus")
        return self


class SheetTray(Record):
    kind: Literal["sheet_tray"]
    id: Identifier
    length: Dimension
    width: Dimension
    thickness: Dimension
    k_factor: Dimension = 0.4
    flanges: Annotated[list[SheetFlange], Field(min_length=1, max_length=4)]
    allowance_table: Annotated[list[BendAllowance], Field(max_length=64, exclude_if=lambda value: not value)] = Field(default_factory=list)
    corner_joints: Annotated[list[SheetCornerJoint], Field(max_length=4, exclude_if=lambda value: not value)] = Field(default_factory=list)
    process: SheetFormingMaterial | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def distinct_sides(self):
        if len({item.id for item in self.flanges}) != len(self.flanges) or len({item.side for item in self.flanges}) != len(self.flanges):
            raise ValueError("Tray flange names and base edges must be unique")
        if len({item.id for item in self.corner_joints}) != len(self.corner_joints) or len({item.corner for item in self.corner_joints}) != len(self.corner_joints):
            raise ValueError("Specify each tray corner joint once")
        return self


class SheetEmboss(Record):
    kind: Literal["sheet_emboss"]
    id: Identifier
    body: Identifier
    center: tuple[Dimension, Dimension]
    radius: Dimension
    height: Dimension
    radius_y: Dimension | None = Field(default=None, exclude_if=lambda value: value is None)


class AssetImport(Record):
    kind: Literal["step_import", "iges_import", "dxf_import", "xyz_import"]
    id: Identifier
    asset_id: UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]

    @property
    def format(self) -> SourceFormat:
        return self.kind.removesuffix("_import")


class ScanLandmark(Record):
    local: Vector
    reference: Vector


class ScanPlacement(Record):
    source: Identifier
    translation: Vector = (0, 0, 0)
    rotation: Vector = (0, 0, 0)
    landmarks: Annotated[list[ScanLandmark], Field(max_length=32)] = Field(default_factory=list)

    @model_validator(mode="after")
    def registration(self):
        if self.landmarks and (len(self.landmarks) < 3 or any(self.translation) or any(self.rotation)):
            raise ValueError("标志点配准需要至少三对测点，并使用独立坐标系。")
        return self


class ScanExclusion(Record):
    center: Vector
    radius: Annotated[FiniteFloat, Field(gt=0)]


class ScanCylinder(Record):
    kind: Literal["scan_cylinder"]
    id: Identifier
    scans: Annotated[list[ScanPlacement], Field(min_length=1, max_length=16)]
    tolerance_mm: Annotated[FiniteFloat, Field(gt=0)]
    neighbor_radius_mm: Annotated[FiniteFloat, Field(gt=0)] | None = None
    exclusions: Annotated[list[ScanExclusion], Field(max_length=64)] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct(self):
        if len({item.source for item in self.scans}) != len(self.scans):
            raise ValueError("每片扫描应有独立的来源。")
        return self


class ScanFreeform(Record):
    kind: Literal["scan_freeform"]
    id: Identifier
    scans: Annotated[list[ScanPlacement], Field(min_length=1, max_length=12)]
    check_scans: Annotated[list[ScanPlacement], Field(min_length=1, max_length=4)]
    plane: PlaneName = "XY"
    u_range: tuple[FiniteFloat, FiniteFloat]
    v_range: tuple[FiniteFloat, FiniteFloat]
    control_counts: tuple[Annotated[int, Field(ge=4, le=12)], Annotated[int, Field(ge=4, le=12)]] = (4, 4)
    tolerance_mm: Annotated[FiniteFloat, Field(gt=0)]
    exclusions: Annotated[list[ScanExclusion], Field(max_length=64)] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_domains(self):
        for bounds in (self.u_range, self.v_range):
            if bounds[1] <= bounds[0]:
                raise ValueError("曲面片的 U、V 测量区间须各自递增。")
        sources = [item.source for item in [*self.scans, *self.check_scans]]
        if len(sources) != len(set(sources)):
            raise ValueError("拟合和独立检测须分别使用不同测站。")
        return self


class CageInterface(Record):
    name: Identifier
    quad: Annotated[int, Field(ge=0)]


class SemiSharpEdge(Record):
    edge: tuple[int, int]
    sharpness: Annotated[FiniteFloat, Field(gt=0, le=4)]


class BranchedCage(Record):
    kind: Literal["branched_cage"]
    id: Identifier
    vertices: Annotated[list[Vector], Field(min_length=8, max_length=160)]
    quads: Annotated[list[tuple[int, int, int, int]], Field(min_length=6, max_length=128)]
    interfaces: Annotated[list[CageInterface], Field(max_length=12)] = Field(default_factory=list)
    crease_edges: Annotated[list[tuple[int, int]], Field(max_length=128)] = Field(default_factory=list)
    semi_sharp_edges: Annotated[list[SemiSharpEdge], Field(max_length=128)] = Field(default_factory=list)

    def edges(self):
        return {tuple(sorted((a,quad[(i+1)%4]))) for quad in self.quads for i,a in enumerate(quad)}

    def interface_edges(self):
        return {
            tuple(sorted((vertex, face[(i + 1) % 4])))
            for interface in self.interfaces
            for face in [self.quads[interface.quad]]
            for i, vertex in enumerate(face)
        }

    @model_validator(mode="after")
    def valid_cage(self):
        if any(len(set(face)) != 4 or min(face) < 0 or max(face) >= len(self.vertices) for face in self.quads):
            raise ValueError("每个四边形须引用四个不同且存在的笼顶点。")
        if any(i.quad >= len(self.quads) for i in self.interfaces):
            raise ValueError("固定接口须引用有效笼面。")
        if (len({i.name for i in self.interfaces}) != len(self.interfaces)
                or len({i.quad for i in self.interfaces}) != len(self.interfaces)):
            raise ValueError("每项固定接口须有独立的名称和笼面。")
        all_edges = [*self.crease_edges, *(mark.edge for mark in self.semi_sharp_edges)]
        marks = {tuple(sorted(edge)) for edge in all_edges}
        if len(marks) != len(all_edges):
            raise ValueError("局部折痕不能重复引用同一条笼边。")
        if marks - self.edges():
            raise ValueError("局部折痕须引用实际存在的笼边。")
        if marks & self.interface_edges():
            raise ValueError("固定接口边界不能编辑折痕。")
        return self


class CageStation(Record):
    x: FiniteFloat
    half_profile: Annotated[list[tuple[FiniteFloat, FiniteFloat]], Field(min_length=3, max_length=13)]


class CageRefinement(Record):
    span: Annotated[int, Field(ge=0)]
    column: Annotated[int, Field(ge=0)]
    displacement: Vector = (0, 0, 0)


class SubdivisionCage(Record):
    kind: Literal["subdivision_cage"]
    id: Identifier
    stations: Annotated[list[CageStation], Field(min_length=2, max_length=16)]
    crease_columns: Annotated[list[int], Field(max_length=13)] = Field(default_factory=list)
    refinements: Annotated[list[CageRefinement], Field(max_length=48)] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_topology(self):
        width = len(self.stations[0].half_profile)
        for station in self.stations:
            section = station.half_profile
            if (len(section) != width or section[0][0] != 0 or section[-1][0] != 0
                    or section[0][1] <= section[-1][1] or any(y <= 0 for y, _ in section[1:-1])):
                raise ValueError("每个半截面需要相同点数，两端在 Y=0 对称面上并从上向下排列，内部点在正 Y 侧。")
        if any(right.x <= left.x for left, right in zip(self.stations, self.stations[1:])):
            raise ValueError("细分笼截面的 X 坐标需要严格递增。")
        if len(set(self.crease_columns)) != len(self.crease_columns) or any(
                column < 0 or column >= width for column in self.crease_columns):
            raise ValueError("折痕需要指向不同的有效纵棱。")
        cells = {(item.span, item.column) for item in self.refinements}
        if len(cells) != len(self.refinements) or any(
                span >= len(self.stations)-1 or column >= width-1 for span, column in cells):
            raise ValueError("局部加密格须为不同的有效半笼网格。")
        return self


class HelixDefinition(Record):
    radius: Dimension
    pitch: Dimension
    turns: Annotated[FiniteFloat, Field(gt=0, le=128)]
    axis: AxisSelection = "Z"
    origin: Position = (0, 0, 0)
    phase: Dimension = 0
    left_hand: bool = False


class Curve(Record):
    kind: Literal["curve"]
    id: Identifier
    curve_type: Literal["polyline", "spline", "bezier", "nurbs", "helix"] = "polyline"
    points: Annotated[list[Position], Field(max_length=128, exclude_if=lambda value: not value)] = Field(default_factory=list)
    helix: HelixDefinition | None = Field(default=None, exclude_if=lambda value: value is None)
    closed: bool = False
    degree: Annotated[int, Field(ge=1, le=12)] | None = Field(default=None, exclude_if=lambda value: value is None)
    weights: Annotated[list[Annotated[FiniteFloat, Field(gt=0, le=1000)]], Field(min_length=2, max_length=128)] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    tangents: tuple[Position, Position] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_curve_options(self):
        if self.curve_type == "helix":
            if self.helix is None or self.points or self.closed:
                raise ValueError("螺旋线需要半径、节距和圈数，请移除点列和闭合标记。")
        elif self.helix is not None or len(self.points) < 2:
            raise ValueError("点列曲线至少需要两个点。")
        if self.degree is not None and (self.curve_type != "nurbs" or self.degree >= len(self.points)):
            raise ValueError("NURBS degree must be less than its number of control points")
        if self.weights is not None and (self.curve_type not in {"bezier", "nurbs"} or len(self.weights) != len(self.points)):
            raise ValueError("Each Bezier or NURBS control point needs one positive weight")
        if self.tangents is not None and (self.curve_type != "spline" or self.closed):
            raise ValueError("Endpoint tangents require an open interpolating spline")
        return self


class FrameWeld(Record):
    id: Identifier
    vertex: Annotated[int, Field(ge=0, le=127)]
    leg: Dimension
    length: Dimension


class StructuralFrame(Record):
    kind: Literal["structural_frame"]
    id: Identifier
    skeleton: Identifier
    width: Dimension
    height: Dimension
    wall: Dimension
    normal: Vector = (0, 0, 1)
    material: PublicationName = "Steel"
    welds: Annotated[list[FrameWeld], Field(max_length=128)] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_welds(self):
        if len({w.id for w in self.welds}) != len(self.welds) or len({w.vertex for w in self.welds}) != len(self.welds):
            raise ValueError("每个内角最多一条焊缝，焊缝编号须唯一。")
        return self


class CurveExtend(Record):
    kind: Literal["curve_extend"]
    id: Identifier
    curve: Identifier
    end: Literal["start", "end"] = "end"
    distance: Dimension


class CurveProjection(Record):
    kind: Literal["curve_projection"]
    id: Identifier
    curve: Identifier
    target: Identifier
    direction: Position = (0, 0, -1)


class SurfaceIntersection(Record):
    kind: Literal["surface_intersection"]
    id: Identifier
    first: Identifier
    second: Identifier


class SurfaceExtrude(Record):
    kind: Literal["surface_extrude"]
    id: Identifier
    curve: Identifier
    axis: AxisSelection = "Z"
    distance: Dimension


class SurfaceRevolve(Record):
    kind: Literal["surface_revolve"]
    id: Identifier
    curve: Identifier
    axis: AxisSelection = "Z"
    origin: Position = (0, 0, 0)
    angle: Dimension = 360


class SurfaceLoft(Loft):
    kind: Literal["surface_loft"]
    guides: tuple[Identifier, Identifier] | None = Field(default=None, exclude_if=lambda value: value is None)
    tolerance: Annotated[FiniteFloat, Field(ge=1e-5, le=1)] = Field(default=0.01, exclude_if=lambda value: value == 0.01)

    @model_validator(mode="after")
    def different_guides(self):
        if self.guides is not None and (self.guides[0] == self.guides[1] or any(guide in self.sections for guide in self.guides)):
            raise ValueError("Guides must be distinct from each other and from sections")
        if self.guides is not None and self.ruled:
            raise ValueError("Guided interpolation and ruled lofting are separate modes")
        return self


class ScaleStation(Record):
    fraction: Annotated[FiniteFloat, Field(ge=0, le=1)]
    scale: Annotated[FiniteFloat, Field(gt=0, le=20)]


class SurfaceSweep(Record):
    kind: Literal["surface_sweep"]
    id: Identifier
    curve: Identifier
    path: Identifier
    frame: Literal["corrected", "frenet", "binormal"] = Field(default="corrected", exclude_if=lambda value: value == "corrected")
    binormal: Position | None = Field(default=None, exclude_if=lambda value: value is None)
    guide: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    scale: tuple[Annotated[FiniteFloat, Field(gt=0, le=20)], Annotated[FiniteFloat, Field(gt=0, le=20)]] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    scale_stations: Annotated[list[ScaleStation], Field(min_length=2, max_length=32)] | None = Field(
        default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_frame(self):
        if self.scale_stations:
            positions = [entry.fraction for entry in self.scale_stations]
            if positions[0] != 0 or positions[-1] != 1 or any(b - a < 1e-6 for a, b in zip(positions, positions[1:])):
                raise ValueError("扫掠比例站必须按弧长递增，并包含起点 0 与终点 1。")
            if self.scale is not None or self.guide is not None:
                raise ValueError("请选择一种扫掠截面规律。")
        if (self.frame == "binormal") != (self.binormal is not None):
            raise ValueError("A fixed binormal direction is required for the binormal frame")
        if self.guide is not None and (self.guide in {self.curve, self.path} or self.frame != "corrected" or self.scale is not None):
            raise ValueError("A boundary guide supplies its own frame and scale")
        return self


BoundarySide = Literal["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]
ContinuityLevel = Literal["g0", "g1", "g2"]


class SurfaceBoundary(Record):
    source: Identifier
    edge: EdgeReference | None = Field(default=None, exclude_if=lambda value: value is None)
    side: BoundarySide | None = Field(default=None, exclude_if=lambda value: value is None)
    support_point: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(default=None, exclude_if=lambda value: value is None)
    continuity: ContinuityLevel = "g0"

    @model_validator(mode="after")
    def check_selection(self):
        if self.edge is not None and (self.side is not None or self.edge.source != self.source):
            raise ValueError("Choose a picked edge on its source or an extreme boundary")
        return self


class SurfaceFill(Record):
    kind: Literal["surface_fill"]
    id: Identifier
    curve: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    boundaries: Annotated[list[SurfaceBoundary], Field(min_length=1, max_length=32)] | None = Field(default=None, exclude_if=lambda value: value is None)
    inner_curves: Annotated[list[Identifier], Field(max_length=8)] = Field(default_factory=list, exclude_if=lambda value: not value)
    passing_points: Annotated[list[Position], Field(max_length=8)] = Field(default_factory=list, exclude_if=lambda value: not value)
    passing_curves: Annotated[list[Identifier], Field(max_length=8)] = Field(default_factory=list, exclude_if=lambda value: not value)
    tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=0.1)] = Field(default=0.001, exclude_if=lambda value: value == 0.001)

    @model_validator(mode="after")
    def check_profile(self):
        if (self.curve is None) == (self.boundaries is None):
            raise ValueError("Choose a closed wire or supported boundaries for filling")
        return self


class BlendBoundary(SurfaceBoundary):
    continuity: Literal["g0", "g1", "g2", "g3"] = "g0"


class BlendCoupling(Record):
    first: Annotated[FiniteFloat, Field(gt=0, lt=1)]
    second: Annotated[FiniteFloat, Field(gt=0, lt=1)]


class BlendTensionLaw(Record):
    kind: Literal["linear", "smoothstep", "cosine_cycle"]
    end: Annotated[FiniteFloat, Field(gt=0, le=3)]

    def at(self, fraction, start):
        if self.kind == "cosine_cycle":
            return start + (self.end - start) * (1 - cos(2 * pi * fraction)) / 2
        weight = fraction if self.kind == "linear" else fraction**2 * (3 - 2*fraction)
        return start + (self.end - start)*weight


class BlendClosingPoints(Record):
    first: Vector
    second: Vector
    plane_anchor: Literal["first", "second"] | None = Field(default=None, exclude_if=lambda v: v is None)

    def anchored_sides(self):
        if self.plane_anchor is None:
            return (0, 1)
        return (0,) if self.plane_anchor == "first" else (1,)


class BlendSpine(Record):
    use: Literal["first", "second", "curve"] = "first"
    source: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def curve_reference(self):
        if (self.use == "curve") != (self.source is not None):
            raise ValueError("外部脊线须指定一条曲线，使用边界作为脊线时只需指定第一边或第二边。")
        return self


class DevelopableBlend(Record):
    start: Literal["both", "free_first", "free_second"] = "both"
    end: Literal["both", "free_first", "free_second"] = "both"
    max_gaussian_per_mm2: Annotated[FiniteFloat, Field(ge=1e-12, le=0.01)] = 1e-7
    flat_tolerance_mm: Annotated[FiniteFloat, Field(ge=0.001, le=1)] | None = Field(default=None, exclude_if=lambda value: value is None)


class SurfaceBlend(Record):
    kind: Literal["surface_blend"]
    id: Identifier
    first: BlendBoundary
    second: BlendBoundary
    first_chain: Annotated[list[BlendBoundary],Field(max_length=15,exclude_if=lambda v:not v)] = Field(default_factory=list)
    second_chain: Annotated[list[BlendBoundary],Field(max_length=15,exclude_if=lambda v:not v)] = Field(default_factory=list)
    closing_points: BlendClosingPoints | None = Field(default=None, exclude_if=lambda value: value is None)
    spine: BlendSpine | None = Field(default=None, exclude_if=lambda value: value is None)
    developable: DevelopableBlend | None = Field(default=None, exclude_if=lambda value: value is None)
    tension_first: Annotated[FiniteFloat, Field(gt=0, le=3)] = 1
    tension_second: Annotated[FiniteFloat, Field(gt=0, le=3)] = 1
    first_law: BlendTensionLaw | None = Field(default=None, exclude_if=lambda value: value is None)
    second_law: BlendTensionLaw | None = Field(default=None, exclude_if=lambda value: value is None)
    coupling_points: Annotated[list[BlendCoupling], Field(max_length=16, exclude_if=lambda value: not value)] = Field(default_factory=list)
    reverse_second: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    position_tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=0.1)] = 0.001
    angle_tolerance: Annotated[FiniteFloat, Field(gt=0, le=10)] = 0.1
    curvature_tolerance: Annotated[FiniteFloat, Field(gt=0, le=1)] = 0.001
    curvature_gradient_tolerance: Annotated[FiniteFloat, Field(ge=1e-9, le=1)] = Field(
        default=0.0001, exclude_if=lambda value: value == 0.0001)


    @field_validator("coupling_points")
    @classmethod
    def ordered_pairs(cls, pairs):
        if any(b.first <= a.first or b.second <= a.second for a,b in zip(pairs,pairs[1:])):
            raise ValueError("两条边上的弧长比例都应由小到大排列，对应点不能重合或交叉。")
        return pairs

    @model_validator(mode="after")
    def spine_conditions(self):
        if self.closing_points and self.closing_points.plane_anchor and not self.spine:
            raise ValueError("由单点定位截面需要指定脊线。")
        if self.developable and (self.kind != "surface_blend" or self.spine or self.first_chain or self.second_chain
                or self.closing_points or self.coupling_points or self.first_law or self.second_law
                or self.tension_first != 1 or self.tension_second != 1):
            raise ValueError("可展桥接使用两条开放单边和单位张力，请单独使用可展配对。")
        if (self.first_chain or self.second_chain) and self.kind != "surface_blend":
            raise ValueError("复合边链仅适用于曲面桥接。")
        if self.spine and (self.coupling_points or self.first_law or self.second_law or
                           self.tension_first != 1 or self.tension_second != 1):
            raise ValueError("脊线法平面决定直纹截面。请选择单一配对方式并使用单位张力。")
        if self.spine and self.kind != "surface_blend":
            raise ValueError("脊线配对仅适用于曲面桥接。")
        return self


class SurfaceMatch(SurfaceBlend):
    kind: Literal["surface_match"]
    plane: PlaneName = "YZ"
    offset: Dimension
    keep: Literal["top", "bottom"] = "top"
    maximum_deviation: Annotated[FiniteFloat, Field(ge=1e-6, le=10)]

    @model_validator(mode="after")
    def separate_supports(self):
        if self.first.source == self.second.source:
            raise ValueError("Surface matching needs two different supports")
        return self


class SurfacePanelRetention(Record):
    sources: Annotated[tuple[Identifier, ...], Field(min_length=2, max_length=16)]
    maximum_deviation: Annotated[FiniteFloat, Field(ge=1e-6, le=10)]

    @model_validator(mode="after")
    def distinct_sources(self):
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("请选择不同的原面作为形状参考。")
        return self


class SurfaceCornerPatch(Record):
    kind: Literal["surface_corner_patch"]
    id: Identifier
    u_min: BlendBoundary
    u_max: BlendBoundary
    v_min: BlendBoundary
    v_max: BlendBoundary
    plane: PlaneName = "XY"
    projection_mode: Literal["aligned", "curved"] = Field(default="aligned", exclude_if=lambda value: value == "aligned")
    panels: tuple[Annotated[int, Field(ge=1, le=4)], Annotated[int, Field(ge=1, le=4)]] = Field(
        default=(1, 1), exclude_if=lambda value: value == (1, 1))
    retention: SurfacePanelRetention | None = Field(default=None, exclude_if=lambda value: value is None)
    position_tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=0.1)] = 0.001
    angle_tolerance: Annotated[FiniteFloat, Field(gt=0, le=10)] = 0.1
    curvature_tolerance: Annotated[FiniteFloat, Field(gt=0, le=1)] = 0.001
    curvature_gradient_tolerance: Annotated[FiniteFloat, Field(ge=1e-9, le=1)] = 0.0001


class SurfaceEdgePair(Record):
    fixed: SurfaceBoundary
    moving: SurfaceBoundary


class SurfaceHeal(SurfaceEdgePair):
    kind: Literal["surface_heal"]
    id: Identifier
    maximum_displacement: Annotated[FiniteFloat, Field(ge=1e-7, le=10)]
    rigid_reference: SurfaceEdgePair | None = Field(default=None, exclude_if=lambda value: value is None)
    frozen_boundary: SurfaceBoundary | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def rigid_pair(self):
        if self.frozen_boundary and (self.rigid_reference or self.frozen_boundary.source != self.moving.source
                                     or self.fixed.source == self.moving.source):
            raise ValueError("Frozen-edge repair needs a boundary on the moving sheet and a separate fixed target.")
        if self.rigid_reference and (self.rigid_reference.moving.source != self.moving.source or
                                     self.fixed.source == self.moving.source or
                                     self.rigid_reference.fixed.source == self.moving.source):
            raise ValueError("Rigid repair needs two edges on the same movable face and separate fixed supports")
        return self


class SurfaceBoundaryCurve(Record):
    kind: Literal["surface_boundary"]
    id: Identifier
    boundary: SurfaceBoundary


class SurfaceExtract(Record):
    kind: Literal["surface_extract"]
    id: Identifier
    surface: Identifier
    point: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(default=None, exclude_if=lambda value: value is None)


class SurfaceDevelop(SurfaceExtract):
    kind: Literal["surface_develop"]
    seam_point: Position | None = Field(default=None, exclude_if=lambda value: value is None)
    flat_tolerance_mm: Annotated[FiniteFloat, Field(ge=0.001, le=1)] = 0.01


class SurfaceUntrim(SurfaceExtract):
    kind: Literal["surface_untrim"]


SurfaceDegree = Annotated[int, Field(ge=1, le=12)]
SurfaceKnot = Annotated[FiniteFloat, Field(gt=0, lt=1)]
SurfaceParameter = Annotated[FiniteFloat, Field(ge=-1000000, le=1000000)]


class SurfaceReparameterize(SurfaceExtract):
    kind: Literal["surface_reparameterize"]
    u_degree: SurfaceDegree | None = Field(default=None, exclude_if=lambda value: value is None)
    v_degree: SurfaceDegree | None = Field(default=None, exclude_if=lambda value: value is None)
    u_knots: Annotated[list[SurfaceKnot], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)
    v_knots: Annotated[list[SurfaceKnot], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)
    bounds: tuple[SurfaceParameter, SurfaceParameter, SurfaceParameter, SurfaceParameter] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def ordered_refinement(self):
        if self.bounds and min(self.bounds[1] - self.bounds[0], self.bounds[3] - self.bounds[2]) < 1e-6:
            raise ValueError("Each new surface parameter interval must have a length of at least 0.000001")
        for knots in (self.u_knots, self.v_knots):
            if any(second - first < 1e-7 for first, second in zip([0, *knots], [*knots, 1])):
                raise ValueError("Knot fractions must be sorted and separated from each other and the endpoints")
        if not any((self.u_degree, self.v_degree, self.u_knots, self.v_knots, self.bounds)):
            raise ValueError("Specify a target degree, additional knots, or a new parameter domain")
        return self


class SurfaceSimplify(Record):
    kind: Literal["surface_simplify"]
    id: Identifier
    surface: Identifier
    short_edge_length: Dimension | None = Field(default=None, exclude_if=lambda value: value is None)
    protected_edges: Annotated[list[EdgeReference], Field(max_length=32)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def check_protected_edges(self):
        if self.protected_edges and (self.short_edge_length is None or any(e.source != self.surface for e in self.protected_edges)):
            raise ValueError("冻结边必须来自待处理的曲面，并指定短边长度。")
        return self


class SurfaceRemoveFaces(Record):
    kind: Literal["surface_remove_faces"]
    id: Identifier
    surface: Identifier
    points: Annotated[list[tuple[FiniteFloat, FiniteFloat, FiniteFloat]], Field(min_length=1, max_length=16)]


class SurfaceFillet(Record):
    kind: Literal["surface_fillet"]
    id: Identifier
    boundary: SurfaceBoundary
    radius: Dimension
    end_radius: Dimension | None = Field(default=None, exclude_if=lambda value: value is None)


class SurfaceCorner(Record):
    kind: Literal["surface_corner"]
    id: Identifier
    surface: Identifier
    point: Position
    radius: Dimension


UVFraction = Annotated[FiniteFloat, Field(ge=0, le=1)]


class LaminatePly(Record):
    id: Identifier
    material: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    thickness: Dimension
    angle: Annotated[FiniteFloat, Field(ge=-180, le=180)]
    density_kg_m3: Annotated[FiniteFloat, Field(ge=0.01, le=30000)]
    coverage: tuple[UVFraction, UVFraction, UVFraction, UVFraction] = Field(
        default=(0, 1, 0, 1), exclude_if=lambda value: value == (0, 1, 0, 1),
    )

    @model_validator(mode="after")
    def positive_coverage(self):
        if min(self.coverage[1] - self.coverage[0], self.coverage[3] - self.coverage[2]) < 1e-6:
            raise ValueError("Every ply needs positive U and V coverage")
        return self


class LaminateZone(Record):
    id: Identifier
    bounds: tuple[UVFraction, UVFraction, UVFraction, UVFraction] = (0, 1, 0, 1)
    plies: Annotated[list[LaminatePly], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def usable_zone(self):
        if min(self.bounds[1] - self.bounds[0], self.bounds[3] - self.bounds[2]) < 1e-6:
            raise ValueError("Each laminate zone needs positive U and V ranges")
        if len({ply.id for ply in self.plies}) != len(self.plies):
            raise ValueError("Ply identifiers must be unique within a zone")
        for inner, outer in zip(self.plies, self.plies[1:]):
            if any(not inner.coverage[i] - 1e-9 <= outer.coverage[i] <= outer.coverage[i + 1] <= inner.coverage[i + 1] + 1e-9
                   for i in (0, 2)):
                raise ValueError(f"Ply {outer.id} must lie entirely over ply {inner.id}")
        return self


class SphericalDrape(Record):
    seed: tuple[UVFraction, UVFraction] = (0.5, 0.5)
    samples: Annotated[int, Field(ge=9, le=41)] = 17
    maximum_shear_deg: Annotated[FiniteFloat, Field(gt=0, le=90)] = 15
    maximum_strain_percent: Annotated[FiniteFloat, Field(gt=0, le=100)] = 8


class LaminateCut(Record):
    id: Identifier
    zone: Identifier
    axis: Literal["U", "V"]
    station: UVFraction


class LaminateLap(Record):
    id: Identifier
    source_zone: Identifier
    receiving_zone: Identifier
    width_mm: Annotated[FiniteFloat, Field(gt=0, le=10000)]


class EnergyDrape(Record):
    guide: Identifier
    samples: Annotated[int, Field(ge=7, le=21)] = 9
    lock_angle_deg: Annotated[FiniteFloat, Field(gt=0, lt=89)] = 20
    maximum_strain_percent: Annotated[FiniteFloat, Field(gt=0, le=60)] = 4
    warp_stiffness: Annotated[FiniteFloat, Field(gt=0, le=1e8)] = 150
    weft_stiffness: Annotated[FiniteFloat, Field(gt=0, le=1e8)] = 110
    shear_stiffness: Annotated[FiniteFloat, Field(gt=0, le=1e8)] = 2
    bending_stiffness: Annotated[FiniteFloat, Field(gt=0, le=1e8)] = 0.02
    slip_stiffness: Annotated[FiniteFloat, Field(gt=0, le=1e8)] = 0.15
    wrinkle_wavelength_mm: Annotated[FiniteFloat, Field(gt=0, le=1000)] = 2
    cuts: Annotated[list[LaminateCut], Field(max_length=12)] = Field(default_factory=list)
    laps: Annotated[list[LaminateLap], Field(max_length=8)] = Field(default_factory=list)


class ToolTarget(Record):
    id: Identifier
    nominal: PointSelection
    measured_mm: Vector


class PlyPlacement(Record):
    tool: Identifier
    tolerance_mm: Annotated[FiniteFloat, Field(gt=0, le=10)] = .1
    chord_mm: Annotated[FiniteFloat, Field(ge=.001, le=2)] = .05
    targets: Annotated[list[ToolTarget], Field(min_length=3, max_length=16)]

    @model_validator(mode="after")
    def distinct_targets(self):
        if len({item.id for item in self.targets}) != len(self.targets):
            raise ValueError("工装配准靶标的标识必须唯一。")
        return self


class CompositeLaminate(Record):
    kind: Literal["composite_laminate"]
    id: Identifier
    surface: Identifier
    point: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = Field(default=None, exclude_if=lambda value: value is None)
    zones: Annotated[list[LaminateZone], Field(min_length=1, max_length=12)]
    angle_limit_deg: Annotated[FiniteFloat, Field(ge=0, le=90)] = 5
    drop_limit_mm: Annotated[FiniteFloat, Field(ge=0, le=100)] = 1
    minimum_drop_spacing_mm: Annotated[FiniteFloat, Field(ge=0, le=100000)] = Field(default=0, exclude_if=lambda value: value == 0)
    inward: bool = Field(default=False, exclude_if=lambda value: not value)
    spherical_drape: SphericalDrape | None = Field(default=None, exclude_if=lambda value: value is None)
    energy_drape: EnergyDrape | None = Field(default=None, exclude_if=lambda value: value is None)
    placement: PlyPlacement | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def unique_zones(self):
        if len({zone.id for zone in self.zones}) != len(self.zones):
            raise ValueError("Laminate zone identifiers must be unique")
        if sum(len(zone.plies) for zone in self.zones) > 128:
            raise ValueError("A laminate can contain at most 128 plies")
        if self.energy_drape:
            if self.spherical_drape or self.energy_drape.guide == self.surface:
                raise ValueError("Choose one drape model and a separate guide curve")
            zones = {zone.id: zone for zone in self.zones}
            choices = self.energy_drape.cuts + self.energy_drape.laps
            if len({item.id for item in choices}) != len(choices) or any(lap.id in zones for lap in self.energy_drape.laps):
                raise ValueError("Cut and overlap identifiers must be unique")
            if len({(cut.zone, cut.axis, cut.station) for cut in self.energy_drape.cuts}) != len(self.energy_drape.cuts):
                raise ValueError("Each cut needs a distinct location in its zone")
            for cut in self.energy_drape.cuts:
                axis = 0 if cut.axis == "U" else 2
                if cut.zone not in zones or not zones[cut.zone].bounds[axis] < cut.station < zones[cut.zone].bounds[axis+1]:
                    raise ValueError(f"Cut {cut.id} must cross the interior of its zone")
            for lap in self.energy_drape.laps:
                if lap.source_zone == lap.receiving_zone or set((lap.source_zone, lap.receiving_zone)) - zones.keys():
                    raise ValueError(f"Overlap {lap.id} needs two existing zones")
        return self


class SurfaceControlNet(Record):
    kind: Literal["surface_control_net"]
    id: Identifier
    poles: Annotated[list[Annotated[list[Position], Field(min_length=2, max_length=16)]], Field(min_length=2, max_length=16)]
    degrees: tuple[Annotated[int, Field(ge=1, le=12)], Annotated[int, Field(ge=1, le=12)]] = (3, 3)
    periodic: tuple[bool, bool] = Field(default=(False, False), exclude_if=lambda value: not any(value))
    weights: list[list[Annotated[FiniteFloat, Field(gt=0, le=1000)]]] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_grid(self):
        rows, columns = len(self.poles), len(self.poles[0])
        if any(len(row) != columns for row in self.poles) or not (self.degrees[0] < rows and self.degrees[1] < columns):
            raise ValueError("A rectangular control net needs more poles than its degree in each direction")
        if self.weights is not None and (len(self.weights) != rows or any(len(row) != columns for row in self.weights)):
            raise ValueError("Each surface control point needs one positive weight")
        return self


class SurfacePoleEdit(Record):
    kind: Literal["surface_pole_edit"]
    id: Identifier
    surface: Identifier
    u: Annotated[int, Field(ge=1, le=128)]
    v: Annotated[int, Field(ge=1, le=128)]
    displacement: Position


class SurfaceRegionDeform(Record):
    kind: Literal["surface_region_deform"]
    id: Identifier
    surface: Identifier
    driver: AxisName = "X"
    motion: AxisName = "Z"
    amplitude: Annotated[FiniteFloat, Field(ge=-1000, le=1000)] = 1.0
    maximum_deviation: Annotated[FiniteFloat, Field(gt=0, le=1000)] = 1.0
    tolerance: Annotated[FiniteFloat, Field(ge=1e-7, le=0.01)] = 1e-5
    continuity: Literal["preserve", "g2", "g3"] = "preserve"
    periodic_pole: tuple[Annotated[int, Field(ge=1)], Annotated[int, Field(ge=1)]] | None = Field(
        default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def cross_axis(self):
        if (self.periodic_pole is None and self.driver == self.motion) or self.amplitude == 0:
            raise ValueError("联动变形需要不同的基准轴和位移轴，以及非零幅值。")
        return self


class SurfaceCap(Record):
    kind: Literal["surface_cap"]
    id: Identifier
    edge: EdgeReference
    construction: Literal["fill", "support"] = Field(default="fill", exclude_if=lambda value: value == "fill")
    continuity: ContinuityLevel = "g0"
    tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=0.1)] = 0.001


class SurfaceJoin(Record):
    kind: Literal["surface_join"]
    id: Identifier
    surfaces: Annotated[list[Identifier], Field(min_length=2, max_length=32)]
    tolerance: Annotated[FiniteFloat, Field(ge=1e-7, le=1)] = Field(default=1e-6, exclude_if=lambda value: value == 1e-6)
    angle_tolerance: Annotated[FiniteFloat, Field(gt=0, le=30)] | None = Field(default=None, exclude_if=lambda value: value is None)


class SurfaceTrim(Record):
    kind: Literal["surface_trim"]
    id: Identifier
    surface: Identifier
    plane: PlaneName = "XY"
    offset: Dimension = 0
    keep: Literal["top", "bottom"] = "top"
    tool: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    witness: Position | None = Field(default=None, exclude_if=lambda value: value is None)
    witnesses: Annotated[list[Position], Field(min_length=2, max_length=8)] | None = Field(default=None, exclude_if=lambda value: value is None)
    keep_all: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def select_method(self):
        modes = sum((self.witness is not None, self.witnesses is not None, self.keep_all))
        if modes != (1 if self.tool else 0) or self.tool == self.surface:
            raise ValueError("A cutter requires a distinct tool and one region selection method")
        return self


class SurfaceExtend(Record):
    kind: Literal["surface_extend"]
    id: Identifier
    surface: Identifier
    side: Literal["u_min", "u_max", "v_min", "v_max"] = "u_max"
    distance: Dimension


class SurfaceOffset(Record):
    kind: Literal["surface_offset"]
    id: Identifier
    surface: Identifier
    distance: Dimension


class SurfaceThicken(Record):
    kind: Literal["surface_thicken"]
    id: Identifier
    surface: Identifier
    thickness: Dimension


class SurfaceClose(Record):
    kind: Literal["surface_close"]
    id: Identifier
    surface: Identifier


CURVE_FEATURES = (Curve, CurveExtend, CurveProjection, SurfaceIntersection, SurfaceBoundaryCurve)
SURFACE_FEATURES = (SurfaceExtrude, SurfaceRevolve, SurfaceLoft, SurfaceSweep, SurfaceFill, SurfaceCap, SurfaceJoin, SurfaceTrim, SurfaceExtend,
                    SurfaceOffset, SurfaceBlend, SurfaceHeal, SurfaceExtract, SurfaceDevelop, SurfaceUntrim, SurfaceSimplify, SurfaceFillet,
                    SurfaceControlNet, SurfacePoleEdit, SurfaceRemoveFaces, SurfaceReparameterize, SurfaceMatch, SurfaceCorner,
                    SurfaceCornerPatch, SurfaceRegionDeform, ScanCylinder, ScanFreeform)


Feature = Annotated[
    LayoutView | Sketch | ConstrainedSketch | DatumPoint | DatumAxis | DatumPlane | CoordinateSystem | Extrude | Revolve | Loft | Sweep | Boolean | Transform | Mirror
    | RectangularPattern | CircularPattern | Holes | EdgeTreatment | Pocket | Groove | Rib | Shell | DraftFaces | SheetMetal | SheetTray | RolledWall | ConicalHopper | CircularFlange
    | SheetEmboss | CompositeLaminate | MoldTooling | StructuralFrame | RecognizedSheet | ScanCylinder | ScanFreeform | SubdivisionCage | BranchedCage | AssetImport
    | Curve | CurveExtend | CurveProjection | SurfaceIntersection | SurfaceExtrude | SurfaceRevolve | SurfaceLoft
    | SurfaceSweep | SurfaceFill | SurfaceCap | SurfaceJoin | SurfaceTrim | SurfaceExtend | SurfaceOffset | SurfaceThicken | SurfaceClose
    | SurfaceBlend | SurfaceHeal | SurfaceBoundaryCurve | SurfaceExtract | SurfaceDevelop | SurfaceUntrim | SurfaceSimplify | SurfaceFillet
    | SurfaceControlNet | SurfacePoleEdit | SurfaceRemoveFaces | SurfaceReparameterize | SurfaceMatch | SurfaceCorner | SurfaceCornerPatch
    | SurfaceRegionDeform,
    Field(discriminator="kind"),
]


def references(feature: Feature) -> tuple[str, ...]:
    """Return the features whose geometry this feature consumes."""
    support = getattr(feature, "support", None)
    local = (support.source,) if isinstance(support, (PlanarFaceReference, DatumPlaneReference)) else ()
    axis = getattr(feature, "axis", None)
    orientation = (axis.source,) if isinstance(axis, DatumAxisReference) else ()
    if isinstance(feature, LayoutView):
        return local
    if isinstance(feature, DatumPoint) and feature.layout:
        return (feature.layout.source,)
    if isinstance(feature, DatumAxis):
        return tuple(item.source for item in (feature.start, feature.end) if isinstance(item, DatumPointReference))
    if isinstance(feature, DatumPlane):
        points = feature.through or (feature.origin,)
        return (*local, *(item.source for item in points if isinstance(item, DatumPointReference)))
    if isinstance(feature, CoordinateSystem):
        return (feature.origin.source,) if isinstance(feature.origin, DatumPointReference) else ()
    if isinstance(feature, Extrude) and feature.up_to:
        return (feature.sketch, feature.up_to.source)
    if isinstance(feature, (Extrude, Revolve, Sweep)):
        return (feature.sketch, *orientation)
    if isinstance(feature, Loft):
        return (*feature.sections, *((feature.guides or ()) if isinstance(feature, SurfaceLoft) else ()))
    if isinstance(feature, Boolean):
        return (feature.base, feature.tool)
    if isinstance(feature, (Transform, Mirror, RectangularPattern, CircularPattern)):
        return (feature.source, *orientation, *local)
    if isinstance(feature, (Holes, Rib, DraftFaces)):
        return (feature.body, *local)
    if isinstance(feature, MoldTooling):
        return (feature.body, feature.parting_surface) if feature.parting_surface else (feature.body,)
    if isinstance(feature, StructuralFrame):
        return (feature.skeleton,)
    if isinstance(feature, CircularFlange):
        ref = feature.attachment
        return (ref.edge.source if isinstance(ref, FlangePickedRim) else ref.face.source,)
    if isinstance(feature, ConicalHopper) and isinstance(feature.profile, HopperRims):
        return tuple(ref if isinstance(ref, str) else ref.source for ref in (feature.profile.start, feature.profile.end))
    if isinstance(feature, RolledWall) and isinstance(feature.profile, RollEdge):
        source = feature.profile.source
        return (source if isinstance(source, str) else source.source,)
    if isinstance(feature, RecognizedSheet):
        return (feature.source,)
    if isinstance(feature, ScanFreeform):
        return tuple(scan.source for scan in [*feature.scans, *feature.check_scans])
    if isinstance(feature, ScanCylinder):
        return tuple(scan.source for scan in feature.scans)
    if isinstance(feature, (EdgeTreatment, Shell, SheetEmboss)):
        return (feature.body,)
    if isinstance(feature, (Pocket, Groove)):
        return (feature.body, feature.sketch, *orientation)
    if isinstance(feature, ConstrainedSketch):
        return (*local, *(item.reference.source for item in feature.projections))
    if isinstance(feature, Sketch):
        return local
    if isinstance(feature, Curve) and feature.helix and isinstance(feature.helix.axis, DatumAxisReference):
        return (feature.helix.axis.source,)
    if isinstance(feature, CurveProjection):
        return (feature.curve, feature.target)
    if isinstance(feature, SurfaceIntersection):
        return (feature.first, feature.second)
    if isinstance(feature, SurfaceSweep):
        return (feature.curve, feature.path, feature.guide) if feature.guide else (feature.curve, feature.path)
    if isinstance(feature, (CurveExtend, SurfaceExtrude, SurfaceRevolve)):
        return (feature.curve, *orientation)
    if isinstance(feature, SurfaceFill):
        outer = (feature.curve,) if feature.curve else tuple(item.source for item in feature.boundaries)
        return (*outer, *feature.inner_curves, *feature.passing_curves)
    if isinstance(feature, SurfaceBlend):
        sources = (feature.first.source, feature.second.source, *(b.source for b in (*feature.first_chain,*feature.second_chain)))
        return (*sources,feature.spine.source) if feature.spine and feature.spine.source else sources
    if isinstance(feature, SurfaceCornerPatch):
        supports = (item.source for item in (feature.u_min, feature.u_max, feature.v_min, feature.v_max))
        return tuple(dict.fromkeys((*supports, *(feature.retention.sources if feature.retention else ()))))
    if isinstance(feature, SurfaceHeal):
        sources = (feature.fixed.source, feature.moving.source)
        return (*sources, feature.rigid_reference.fixed.source) if feature.rigid_reference else sources
    if isinstance(feature, (SurfaceBoundaryCurve, SurfaceFillet)):
        return (feature.boundary.source,)
    if isinstance(feature, SurfaceCap):
        return (feature.edge.source,)
    if isinstance(feature, SurfaceJoin):
        return tuple(feature.surfaces)
    if isinstance(feature, SurfaceTrim) and feature.tool:
        return (feature.surface, feature.tool)
    if isinstance(feature, CompositeLaminate):
        targets = feature.placement.targets if feature.placement else ()
        return (feature.surface, *((feature.energy_drape.guide,) if feature.energy_drape else ()),
                *(t.nominal.source for t in targets if isinstance(t.nominal, DatumPointReference)))
    if isinstance(feature, (SurfaceTrim, SurfaceExtend, SurfaceOffset, SurfaceThicken, SurfaceClose, SurfaceExtract, SurfaceSimplify,
                            SurfacePoleEdit, SurfaceRemoveFaces, SurfaceCorner, SurfaceRegionDeform)):
        return (feature.surface,)
    return ()


def feature_closure(features, outputs):
    indexed = {feature.id: feature for feature in features}
    pending = list(outputs)
    seen = set()
    while pending:
        identifier = pending.pop()
        if identifier in seen:
            continue
        if identifier not in indexed:
            raise ValueError(f"Feature {identifier} does not exist in the model")
        seen.add(identifier)
        pending.extend(references(indexed[identifier]))
    return [feature for feature in features if feature.id in seen]


def suppression_source(feature: Feature) -> Identifier | None:
    if isinstance(feature, (Holes, EdgeTreatment, Shell, Pocket, Groove, Rib, DraftFaces, SheetEmboss, MoldTooling)):
        return feature.body
    if isinstance(feature, (Transform, Mirror, RectangularPattern, CircularPattern)):
        return feature.source
    if isinstance(feature, Boolean):
        return feature.base
    if isinstance(feature, SurfaceHeal) and feature.frozen_boundary:
        return feature.moving.source
    if isinstance(feature, SurfaceCap):
        return feature.edge.source
    if isinstance(feature, SurfaceSimplify) and feature.short_edge_length is not None:
        return feature.surface
    if isinstance(feature, (SurfaceTrim, SurfaceExtend, SurfaceOffset)):
        return feature.surface
    if isinstance(feature, CurveExtend):
        return feature.curve
    return None


CheckExpression = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class DesignCheck(Record):
    id: Identifier
    left: CheckExpression
    relation: Literal["lt", "le", "eq", "ge", "gt"]
    right: CheckExpression
    severity: Literal["warning", "error"] = "warning"


class PartMaterial(Record):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    density_kg_m3: Annotated[FiniteFloat, Field(gt=0, le=100000)]
    young_modulus_mpa: Annotated[FiniteFloat, Field(gt=0, le=1e7)] | None = None
    poisson_ratio: Annotated[FiniteFloat, Field(gt=-1, lt=0.499)] | None = None

    @model_validator(mode="after")
    def elastic_pair(self):
        if (self.young_modulus_mpa is None) != (self.poisson_ratio is None):
            raise ValueError("Define both elastic properties or omit both")
        return self


class FeatureTemplate(Record):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    outputs: Annotated[list[Identifier], Field(min_length=1, max_length=16)]
    parameters: Annotated[dict[Identifier, Identifier], Field(max_length=32)] = Field(default_factory=dict)
    planes: Annotated[dict[Identifier, Identifier], Field(max_length=16)] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_inputs(self):
        if (len(set(self.outputs)) != len(self.outputs) or len(set(self.parameters.values())) != len(self.parameters)
                or len(set(self.planes.values())) != len(self.planes)):
            raise ValueError("Template outputs and input targets must be distinct")
        return self


class SurfaceToleranceMark(Record):
    kind: Literal["flatness", "surface_profile"]
    id: Identifier
    reference: PlanarFaceReference
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]


class DiameterMark(Record):
    kind: Literal["diameter"]
    id: Identifier
    reference: EdgeReference


class DatumMark(Record):
    kind: Literal["datum"]
    id: Identifier
    reference: PlanarFaceReference | EdgeReference
    letter: Annotated[str, StringConstraints(pattern=r"^[A-Z]$")]


class OrientationMark(Record):
    kind: Literal["parallelism", "perpendicularity"]
    id: Identifier
    reference: PlanarFaceReference
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]
    datums: Annotated[list[Identifier], Field(min_length=1, max_length=1)]


class PositionMark(Record):
    kind: Literal["position"]
    id: Identifier
    reference: EdgeReference
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]
    datums: Annotated[list[Identifier], Field(min_length=1, max_length=3)]
    material: Literal["MMC", "LMC"] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def distinct_datums(self):
        if len(set(self.datums)) != len(self.datums):
            raise ValueError("Each datum in the position tolerance frame must be distinct")
        return self


class CylindricityMark(Record):
    kind: Literal["cylindricity"]
    id: Identifier
    reference: EdgeReference
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]


class RunoutMark(Record):
    kind: Literal["circular_runout", "total_runout"]
    id: Identifier
    reference: EdgeReference
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]
    datums: Annotated[list[Identifier], Field(min_length=1, max_length=1)]


ManufacturingMark = Annotated[
    SurfaceToleranceMark | DiameterMark | DatumMark | OrientationMark | PositionMark | CylindricityMark | RunoutMark,
    Field(discriminator="kind"),
]


MachineCoordinate = Annotated[FiniteFloat, Field(ge=-100000, le=100000)]
MachineLength = Annotated[FiniteFloat, Field(ge=0.001, le=100000)]
MachinePoint = tuple[MachineCoordinate, MachineCoordinate, MachineCoordinate]


class MachiningBox(Record):
    origin: MachinePoint
    size: tuple[MachineLength, MachineLength, MachineLength]


class MachiningTool(Record):
    number: Annotated[int, Field(ge=1, le=99)]
    diameter_mm: MachineLength
    gauge_mm: MachineLength
    holder_diameter_mm: MachineLength
    holder_length_mm: MachineLength = 20
    tip: Literal["flat", "ball"] = Field(default="flat", exclude_if=lambda value: value == "flat")
    length_compensation_mm: Annotated[FiniteFloat, Field(ge=-1000, le=1000)] = Field(default=0, exclude_if=lambda value: value == 0)

    @model_validator(mode="after")
    def holder(self):
        if self.holder_diameter_mm < self.diameter_mm:
            raise ValueError("The holder diameter must be at least the cutter diameter")
        return self


class CuttingOperation(Record):
    id: Identifier
    tool: Annotated[int, Field(ge=1, le=99)]
    feed_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    spindle_rpm: Annotated[int, Field(ge=1, le=100000)]


class MachiningOperation(CuttingOperation):
    bottom_mm: MachineCoordinate


class DrillOperation(MachiningOperation):
    centers: Annotated[list[tuple[MachineCoordinate, MachineCoordinate]], Field(min_length=1, max_length=32)]


class MillingOperation(MachiningOperation):
    kind: Literal["mill"]
    path: Annotated[list[tuple[MachineCoordinate, MachineCoordinate]], Field(min_length=2, max_length=48)]
    step_down_mm: MachineLength
    plunge_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]


class PocketMilling(CuttingOperation):
    kind: Literal["pocket_mill"]
    floor: PlanarFaceReference
    step_down_mm: MachineLength
    step_over_mm: MachineLength
    wall_allowance_mm: Annotated[FiniteFloat, Field(ge=0, le=100)] = 0
    plunge_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    finish_feed_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]


RotaryCoordinate = Annotated[FiniteFloat, Field(ge=-1080, le=1080)]


class FiveAxisSetup(Record):
    pivot_mm: MachinePoint = (0, 0, 0)
    g54_machine_mm: MachinePoint = (0, 0, 0)
    rotary_offsets_mm: tuple[MachineCoordinate, MachineCoordinate] = (0, 0)
    linear_joint_limits: MachiningBox
    a_limits_deg: tuple[RotaryCoordinate, RotaryCoordinate] = (-90, 90)
    c_limits_deg: tuple[RotaryCoordinate, RotaryCoordinate] = (-180, 180)
    rotary_feed_deg_min: Annotated[FiniteFloat, Field(gt=0, le=36000)] = 900
    simulation_grid_mm: Annotated[FiniteFloat, Field(ge=0.05, le=10)] = 0.25

    @model_validator(mode="after")
    def axis_ranges(self):
        if any(a >= b or not a <= 0 <= b for a, b in (self.a_limits_deg, self.c_limits_deg)):
            raise ValueError("Rotary joint ranges must be increasing and contain the neutral pose")
        return self


class SurfacePocket(CuttingOperation):
    kind: Literal["surface_pocket"]
    support_point: MachinePoint
    step_down_mm: MachineLength
    step_over_mm: MachineLength
    finish_feed_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    plunge_mm_min: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    finishing_clearance_mm: Annotated[FiniteFloat, Field(ge=0, le=5)] = 0.01
    roughing_allowance_mm: Annotated[FiniteFloat, Field(ge=0, le=20)] = 0.2


class MachinePose(Record):
    point_mm: MachinePoint
    a_deg: RotaryCoordinate = 0
    c_deg: RotaryCoordinate = 0
    cutting: bool = False


class MultiAxisPath(CuttingOperation):
    kind: Literal["axis_path"]
    poses: Annotated[list[MachinePose], Field(min_length=2, max_length=64)]

    @model_validator(mode="after")
    def motion(self):
        if self.poses[0].cutting:
            raise ValueError("The first tool pose is the approach position")
        return self


class MachiningPlan(Record):
    id: Identifier
    target: Identifier
    stock: MachiningBox
    fixtures: Annotated[list[MachiningBox], Field(max_length=12, exclude_if=lambda value: not value)] = Field(default_factory=list)
    work_origin: MachinePoint = (0, 0, 0)
    travel_wcs: MachiningBox | None = Field(default=None, exclude_if=lambda value: value is None)
    machine: FiveAxisSetup | None = Field(default=None, exclude_if=lambda value: value is None)
    safe_z_mm: MachineCoordinate
    tools: Annotated[list[MachiningTool], Field(min_length=1, max_length=12)]
    operations: Annotated[list[DrillOperation | MillingOperation | PocketMilling | SurfacePocket | MultiAxisPath],
                          Field(min_length=1, max_length=12)]
    volume_tolerance_mm3: Annotated[FiniteFloat, Field(ge=1e-8, le=10000)] = 1e-5

    @model_validator(mode="after")
    def unique_setup(self):
        tools = {tool.number for tool in self.tools}
        if len(tools) != len(self.tools) or len({item.id for item in self.operations}) != len(self.operations):
            raise ValueError("Tool numbers and operation identifiers must be unique")
        if any(item.tool not in tools for item in self.operations):
            raise ValueError("Each machining operation needs a tool in its setup")
        if any(isinstance(item, PocketMilling) and item.floor.source != self.target for item in self.operations):
            raise ValueError("The pocket floor must belong to the finished output of the plan")
        multi_axis = [item for item in self.operations if isinstance(item, (SurfacePocket, MultiAxisPath))]
        if multi_axis and self.machine is None:
            raise ValueError("Multi-axis finishing uses a machine with rotary and linear joint limits")
        if self.machine and len(multi_axis) != len(self.operations):
            raise ValueError("This machine uses surface pockets and explicit multi-axis paths")
        if not self.machine and self.volume_tolerance_mm3 > 1:
            raise ValueError("Three-axis exact milling accepts at most 1 cubic millimetre of volume tolerance")
        ball = {tool.number for tool in self.tools if tool.tip == "ball" and tool.gauge_mm > tool.diameter_mm / 2}
        if any(item.tool not in ball for item in multi_axis):
            raise ValueError("Use a ball endmill with sufficient flute length for the multi-axis program")
        if sum(len(item.centers if isinstance(item, DrillOperation) else item.path) for item in self.operations
               if isinstance(item, (DrillOperation, MillingOperation))) > 128:
            raise ValueError("A machining setup can contain at most 128 program locations")
        return self


class TurningTool(Record):
    number: Annotated[int, Field(ge=1, le=99)]
    width_mm: MachineLength
    projection_mm: MachineLength
    holder_width_mm: MachineLength


class TurningPass(Record):
    id: Identifier
    kind: Literal["outside", "groove", "partoff"]
    tool: Annotated[int, Field(ge=1, le=99)]
    start_mm: Annotated[FiniteFloat, Field(ge=0, le=100000)]
    end_mm: MachineLength
    diameter_mm: Annotated[FiniteFloat, Field(ge=0, le=100000)]
    radial_step_mm: MachineLength = 2
    feed_mm_min: Annotated[FiniteFloat, Field(gt=0, le=100000)]
    spindle_rpm: Annotated[int, Field(ge=1, le=100000)]


class TurretPose(Record):
    time_s: Annotated[FiniteFloat, Field(ge=0, le=86400)]
    center_mm: MachinePoint


class TurretTrack(Record):
    id: Identifier
    envelope_radius_mm: MachineLength
    poses: Annotated[list[TurretPose], Field(min_length=2, max_length=60)]

    @model_validator(mode="after")
    def ordered(self):
        if any(b.time_s <= a.time_s for a,b in zip(self.poses,self.poses[1:])):
            raise ValueError("刀塔轨迹时刻应严格递增。")
        return self


class TurningPlan(Record):
    kind: Literal["lathe"]
    id: Identifier
    target: Identifier
    work_origin: MachinePoint = (0,0,0)
    stock_diameter_mm: MachineLength
    stock_length_mm: MachineLength
    stickout_mm: MachineLength
    chuck_outer_diameter_mm: MachineLength
    approach_mm: MachineLength = 3
    tools: Annotated[list[TurningTool], Field(min_length=1, max_length=12)]
    operations: Annotated[list[TurningPass], Field(min_length=1,max_length=24)]
    turrets: Annotated[list[TurretTrack], Field(max_length=2,exclude_if=lambda v:not v)] = Field(default_factory=list)

    @model_validator(mode="after")
    def setup(self):
        tools={item.number:item for item in self.tools}
        if self.stickout_mm>=self.stock_length_mm or self.chuck_outer_diameter_mm<=self.stock_diameter_mm:
            raise ValueError("卡爪外径须大于棒料直径，棒料应伸入卡爪内。")
        if len(tools)!=len(self.tools) or len({op.id for op in self.operations})!=len(self.operations):
            raise ValueError("车刀号与各工序 ID 必须唯一。")
        for op in self.operations:
            if op.tool not in tools or not (op.start_mm<op.end_mm<=self.stock_length_mm):
                raise ValueError("车削工序应引用已有车刀，轴向范围应在棒料之内。")
            if op.diameter_mm>=self.stock_diameter_mm or (op.diameter_mm==0)!=(op.kind=="partoff"):
                raise ValueError("切断终径为零，外圆与槽底直径应为正且小于毛坯直径。")
            if op.kind!="outside" and op.end_mm-op.start_mm+1e-7<tools[op.tool].width_mm:
                raise ValueError("槽或切断宽度应容纳刀片。")
            if op.kind=="partoff" and abs(op.end_mm-op.start_mm-tools[op.tool].width_mm)>1e-7:
                raise ValueError("末道切断使用一次径向进刀，宽度应等于切断刀片宽度。")
        if self.operations[-1].kind!="partoff" or any(op.kind=="partoff" for op in self.operations[:-1]):
            raise ValueError("末道工序应切断成品，前序仍需保持棒料连接。")
        if self.turrets and (len(self.turrets)!=2 or self.turrets[0].id==self.turrets[1].id):
            raise ValueError("多滑板校核需提供两个不同刀塔的同一时间基准轨迹。")
        return self


class ExperimentFactor(Record):
    parameter: Identifier
    levels: Annotated[list[ParameterValue], Field(min_length=2, max_length=12)]

    @model_validator(mode="after")
    def different_levels(self):
        if any(level in self.levels[:i] for i, level in enumerate(self.levels)):
            raise ValueError("同一试验因素应使用不同的水平。")
        return self


class CantileverRule(Record):
    span_axis: AxisName
    load_axis: AxisName
    end_force_n: Annotated[FiniteFloat, Field(gt=0, le=1e9)]
    allowable_mpa: Annotated[FiniteFloat, Field(gt=0, le=1e6)]
    deflection_limit_mm: Annotated[FiniteFloat, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def transverse_load(self):
        if self.span_axis == self.load_axis:
            raise ValueError("梁轴和横向载荷方向必须垂直。")
        return self


class DesignExperiment(Record):
    id: Identifier
    name: PublicationName
    rule_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    factors: Annotated[list[ExperimentFactor], Field(min_length=1, max_length=4)]
    configurations: Annotated[list[Identifier], Field(max_length=12)] = Field(default_factory=list)
    cantilever: CantileverRule

    def trial_count(self):
        return max(1, len(self.configurations)) * prod(len(factor.levels) for factor in self.factors)

    @model_validator(mode="after")
    def independent_factors(self):
        if len(set(self.configurations)) != len(self.configurations):
            raise ValueError("试验中的配置不可重复。")
        if len({factor.parameter for factor in self.factors}) != len(self.factors):
            raise ValueError("试验因素的参数不可重复。")
        return self


class CatalogOrigin(Record):
    library_project: UUID
    catalog: Identifier
    edition: Annotated[int, Field(ge=1)]
    entry: Identifier
    part_number: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    category: Annotated[str, StringConstraints(min_length=1, max_length=120)]


class GeometrySet(Record):
    id: Identifier
    name: PublicationName
    kind: Literal["geometrical", "ordered"] = "geometrical"
    parent: Identifier | None = None
    members: list[Identifier] = Field(default_factory=list)


class PartSettings(Record):
    geometry_sets: Annotated[list[GeometrySet], Field(max_length=128)] = Field(
        default_factory=list, exclude_if=lambda values: not values)
    catalog_origin: CatalogOrigin | None = Field(default=None, exclude_if=lambda v:v is None)
    parameters: dict[Identifier, ParameterValue] = Field(default_factory=dict)
    configurations: Annotated[dict[Identifier, dict[Identifier, ParameterValue]], Field(max_length=64)] = Field(
        default_factory=dict, exclude_if=lambda value: not value,
    )
    active_configuration: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    design_checks: Annotated[list[DesignCheck], Field(max_length=64)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    material: PartMaterial | None = Field(default=None, exclude_if=lambda value: value is None)
    templates: Annotated[dict[Identifier, FeatureTemplate], Field(max_length=32)] = Field(
        default_factory=dict, exclude_if=lambda value: not value,
    )
    manufacturing_marks: Annotated[list[ManufacturingMark], Field(max_length=48)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    machining_plans: Annotated[list[MachiningPlan | TurningPlan], Field(max_length=8)] = Field(default_factory=list, exclude_if=lambda value: not value)
    experiments: Annotated[list[DesignExperiment], Field(max_length=4)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def validate_parameter_sets(self):
        if len({study.id for study in self.experiments}) != len(self.experiments):
            raise ValueError("试验 ID 必须唯一。")
        if sum(study.trial_count() for study in self.experiments) > 32:
            raise ValueError("一个零件修订最多运行 32 个试验组合。")
        for study in self.experiments:
            if not set(study.configurations) <= self.configurations.keys():
                raise ValueError("试验引用了不存在的零件配置。")
            if any(factor.parameter not in self.parameters for factor in study.factors):
                raise ValueError("试验因素引用了不存在的零件参数。")
        if self.active_configuration is not None and self.active_configuration not in self.configurations:
            raise ValueError("Choose an existing configuration")
        for name, overrides in self.configurations.items():
            if not overrides.keys() <= self.parameters.keys():
                raise ValueError(f"Configuration {name} references an undefined base parameter")
        if len({item.id for item in self.design_checks}) != len(self.design_checks):
            raise ValueError("Design check identifiers must be unique")
        if len({item.id for item in self.manufacturing_marks}) != len(self.manufacturing_marks):
            raise ValueError("Manufacturing mark identifiers must be unique")
        datums = {item.id: item.letter for item in self.manufacturing_marks if isinstance(item, DatumMark)}
        if len(datums) != len(set(datums.values())):
            raise ValueError("Each datum letter must be unique in the part")
        for item in self.manufacturing_marks:
            if isinstance(item, (OrientationMark, PositionMark, RunoutMark)) and not set(item.datums) <= datums.keys():
                raise ValueError(f"Manufacturing mark {item.id} references a missing datum")
            if isinstance(item, RunoutMark):
                datum = next(mark for mark in self.manufacturing_marks if mark.id == item.datums[0])
                if not isinstance(datum.reference, EdgeReference):
                    raise ValueError(f"跳动标注 {item.id} 需要通过圆柱面建立的基准轴 {datum.id}。")
        if len({plan.id for plan in self.machining_plans}) != len(self.machining_plans):
            raise ValueError("Machining plan identifiers must be unique")
        return self

    def effective_parameters(self):
        return {**self.parameters, **self.configurations.get(self.active_configuration, {})}


class Document(PartSettings):
    features: Annotated[list[Feature], Field(min_length=1)]
    outputs: Annotated[list[Identifier], Field(min_length=1)]
    suppressed: list[Identifier] = Field(default_factory=list, exclude_if=lambda values: not values)
    publications: Annotated[dict[PublicationName, Publication], Field(max_length=64)] = Field(
        default_factory=dict, exclude_if=lambda values: not values,
    )

    def assets(self) -> set[UUID]:
        return {feature.asset_id for feature in self.features if isinstance(feature, AssetImport)}

    @model_validator(mode="after")
    def unique_identifiers(self):
        ids = {feature.id for feature in self.features}
        if len(ids) != len(self.features):
            raise ValueError("Feature identifiers must be unique")
        if self.geometry_sets:
            from .geometry_sets import ordered_features
            if ordered_features(self.features, self.geometry_sets) != self.features:
                raise ValueError("特征历史与有序几何集或建模依赖不一致。")
        if len(set(self.outputs)) != len(self.outputs) or not set(self.outputs) <= ids:
            raise ValueError("Outputs must be distinct existing feature identifiers")
        if any(item.reference.source not in self.outputs for item in self.manufacturing_marks):
            raise ValueError("Manufacturing marks must reference a current output. Rebind or remove the affected marks.")
        if any(plan.target not in ids for plan in self.machining_plans):
            raise ValueError("Machining plans must reference an existing feature")
        datums = {feature.id for feature in self.features if isinstance(feature, DATUM_FEATURES)}
        if datums.intersection(self.outputs):
            raise ValueError("Datum features are construction references")
        if len(set(self.suppressed)) != len(self.suppressed) or not set(self.suppressed) <= ids:
            raise ValueError("Suppressed features must be distinct existing feature identifiers")
        if any(item.reference.source not in ids for item in self.publications.values()
               if isinstance(item, (PlanePublication, RimPublication))):
            raise ValueError("Published geometry must reference an existing feature")
        if any(item.source not in datums for item in self.publications.values() if isinstance(item, DatumPublication)):
            raise ValueError("A published datum must reference a datum feature")
        if any(item.source not in ids for item in self.publications.values() if isinstance(item, HolePublication)):
            raise ValueError("A published hole must reference an existing feature")
        for name, template in self.templates.items():
            if not set(template.parameters.values()) <= self.parameters.keys():
                raise ValueError(f"Template {name} contains an undefined input parameter")
            subtree = feature_closure(self.features, template.outputs)
            if any(isinstance(item, AssetImport) for item in subtree):
                raise ValueError(f"Template {name} requires native features")
            planar = {item.id for item in subtree if isinstance(item, (Sketch, ConstrainedSketch, Holes, Rib, DatumPlane, Mirror, DraftFaces))}
            if not set(template.planes.values()) <= planar:
                raise ValueError(f"Template {name} has an unsupported plane input")
        return self
