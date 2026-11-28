"""Resolve a request for an existing part's developed cutting pattern."""

import json
import re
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


def _explicit_pattern_creation(request):
    text = re.sub(r'「[^」]*」|“[^”]*”|"[^"]*"', "", request).casefold()
    if re.search(
        r"不要|无需|不用|不必|仅下载|只下载|工程图|图框|图签|是否|能否|[?？]|"
        r"\b(?:don't|do not|without|only download|drawing sheet|title block)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"(?<![导输])出(?:一[张份])?(?:二维)?(?:展开|下料)|(?:生成|制作|创建|做)(?:一[张个份])?[^。！？；;\n]{0,24}(?:下料|展开图|展开轮廓)|"
            r"\b(?:create|generate|make|produce)\b[^.!?;\n]{0,50}\b(?:flat pattern|cutting pattern|cutting blank)\b",
            text,
        )
    )


def cutting_output_plan(draft, request, plan):
    """Keep a requested cutting DXF associated with its sheet and preserve the part outputs."""
    from .agent import AddFeature, Plan, ReplaceFeature, SetOutputs

    additions = [c for c in plan.commands if isinstance(c, AddFeature)]
    if len(additions) != 1 or not isinstance(additions[0].feature, model.SurfaceDevelop):
        return plan
    pattern = additions[0].feature
    if not _explicit_pattern_creation(request) or re.search(
        r"(?:设为|设成|作为|加入|添加到|新增|显示为)(?:三维|零件|实体|模型|的)*输出|"
        r"(?:show|include|add|set)\b[^.!?]{0,42}\b(?:3d|part|model) outputs?", request, re.I
    ):
        return plan
    if len(plan.commands) > 1:
        outputs = [c for c in plan.commands if isinstance(c, SetOutputs)]
        if (
            len(plan.commands) != 2 or len(outputs) != 1
            or outputs[0].outputs not in (draft.outputs, [*draft.outputs, pattern.id])
        ):
            return plan
        # A derived cut file is exported on its own endpoint. Adding it to model
        # outputs would export a duplicate face alongside the original STEP solid.
        plan = plan.model_copy(update={"commands": additions})
    if (
        pattern.seam_point is not None
        or pattern.id.casefold() in request.casefold()
        or re.search(r"独立|单独|另[行存建]|副本|命名|取名|新特征|separate|independent|copy|named|new feature", request, re.I)
    ):
        return plan
    sheet = next((f for f in draft.features if f.id == pattern.surface), None)
    if not isinstance(sheet, model.SurfaceBlend) or sheet.developable is None:
        return plan
    settings = sheet.developable.model_copy(update={"flat_tolerance_mm": pattern.flat_tolerance_mm})
    updated = sheet.model_copy(update={"developable": settings})
    if updated == sheet:
        return Plan(action="inspect", message=plan.message, basis=plan.basis)
    return plan.model_copy(update={
        "commands": [ReplaceFeature(kind="replace_feature", feature=updated)],
        "construction_roots": [f for f in plan.construction_roots if f != pattern.id],
    })


def _seam_reference(request):
    """Return the user's literal witness or request to bind the current material pick."""
    number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
    triple = rf"[（(]\s*({number})\s*[,，]\s*({number})\s*[,，]\s*({number})\s*[)）]"
    locations = re.findall(
        r"(?:经过|穿过|通过|见证点|切缝位置(?:为|是)?|through)\s*(?:点|point)?\s*"
        + triple
        + r"(?:\s*(mm|毫米|cm|厘米|inch|英寸))?",
        request,
        re.IGNORECASE,
    )
    clauses = re.split(r"[。！？；;.!?\n]", request.casefold())
    picked = any(
        re.search(r"切缝|开缝|seam|slit", clause)
        and re.search(
            r"(?:点选|拾取|点击|点中|选中)(?:的|过的)?(?:面内)?(?:位置|点)|我(?:刚才)?点的(?:这个)?(?:位置|点)|"
            r"(?:picked|clicked|selected) (?:point|location|position)",
            clause,
        )
        for clause in clauses
    )
    literal = None
    if len(locations) == 1:
        x, y, z, unit = locations[0]
        factor = {"cm": 10, "厘米": 10, "inch": 25.4, "英寸": 25.4}.get(unit.lower(), 1)
        literal = tuple(float(n) * factor for n in (x, y, z))
    return literal, picked, len(locations) > 1 or (literal is not None and picked)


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
    creation = _explicit_pattern_creation(request)
    quantity = re.findall(
        r"(?:轮廓公差|弦偏差公差|outline tolerance|chord tolerance|tolerance)\s*"
        r"(?:为|设为|设置为|收紧到|to|of|=)?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)"
        r"\s*(mm|毫米|µm|μm|微米|cm|厘米|inch(?:es)?|英寸)(?![a-z])",
        request,
        re.IGNORECASE,
    )
    if (
        len(quantity) == 1
        and choice.action in ("edit", "picked_face", "download")
        and creation
    ):
        number, unit = quantity[0]
        factor = {
            "mm": 1,
            "毫米": 1,
            "µm": 0.001,
            "μm": 0.001,
            "微米": 0.001,
            "cm": 10,
            "厘米": 10,
            "inch": 25.4,
            "inches": 25.4,
            "英寸": 25.4,
        }[unit.lower()]
        tolerance = float(number) * factor
        if not 0.001 <= tolerance <= 1:
            return Plan(
                action="clarify", message="展开轮廓公差需要在 0.001 至 1 mm 之间。"
            )
        choice = choice.model_copy(update={"flat_tolerance_mm": tolerance})
    if choice.action == "download" and creation:
        owner = sheets.get(choice.sheet)
        if owner is None and len(eligible) == 1:
            owner = sheets.get(eligible[0]["source"])
        if owner is not None:
            choice = choice.model_copy(update={"action": "edit", "sheet": owner.id})
        elif len(eligible) == 1:
            choice = choice.model_copy(update={"action": "picked_face"})
    if choice.action == "other":
        return None
    if choice.action == "clarify":
        return Plan(action="clarify", message=choice.message)
    seam_point = getattr(choice, "seam_point_mm", None)
    seam_pick = getattr(choice, "seam_at_pick", False)
    if wants_seam:
        literal, picked_witness, ambiguous = _seam_reference(request)
        if ambiguous:
            return Plan(action="clarify", message="请指定要作为切缝的一个见证点。")
        if literal is not None:
            seam_point, seam_pick = literal, False
        elif picked_witness:
            seam_point, seam_pick = None, True
    if seam_pick:
        if len(eligible) != 1 or (
            seam_point is not None
            and any(
                abs(a - b) > 0.001
                for a, b in zip(seam_point, eligible[0]["point_mm"], strict=True)
            )
        ):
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
