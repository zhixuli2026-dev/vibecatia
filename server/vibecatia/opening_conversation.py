"""Resolve abbreviated shell-inspection questions against measured, revision-pinned CAD history."""

from dataclasses import dataclass
import re

from . import model


@dataclass(frozen=True)
class OpeningQuestion:
    revisions: tuple[int, ...]
    compare: bool
    previous: bool = False


def revision_numbers(text):
    def chinese_number(match):
        word = match[1]
        digits = "零一二三四五六七八九"
        if "十" in word:
            left, right = word.split("十")
            n = (digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)
        elif len(word) == 1:
            n = digits.index(word)
        else:
            return match[0]
        return f"修订{n}"

    text = re.sub(r"第([一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])版", chinese_number, text)
    version = r"(?:修订(?:版)?\s*|第\s*)(\d{1,9})\s*(?:版|次修订)?|\b(?:revisions?|r)\s*(\d{1,9})\b"
    text = re.sub(r"\brevisions?\s+(\d+)\s+and\s+(\d+)\b", r"revision \1 and revision \2", text)
    return tuple(int(a or b) for a, b in re.findall(version, text)), re.sub(version, "@", text)


def contextual_wording(prompt):
    return (
        re.search(
            r"刚才|那时|当时|上次|之前|原先|以前|改完|补好|这个数|那一版|第.{1,6}版|"
            r"\b(?:earlier|previous|before|afterwards|last time|that (?:count|version))\b",
            prompt,
            re.I,
        )
        is not None
    )


def question(prompt):
    """Only self-contained follow-ups bypass general planning. Compound edits stay in the planner."""
    text = re.sub(r"[，,。.!！?？、：:]", " ", prompt.strip().lower()).strip()
    numbers, normalized = revision_numbers(text)
    if len(numbers) > 2:
        return None
    compact = re.sub(r"\s+", "", normalized)
    count = r"(?:那|那么|所以|现在|目前|这次|这版|总共|一共|它|这个壳|这张面)*(?:还剩|剩下|还有|剩|有|还留有|还剩下)?(?:几个|多少个|多少|几处)(?:开口|闭环)?(?:呢|了|吗)?"
    if re.fullmatch(count, compact) or re.fullmatch(
        r"(?:and|so)?howmany(?:openings?)?(?:are|do)?(?:there|we)?(?:remain|remaining|left|have)?(?:now)?",
        compact,
    ):
        return OpeningQuestion(numbers, False)
    if numbers:
        historic = r"(?:那|看下|查看|再看|看|在|当时|回到)*@(?:当时|那时|的时候)?(?:呢|的)?(?:(?:还剩|剩下|还有|有)?(?:几个|多少个|多少)(?:开口|闭环)?|开口数)?(?:呢|吗)?"
        if re.fullmatch(historic, compact) or re.fullmatch(
            r"(?:whatabout|howmanyopenings(?:wereleft)?(?:in|at)?|at)@", compact
        ):
            return OpeningQuestion(numbers, False)
    compare = r"(?:请|那|再)?(?:对比|比较)?(?:一下)?(?:修补前后|修改前后|跟上次|和上次|跟刚才|和刚才|@(?:和|与|到)@)(?:比|相比)?(?:一下)?(?:的)?(?:开口数|开口数量|开口|闭环数)?(?:变化|差几个|各有几个|各有多少|少了几个|变了多少)?(?:呢|吗)?"
    if re.fullmatch(compare, compact) or re.fullmatch(
        r"(?:compareopenings(?:beforeandafter|in@and@)|howmanyfewer(?:openings)?(?:thanbefore)?)", compact
    ):
        return OpeningQuestion(numbers, True)
    return None


def facts(result):
    return [
        {
            "source": check["first"],
            "loops": sum(o["closed"] for o in check["openings"]),
            "free_edges": len(check["open_boundaries"]),
            "branches": sum(not o["closed"] for o in check["openings"]),
        }
        for check in (result.get("measurements") or {}).get("surface_checks", ())
        if check.get("second") is None and "openings" in check and "open_boundaries" in check
    ]


def edited_shells(commands):
    operations = {"surface_cap", "surface_close", "surface_join", "surface_simplify"}
    return {
        feature["id"]
        for command in commands or ()
        if isinstance(feature := command.get("feature"), dict)
        and (feature.get("kind") in operations or feature.get("kind") == "surface_heal" and feature.get("frozen_boundary"))
    }


def previous_reports(rows, earlier_than=None):
    """Keep the latest measurement and, when requested, a distinct earlier baseline."""
    found = []
    document_id = None
    edits = set()
    for row in rows:
        doc = row["destination"] or {}
        if row["state"] != "ready" or doc.get("kind") != "part" or (document_id and doc["id"] != document_id):
            break
        document_id = doc["id"]
        if row["action"] == "inspect" and row["base_revision"]:
            counts = facts({"measurements": {"surface_checks": row["checks"] or []}})
            if not counts:
                break
            mixed = row.get("other_checks") or any(c.get("second") for c in row["checks"])
            if mixed and found:
                break
            if not found or earlier_than is not None and row["base_revision"] < earlier_than:
                found.append(
                    {
                        "destination": doc,
                        "base_revision": row["base_revision"],
                        "counts": counts,
                        "mixed": bool(mixed),
                        "edited_shells": sorted(edits),
                    }
                )
            edits.clear()
            if earlier_than is None or row["base_revision"] < earlier_than:
                break
        elif repaired := edited_shells(row.get("confirmed_commands")):
            edits.update(repaired)
        elif not row["awaiting"]:
            break
    return found


def ancestors(document, source):
    """Only follow the material being edited, excluding cutting tools and construction curves."""
    features = {f.id: f for f in document.features}
    seen = set()
    pending = [source]
    while pending:
        name = pending.pop()
        if name in seen or name not in features:
            continue
        seen.add(name)
        f = features[name]
        if isinstance(f, model.SurfaceCap):
            pending.append(f.edge.source)
        elif isinstance(f, model.SurfaceJoin):
            pending.extend(f.surfaces)
        elif isinstance(
            f,
            (
                model.SurfaceClose,
                model.SurfaceTrim,
                model.SurfaceOffset,
                model.SurfaceExtend,
                model.SurfaceExtract,
                model.SurfaceSimplify,
                model.SurfaceRemoveFaces,
                model.SurfacePoleEdit,
                model.SurfaceRegionDeform,
            ),
        ):
            pending.append(f.surface)
        elif parent := model.suppression_source(f):
            pending.append(parent)
    return seen


def resolve_targets(anchor_doc, revision_doc, sources, picks):
    by_name = {f.id: f for f in revision_doc.features}
    outputs = [
        name
        for name in revision_doc.outputs
        if name in by_name
        and (name not in revision_doc.suppressed or model.suppression_source(by_name[name]) is not None)
    ]
    old_features = {f.id: f for f in anchor_doc.features}
    chosen = []
    for source in sources:
        old = ancestors(anchor_doc, source)
        if not old:
            return [], f"原检查中的片体 {source} 已不可用。请在当前修订重新选择片体。"
        capable = []
        for name in outputs:
            new = ancestors(revision_doc, name)
            common = new & old
            if source not in new and name not in old:
                continue
            if any(
                type(old_features[k]) is not type(by_name[k])
                or isinstance(by_name[k], model.AssetImport)
                and old_features[k].asset_id != by_name[k].asset_id
                for k in common
            ):
                continue
            capable.append(name)
        selected = [name for name in capable if name in picks]
        if len(selected) == 1:
            capable = selected
        if len(capable) != 1:
            return [], (
                f"{source} 对应多个可见结果，请选定要复测的片体：" + "、".join(capable) + "。"
                if capable
                else f"此修订中没有 {source} 对应的可见片体，请选定要检查的结果。"
            )
        if capable[0] in chosen:
            return [], "多个原片体已合并为同一个结果。请指定要比较的片体。"
        chosen.append(capable[0])
    materials = set().union(*(ancestors(revision_doc, name) for name in chosen))
    if picks and not set(picks).issubset(materials):
        return [], "本轮选区与上次检查的片体不同。请指明是重新检查上次的片体，还是检查新选区。"
    return chosen, None


def answer(request, records, focus, picks, document_at, measure):
    last = records[0]
    doc = last["destination"]

    def clarify(message):
        return {"action": "clarify", "message": message, "opening_topic": doc}

    if not focus or focus["id"] != doc["id"]:
        return clarify(f"上次检查的是「{doc['name']}」的开口。请指定这次要检查的文档和片体。")
    if last.get("mixed"):
        return clarify("上一轮同时检查了开口和其他几何。请说明要统计哪一项。")
    current = focus["revision"]
    revision = request.revisions[-1] if request.revisions else current
    if any(n < 1 or n > current for n in request.revisions):
        return clarify(f"「{focus['name']}」当前为修订 {current}，请指定已保存的修订。")
    if request.previous:
        revision = next((r["base_revision"] for r in records if r["base_revision"] < current), None)
        if revision is None:
            return clarify("没有更早的开口检查记录。请指定要回看的已保存修订。")
    before = None
    if request.compare:
        before = (
            request.revisions[0]
            if len(request.revisions) == 2
            else next((r["base_revision"] for r in records if r["base_revision"] < revision), None)
        )
        if before is None:
            return clarify("没有更早的开口检查可作基准。请指定要比较的两个已保存修订。")
    names = [item["source"] for item in last["counts"]]
    anchor_n = last["base_revision"]
    docs = {anchor_n: document_at(anchor_n)}
    if (picks or last.get("edited_shells")) and current not in docs:
        docs[current] = document_at(current)
    for repaired in last.get("edited_shells", ()):
        if not set(names).intersection(ancestors(docs[current], repaired)):
            return clarify("刚才修改的片体与上次测量的对象不同。请指明要检查的片体。")
    if picks and len(names) > 1:
        related = []
        for name in names:
            for pick in picks:
                matches, _ = resolve_targets(docs[anchor_n], docs[current], [name], {pick})
                if matches:
                    related.append(name)
                    break
        if not related:
            return clarify("本轮选区与上次检查的片体不同。请指定要复测的片体。")
        names = related
    if picks and revision != current:
        _, error = resolve_targets(docs[anchor_n], docs[current], names, picks)
        if error:
            return clarify(error)

    def checks(number):
        if number not in docs:
            docs[number] = document_at(number)
        sources, error = resolve_targets(
            docs[anchor_n], docs[number], names, picks if number == current else ()
        )
        if error:
            return None, error
        measured = [measure(docs[number], source) for source in sources]
        return {"surface_checks": measured}, None

    measured, error = checks(revision)
    if error:
        return clarify(error)
    result = {"action": "inspect", "base_revision": revision, "destination": doc, "measurements": measured}
    now = facts(result)
    lines = [
        f"修订 {revision} 的 {item['source']} 有 {item['loops']} 个闭环、{item['free_edges']} 条开边"
        + (f"，另有 {item['branches']} 组分支或未闭合的边" if item["branches"] else "")
        + "。"
        for item in now
    ]
    if before is not None:
        earlier, error = checks(before)
        if error:
            return clarify(error)
        old = facts({"measurements": earlier})
        if not request.revisions:
            prior = next(row for row in records if row["base_revision"] == before)
            if {item["source"] for item in prior["counts"]} != {item["source"] for item in old}:
                return clarify("上次测量针对其他片体。请指定比较的两个修订和片体。")
        changes = [
            {"before": a, "after": b, "delta": b["loops"] - a["loops"]} for a, b in zip(old, now, strict=True)
        ]
        measured["opening_comparison"] = {"from_revision": before, "to_revision": revision, "items": changes}
        for change in changes:
            a, b = change["before"], change["after"]
            lines.append(
                f"修订 {before} 的 {a['source']} 为 {a['loops']} 个闭环，修订 {revision} 的 {b['source']} 为 {b['loops']} 个。"
            )
    result["message"] = " ".join(lines)
    return result
