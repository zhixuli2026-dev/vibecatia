"""Entry points for the local CAD process pool."""

from pathlib import Path
from uuid import UUID

from . import model


def evaluate(document: model.Document, path: Path | None = None, format: model.Format = "step",
             assets: dict[UUID, Path] | None = None):
    # Load the native kernel inside the worker process.
    from .geometry import GeometryError, rebuild

    try:
        geometry = rebuild(document, assets)
        if path is not None:
            geometry.export(path, format)
        measurements = geometry.measurements()
        if path is None and document.experiments:
            from .design_experiment import reports
            measurements.update(reports(document, assets))
        return {"measurements": measurements}
    except GeometryError as error:
        return {"error": error.as_detail()}


def evaluate_sketch(feature: model.ConstrainedSketch, parameters, history=None, assets=None):
    from .geometry import solve_sketch

    try:
        return solve_sketch(feature, parameters, history, assets)
    except (RuntimeError, TypeError, ValueError, AttributeError) as error:
        return {"error": {"feature": feature.id, "message": str(error)}}


def edit_sketch(feature: model.ConstrainedSketch, parameters, operation, history=None, assets=None):
    from .geometry import edit_sketch as apply

    try:
        return apply(feature, parameters, operation, history, assets)
    except (RuntimeError, TypeError, ValueError, AttributeError) as error:
        return {"error": {"feature": feature.id, "message": str(error)}}


def sketch_with_history(history, feature, parameters, operation, assets=None):
    if operation is None:
        return evaluate_sketch(feature, parameters, history, assets)
    return edit_sketch(feature, parameters, operation, history, assets)


def recognize_step(document, source, assets=None):
    from .feature_recognition import recognize

    return recognize(document, source, assets)


def export_part_occurrence(document, assets, pose, key, name, color, path):
    import build123d as bd
    from .assembly import _place
    from .geometry import GeometryError, Result, rebuild

    try:
        shape = _place(rebuild(document, assets).shape, pose)
        shape.label = name
        if color is not None:
            shape.color = bd.Color(*color)
        Result(shape, {key: shape}, {}, {}, output_shapes=[shape]).export(path, "glb", selectable={key: shape})
        return {}
    except (ValueError, RuntimeError) as error:
        return {"error": error.as_detail() if isinstance(error, GeometryError) else str(error)}


def pick_face(document: model.Document, point, normal, source=None, contextual=False, assets=None, *, highlight=False):
    from .geometry import GeometryError, rebuild
    from .topology import select_face

    try:
        result = rebuild(document, assets)
        return select_face(result.pickable_outputs(source), point, normal, contextual, highlight=highlight)
    except (GeometryError, ValueError) as error:
        return {"error": {"feature": getattr(error, "feature", "selection"), "message": str(error)}}


def transfer_reference_picks(document, previous, picks, assets=None):
    from .reference_transfer import transfer_part
    return transfer_part(document, previous, picks, assets)


def pick_edge(document: model.Document, point, tolerance, source=None, assets=None):
    from .geometry import GeometryError, rebuild
    from .topology import select_edge

    try:
        result = rebuild(document, assets)
        return select_edge(result.pickable_outputs(source), point, tolerance)
    except (GeometryError, ValueError) as error:
        return {"error": {"feature": getattr(error, "feature", "selection"), "message": str(error)}}


def pick_opening_edge(document, reference, point, tolerance, assets=None):
    from .geometry import GeometryError, rebuild
    from .surface_openings import resolve_opening_pick

    try:
        return resolve_opening_pick(rebuild(document, assets), reference, point, tolerance)
    except (GeometryError, ValueError) as error:
        return {"error": {"feature": reference.source, "message": str(error)}}


def evaluate_assembly(document, definitions, assets, path=None, format="step", inspection=None, label="VibeCATIA Assembly"):
    from .assembly import evaluate as assemble

    return assemble(document, definitions, assets, path, format, inspection, label)


def evaluate_section(document, request, assets=None):
    from .inspection import evaluate_section as measure

    return measure(document, request, assets)


def evaluate_measurement(document, request, assets=None):
    from .inspection import evaluate_measurement as measure

    return measure(document, request, assets)


def evaluate_inspections(document, requests, assets=None):
    from .inspection import evaluate_inspections as measure

    return measure(document, requests, assets)


def pick_vertex(document, point, tolerance, source=None, assets=None):
    from .inspection import pick_vertex as select

    return select(document, point, tolerance, assets, source=source)


def evaluate_difference(document, reference, output=None, assets=None):
    from .inspection import evaluate_difference as measure

    return measure(document, reference, output, assets)


def evaluate_surface_continuity(document, request, output=None, assets=None):
    from copy import copy

    import build123d as bd

    from .geometry import GeometryError, Result, rebuild
    from .surface_operations import continuity

    try:
        features = rebuild(document, assets).features
        report = continuity(features, request)
        if output is not None:
            faces = [copy(features[name]) for name in (request.first, request.second) if name is not None]
            Result(bd.Compound(children=faces), {}, {}, {}).export(output, "glb")
        return report
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", "surface_continuity"), "message": str(error)}}


def evaluate_short_edges(document, request, assets=None):
    from .geometry import GeometryError, rebuild
    from .surface_editing import inspect_short_edges

    try:
        shape = rebuild(document, assets).features.get(request.surface)
        if shape is None:
            raise ValueError("该修订找不到要检查的曲面。")
        return inspect_short_edges(shape, request)
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", request.surface), "message": str(error)}}


def evaluate_surface_curvature(document, request, output=None, assets=None):
    from .geometry import GeometryError, Result, rebuild
    from .surface_curvature import report

    try:
        shape = rebuild(document, assets).features.get(request.feature)
        if shape is None:
            raise ValueError("该修订找不到所选曲面特征。")
        if output is not None:
            Result(shape, {}, {}, {}).export(output, "glb")
            return {}
        return report(shape, request)
    except (GeometryError, ValueError, RuntimeError) as error:
        return {"error": {"feature": getattr(error, "feature", request.feature), "message": str(error)}}


def evaluate_drawing(document, root, definitions, assets, path=None, format=None):
    from .drawing import evaluate as draw

    return draw(document, root, definitions, assets, path, format)


def export_flat_pattern(document, output, feature, assets=None):
    from .geometry import GeometryError, rebuild
    from .sheet_metal import export_flat

    try:
        flat = rebuild(document, assets).flat_profiles.get(feature)
        if flat is None:
            raise GeometryError(feature, "该修订没有这个钣金特征。")
        export_flat(flat, output)
        return {}
    except (GeometryError, ValueError) as error:
        return {"error": {"feature": getattr(error, "feature", feature), "message": str(error)}}
