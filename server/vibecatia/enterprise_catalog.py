"""Project-owned fastener editions with deterministic fit and native geometry."""

from math import sqrt
from typing import Annotated
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field, FiniteFloat, StringConstraints, model_validator

from . import model, standard_parts
from .repository import CommandConflict, MissingDocument, RevisionConflict

Length = Annotated[FiniteFloat, Field(gt=0, le=10000)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Edition = Annotated[int, Field(ge=1)]


class Screw(model.Record):
    id: model.Identifier
    part_number: Text
    category: Text
    shank_mm: Length
    length_mm: Length
    head_mm: Length
    head_height_mm: Length
    socket_mm: Length
    socket_depth_mm: Length
    pitch_mm: Length
    bore_range_mm: tuple[Length, Length]
    engagement_range_mm: tuple[Length, Length]

    @model_validator(mode="after")
    def dimensions(self):
        low, high = self.bore_range_mm
        minimum, maximum = self.engagement_range_mm
        if not self.shank_mm <= low <= high or not minimum <= maximum <= self.length_mm:
            raise ValueError("孔径区间须容纳杆径，啮合区间须有序且位于螺杆长度内。")
        if (
            self.head_mm <= self.shank_mm
            or self.socket_mm * 2 / sqrt(3) >= self.head_mm
            or self.socket_depth_mm >= self.head_height_mm
        ):
            raise ValueError("内六角槽与杆部尺寸须能装入指定螺钉头。")
        return self


class Library(model.Record):
    name: Text
    entries: Annotated[list[Screw], Field(min_length=1, max_length=128)]

    @model_validator(mode="after")
    def unique_entries(self):
        if len({e.id for e in self.entries}) != len(self.entries) or len(
            {e.part_number.casefold() for e in self.entries}
        ) != len(self.entries):
            raise ValueError("目录中的规格 ID 和企业件号须各自唯一。")
        return self


class Publish(model.Record):
    base_edition: Annotated[int, Field(ge=0)]
    command_id: UUID
    document: Library


class Installation(model.Record):
    bore_mm: Length
    grip_mm: Length
    category: Text | None = None


class Choose(Installation):
    entry: model.Identifier
    target_project: UUID


class AssemblyChoice(Installation):
    catalog: model.Identifier
    edition: Edition
    entry: model.Identifier


def latest(repo, owner, project):
    with repo._connect() as db:
        repo._project(db, owner, project)
        return db.execute(
            """SELECT DISTINCT ON(catalog_key) catalog_key AS key,edition,document
                              FROM component_catalog_editions WHERE project_id=%s ORDER BY catalog_key,edition DESC""",
            (project,),
        ).fetchall()


def planning_catalog(repo, owner, project):
    def summary(e):
        return {
            k: e[k]
            for k in (
                "id",
                "category",
                "part_number",
                "shank_mm",
                "length_mm",
                "bore_range_mm",
                "engagement_range_mm",
            )
        }

    return [
        {
            "catalog": row["key"],
            "edition": row["edition"],
            "name": row["document"]["name"],
            "entries": [summary(e) for e in row["document"]["entries"]],
        }
        for row in latest(repo, owner, project)
    ]


def matches(library, installation):
    rows = []
    for e in library.entries:
        engagement = e.length_mm - installation.grip_mm
        if (
            (installation.category is None or installation.category == e.category)
            and e.bore_range_mm[0] <= installation.bore_mm <= e.bore_range_mm[1]
            and e.engagement_range_mm[0] <= engagement <= e.engagement_range_mm[1]
        ):
            rows.append(
                {
                    "entry": e.id,
                    "part_number": e.part_number,
                    "category": e.category,
                    "diametral_clearance_mm": installation.bore_mm - e.shank_mm,
                    "engagement_mm": engagement,
                    "length_mm": e.length_mm,
                    "shank_mm": e.shank_mm,
                    "head_height_mm": e.head_height_mm,
                }
            )
    return rows


def measure_bores(document, assets=None):
    import build123d as bd
    from .geometry import GeometryError, rebuild

    try:
        result = rebuild(document, assets)
        rows = []
        for output in result.output_shapes:
            for face in output.faces():
                if face.geom_type != bd.GeomType.CYLINDER:
                    continue
                rings = [
                    edge for edge in face.edges() if edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed
                ]
                if len(rings) != 2:
                    continue
                axis = face.axis_of_rotation
                point = face.position_at(0.5, 0.5)
                radial = point - axis.position - axis.direction * ((point - axis.position).dot(axis.direction))
                if radial.dot(face.normal_at(point)) >= 0:
                    continue
                ends = sorted((tuple(e.arc_center) for e in rings))
                span = abs((bd.Vector(*ends[1]) - bd.Vector(*ends[0])).dot(axis.direction))
                rows.append(
                    {
                        "output": output.label,
                        "diameter_mm": 2 * rings[0].radius,
                        "span_mm": span,
                        "ends_mm": ends,
                    }
                )
        rows.sort(key=lambda row: (row["output"], row["ends_mm"], row["diameter_mm"]))
        return {"bores": rows}
    except GeometryError as error:
        return {"error": error.as_detail()}


def current(repo, owner, project, key, edition):
    with repo._connect() as db:
        repo._project(db, owner, project)
        row = db.execute(
            """SELECT edition, document, created_at FROM component_catalog_editions
                          WHERE project_id=%s AND catalog_key=%s AND edition=%s""",
            (project, key, edition),
        ).fetchone()
        if row is None:
            raise MissingDocument("未找到指定的企业目录版次。")
        return row


def publish(repo, owner, project, key, request):
    data = request.document.model_dump(mode="json")
    with repo._connect() as db:
        repo._project(db, owner, project, lock=True, write=True)
        previous = db.execute(
            """SELECT edition, document, created_at FROM component_catalog_editions
                               WHERE project_id=%s AND catalog_key=%s AND command_id=%s""",
            (project, key, request.command_id),
        ).fetchone()
        if previous:
            if previous["edition"] != request.base_edition + 1 or previous["document"] != data:
                raise CommandConflict("该命令编号已用于其他目录内容。")
            return previous
        latest = db.execute(
            "SELECT coalesce(max(edition),0) AS edition FROM component_catalog_editions WHERE project_id=%s AND catalog_key=%s",
            (project, key),
        ).fetchone()["edition"]
        if latest != request.base_edition:
            raise RevisionConflict(latest)
        return db.execute(
            """INSERT INTO component_catalog_editions(project_id,catalog_key,edition,command_id,document)
                             VALUES(%s,%s,%s,%s,%s) RETURNING edition,document,created_at""",
            (project, key, latest + 1, request.command_id, Jsonb(data)),
        ).fetchone()


def materialize(repo, calculate, owner, project_id, key, edition, request):
    row = current(repo, owner, project_id, key, edition)
    library = Library.model_validate(row["document"])
    if not any(match["entry"] == request.entry for match in matches(library, request)):
        raise HTTPException(422, "该规格不满足选择的孔径、夹持长度和分类。")
    entry = next(e for e in library.entries if e.id == request.entry)
    origin = model.CatalogOrigin(
        library_project=project_id,
        catalog=key,
        edition=edition,
        entry=entry.id,
        part_number=entry.part_number,
        category=entry.category,
    )
    source = uuid5(
        NAMESPACE_URL,
        f"vibecatia/company-part/{request.target_project}/{project_id}/{key}/{edition}/{entry.id}",
    )
    root = repo.project(owner, request.target_project, write=True)
    if root["parent_project_id"] is not None:
        raise HTTPException(422, "请选择接收零件的工程根目录。")
    doc = standard_parts.enterprise_screw(entry, origin)
    measurements = calculate(source, doc)
    stored = repo.seed_part(
        source,
        owner,
        entry.part_number,
        uuid5(source, "native-v1"),
        doc.model_dump(mode="json"),
        measurements,
        parent=request.target_project,
    )
    return {**stored, "source_revision": 1, "catalog_origin": origin.model_dump(mode="json")}


def router(repository, authenticate, calculate):
    api = APIRouter(prefix="/api/projects/{project_id}/fastener-catalogs")

    @api.get("")
    def catalogs(project_id: UUID, owner: str = Depends(authenticate)):
        return [
            {"key": row["key"], "edition": row["edition"], "name": row["document"]["name"]}
            for row in latest(repository(), owner, project_id)
        ]

    @api.post("/{key}/editions", status_code=201)
    def publish_edition(
        project_id: UUID, key: model.Identifier, request: Publish, owner: str = Depends(authenticate)
    ):
        return publish(repository(), owner, project_id, key, request)

    @api.get("/{key}/editions/{edition}")
    def edition_record(
        project_id: UUID, key: model.Identifier, edition: Edition, owner: str = Depends(authenticate)
    ):
        return current(repository(), owner, project_id, key, edition)

    @api.post("/{key}/editions/{edition}/fit")
    def fit(
        project_id: UUID,
        key: model.Identifier,
        edition: Edition,
        request: Installation,
        owner: str = Depends(authenticate),
    ):
        row = current(repository(), owner, project_id, key, edition)
        return matches(Library.model_validate(row["document"]), request)

    @api.post("/{key}/editions/{edition}/parts", status_code=201)
    def make_part(
        project_id: UUID,
        key: model.Identifier,
        edition: Edition,
        request: Choose,
        owner: str = Depends(authenticate),
    ):
        return materialize(repository(), calculate, owner, project_id, key, edition, request)

    return api
