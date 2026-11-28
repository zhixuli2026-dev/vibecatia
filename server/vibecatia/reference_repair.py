"""Preview reference recovery without changing a model, a turn or its historical context."""

from fastapi import HTTPException


def _identity(source):
    return {key: value for key, value in source.items() if key != "revision"}


def _selection(ref, revision, pick):
    data = ref.model_dump(mode="json")
    return type(ref).model_validate({**data, "revision": revision, "selections": [pick]})


def _drawing_anchor(document, pick):
    pages = [document, *document.get("additional_pages", [])]
    if pick.page > len(pages):
        raise ValueError("原图纸页已删除。")
    page = pages[pick.page - 1]
    mark = next(
        (a for a in page.get("annotations", []) if a["id"] == pick.annotation and a["kind"] == "dimension"),
        None,
    )
    if not mark:
        raise ValueError("该页原尺寸已删除。")
    view = next(v for v in page["views"] if v["id"] == mark["view"])
    return (
        _identity(document["source"]),
        page.get("title"),
        view,
        {k: mark.get(k) for k in ("id", "view", "measure", "hole", "edges")},
    )


def _local(pick, pose):
    result = {**pick, "point": pose.rotation.inv().apply(pick["point"] - pose.translation).tolist()}
    if "normal" in pick:
        result["normal"] = pose.rotation.inv().apply(pick["normal"]).tolist()
    return result


def _world(pick, pose, source):
    result = {
        **pick,
        "source": source,
        "point": (pose.rotation.apply(pick["point"]) + pose.translation).tolist(),
    }
    if "normal" in pick:
        result["normal"] = pose.rotation.apply(pick["normal"]).tolist()
    return result


def repair_document(ref, head, part_transfer, snapshot, occurrences, document):
    revision = head["current_revision"]
    identifier = ref.project_id if ref.kind == "part" else ref.id
    output = {
        "id": str(identifier),
        "name": head["name"],
        "kind": ref.kind,
        "from_revision": ref.revision,
        "revision": revision,
    }
    picks = [item.model_dump(mode="json", exclude_none=True) for item in ref.selections]
    if ref.kind == "part":
        return {**output, "items": part_transfer(identifier, ref.revision, revision, picks)}

    before, after = document(ref.revision), document(revision)
    placements = None
    rows = []
    for item, pick in zip(ref.selections, picks, strict=True):
        try:
            if ref.kind == "drawing":
                if _drawing_anchor(before, item) != _drawing_anchor(after, item):
                    raise ValueError("尺寸所在的图纸页、视图或测量对象发生变化。")
                snapshot(_selection(ref, revision, pick))
            else:
                recorded = snapshot(_selection(ref, ref.revision, pick))["selections"][0]
                if item.kind == "component":
                    selected = snapshot(_selection(ref, revision, pick))["selections"][0]
                    if _identity(selected["document"]) != _identity(recorded["document"]):
                        raise ValueError("该实例路径已换成另一份源文档。")
                else:
                    if before.get("drilling") or after.get("drilling"):
                        raise ValueError("该装配含实例级加工，请重选加工后的几何。")
                    if placements is None:
                        placements = occurrences(ref.revision), occurrences(revision)
                    path = tuple(recorded["path"])
                    old, new = (group.get(path) for group in placements)
                    if not old or not new or old[1].project_id != new[1].project_id:
                        raise ValueError("原叶实例已移除或更换源零件。")
                    local = _local(pick, old[2])
                    local["source"] = recorded.get("source") or recorded.get("reference", {}).get("source")
                    (mapped,) = part_transfer(old[1].project_id, old[1].revision, new[1].revision, [local])
                    if "reason" in mapped:
                        raise ValueError(mapped["reason"])
                    pick = _world(mapped["pick"], new[2], path[0])
                    confirmed = snapshot(_selection(ref, revision, pick))["selections"][0]
                    if tuple(confirmed["path"]) != path:
                        raise ValueError("新位置命中了另一条实例路径。")
            rows.append({"kind": item.kind, "pick": pick})
        except HTTPException as error:
            if error.status_code != 422:
                raise
            detail = error.detail
            rows.append(
                {
                    "kind": item.kind,
                    "reason": detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail),
                }
            )
        except ValueError as error:
            rows.append({"kind": item.kind, "reason": str(error)})
    return {**output, "items": rows}
