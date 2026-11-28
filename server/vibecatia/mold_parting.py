"""Split closed tooling bodies along a referenced, native trimmed surface."""

import build123d as bd
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepTools import BRepTools
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt2d

from .surface_quality import SurfaceError


class PartingSurface:
    def __init__(self, shape, direction, box):
        if shape.solids() or not shape.faces() or len(shape.faces()) > 16:
            raise ValueError("曲面分型需要 1–16 张连通的裁剪面。")
        if len(shape.faces()) > 1 and (len(shape.shells()) != 1 or len(shape.shells()[0].faces()) != len(shape.faces())):
            raise ValueError("多张分型面需要先缝合为单壳。")
        self.shape = shape
        self.direction = direction
        self.axis = gp_Dir(*tuple(direction))
        bounds = shape.bounding_box()
        stock = box.bounding_box()
        self.extent = max((corner - center).length for corner in (bounds.min, bounds.max)
                          for center in (stock.min, stock.max)) + bounds.diagonal + 1
        self.ray = IntCurvesFace_ShapeIntersector()
        self.ray.Load(shape.wrapped, 1e-7)

    def signed_height(self, point):
        self.ray.Perform(gp_Lin(point.to_pnt(), self.axis), -self.extent, self.extent)
        offsets = ([self.ray.WParameter(i) for i in range(1, 1 + self.ray.NbPnt())] if self.ray.IsDone() else [])
        if not offsets or max(offsets) - min(offsets) > 1e-6:
            coordinates = ", ".join(f"{value:.6g}" for value in point)
            raise SurfaceError(f"分型面沿开模向量在 ({coordinates}) mm 缺失或存在多层交点。", self.shape.edges()[:12])
        return -sum(offsets) / len(offsets)

    def split(self, solid, purpose):
        pieces = [piece for shape in solid.split(self.shape, keep=bd.Keep.ALL) for piece in shape.solids()]
        if len(pieces) != 2 or any(not piece.is_valid for piece in pieces) or abs(
            sum(piece.volume for piece in pieces) - solid.volume
        ) > max(1e-6, solid.volume * 1e-7):
            raise SurfaceError(f"曲面分型未将{purpose}切分成两个闭合实体。请检查分型面范围。", self.shape.edges()[:12])
        other = pieces[1].faces()
        interface = [face for face in pieces[0].faces() if any(face.is_same(candidate) for candidate in other)]
        if not interface:
            raise ValueError(f"{purpose}的两个实体缺少共同分型面。")
        return pieces, interface

    def halves(self, stock):
        pieces, interfaces = self.split(stock, "毛坯")
        indices = set()
        step = self.direction * max(1e-5, stock.bounding_box().diagonal * 1e-5)
        fractions = np.array((0.015, 0.06, 0.18, 0.34, 0.5, 0.66, 0.82, 0.94, 0.985))
        for face in interfaces:
            surface = BRep_Tool.Surface_s(face.wrapped)
            a, b, c, d = BRepTools.UVBounds_s(face.wrapped)
            for u in a + (b - a) * fractions:
                for v in c + (d - c) * fractions:
                    if BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), 1e-7).State() != TopAbs_IN:
                        continue
                    point = bd.Vector(surface.Value(u, v))
                    top = [index for index, piece in enumerate(pieces) if piece.is_inside(point + step)]
                    bottom = [index for index, piece in enumerate(pieces) if piece.is_inside(point - step)]
                    if len(top) == len(bottom) == 1 and top != bottom:
                        indices.add(top[0])
        if len(indices) != 1:
            raise SurfaceError("分型界面无法沿开模方向区分凸模和凹模。", self.shape.edges()[:12])
        top = indices.pop()
        return pieces[top], pieces[1 - top]

    def product_section(self, body):
        _, faces = self.split(body, "源零件")
        boundary = []
        for face in faces:
            for edge in face.edges():
                shared = any(not face.is_same(other) and any(edge.is_same(candidate) for candidate in other.edges()) for other in faces)
                if not shared:
                    boundary.append(edge)
        outlines = bd.Wire.combine(boundary, tol=1e-6)
        if not outlines or any(not wire.is_closed for wire in outlines):
            raise SurfaceError("曲面分型未取得闭合的产品分型线。", boundary[:12])
        return faces, outlines
