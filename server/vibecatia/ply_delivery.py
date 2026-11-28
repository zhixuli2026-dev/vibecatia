"""Build revision-pinned layup instructions and closed 3D shop-floor contours."""

from hashlib import sha256
from io import BytesIO, StringIO
import json
from math import cos, radians, sin

import build123d as bd
import ezdxf
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.gp import gp_Pnt, gp_Vec

from . import datum_geometry
from .scan_fitting import rigid_registration


def digest(value):
    # JSON clients can serialize the same coordinate as 5, 5.0 or -0.0/0.
    # Canonicalize numeric values while preserving JSON booleans and strings.
    def normalize(item):
        if isinstance(item,float) and item.is_integer():
            return int(item)
        if isinstance(item,(list,tuple)):
            return [normalize(v) for v in item]
        if isinstance(item,dict):
            return {k:normalize(v) for k,v in item.items()}
        return item
    canonical = json.dumps(normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


def contact_path(surface, bounds, angle_deg, deflection, measured_warp=None):
    """Follow the four trimmed iso-curves in UV order on the ply contact surface."""
    u0, u1, v0, v1 = bounds
    boundaries = (
        (surface.VIso(v0), u0, u1, False),
        (surface.UIso(u1), v0, v1, False),
        (surface.VIso(v1), u0, u1, True),
        (surface.UIso(u0), v0, v1, True),
    )
    path = []
    for curve, low, high, reverse in boundaries:
        edge = bd.Edge(BRepBuilderAPI_MakeEdge(curve, low, high).Edge())
        points = [tuple(p) for p in edge.positions(deflection=deflection)]
        if reverse:
            points.reverse()
        path.extend(points[:-1])
    if len(path) < 3 or len(path) > 8192:
        raise ValueError("铺层轮廓采样点数超出交付范围，请调整弦高或裁片范围。")
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    surface.D1((u0 + u1) / 2, (v0 + v1) / 2, p, du, dv)
    first = np.array(du.Coord())
    first /= np.linalg.norm(first)
    normal = np.cross(first, dv.Coord())
    normal /= np.linalg.norm(normal)
    if measured_warp is None:
        roll = radians(angle_deg)
        warp = cos(roll) * first + sin(roll) * np.cross(normal, first)
    else:
        warp = np.asarray(measured_warp) - normal * np.dot(measured_warp, normal)
        if np.linalg.norm(warp) < 1e-8:
            raise ValueError("无法在裁片中点确定已铺放纤维的切向。")
        warp /= np.linalg.norm(warp)
    return {"outline_mm": path, "anchor_mm": list(p.Coord()), "warp": warp.tolist(), "normal": normal.tolist()}


def register(settings, datums, dim):
    local = np.array([tuple(datum_geometry.point(datums, target.nominal, dim)) for target in settings.targets])
    measured = np.array([target.measured_mm for target in settings.targets])
    rotation, translation, _ = rigid_registration(local, measured, settings.tolerance_mm, settings.tool)
    residuals = np.linalg.norm(local @ rotation.T + translation - measured, axis=1)
    return {
        "tool": settings.tool,
        "rotation": rotation.tolist(),
        "translation_mm": translation.tolist(),
        "max_residual_mm": float(residuals.max()),
        "tolerance_mm": settings.tolerance_mm,
        "targets": [
            {
                "id": target.id,
                "nominal_mm": point.tolist(),
                "measured_mm": target.measured_mm,
                "residual_mm": float(residual),
            }
            for target, point, residual in zip(settings.targets, local, residuals)
        ],
    }


def instructions(report, alignment, chord_mm):
    rotation = np.asarray(alignment["rotation"])
    translation = np.asarray(alignment["translation_mm"])
    pieces = []
    for zone in report["zones"]:
        for ply in zone["plies"]:
            path = ply.pop("contact_path")
            drape = ply.get("drape") or {}
            w, h = ply["width_mm"], ply["height_mm"]
            flat = drape.get("outline_mm", [[0, 0], [w, 0], [w, h], [0, h]])
            piece = {
                "zone": zone["id"],
                "id": ply["id"],
                "source_ply": ply.get("source_ply", ply["id"]),
                "material": ply["material"],
                "angle_deg": ply["angle_deg"],
                "thickness_mm": ply["thickness_mm"],
                "flat_mm": flat,
                "flat_center_mm": drape.get("flat_center_mm", [w / 2, h / 2]),
                "flat_warp_deg": 0 if drape.get("method") == "orthotropic_energy" else ply["angle_deg"],
            }
            pieces.append(
                {
                    **piece,
                    "sequence": len(pieces) + 1,
                    "piece_sha256": digest({**piece, "path": path}),
                    "outline_mm": (np.asarray(path["outline_mm"]) @ rotation.T + translation).tolist(),
                    "anchor_mm": (rotation @ path["anchor_mm"] + translation).tolist(),
                    "normal": (rotation @ path["normal"]).tolist(),
                    "warp": (rotation @ path["warp"]).tolist(),
                }
            )
    return {"registration": alignment, "chord_mm": chord_mm, "pieces": pieces}


def release(project_id, revision, feature_id, report):
    content = {
        "format": "vibecatia.ply-placement.v1",
        "project_id": str(project_id),
        "revision": revision,
        "feature": feature_id,
        "unit": "mm",
        "surface": "contact",
        **report["placement"],
    }
    return {**content, "sha256": digest(content)}


def projection_dxf(release):
    document = ezdxf.new("R2010")
    document.units = ezdxf.units.MM
    for layer in ("PLACEMENT", "WARP", "NORMAL", "TOOL_TARGET"):
        document.layers.new(layer)
    document.appids.new("VIBECATIA")
    space = document.modelspace()
    identity = [(1000, release["project_id"]), (1071, release["revision"]), (1000, release["feature"])]
    for target in release["registration"]["targets"]:
        entity = space.add_point(target["measured_mm"], dxfattribs={"layer": "TOOL_TARGET"})
        entity.set_xdata("VIBECATIA", [*identity, (1000, target["id"])])
    for piece in release["pieces"]:
        meta = [
            *identity,
            (1071, piece["sequence"]),
            (1000, piece["zone"]),
            (1000, piece["id"]),
            (1040, piece["angle_deg"]),
            (1000, piece["piece_sha256"]),
        ]
        outline = space.add_polyline3d(piece["outline_mm"], close=True, dxfattribs={"layer": "PLACEMENT"})
        outline.set_xdata("VIBECATIA", meta)
        start = np.array(piece["anchor_mm"])
        extent = np.linalg.norm(np.ptp(piece["outline_mm"], axis=0))
        arrow = space.add_line(
            start, start + np.asarray(piece["warp"]) * extent * 0.12, dxfattribs={"layer": "WARP"}
        )
        arrow.set_xdata("VIBECATIA", meta)
        surface_normal = space.add_line(
            start, start + np.asarray(piece["normal"]) * extent * 0.08, dxfattribs={"layer": "NORMAL"}
        )
        surface_normal.set_xdata("VIBECATIA", meta)
    stream = StringIO()
    document.write(stream)
    return stream.getvalue().encode("utf-8")


def check_release(manifest, project_id, feature_id, original, current_revision, current):
    issued = release(project_id, manifest["revision"], feature_id, original)
    result = {"file_revision": manifest["revision"], "current_revision": current_revision}
    try:
        intact = digest(manifest) == digest(issued)
    except (ValueError, TypeError):
        intact = False
    if not intact:
        return {**result, "status": "invalid", "reason": "文件内容与源修订发放的数据不符。"}
    if not current.get("placement") or current.get("drape", {}).get("status") == "exceeds_limits":
        return {**result, "status": "withdrawn", "reason": "当前修订已移除工装或铺放超限。"}
    old, new = original["placement"], current["placement"]

    def identities(placement):
        return {(p["zone"], p["id"]): (p["piece_sha256"], p["sequence"]) for p in placement["pieces"]}

    a, b = identities(old), identities(new)
    return {
        **result,
        "status": "current" if manifest["revision"] == current_revision else "outdated",
        "registration_changed": digest(old["registration"]) != digest(new["registration"]),
        "changed_pieces": ["/".join(key) for key in sorted(a.keys() | b.keys()) if a.get(key) != b.get(key)],
    }


def ply_book(release):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas
    from .drawing import _font

    stream = BytesIO()
    pdf = Canvas(stream, pagesize=A4)
    font = _font()
    registration = release["registration"]
    for piece in release["pieces"]:
        pdf.setFont(font, 20)
        pdf.drawString(48, 780, f"铺贴手册   {piece['zone']} / {piece['id']}")
        pdf.setFont(font, 11)
        lines = [
            f"第 {piece['sequence']} 步，共 {len(release['pieces'])} 步    工装 {registration['tool']}",
            f"零件 {release['project_id']}   修订 R{release['revision']}   特征 {release['feature']}",
            f"材料 {piece['material']}    厚度 {piece['thickness_mm']:g} mm    纤维角 {piece['angle_deg']:g}°",
            f"工装配准最大偏差 {registration['max_residual_mm']:.4g} mm",
            "裁片展开轮廓与纤维方向（示意比例）",
        ]
        for i, line in enumerate(lines):
            pdf.drawString(48, 742 - 21 * i, line)
        outline = np.array(piece["flat_mm"])
        extent = np.ptp(outline, axis=0)
        scale = min(468 / max(extent[0], 1e-6), 245 / max(extent[1], 1e-6))
        translation = np.array([294, 508]) - (outline.min(axis=0) + extent / 2) * scale
        outline = outline * scale + translation
        path = pdf.beginPath()
        path.moveTo(*outline[0])
        for pt in outline[1:]:
            path.lineTo(*pt)
        path.close()
        pdf.drawPath(path)
        angle = radians(piece["flat_warp_deg"])
        delta = np.array([cos(angle), sin(angle)]) * min(extent) * scale * 0.22
        center = np.asarray(piece["flat_center_mm"]) * scale + translation
        pdf.line(*(center - delta), *(center + delta))
        pdf.drawString(*(center + delta + 4), "纤维")
        pdf.drawString(48, 354, "工装坐标下的接触面轮廓")
        axes = np.array([[1, -1, 0], [0.5, 0.5, 1]])
        silhouette = np.asarray(piece["outline_mm"]) @ axes.T
        spans = np.ptp(silhouette, axis=0)
        ratio = min(190 / max(spans[0], 1e-6), 150 / max(spans[1], 1e-6))
        projected = (silhouette - silhouette.min(axis=0)) * ratio + [50, 165]
        path = pdf.beginPath()
        path.moveTo(*projected[0])
        for xy in projected[1:]:
            path.lineTo(*xy)
        path.close()
        pdf.drawPath(path)
        for i, (name, values) in enumerate(
            (("纤维起点 mm", piece["anchor_mm"]), ("纤维方向", piece["warp"]), ("接触面法向", piece["normal"]))
        ):
            pdf.drawString(275, 310 - 33 * i, name)
            pdf.drawString(275, 296 - 33 * i, " / ".join(f"{v:.4g}" for v in values))
        pdf.drawString(275, 185, f"三维轮廓弦高 {release['chord_mm']:g} mm")
        pdf.drawString(48, 130, "定位靶标  " + " / ".join(t["id"] for t in registration["targets"]))
        pdf.setFont(font, 9)
        pdf.drawString(48, 103, "裁片指纹  " + piece["piece_sha256"])
        pdf.drawString(48, 83, "交付指纹  " + release["sha256"])
        pdf.showPage()
    pdf.save()
    return stream.getvalue()
