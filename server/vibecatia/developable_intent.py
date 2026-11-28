"""Resolve a request for an existing part's developed cutting pattern."""

import json
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from . import model


class ExistingPatternRequest(model.Record):
    action: Literal["edit", "download", "clarify", "other"]
    message: str
    sheet: model.Identifier | None = None
    flat_tolerance_mm: Annotated[FiniteFloat, Field(ge=0.001, le=1)] | None = None
    first_source: model.Identifier | None = None
    second_source: model.Identifier | None = None


class PatternRequest(ExistingPatternRequest):
    action: Literal["edit", "picked_face", "download", "clarify", "other"]


class SeamPatternRequest(PatternRequest):
    seam_point_mm: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = None
    seam_at_pick: bool = False


def pattern_plan(service, draft, request, selection, context, feedback):
    from .agent import AddFeature, InvalidPlan, Plan, ReplaceFeature

    sheets = {
        f.id: f
        for f in draft.features
        if isinstance(f, model.SurfaceDevelop)
        or (isinstance(f, model.SurfaceBlend) and f.developable)
    }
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
    current = geometry(picks)
    previous = next(
        (
            turn["picked_geometry"]
            for turn in reversed(history)
            if turn["revision"] == part.get("revision") and turn["picked_geometry"]
        ),
        [],
    )
    eligible = [
        pick
        for pick in (current or previous)
        if pick["kind"] == "face" and pick["point_mm"] is not None
    ]
    if not sheets and not eligible:
        return None
    can_create = any(pick["source"] not in sheets for pick in eligible)
    schema = PatternRequest if can_create else ExistingPatternRequest
    face_instruction = (
        "For the first cutting pattern of the explicitly picked imported or trimmed face use picked_face. "
        "For one explicit face leave sheet unset; its ID and geometry will be bound by the workbench. "
        if can_create
        else ""
    )
    wants_seam = any(
        word in request.casefold()
        for word in (
            "切缝",
            "开缝",
            "指定母线",
            "cut seam",
            "opening seam",
            "slit",
            "seam",
        )
    )
    if wants_seam:
        schema = SeamPatternRequest
        face_instruction += (
            "A closed cylindrical or conical sheet can be cut on the generator through a material point. "
            "Set seam_point_mm only for the explicit numeric XYZ supplied by the user, in mm. "
            "Use seam_at_pick only when instructed to make the existing 3D pick the seam. "
            "To move a seam, edit the same saved surface_develop; preserve the selected source face and tolerance. "
        )
    if any(isinstance(f, model.SurfaceDevelop) for f in sheets.values()):
        face_instruction += "To change the tolerance of a saved surface_develop, use edit with its existing feature ID. "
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
        + json.dumps(schema.model_json_schema())
        + " "
        + face_instruction,
        schema,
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
    seam_point = getattr(choice, "seam_point_mm", None)
    seam_pick = getattr(choice, "seam_at_pick", False)
    if seam_pick:
        if seam_point is not None or len(eligible) != 1:
            return Plan(
                action="clarify",
                message="请只指定一个切缝位置，或给出板面上一点的 XYZ 毫米坐标。",
            )
        seam_point = tuple(eligible[0]["point_mm"])
    if seam_point is not None and choice.action == "download":
        raise InvalidPlan("修改切缝会产生新的下料修订，请先预览。")
    if choice.action == "picked_face":
        if choice.first_source or choice.second_source:
            return None
        matching = (
            eligible
            if len(eligible) == 1
            else [pick for pick in eligible if choice.sheet == pick["source"]]
        )
        if len(matching) != 1 or not matching[0]["source"]:
            return Plan(
                action="clarify", message="请在需要展开的面内选一点，再生成下料图。"
            )
        pick = matching[0]
        owner = pick["source"]
        if owner not in {f.id for f in draft.features}:
            raise InvalidPlan("所选面不属于当前零件修订。")
        if owner not in sheets:
            # Distinct faces on a solid can have the same source. Reuse only an exact prior witness.
            matches = [
                f
                for f in sheets.values()
                if isinstance(f, model.SurfaceDevelop)
                and f.surface == owner
                and f.point == tuple(pick["point_mm"])
            ]
            if len(matches) > 1:
                return Plan(
                    action="clarify",
                    message="这个面有多版展开定义，请指定要使用的特征。",
                )
            if not matches:
                names = {f.id for f in draft.features}
                name = next(
                    "flat_" + str(i)
                    for i in range(1, len(names) + 2)
                    if "flat_" + str(i) not in names
                )
                spec = model.SurfaceDevelop(
                    kind="surface_develop",
                    id=name,
                    surface=owner,
                    point=pick["point_mm"],
                    seam_point=seam_point,
                    flat_tolerance_mm=choice.flat_tolerance_mm or 0.01,
                )
                return Plan(
                    action="change",
                    message=choice.message,
                    commands=[AddFeature(kind="add_feature", feature=spec)],
                )
            owner = matches[0].id
        choice = choice.model_copy(update={"sheet": owner, "action": "edit"})
    sheet = sheets.get(choice.sheet)
    if sheet is None:
        raise InvalidPlan("请从当前零件中指定一个已有的可展板特征。")
    if isinstance(sheet, model.SurfaceDevelop):
        if choice.first_source or choice.second_source:
            return None
        if choice.action == "download" and choice.flat_tolerance_mm is not None:
            raise InvalidPlan("只读下料请求不能修改轮廓公差。")
        if seam_pick and eligible[0]["source"] not in (sheet.id, sheet.surface):
            raise InvalidPlan("请从这张卷板的源面选取切缝位置。")
        changes = {}
        if choice.flat_tolerance_mm is not None:
            changes["flat_tolerance_mm"] = choice.flat_tolerance_mm
        if seam_point is not None:
            changes["seam_point"] = seam_point
        updated = sheet.model_copy(update=changes)
        if updated == sheet:
            return Plan(action="inspect", message=choice.message)
        return Plan(
            action="change",
            message=choice.message,
            commands=[ReplaceFeature(kind="replace_feature", feature=updated)],
        )
    if seam_point is not None:
        return None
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
                action="clarify",
                message=f"{sheet.id} 当前修订尚未生成展开轮廓。是否按 0.01 mm 轮廓公差生成？",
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
