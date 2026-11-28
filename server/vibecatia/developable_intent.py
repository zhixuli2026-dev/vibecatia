"""Resolve a request for an existing part's developed cutting pattern."""

import json
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from . import model


class PatternRequest(model.Record):
    action: Literal["edit", "download", "clarify", "other"]
    message: str
    sheet: model.Identifier | None = None
    flat_tolerance_mm: Annotated[FiniteFloat, Field(ge=0.001, le=1)] | None = None
    first_source: model.Identifier | None = None
    second_source: model.Identifier | None = None


def pattern_plan(service, draft, request, selection, context, feedback):
    from .agent import InvalidPlan, Plan, ReplaceFeature

    sheets = {
        f.id: f
        for f in draft.features
        if isinstance(f, model.SurfaceBlend) and f.developable
    }
    if not sheets:
        return None
    part = context["focused_part"]

    def geometry(picks):
        return [
            {
                "kind": pick["kind"],
                "source": pick.get("source")
                or (pick.get("reference") or {}).get("source"),
                "point_mm": pick.get("point_mm"),
                "surface_type": (pick.get("surface") or {}).get("type"),
            }
            for pick in picks
        ]

    def prior_picks(turn):
        saved = (turn.get("selection") or {}).get("part") or {}
        return (
            geometry(saved.get("selections", []))
            if saved.get("project_id") == part["id"]
            else []
        )

    pinned = next(
        (
            ref
            for ref in context.get("references", [])
            if ref["kind"] == "part" and ref["id"] == part["id"]
        ),
        None,
    )
    picks = (
        pinned.get("selections", [])
        if pinned
        else (
            context.get("selected", [])
            if context.get("selected_part_id") == part["id"]
            else []
        )
    )
    history = []
    for turn in context.get("history", []):
        revision = turn.get("confirmed_revision")
        previous = prior_picks(turn)
        if not (revision and (turn.get("document") or {}).get("id") == part["id"]):
            source_revision = ((turn.get("selection") or {}).get("part") or {}).get(
                "revision"
            )
            if (
                turn.get("action") != "inspect"
                or turn.get("state") != "ready"
                or not previous
                or source_revision != part.get("revision")
            ):
                continue
            revision = source_revision
        history.append(
            {
                "request": turn["prompt"],
                "revision": revision,
                "picked_geometry": previous,
            }
        )
    choice = service.complete(
        "Classify a manufacturing request concerning existing developable sheets in the focused CAD part. "
        "A cutting-pattern DXF is available directly on the part. Creating the flat boundary, changing its "
        "tolerance, or substituting an existing whole rail while retaining the pattern uses edit. "
        "Use download for a read-only request for the current saved cutting pattern. Identify its sheet using "
        "the selection, sheet names and conversation. For 'this face' use the source of its picked_geometry; "
        "when the user refers to the previous sheet, use the confirmed geometry and document history. "
        "Include source IDs only for explicitly changed whole "
        "rail references. Include a tolerance only when supplied, converted to millimeters. "
        "Use other for an engineering drawing/view, a vector sheet with dimensions or title block, other file "
        "formats, cross-document or compound work outside these operations, a new 3D feature, explicit support "
        "or continuity changes, disabling unfolding, comparisons or unrelated questions. Use clarify for an "
        "ambiguous sheet, boundary or unsupported tolerance. Respond in the user's language. Schema: "
        + json.dumps(PatternRequest.model_json_schema()),
        PatternRequest,
        {
            "request": request,
            "selected": selection,
            "picked_geometry": geometry(picks),
            "part": part["name"],
            "history": history[-6:],
            "sheets": {
                key: item.model_dump(exclude_defaults=True)
                for key, item in sheets.items()
            },
            "available_sources": [f.id for f in draft.features],
            "previous_error": feedback,
        },
    )
    if choice.action == "other":
        return None
    if choice.action == "clarify":
        return Plan(action="clarify", message=choice.message)
    sheet = sheets.get(choice.sheet)
    if sheet is None:
        raise InvalidPlan("请从当前零件中指定一个已有的可展板特征。")
    spec = sheet.developable
    if choice.action == "download":
        if any(
            value is not None
            for value in (
                choice.flat_tolerance_mm,
                choice.first_source,
                choice.second_source,
            )
        ):
            raise InvalidPlan("只读下料请求不能修改公差或边界。")
        if spec.flat_tolerance_mm is None:
            return Plan(
                action="clarify", message=f"{sheet.id} 当前修订尚未生成展开轮廓。是否按 0.01 mm 轮廓公差生成？"
            )
        return Plan(action="inspect", message=choice.message)
    changes = {}
    requested = choice.flat_tolerance_mm
    tolerance = requested if requested is not None else (spec.flat_tolerance_mm or 0.01)
    changes["developable"] = spec.model_copy(update={"flat_tolerance_mm": tolerance})
    available_sources = {f.id for f in draft.features[: draft.features.index(sheet)]}
    for side, source in (
        ("first", choice.first_source),
        ("second", choice.second_source),
    ):
        if not source:
            continue
        boundary = getattr(sheet, side)
        if source not in available_sources:
            raise InvalidPlan(f"{source} 不是该板面之前的有效特征。")
        if source != boundary.source and any(
            (boundary.edge, boundary.side, boundary.support_point)
        ):
            return None
        changes[side] = boundary.model_copy(update={"source": source})
    updated = sheet.model_copy(update=changes)
    if updated == sheet:
        return Plan(action="inspect", message=choice.message)
    return Plan(
        action="change",
        message=choice.message,
        commands=[ReplaceFeature(kind="replace_feature", feature=updated)],
    )
