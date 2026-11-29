import type { ConstrainedSketch, Document, Feature, GeometrySource, PlanarFaceReference, PlaneSupport, SourceFormat } from "./api";

export const kinds: Record<string, string> = {
  sketch: "草图", layout_view:"二维布局视图", extrude: "拉伸", revolve: "旋转", holes: "打孔",
  transform: "变换", boolean: "布尔", fillet: "圆角", chamfer: "倒角",
  step_import: "导入 STEP", iges_import: "导入 IGES", dxf_import: "导入 DXF 草图",
  xyz_import: "扫描点云", scan_cylinder: "扫描圆柱面拟合", scan_freeform: "扫描自由曲面拟合",
  subdivision_cage: "对称细分控制笼",
  branched_cage: "分支细分控制笼",
  constrained_sketch: "约束草图",
  datum_plane: "基准平面", datum_point: "基准点", datum_axis: "基准轴", coordinate_system: "坐标系",
  loft: "放样", sweep: "扫掠", shell: "抽壳", mirror: "镜像",
  pocket: "拉伸切除", groove: "旋转切除", rib: "直线加强筋", draft: "拔模",
  rectangular_pattern: "矩形阵列", circular_pattern: "圆周阵列",
  circular_flange: "圆周翻边", conical_hopper: "锥形料斗", rolled_wall: "钣金卷壁", sheet_metal: "钣金", sheet_tray: "多边法兰钣金", sheet_emboss: "钣金压凸",
  mold_tooling: "模具分型与开模检查",
  structural_frame: "矩形型材框架",
  recognized_sheet: "识别折弯板",
  curve: "空间曲线", curve_extend: "曲线延伸", curve_projection: "曲线投影", surface_intersection: "曲面求交线",
  surface_extrude: "曲面拉伸", surface_revolve: "曲面旋转", surface_loft: "曲面放样", surface_sweep: "曲面扫掠",
  surface_fill: "曲面填充", surface_join: "曲面缝合", surface_cap: "修补壳体开口", surface_trim: "曲面分割", surface_extend: "曲面延伸",
  surface_offset: "曲面偏置", surface_thicken: "曲面加厚", surface_close: "封闭曲面生成实体",
  surface_blend: "曲面桥接", surface_heal: "接缝修复", surface_boundary: "提取曲面边界",
  surface_extract: "提取单面", surface_develop: "按修剪边界展开", surface_untrim: "撤去修剪", surface_simplify: "曲面简化与短边处理",
  surface_fillet: "片体圆角", surface_control_net: "控制网曲面", surface_pole_edit: "移动曲面控制点",
  surface_remove_faces: "移除片体上的面", surface_reparameterize: "曲面重参数化", surface_match: "曲面边界匹配",
  surface_corner_patch: "四边连续性补片", surface_region_deform: "曲面区域联动变形",
  surface_corner: "三面角过渡",
  composite_laminate: "复材分区铺层",
};

export const curveKinds = ["curve", "curve_extend", "curve_projection", "surface_intersection", "surface_boundary"];
export const sheetSurfaceKinds = ["surface_extrude", "surface_revolve", "surface_loft", "surface_sweep",
  "surface_fill", "surface_join", "surface_cap", "surface_trim", "surface_extend", "surface_offset", "surface_blend", "surface_heal",
  "surface_extract", "surface_develop", "surface_untrim", "surface_simplify", "surface_fillet", "surface_control_net", "surface_pole_edit",
  "surface_remove_faces", "surface_reparameterize", "surface_match", "surface_corner", "surface_corner_patch", "surface_region_deform", "scan_cylinder", "scan_freeform"];
export const sourceExtensions: Record<SourceFormat, string> = { step: ".step,.stp", iges: ".iges,.igs", dxf: ".dxf", xyz: ".xyz" };

const surfaceTypes: Record<string, string> = {
  cylinder: "圆柱面", cone: "圆锥面", sphere: "球面", torus: "环面", bspline: "B 样条曲面",
  bezier: "Bézier 曲面", revolution: "旋转面", extrusion: "拉伸面", offset: "偏置面", other: "其他曲面",
};

export function surfaceTypeName(type: string) {
  return surfaceTypes[type] ?? type;
}

export function faceLabel(reference: PlanarFaceReference) {
  return reference.side ?? "法向 " + reference.normal.map(coordinate => Number(coordinate.toFixed(3))).join(" / ");
}

export function supportLabel(reference: PlaneSupport) {
  if (!("kind" in reference)) return reference.source + " · " + faceLabel(reference);
  if (reference.kind === "publication") return `${reference.publication} · 源修订 ${reference.revision}`;
  if (reference.kind === "datum_plane") return reference.source + " · " + (reference.plane ?? "XY");
  return "固定坐标面";
}

export function isSurfaceTool(feature: Feature) {
  return curveKinds.includes(feature.kind) || (!["scan_cylinder", "scan_freeform"].includes(feature.kind) && sheetSurfaceKinds.includes(feature.kind)) ||
    ["surface_thicken", "surface_close", "composite_laminate"].includes(feature.kind);
}

export function isSketch(feature: Feature) {
  return ["sketch", "constrained_sketch", "dxf_import"].includes(feature.kind);
}

export function canSupplySolid(feature: Feature) {
  return !isSketch(feature) && !isDatum(feature) && !["xyz_import","layout_view", ...curveKinds, ...sheetSurfaceKinds].includes(feature.kind);
}

export const datumKinds = ["datum_point", "datum_axis", "datum_plane", "coordinate_system"] as const;
export const isDatum = (feature: Feature) => (datumKinds as readonly string[]).includes(feature.kind);

export function emptyDocument(): Document {
  return { parameters: {}, features: [], outputs: [] };
}

export function mountingPlate(): Document {
  return {
    parameters: { width: 80, height: 50, thickness: 6, hole_diameter: 6 },
    features: [
      { kind: "sketch", id: "outline", profiles: [
        { kind: "rectangle", width: { parameter: "width" }, height: { parameter: "height" } },
      ] },
      { kind: "extrude", id: "plate", sketch: "outline", distance: { parameter: "thickness" } },
      { kind: "holes", id: "mounting_holes", body: "plate", diameter: { parameter: "hole_diameter" },
        centers: [[-30, -15], [-30, 15], [30, -15], [30, 15]] },
    ],
    outputs: ["mounting_holes"],
  };
}

export function nextFeatureId(draft: Document, prefix: string) {
  let number = 1;
  while (draft.features.some((item) => item.id === prefix + number)) number += 1;
  return prefix + number;
}

export function newConstrainedSketch(draft: Document): ConstrainedSketch {
  return {
    id: nextFeatureId(draft, "sketch"), kind: "constrained_sketch", plane: "XY", offset: 0,
    points: {}, outline: [], constraints: [],
  };
}

export function addGeometrySource(draft: Document, source: GeometrySource, format: SourceFormat): Document {
  const id = nextFeatureId(draft, "import");
  const feature = { id, kind: format + "_import", asset_id: source.id, name: source.name };
  return { ...draft, features: [...draft.features, feature], outputs: [...draft.outputs, id] };
}

export function addFeature(draft: Document, kind: "rectangle" | "circle" | "extrude" | "holes",
                           selected: string, support?: PlanarFaceReference): Document {
  const parameters = { ...draft.parameters };
  const dim = (name: string, value: number) => {
    let identifier = name;
    let suffix = 2;
    while (Object.hasOwn(parameters, identifier)) identifier = `${name}_${suffix++}`;
    parameters[identifier] = value;
    return { parameter: identifier };
  };
  let item: Feature;
  let outputs = draft.outputs;
  if (kind === "rectangle" || kind === "circle") {
    const id = nextFeatureId(draft, "sketch");
    const profile = kind === "rectangle"
      ? { kind, width: dim(id + "_width", 60), height: dim(id + "_height", 40) }
      : { kind, diameter: dim(id + "_diameter", 30) };
    item = { id, kind: "sketch", profiles: [profile] };
  } else if (kind === "extrude") {
    const sketches = draft.features.filter(feature => !draft.suppressed?.includes(feature.id) && isSketch(feature));
    const sketch = sketches.find(feature => feature.id === selected) ?? sketches.at(-1);
    if (!sketch) throw new Error("请先添加草图。");
    const id = nextFeatureId(draft, "pad");
    item = { id, kind, sketch: sketch.id, distance: dim(id + "_depth", 6) };
    outputs = [...outputs.filter(output => output !== sketch.id), id];
  } else {
    const bodies = draft.outputs.filter(id => draft.features.some(feature => feature.id === id && canSupplySolid(feature)));
    const body = bodies.includes(selected) ? selected : bodies.at(-1);
    if (!body) throw new Error("请先生成实体。");
    const id = nextFeatureId(draft, "hole");
    item = { id, kind, body, diameter: dim(id + "_diameter", 6),
      centers: [[dim(id + "_x", 0), dim(id + "_y", 0)]] };
    if (support?.source === body) item.support = support;
    outputs = outputs.map((output) => output === body ? id : output);
  }
  return { ...draft, parameters, features: [...draft.features, item], outputs };
}
