"""Compile a repair of one diagnosed opening using the exact verified boundary."""
import json
import re
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from . import model


class RepairIntent(model.Record):
    action: Literal["cap", "cap_and_close", "other"]
    message: str
    construction: Literal["fill", "support"] = "fill"
    continuity: Literal["g0", "g1", "g2"] = "g0"
    tolerance: Annotated[FiniteFloat, Field(ge=1e-6, le=0.1)] = 0.001
    visibility: Literal["replace_source", "only_result", "keep_source"] = "replace_source"
    cap_id: model.Identifier | None = None
    solid_id: model.Identifier | None = None
    delivery_formats: list[model.Format] = Field(default_factory=list)


def selected_repair(service, draft, prompt, edge, feedback):
    from .agent import AddFeature, InvalidPlan, Plan, SetOutputs

    if not re.search(r"补|修复|封|填|缝|\b(?:cap|patch|restore|repair|fill|close|sew)\b", prompt, re.I):
        return None
    if edge.source not in draft.outputs:
        return None
    intent = service.complete(
        "Interpret the request about one already measured and picked closed free boundary. Use cap to fill "
        "and sew just that rim. Keeping other openings or ports open always means cap. Use cap_and_close "
        "only if the user asks for a solid after capping the last rim. Use support to restore the original "
        "trimmed surface, fill for a new patch. Only return explicitly requested feature IDs. Deliverables "
        "can follow confirmation. Preserve other outputs unless the user requests only the result. Return "
        "other for negation, measurement-only requests, ambiguities, different openings, other modelling "
        "operations, or any needed geometry beyond this precise rim. Reply in the user's language. JSON: "
        + json.dumps(RepairIntent.model_json_schema()),
        RepairIntent,
        {"request": prompt, "source": edge.source, "outputs": draft.outputs, "previous_error": feedback},
    )
    if intent.action == "other":
        return None
    if intent.action == "cap_and_close" and re.search(
        r"保留.{0,18}(?:窗口|筒口|开口)|保持.{0,12}敞开|keep.{0,30}open", prompt, re.I
    ):
        raise InvalidPlan("其他边界需要保持敞开。本轮仅补选定环，请保留有开口的曲面壳。")
    used = {feature.id for feature in draft.features}

    def identifier(requested, stem):
        named = requested and re.search(
            r"(?:命名为?|取名(?:为)?|名为|名称(?:为)?|特征名(?:为)?|命名成|叫做?|\b(?:named?|call(?:ed)?|identifier|feature id)\s+)"
            r"\s*[“\"']?\s*" + re.escape(requested) + r"(?![A-Za-z0-9_.-])",
            prompt,
            re.I,
        )
        if named and requested in used:
            raise InvalidPlan(f"本轮请求的特征名 {requested} 已存在。请保留原特征。")
        mentioned = requested and re.search(
            r"(?<![A-Za-z0-9_.-])" + re.escape(requested) + r"(?![A-Za-z0-9_.-])", prompt
        )
        value = requested if named or (mentioned and requested not in used) else stem
        index = 1
        while value in used:
            index += 1
            value = f"{stem}_{index}"
        used.add(value)
        return value

    cap = model.SurfaceCap(
        kind="surface_cap",
        id=identifier(intent.cap_id, "cap"),
        edge=edge,
        construction=intent.construction,
        continuity=intent.continuity,
        tolerance=intent.tolerance,
    )
    commands = [AddFeature(kind="add_feature", feature=cap)]
    result = cap.id
    if intent.action == "cap_and_close":
        closed = model.SurfaceClose(
            kind="surface_close", id=identifier(intent.solid_id, "solid"), surface=cap.id
        )
        commands.append(AddFeature(kind="add_feature", feature=closed))
        result = closed.id
    if intent.visibility == "only_result":
        outputs = [result]
    elif intent.visibility == "keep_source":
        outputs = [*draft.outputs, result]
    else:
        outputs = [result if name == edge.source else name for name in draft.outputs]
    commands.append(SetOutputs(kind="set_outputs", outputs=outputs))
    return Plan(
        action="change", message=intent.message, commands=commands, delivery_formats=intent.delivery_formats
    )
