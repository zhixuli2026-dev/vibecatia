# 0017 闭合桥接的起缝与周期

2026-11-28，已采纳。此决策扩展开放边的弧长对应。 [开放边的对应与张力](0016-blend-correspondence.md)

## 工程需求

两段偏心圆管可以有不同的半径和建模起点。工程师需要指定下管和上管各自从何处开始对应，并在单独移动一侧后保持两处 G2 接合。闭边配对的交互参照原生桥接的 closing point。 [桥接工作流](https://catiahelp.azurewebsites.net/English/GsdUserMap/gsd-t-Surfaces-Blend.htm)

## 决定

特征保存两项边引用和可选的一对起缝坐标。拾取时将视口交点投到精确边上。重建时再定位两点，按两条边各自的物理弧长绕行一周。上游编辑使点偏离边的容差范围时，工作台请求重选。对于处于平行平面内的两条轮廓，通过轮廓的有向面积确定一致方向。

在起缝及用户指定的对应位置插入完整截面，沿周向做周期五次插值。传给 OCCT 的周期控制列只存一份。这样首末截面共享同一条拓扑缝，STEP 读回后仍可沿周向求导。周期张力从起始值平滑变化到半周值，再回到起始值。 [SciPy 周期插值](https://docs.scipy.org/doc/scipy/reference/generated/scipy.interpolate.make_interp_spline.html) · [OCCT 周期样条曲面](https://dev.opencascade.org/doc/refman/html/class_geom___b_spline_surface.html)

## 几何校验

双边接受各自的连续性检查。闭合圆环、椭圆和样条的边长比较使用指定积分精度。对环带内部的多条截线检查面积导数，遇到中途收缩到奇点的配对时返回起缝诊断。此抽样用于定位退化，任意自交的全域证明和跨多个支撑面的复合边链仍需单独处理。 [内核工件](../../tests/test_closed_bridge.py)
