"""Merge immutable part drafts with explicit choices at conflicting CAD fields."""


_ABSENT = object()
_KEYED_FIELDS = {"features": "id", "manufacturing_marks": "id", "machining_plans": "id"}
_OPTIONAL_MAPS = {"configurations", "publications"}


def _path(parent, field):
    return parent + "/" + str(field).replace("~", "~0").replace("/", "~1")


def merge_documents(base, candidates, choices):
    conflicts = []
    accepted = set()

    def differing(value, versions):
        changed = [item for item in versions.values() if item != value]
        return changed, any(item != changed[0] for item in changed[1:])

    def conflict(value, versions, path):
        selected = choices.get(path)
        if selected in versions:
            accepted.add(path)
            return versions[selected]
        conflicts.append({"path": path, "values": {source: {"present": item is not _ABSENT,
                                                             **({"value": item} if item is not _ABSENT else {})}
                                                     for source, item in versions.items()}})
        return value

    def merge(value, versions, path):
        if path[1:] in _KEYED_FIELDS:
            value = [] if value is _ABSENT else value
            versions = {source: [] if item is _ABSENT else item for source, item in versions.items()}
        elif path[1:] in _OPTIONAL_MAPS:
            value = {} if value is _ABSENT else value
            versions = {source: {} if item is _ABSENT else item for source, item in versions.items()}
        changed, diverged = differing(value, versions)
        if not diverged:
            return changed[0] if changed else value
        if isinstance(value, dict) and all(isinstance(item, dict) for item in versions.values()):
            keys = dict.fromkeys(key for item in (value, *versions.values()) for key in item)
            result = {}
            for key in keys:
                merged = merge(value.get(key, _ABSENT), {source: item.get(key, _ABSENT) for source, item in versions.items()}, _path(path, key))
                if merged is not _ABSENT:
                    result[key] = merged
            return result
        keyed = _KEYED_FIELDS.get(path[1:])
        if keyed and isinstance(value, list) and all(isinstance(item, list) for item in versions.values()):
            existing = {item[keyed]: item for item in value}
            revisions = {source: {item[keyed]: item for item in rows} for source, rows in versions.items()}
            ids = dict.fromkeys(key for item in (existing, *revisions.values()) for key in item)
            entries = {}
            for key in ids:
                merged = merge(existing.get(key, _ABSENT), {source: items.get(key, _ABSENT) for source, items in revisions.items()}, _path(path, key))
                if merged is not _ABSENT:
                    entries[key] = merged
            # Lists of CAD features carry regeneration order. Never silently prefer one reorder.
            base_order = [key for key in existing if key in entries]
            order_choices = {source: [key for key in items if key in entries and key in existing]
                             for source, items in revisions.items()}
            # Missing items in one candidate may have been kept by an explicit field resolution.
            order_choices = {source: order if set(order) == set(base_order) else base_order for source, order in order_choices.items()}
            order = merge(base_order, order_choices, _path(path, "$order"))
            return [entries[key] for key in [*order, *(key for key in entries if key not in existing)]]
        return conflict(value, versions, path)

    result = merge(base, candidates, "")
    return result, conflicts, accepted
