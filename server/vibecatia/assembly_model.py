"""Versioned source references and rigid instances for mechanical assemblies."""

from math import ceil, hypot
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from .inspection_model import Mechanism
from .model import (AxisName, DatumMark, EdgeReference, FaceSide, HoleSeat, Identifier, MetricThread, OrientationMark, PlanarFaceReference, PositionMark,
                    PublicationName, Record, SurfaceToleranceMark)
from .schematic_model import Schematic
from .appearance_model import RenderScene
from .ergonomics_model import ReachStudy
from .supplier_model import SupplierRelease


MAX_DIRECT_INSTANCES = 512
MAX_EXPANDED_INSTANCES = 2048
MAX_DEPTH = 8


Revision = Annotated[int, Field(ge=1)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Vector = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
Channel = Annotated[FiniteFloat, Field(ge=0, le=1)]
Color = tuple[Channel, Channel, Channel, Channel]


class PartSource(Record):
    kind: Literal["part"]
    project_id: UUID
    revision: Revision


class AssemblySource(Record):
    kind: Literal["assembly"]
    assembly_id: UUID
    revision: Revision


Source = Annotated[PartSource | AssemblySource, Field(discriminator="kind")]


OccurrencePath = Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=8)]


class AssemblyFaceReference(Record):
    path: OccurrencePath
    part: PartSource
    geometry: PlanarFaceReference


PositiveLength = Annotated[FiniteFloat, Field(gt=0)]


class AssemblyHoleTarget(Record):
    path: OccurrencePath
    part: PartSource
    body: Identifier
    diameter: PositiveLength
    depth: PositiveLength | None = None
    seat: HoleSeat | None = None
    thread: MetricThread | None = None


class AssemblyHole(Record):
    id: Identifier
    guide: AssemblyFaceReference
    centers: Annotated[list[tuple[FiniteFloat, FiniteFloat]], Field(min_length=1, max_length=128)]
    targets: Annotated[list[AssemblyHoleTarget], Field(min_length=1, max_length=64)]

    @model_validator(mode="after")
    def unique_targets(self):
        if len(set(self.centers)) != len(self.centers):
            raise ValueError(f"装配孔 {self.id} 的孔心重复。")
        if len({(item.path, item.body) for item in self.targets}) != len(self.targets):
            raise ValueError(f"装配孔 {self.id} 的作用目标重复。")
        return self


class AssemblyEdgeReference(Record):
    path: OccurrencePath
    part: PartSource
    geometry: EdgeReference


class AssemblyDatum(DatumMark):
    reference: AssemblyFaceReference | AssemblyEdgeReference
    other_targets: Annotated[list[AssemblyFaceReference], Field(max_length=15)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def common_plane(self):
        if self.other_targets and (not isinstance(self.reference, AssemblyFaceReference)
                                   or len(set((self.reference, *self.other_targets))) != 1 + len(self.other_targets)):
            raise ValueError("多面基准须引用不同的共面平面。")
        return self


DatumBoundaries = Annotated[dict[Identifier, Literal["MMB", "LMB"]], Field(max_length=3)]


class AssemblyFlatness(SurfaceToleranceMark):
    kind: Literal["flatness"]
    reference: AssemblyFaceReference


class AssemblyOrientation(OrientationMark):
    reference: AssemblyFaceReference
    datum_boundaries: DatumBoundaries = Field(default_factory=dict, exclude_if=lambda value: not value)


class PositionRefinement(Record):
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=100)]
    datums: Annotated[list[Identifier], Field(max_length=3)] = Field(default_factory=list)
    material: Literal["MMC", "LMC"] | None = Field(default=None, exclude_if=lambda value: value is None)
    datum_boundaries: DatumBoundaries = Field(default_factory=dict, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def distinct_datums(self):
        if len(self.datums) != len(set(self.datums)):
            raise ValueError("复合公差框内同一格的基准引用须各不相同。")
        return self


class AssemblyPosition(PositionMark):
    reference: AssemblyEdgeReference
    other_targets: Annotated[list[AssemblyEdgeReference], Field(max_length=15)] = Field(default_factory=list, exclude_if=lambda value: not value)
    refinements: Annotated[list[PositionRefinement], Field(max_length=2)] = Field(default_factory=list, exclude_if=lambda value: not value)
    datum_boundaries: DatumBoundaries = Field(default_factory=dict, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def composite_targets(self):
        if len(set((self.reference, *self.other_targets))) != 1 + len(self.other_targets):
            raise ValueError("同一组位置度目标须引用不同的孔。")
        return self


AssemblyManufacturingMark = Annotated[AssemblyDatum | AssemblyPosition | AssemblyFlatness | AssemblyOrientation, Field(discriminator="kind")]


class ComponentFace(Record):
    instance: Identifier
    side: FaceSide | None = Field(default=None, exclude_if=lambda value: value is None)
    publication: PublicationName | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def selector(self):
        if (self.side is None) == (self.publication is None):
            raise ValueError("Select an outer side or a published plane")
        return self


class ExternalPlaneDrive(Record):
    kind: Literal["external_plane"]
    target: ComponentFace
    moving: Literal["first", "second"] = "second"
    offset: FiniteFloat = 0


class Instance(Record):
    id: Identifier
    name: Name
    source: Source
    translation: Vector = (0, 0, 0)
    rotation: Vector = (0, 0, 0)
    fixed: bool = Field(default=False, exclude_if=lambda value: not value)
    color: Color | None = Field(default=None, exclude_if=lambda value: value is None)
    mate_drives: Annotated[dict[Identifier, FiniteFloat | ExternalPlaneDrive], Field(max_length=96)] = Field(default_factory=dict, exclude_if=lambda values: not values)

    @model_validator(mode="after")
    def drive_subassembly(self):
        if self.mate_drives and not isinstance(self.source, AssemblySource):
            raise ValueError("实例级配合驱动需要子装配来源。")
        return self


class ComponentPoint(Record):
    instance: Identifier
    point: Vector = (0, 0, 0)
    publication: PublicationName | None = Field(default=None, exclude_if=lambda value: value is None)


class ComponentAxis(Record):
    instance: Identifier
    axis: AxisName = "Z"
    origin: Vector = (0, 0, 0)
    publication: PublicationName | None = Field(default=None, exclude_if=lambda value: value is None)


class PlaneMate(Record):
    kind: Literal["plane"]
    id: Identifier
    first: ComponentFace
    second: ComponentFace
    gap: FiniteFloat = 0
    opposite: bool = True


class PointMate(Record):
    kind: Literal["coincident"]
    id: Identifier
    first: ComponentPoint
    second: ComponentPoint


class AxisMate(Record):
    kind: Literal["coaxial"]
    id: Identifier
    first: ComponentAxis
    second: ComponentAxis
    opposite: bool = False


class AngleMate(Record):
    kind: Literal["angle"]
    id: Identifier
    first: ComponentAxis
    second: ComponentAxis
    angle: Annotated[FiniteFloat, Field(ge=0, le=180)]


Mate = Annotated[PlaneMate | PointMate | AxisMate | AngleMate, Field(discriminator="kind")]


class MechanismDefinition(Record):
    id: Identifier
    name: Name
    motion: Mechanism


class RemovalTranslation(Record):
    kind: Literal["translate"]
    by: Vector

    @model_validator(mode="after")
    def moving(self):
        if hypot(*self.by) < 1e-6:
            raise ValueError("拆装平移段需要非零位移。")
        return self


class RemovalRotation(Record):
    kind: Literal["rotate"]
    axis: Vector
    origin: Vector
    degrees: Annotated[FiniteFloat, Field(ge=-360, le=360)]

    @model_validator(mode="after")
    def moving(self):
        if hypot(*self.axis) < 1e-9 or abs(self.degrees) < 1e-6:
            raise ValueError("拆装旋转段需要有效轴线和非零转角。")
        return self


RemovalMotion = Annotated[RemovalTranslation | RemovalRotation, Field(discriminator="kind")]


class ComponentMotion(Record):
    component: Identifier
    motion: RemovalMotion


class CoordinatedStep(Record):
    kind: Literal["coordinated"]
    moves: Annotated[list[ComponentMotion], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def separate_components(self):
        if len({item.component for item in self.moves}) != len(self.moves):
            raise ValueError("同一时段每个组件只能有一个刚体动作。")
        return self


class ServicePath(Record):
    id: Identifier
    name: Name
    moving: Identifier
    obstacles: Annotated[list[Identifier], Field(min_length=1, max_length=32)]
    steps: Annotated[list[Annotated[RemovalTranslation | RemovalRotation | CoordinatedStep, Field(discriminator="kind")]],
                     Field(min_length=1, max_length=24)]

    @model_validator(mode="after")
    def distinct_components(self):
        if self.moving in self.obstacles or len(set(self.obstacles)) != len(self.obstacles):
            raise ValueError("拆装运动件与各障碍件须互不重复。")
        watched = {self.moving, *self.obstacles}
        for step in self.steps:
            if isinstance(step, CoordinatedStep) and any(item.component not in watched for item in step.moves):
                raise ValueError("协同动作的组件须在该轨迹的运动件或检查对象中。")
        return self


class ToleranceTerm(Record):
    first: ComponentFace
    second: ComponentFace
    sign: Literal[-1, 1] = 1
    lower_mm: Annotated[FiniteFloat, Field(ge=-1000, le=0)] = 0
    upper_mm: Annotated[FiniteFloat, Field(ge=0, le=1000)] = 0

    @model_validator(mode="after")
    def distinct_planes(self):
        if self.first == self.second:
            raise ValueError("A tolerance term needs two distinct plane references")
        return self


class AngularTolerance(Record):
    id: Identifier
    instance: Identifier
    pivot_mm: Vector = (0, 0, 0)
    axis_direction: Vector = (0, 0, 1)
    limits_deg: tuple[Annotated[FiniteFloat, Field(ge=-45, le=0)], Annotated[FiniteFloat, Field(ge=0, le=45)]]

    @model_validator(mode="after")
    def usable(self):
        if hypot(*self.axis_direction) < 1e-9 or self.limits_deg[0] >= self.limits_deg[1]:
            raise ValueError("An angular tolerance needs a nonzero axis and distinct angular limits")
        return self


class ToleranceStack(Record):
    id: Identifier
    name: Name
    axis: AxisName
    axis_direction: Vector | None = Field(default=None, exclude_if=lambda value: value is None)
    terms: Annotated[list[ToleranceTerm], Field(min_length=1, max_length=12)]
    limits_mm: tuple[FiniteFloat, FiniteFloat]
    angular_sources: Annotated[list[AngularTolerance], Field(max_length=12)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )

    @model_validator(mode="after")
    def ordered_limits(self):
        if self.limits_mm[0] > self.limits_mm[1]:
            raise ValueError("Set the acceptance limits from lower to upper")
        if self.axis_direction is not None and hypot(*self.axis_direction) < 1e-9:
            raise ValueError("A projected tolerance stack needs a nonzero direction")
        if len({item.id for item in self.angular_sources}) != len(self.angular_sources) or len({
                item.instance for item in self.angular_sources}) != len(self.angular_sources):
            raise ValueError("Specify one independent angular tolerance per affected instance")
        if any(item.instance not in self.components() for item in self.angular_sources):
            raise ValueError("Angular tolerances must target instances used by a dimension")
        return self

    def components(self):
        return {plane.instance for term in self.terms for plane in (term.first, term.second)}


class RoutePort(Record):
    instance: Identifier
    publication: PublicationName
    reversed: bool = Field(default=False, exclude_if=lambda value: not value)


class Route(Record):
    id: Identifier
    name: Name
    first: RoutePort
    second: RoutePort
    diameter_mm: Annotated[FiniteFloat, Field(ge=0.001, le=10000)]
    bend_radius_mm: Annotated[FiniteFloat, Field(ge=0.001, le=100000)]
    lead_mm: Annotated[FiniteFloat, Field(ge=0.001, le=100000)]
    clearance_mm: Annotated[FiniteFloat, Field(ge=0, le=10000)] = 1
    via: Annotated[list[Vector], Field(max_length=12, exclude_if=lambda value: not value)] = Field(default_factory=list)
    obstacles: Annotated[list[Identifier], Field(max_length=24, exclude_if=lambda value: not value)] = Field(default_factory=list)

    @model_validator(mode="after")
    def clearances(self):
        if self.first.instance == self.second.instance:
            raise ValueError("A route joins two distinct component ports")
        if self.bend_radius_mm <= self.diameter_mm / 2:
            raise ValueError("Route bend radius must exceed the outer radius")
        if len(set(self.obstacles)) != len(self.obstacles) or {self.first.instance, self.second.instance}.intersection(self.obstacles):
            raise ValueError("Route obstacle checks need distinct components outside the connected pair")
        return self

    def components(self):
        return {self.first.instance, self.second.instance, *self.obstacles}


class PipeRoute(Route):
    kind: Literal["pipe"]
    wall_mm: Annotated[FiniteFloat, Field(gt=0, le=5000)]

    @model_validator(mode="after")
    def positive_bore(self):
        if self.wall_mm * 2 >= self.diameter_mm:
            raise ValueError("Pipe wall thickness must leave a positive bore")
        return self


Pin = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Conductor(Record):
    id: Identifier
    first_pin: Pin
    second_pin: Pin
    area_mm2: Annotated[FiniteFloat, Field(gt=0, le=5000)]
    termination_extra_mm: Annotated[FiniteFloat, Field(ge=0, le=10000)] = 0


class HarnessRoute(Route):
    kind: Literal["harness"]
    wires: Annotated[list[Conductor], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def unique_wires(self):
        for name in ("id", "first_pin", "second_pin"):
            if len({getattr(wire, name) for wire in self.wires}) != len(self.wires):
                raise ValueError("Harness wire identifiers and terminal pins must be unique within each segment")
        return self


AssemblyRoute = Annotated[PipeRoute | HarnessRoute, Field(discriminator="kind")]


class HarnessSegment(Record):
    route: Identifier
    wire: Identifier


class BoardBranch(Record):
    route: Identifier
    heading_deg: Annotated[FiniteFloat, Field(ge=-360, le=360)]
    mirrored: bool = False


class HarnessFormboard(Record):
    root_instance: Identifier
    root_pin: Pin
    clearance_mm: Annotated[FiniteFloat, Field(ge=0, le=1000)] = 1
    junction_mm: Annotated[FiniteFloat, Field(ge=0, le=1000)] = 5
    peg_diameter_mm: Annotated[FiniteFloat, Field(gt=0, le=100)] = 2
    branches: Annotated[list[BoardBranch], Field(max_length=48)] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_settings(self):
        if len({item.route for item in self.branches}) != len(self.branches):
            raise ValueError("钉板的每一条分支只应设置一次板上朝向。")
        return self


class HarnessCircuit(Record):
    id: Identifier
    name: Name
    segments: Annotated[list[HarnessSegment], Field(min_length=2, max_length=48)]
    formboard: HarnessFormboard | None = Field(default=None, exclude_if=lambda value: value is None)

    def edges(self, routes):
        for segment in self.segments:
            route = routes.get(segment.route)
            wire = next((item for item in route.wires if item.id == segment.wire), None) if isinstance(route, HarnessRoute) else None
            if wire is None:
                raise ValueError(f"Circuit {self.name} references missing harness wire {segment.route}/{segment.wire}")
            yield segment, (route.first.instance, wire.first_pin), (route.second.instance, wire.second_pin)


class AnnotationView(Record):
    id: Identifier
    name: Name
    orientation: Literal["iso", "top", "front", "right"]
    marks: Annotated[list[Identifier], Field(min_length=1, max_length=48)]


class Assembly(Record):
    instances: Annotated[list[Instance], Field(min_length=1, max_length=MAX_DIRECT_INSTANCES)]
    render_scenes: Annotated[list[RenderScene], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)
    reach_studies: Annotated[list[ReachStudy], Field(max_length=12)] = Field(default_factory=list, exclude_if=lambda value: not value)
    supplier_releases: Annotated[list[SupplierRelease],Field(max_length=16)] = Field(default_factory=list,exclude_if=lambda v:not v)
    default_representation: Literal["exact", "envelope"] | None = Field(default=None, exclude_if=lambda value: value is None)
    drilling: Annotated[list[AssemblyHole], Field(max_length=48)] = Field(default_factory=list, exclude_if=lambda value: not value)
    mates: Annotated[list[Mate], Field(max_length=96)] = Field(default_factory=list, exclude_if=lambda value: not value)
    mechanisms: Annotated[list[MechanismDefinition], Field(max_length=16)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    service_paths: Annotated[list[ServicePath], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)
    tolerance_stacks: Annotated[list[ToleranceStack], Field(max_length=16)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    routes: Annotated[list[AssemblyRoute], Field(max_length=16)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    harness_circuits: Annotated[list[HarnessCircuit], Field(max_length=32)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    schematics: Annotated[list[Schematic], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)
    manufacturing_marks: Annotated[list[AssemblyManufacturingMark], Field(max_length=48)] = Field(
        default_factory=list, exclude_if=lambda value: not value,
    )
    annotation_views: Annotated[list[AnnotationView], Field(max_length=16)] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def unique_instances(self):
        identifiers = {instance.id for instance in self.instances}
        if len(identifiers) != len(self.instances):
            raise ValueError("Assembly instance identifiers must be unique")
        if len({scene.id for scene in self.render_scenes}) != len(self.render_scenes):
            raise ValueError("外观场景必须有唯一 ID。")
        for scene in self.render_scenes:
            if any(b.instance not in identifiers for b in scene.bindings):
                raise ValueError(f"外观场景 {scene.id} 含未找到的装配实例。")
        if len({s.id for s in self.reach_studies}) != len(self.reach_studies):
            raise ValueError("人因检查必须使用唯一 ID。")
        for study in self.reach_studies:
            if not {study.target_instance, *study.obstacles} <= identifiers:
                raise ValueError(f"人因检查 {study.id} 含未找到的装配实例。")
        if len({r.id for r in self.supplier_releases}) != len(self.supplier_releases):
            raise ValueError("供应商交付方案 ID 必须唯一。")
        if any(c.path[0] not in identifiers for r in self.supplier_releases for c in r.components):
            raise ValueError("供应商交付清单引用了不存在的组件。")
        for item in self.instances:
            for name, drive in item.mate_drives.items():
                if isinstance(drive, ExternalPlaneDrive) and (drive.target.instance not in identifiers or drive.target.instance == item.id):
                    raise ValueError(f"{item.id}/{name} 的外部参考须使用父装配中的另一个组件。")
        if len({hole.id for hole in self.drilling}) != len(self.drilling):
            raise ValueError("装配孔编号须各不相同。")
        for hole in self.drilling:
            for binding in (hole.guide, *hole.targets):
                if binding.path[0] not in identifiers:
                    raise ValueError(f"装配孔 {hole.id} 的实例路径 {'/'.join(binding.path)} 已失效，请重新绑定。")
        if len({mate.id for mate in self.mates}) != len(self.mates):
            raise ValueError("Assembly mate identifiers must be unique")
        for mate in self.mates:
            pair = {mate.first.instance, mate.second.instance}
            if len(pair) != 2 or not pair <= identifiers:
                raise ValueError(f"Mate {mate.id} must reference two distinct instances")
        if len({item.id for item in self.mechanisms}) != len(self.mechanisms):
            raise ValueError("Mechanism identifiers must be unique")
        for item in self.mechanisms:
            missing = item.motion.components() - identifiers
            if missing:
                raise ValueError(f"Mechanism {item.id} requires these instances: {', '.join(sorted(missing))}")
        if len({item.id for item in self.service_paths}) != len(self.service_paths):
            raise ValueError("拆装轨迹编号须互不重复。")
        for path in self.service_paths:
            if {path.moving, *path.obstacles} - identifiers:
                raise ValueError(f"拆装轨迹 {path.name} 的运动件或障碍件已失效。")
        if len({item.id for item in self.tolerance_stacks}) != len(self.tolerance_stacks):
            raise ValueError("Tolerance stack identifiers must be unique")
        for stack in self.tolerance_stacks:
            if not stack.components() <= identifiers:
                raise ValueError(f"Tolerance stack {stack.id} references a missing instance")
        if len({item.id for item in self.routes}) != len(self.routes):
            raise ValueError("Route identifiers must be unique")
        for route in self.routes:
            if not route.components() <= identifiers:
                raise ValueError(f"Route {route.id} references a missing port or obstacle component")
        if len({item.id for item in self.harness_circuits}) != len(self.harness_circuits):
            raise ValueError("Harness circuit identifiers must be unique")
        route_by_id = {route.id: route for route in self.routes}
        assigned = set()
        terminals = {}
        for circuit in self.harness_circuits:
            for segment, first, second in circuit.edges(route_by_id):
                key = segment.route, segment.wire
                if key in assigned:
                    raise ValueError(f"Harness wire {segment.route}/{segment.wire} can belong to one circuit only")
                assigned.add(key)
                for node in (first, second):
                    if terminals.setdefault(node, circuit.id) != circuit.id:
                        raise ValueError(f"Terminal {node[0]}/{node[1]} is joined to distinct harness circuits")
        if len({item.id for item in self.schematics}) != len(self.schematics):
            raise ValueError("连接示意图编号须各不相同。")
        marked = self.manufacturing_marks
        datums = [item for item in marked if isinstance(item, AssemblyDatum)]
        datum_ids = {item.id for item in datums}
        cylindrical = {item.id for item in datums if isinstance(item.reference, AssemblyEdgeReference)}
        mark_ids = {item.id for item in marked}
        if len(mark_ids) != len(marked) or len({item.letter for item in datums}) != len(datums):
            raise ValueError("Assembly marks and datum letters must be unique in the assembly")
        for item in marked:
            if item.reference.path[0] not in identifiers:
                raise ValueError(f"Manufacturing mark {item.id} references a missing occurrence")
            if isinstance(item, (AssemblyPosition, AssemblyDatum)):
                if any(target.path[0] not in identifiers for target in item.other_targets):
                    raise ValueError(f"Manufacturing mark {item.id} references a missing pattern occurrence")
            if isinstance(item, (AssemblyPosition, AssemblyOrientation)):
                frames = (item, *item.refinements) if isinstance(item, AssemblyPosition) else (item,)
                for frame in frames:
                    if set(frame.datums) - datum_ids:
                        raise ValueError(f"Manufacturing mark {item.id} references a missing assembly datum")
                    if not set(frame.datum_boundaries) <= cylindrical.intersection(frame.datums):
                        raise ValueError(f"总装标注 {item.id} 的材料边界须关联该行有效的圆柱基准。")
        if (len({item.id for item in self.annotation_views}) != len(self.annotation_views)
                or len({item.name.casefold() for item in self.annotation_views}) != len(self.annotation_views)):
            raise ValueError("总装标注视图的编号与名称须各不相同。")
        for view in self.annotation_views:
            if len(set(view.marks)) != len(view.marks) or not set(view.marks) <= mark_ids:
                raise ValueError(f"标注视图 {view.name} 须使用本装配中存在且互不重复的标注。")
        return self


class Candidate(Record):
    base_revision: Annotated[int, Field(ge=0)]
    document: Assembly


class ManufacturingGeometryPick(Record):
    kind: Literal["face", "edge"]
    path: OccurrencePath
    point: Vector
    normal: Vector
    tolerance: Annotated[FiniteFloat, Field(gt=0, le=5)]


class ManufacturingPick(Candidate):
    pick: ManufacturingGeometryPick


class ManufacturingOccurrence(Candidate):
    path: OccurrencePath


class Submission(Candidate):
    command_id: UUID


class DragTarget(Record):
    instance: Identifier
    translation: Vector


class Drag(Candidate):
    drag: DragTarget


class Explosion(Record):
    axis: AxisName = "X"
    spacing: Annotated[FiniteFloat, Field(ge=0, le=10000)] = 20


class ExplodedCandidate(Candidate):
    explosion: Explosion


class InterferencePair(Record):
    first: Identifier
    second: Identifier

    @model_validator(mode="after")
    def distinct_instances(self):
        if self.first == self.second:
            raise ValueError("Select two distinct instances")
        return self


class ContactPlane(Record):
    instance: Identifier
    side: FaceSide


class ContactMaterial(Record):
    modulus_mpa: Annotated[FiniteFloat, Field(ge=0.01, le=1000000)]
    depth_mm: Annotated[FiniteFloat, Field(ge=0.01, le=10000)]
    heat_capacity_j_k: Annotated[FiniteFloat, Field(ge=0.001, le=10000000)]
    temperature_c: Annotated[FiniteFloat, Field(ge=-273.15, le=2000)] = 20
    thermal_cells: Annotated[int, Field(ge=1, le=24)] = Field(default=1, exclude_if=lambda value: value == 1)
    conductivity_w_m_k: Annotated[FiniteFloat, Field(ge=0.001, le=10000)] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def heat_in_depth(self):
        if self.thermal_cells > 1 and self.conductivity_w_m_k is None:
            raise ValueError("A through-thickness thermal mesh requires a thermal conductivity")
        return self


class ContactRun(Record):
    moving: ContactPlane
    stop: ContactPlane
    moving_material: ContactMaterial
    stop_material: ContactMaterial
    mass_kg: Annotated[FiniteFloat, Field(ge=0.001, le=100000)]
    initial_speed_mm_s: Annotated[FiniteFloat, Field(ge=-100000, le=100000)]
    force_n: Annotated[FiniteFloat, Field(ge=-1000000, le=1000000)] = 0
    damping_ns_mm2: Annotated[FiniteFloat, Field(ge=0, le=1000)] = 0
    guide_friction: Annotated[FiniteFloat, Field(ge=0, le=2)] = 0
    guide_preload_n: Annotated[FiniteFloat, Field(ge=0, le=1000000)] = 0
    heat_share_moving: Annotated[FiniteFloat, Field(ge=0, le=1)] = 0.5
    conductance_w_k: Annotated[FiniteFloat, Field(ge=0, le=100000)] = 0
    duration_s: Annotated[FiniteFloat, Field(ge=0.00001, le=30)]
    sample_step_s: Annotated[FiniteFloat, Field(ge=0.000001, le=10)]

    @model_validator(mode="after")
    def usable(self):
        if self.moving.instance == self.stop.instance:
            raise ValueError("Select different moving and stop components")
        if self.sample_step_s > self.duration_s or ceil(self.duration_s / self.sample_step_s) > 500:
            raise ValueError("Choose a sampling interval producing between 2 and 501 samples")
        return self
