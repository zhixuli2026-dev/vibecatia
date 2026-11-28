"""Render the visible surfaces of an exact assembly with a depth buffer on Linux."""

from math import radians, tan

import numpy as np
from PIL import Image, PngImagePlugin

from .appearance_model import Finish
from .topology import resolve_face


def binding_map(scene, local):
    defaults, faces = {}, {}
    for binding in scene.bindings:
        key = binding.instance
        if binding.face:
            surface = resolve_face(local[key], binding.face)
            table = faces.setdefault(key, {})
            if surface in table:
                raise ValueError(f"场景 {scene.id} 对同一实例面重复指定材质。")
            table[surface] = binding.material
        elif key in defaults:
            raise ValueError(f"场景 {scene.id} 对实例 {key} 重复指定默认材质。")
        else:
            defaults[key] = binding.material
    return defaults, faces


def unit(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-12)


def rgb(color):
    return np.array([int(color[i : i + 2], 16) for i in (1, 3, 5)], dtype=float) / 255


def to_linear(srgb):
    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


def shade(finish, normal, toward_eye, lights, ambient):
    base = to_linear(rgb(finish.color))
    result = base * ambient
    specular = 0.04 * (1 - finish.metallic) + base * finish.metallic
    for direction, color in lights:
        cosine = max(0.0, float(np.dot(normal, direction)))
        if cosine:
            half = unit(direction + toward_eye)
            exponent = min(1024, 2 / (finish.roughness**2) - 2)
            highlight = max(0.0, float(np.dot(normal, half))) ** max(1, exponent)
            result += color * cosine * (base * (1 - finish.metallic) + specular * highlight)
    result = np.clip(result, 0, 1)
    srgb = np.where(result <= 0.0031308, 12.92 * result, 1.055 * result ** (1 / 2.4) - 0.055)
    return np.rint(srgb * 255).astype(np.uint8)


def near_clip(triangle, near):
    """Clip a crossing triangle in camera space before its perspective division."""
    if np.all(triangle[:, 2] >= near):
        return [triangle]
    points = []
    for a, b in zip(triangle, np.roll(triangle, -1, axis=0)):
        if a[2] >= near:
            points.append(a)
        if (a[2] >= near) != (b[2] >= near):
            points.append(a + (near - a[2]) / (b[2] - a[2]) * (b - a))
    return [np.asarray((points[0], points[i], points[i + 1])) for i in range(1, len(points) - 1)]


def paint_triangle(canvas, depth, triangle, factor, perspective, color):
    height, width = depth.shape
    z = triangle[:, 2]
    scale = factor / z if perspective else np.full(3, factor)
    sx = width / 2 + triangle[:, 0] * scale
    sy = height / 2 - triangle[:, 1] * scale
    left, right = max(0, int(np.floor(sx.min()))), min(width - 1, int(np.ceil(sx.max())))
    top, bottom = max(0, int(np.floor(sy.min()))), min(height - 1, int(np.ceil(sy.max())))
    if left > right or top > bottom:
        return
    area = (sy[1] - sy[2]) * (sx[0] - sx[2]) + (sx[2] - sx[1]) * (sy[0] - sy[2])
    if abs(area) < 1e-9:
        return
    yy, xx = np.ogrid[top : bottom + 1, left : right + 1]
    x, y = xx + 0.5 - sx[2], yy + 0.5 - sy[2]
    a = ((sy[1] - sy[2]) * x + (sx[2] - sx[1]) * y) / area
    b = ((sy[2] - sy[0]) * x + (sx[0] - sx[2]) * y) / area
    c = 1 - a - b
    inside = (a >= -1e-10) & (b >= -1e-10) & (c >= -1e-10)
    if perspective:
        inv = a / z[0] + b / z[1] + c / z[2]
        distance = np.divide(1, inv, out=np.full_like(inv, np.inf), where=inv > 0)
    else:
        distance = a * z[0] + b * z[1] + c * z[2]
    previous = depth[top : bottom + 1, left : right + 1]
    visible = inside & (distance < previous)
    previous[visible] = distance[visible]
    canvas[top : bottom + 1, left : right + 1][visible] = color


def render(scene, local, poses, extras, path, metadata):
    defaults, faces = binding_map(scene, local)
    eye = np.asarray(scene.camera.eye)
    forward = unit(np.asarray(scene.camera.target) - eye)
    right = unit(np.cross(forward, scene.camera.up))
    basis = np.stack([right, np.cross(right, forward), forward])
    perspective = scene.camera.projection == "perspective"
    factor = (
        scene.height / (2 * tan(radians(scene.camera.fov_deg) / 2))
        if perspective
        else scene.height / scene.camera.height_mm
    )
    lights = [(unit(np.array(l.direction)), to_linear(rgb(l.color)) * l.intensity) for l in scene.lights]
    canvas = np.empty((scene.height, scene.width, 3), dtype=np.uint8)
    canvas[:] = np.rint(rgb(scene.background) * 255)
    depth = np.full(canvas.shape[:2], np.inf)
    neutral = Finish(color="#aeb7bd")
    for name, body in {**local, **extras}.items():
        for surface in body.faces():
            material_id = faces.get(name, {}).get(surface, defaults.get(name))
            finish = scene.materials.get(material_id, neutral)
            mesh, indices = surface.tessellate(0.08)
            if not indices:
                continue
            positions = np.asarray([tuple(p) for p in mesh])
            if name in poses:
                positions = poses[name].point(positions)
            camera = (positions - eye) @ basis.T
            for i in indices:
                idx = list(i)
                xyz = positions[idx]
                normal = unit(np.cross(xyz[1] - xyz[0], xyz[2] - xyz[0]))
                toward_eye = unit(eye - xyz.mean(axis=0)) if perspective else -forward
                if np.dot(normal, toward_eye) < 0:
                    normal = -normal
                color = shade(finish, normal, toward_eye, lights, scene.ambient)
                for projected in near_clip(camera[idx], 1e-4):
                    paint_triangle(canvas, depth, projected, factor, perspective, color)
    info = PngImagePlugin.PngInfo()
    for key, value in metadata.items():
        info.add_text(key, str(value))
    Image.fromarray(canvas).save(path, format="PNG", pnginfo=info)
    return {"width": scene.width, "height": scene.height, "foreground_pixels": int(np.isfinite(depth).sum())}
