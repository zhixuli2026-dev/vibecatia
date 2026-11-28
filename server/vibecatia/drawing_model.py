"""A reproducible drawing sheet linked to an exact part or assembly revision."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from .assembly_model import Source
from .model import Identifier, PublicationName, Record


Kind = Literal["front", "top", "right", "isometric", "section", "detail", "flat_pattern",
               "auxiliary", "stepped_section", "broken", "breakout"]
Format = Literal["pdf", "dxf"]
Paper = Literal["A4", "A3"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Scale = Annotated[FiniteFloat, Field(gt=0, le=10)]
Projection = Literal["first_angle", "third_angle"]
PAPER_SIZES = {"A4": (297, 210), "A3": (420, 297)}
Point = tuple[FiniteFloat, FiniteFloat]
Side = Literal["bottom", "left", "top", "right"]
Tolerance = Annotated[FiniteFloat, Field(ge=0, le=1000)]
DatumLetter = Annotated[str, StringConstraints(pattern=r"^[A-Z]$")]


def flat_profiles(sheet_metal, coupled_blends, developed_faces=None):
    return {**sheet_metal, **(developed_faces or {}), **{name: report["flat_pattern"] for name, report in coupled_blends.items()
                              if "flat_pattern" in report}}


class PublishedFrame(Record):
    path: Annotated[tuple[Identifier, ...], Field(max_length=8)] = ()
    publication: PublicationName


class Auxiliary(Record):
    kind: Literal["auxiliary"]
    plane: PublishedFrame


class AssemblyHoleCenter(Record):
    drilling: Identifier
    center: Annotated[int, Field(ge=1, le=128)]


class SourceGeometry(Record):
    source: Source


class SteppedSection(Record):
    kind: Literal["stepped_section"]
    along: Literal["X", "Y"] = "X"
    stations: Annotated[list[PublishedFrame | AssemblyHoleCenter | Point], Field(min_length=2, max_length=16)]


class Broken(Record):
    kind: Literal["broken"]
    projection: Literal["front", "top", "right"] = "front"
    interval: Point
    gap_mm: Annotated[FiniteFloat, Field(gt=0)] = 5

    @model_validator(mode="after")
    def leaves_material(self):
        if self.interval[1] - self.interval[0] <= self.gap_mm:
            raise ValueError("断裂区间须从小到大，且长于图上保留的间距。")
        return self


class Breakout(Record):
    kind: Literal["breakout"]
    projection: Literal["front", "top", "right"] = "front"
    outline: Annotated[list[Point], Field(min_length=3, max_length=64)]
    depth_mm: Annotated[FiniteFloat, Field(gt=0)]


SpecialView = Annotated[Auxiliary | SteppedSection | Broken | Breakout, Field(discriminator="kind")]


class View(Record):
    id: Identifier
    kind: Kind
    section_height: FiniteFloat = 0
    center_marks: bool = Field(default=False, exclude_if=lambda value: not value)
    hole_callouts: bool = Field(default=False, exclude_if=lambda value: not value)
    detail_from: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    detail_center: Point | None = Field(default=None, exclude_if=lambda value: value is None)
    detail_size: tuple[Annotated[FiniteFloat, Field(gt=0, le=10000)], Annotated[FiniteFloat, Field(gt=0, le=10000)]] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    magnification: Annotated[FiniteFloat, Field(ge=1.25, le=10)] | None = Field(default=None, exclude_if=lambda value: value is None)
    flat_feature: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    construction: SpecialView | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_view(self):
        if self.kind in {"auxiliary", "stepped_section", "broken", "breakout"}:
            if self.construction is None or self.construction.kind != self.kind:
                raise ValueError(f"视图 {self.id} 缺少匹配的投影或剖切定义。")
        elif self.construction is not None:
            raise ValueError("该视图类型不接受额外剖切定义。")
        detail = (self.detail_from, self.detail_center, self.detail_size, self.magnification)
        if self.kind == "detail" and any(item is None for item in detail):
            raise ValueError("A detail view requires a source view, projected center, size and magnification")
        if self.kind != "detail" and any(item is not None for item in detail):
            raise ValueError("Only a detail view has a crop and magnification")
        if (self.kind == "flat_pattern") != (self.flat_feature is not None):
            raise ValueError("A flat pattern view requires a sheet metal feature")
        return self


class Note(Record):
    id: Identifier
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    position: Point


class Annotation(Record):
    id: Identifier
    view: Identifier


class Dimension(Annotation):
    kind: Literal["dimension"]
    measure: Literal["width", "height", "hole_diameter", "hole_x", "hole_y", "edge_length", "edge_angle"]
    hole: Point | None = None
    edges: Annotated[list[tuple[Point, Point]], Field(max_length=2)] = Field(default_factory=list, exclude_if=lambda value: not value)
    tolerance: tuple[Tolerance, Tolerance] | None = None
    offset: Annotated[FiniteFloat, Field(ge=3, le=40)] = 8

    @model_validator(mode="after")
    def check_anchor(self):
        if self.measure.startswith("hole_") != (self.hole is not None):
            raise ValueError("Projected hole coordinates are required only for hole dimensions")
        expected = {"edge_length": 1, "edge_angle": 2}.get(self.measure, 0)
        if len(self.edges) != expected or any(a == b for a, b in self.edges):
            raise ValueError("Projected edge dimensions require one or two distinct edge targets")
        return self


class EdgeAnnotation(Annotation):
    side: Side = "top"
    fraction: Annotated[FiniteFloat, Field(ge=0, le=1)] = 0.5
    hole: Point | None = None
    position: Point


class Datum(EdgeAnnotation):
    kind: Literal["datum"]
    letter: DatumLetter


class GeometricTolerance(EdgeAnnotation):
    kind: Literal["geometric_tolerance"]
    characteristic: Literal["flatness", "parallelism", "perpendicularity", "position"]
    value_mm: Annotated[FiniteFloat, Field(gt=0, le=1000)]
    datums: Annotated[list[DatumLetter], Field(max_length=3)] = Field(default_factory=list)
    diametral: bool = False

    @model_validator(mode="after")
    def check_datums(self):
        if len(self.datums) != len(set(self.datums)):
            raise ValueError("The tolerance frame must use distinct datum letters")
        if self.characteristic == "flatness" and (self.datums or self.diametral):
            raise ValueError("Flatness requires a planar tolerance zone without a datum")
        if self.characteristic in ("parallelism", "perpendicularity") and not self.datums:
            raise ValueError("The orientation tolerance requires a datum")
        return self


class Roughness(EdgeAnnotation):
    kind: Literal["roughness"]
    ra_um: Annotated[FiniteFloat, Field(gt=0, le=1000)]


class Balloon(Annotation):
    kind: Literal["balloon"]
    occurrence: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=8)]
    position: Point


class ManufacturingProjection(Annotation):
    kind: Literal["manufacturing_projection"]
    source_mark: Identifier
    position: Point


Mark = Annotated[Dimension | Datum | GeometricTolerance | Roughness | Balloon | ManufacturingProjection,
                 Field(discriminator="kind")]


class Page(Record):
    title: Title
    paper: Paper = "A4"
    projection: Projection = "first_angle"
    scale: Scale | None = None
    hidden_lines: bool = True
    dimension_extents: bool = True
    include_bom: bool = Field(default=False, exclude_if=lambda value: not value)
    include_frame_schedule: bool = Field(default=False, exclude_if=lambda value: not value)
    include_tooling_bom: bool = Field(default=False, exclude_if=lambda value: not value)
    views: Annotated[list[View], Field(max_length=8)] = Field(default_factory=lambda: [
        View(id="front", kind="front"), View(id="top", kind="top"), View(id="right", kind="right"),
        View(id="isometric", kind="isometric"),
    ])
    notes: Annotated[list[Note], Field(max_length=20)] = Field(default_factory=list)
    annotations: Annotated[list[Mark], Field(max_length=40, exclude_if=lambda value: not value)] = Field(default_factory=list)


class Draft(Page):
    source: Source | None = None
    additional_pages: Annotated[list[Page], Field(max_length=15, exclude_if=lambda value: not value)] = Field(default_factory=list)


class Drawing(Draft):
    source: Source
    views: Annotated[list[View], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def validate_sheet(self):
        for index, page in enumerate((self, *self.additional_pages), 1):
            try:
                self.validate_page(page)
            except ValueError as error:
                raise ValueError(f"Drawing page {index}: {error}") from error
        return self

    def validate_page(self, page: Page):
        if page.include_tooling_bom and self.source.kind != "part":
            raise ValueError("模架明细表需要含模架的零件修订。")
        if page.include_frame_schedule and self.source.kind != "part":
            raise ValueError("型材下料与焊缝表需要型材框架零件来源。")
        standard = [view.kind for view in page.views if view.kind in {"front", "top", "right", "isometric", "flat_pattern"}]
        if not page.views or len(page.views) > (4 if page.paper == "A4" else 8):
            raise ValueError("An A4 page needs one to four views and an A3 page one to eight")
        if len(set(standard)) != len(standard) or len({view.id for view in page.views}) != len(page.views):
            raise ValueError("Drawing view identifiers must be unique. Section and detail types can repeat")
        if len({note.id for note in page.notes}) != len(page.notes):
            raise ValueError("Drawing note identifiers must be unique")
        if len({mark.id for mark in page.annotations}) != len(page.annotations):
            raise ValueError("Drawing annotation identifiers must be unique")
        if page.include_bom and self.source.kind != "assembly":
            raise ValueError("A drawing bill of materials requires an assembly source")
        width, height = PAPER_SIZES[page.paper]
        if any(not (5 <= note.position[0] <= width - 12 and 6 <= note.position[1] <= height - 6) for note in page.notes):
            raise ValueError("Drawing notes must start within the sheet border")
        views = {view.id: view for view in page.views}
        for view in page.views:
            if view.kind == "detail" and (view.detail_from not in views or views[view.detail_from].kind not in ("front", "top", "right")):
                raise ValueError(f"Detail view {view.id} requires an existing front, top or right parent view")
            if view.kind == "flat_pattern" and self.source.kind != "part":
                raise ValueError(f"Flat pattern view {view.id} requires a sheet metal part source")
        letters = [mark.letter for mark in page.annotations if isinstance(mark, Datum)]
        if len(letters) != len(set(letters)):
            raise ValueError("Drawing datums must have distinct letters")
        for mark in page.annotations:
            if mark.view not in views:
                raise ValueError(f"Annotation {mark.id} refers to a missing view")
            kind = views[mark.view].kind
            if isinstance(mark, ManufacturingProjection) and (self.source.kind != "part" or kind not in ("front", "top", "right")):
                raise ValueError(f"投影标注 {mark.id} 需要零件源和主视、俯视或右视图。")
            if isinstance(mark, Dimension) and kind in ("isometric", "detail"):
                raise ValueError(f"Annotation {mark.id} requires an appropriate orthographic view")
            if isinstance(mark, (Dimension, EdgeAnnotation)) and mark.hole is not None and kind not in ("front", "top", "right", "flat_pattern"):
                raise ValueError(f"Annotation {mark.id} requires an orthographic hole view")
            if isinstance(mark, Balloon) and (not page.include_bom or kind not in ("front", "top", "right", "isometric")):
                raise ValueError(f"Balloon {mark.id} requires an assembly bill of materials and a projection view")
            if isinstance(mark, GeometricTolerance) and not set(mark.datums).issubset(letters):
                raise ValueError(f"Annotation {mark.id} refers to an undefined datum letter")
            if not isinstance(mark, Dimension) and not (9 <= mark.position[0] <= width - 9 and 9 <= mark.position[1] <= height - 9):
                raise ValueError(f"Annotation {mark.id} must start within the sheet border")


class Candidate(Record):
    base_revision: Annotated[int, Field(ge=0)]
    document: Drawing


class Submission(Candidate):
    command_id: UUID
