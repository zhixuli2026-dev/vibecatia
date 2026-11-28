export type Source = { kind: "part"; project_id: string; revision: number }
  | { kind: "assembly"; assembly_id: string; revision: number };
export const viewNames = { front: "主视图", top: "俯视图", right: "右视图", isometric: "等轴测", section: "剖切截面",
  detail: "局部详图", flat_pattern: "钣金展开", auxiliary: "辅助视图", stepped_section: "阶梯剖视", broken: "断裂视图", breakout: "局部剖视" };
export type ViewKind = keyof typeof viewNames;
export type Point = [number, number];
export type Frame = { path: string[]; publication: string };
export type Station = Point | Frame | { drilling: string; center: number };
export type Direction = "front" | "top" | "right";
export type Construction = { kind: "auxiliary"; plane: Frame } | { kind: "stepped_section"; along: "X" | "Y"; stations: Station[] }
  | { kind: "broken"; projection: Direction; interval: Point; gap_mm: number }
  | { kind: "breakout"; projection: Direction; outline: Point[]; depth_mm: number };
export type View = { id: string; kind: ViewKind; section_height: number; center_marks?: boolean; hole_callouts?: boolean;
  detail_from?: string; detail_center?: Point; detail_size?: Point; magnification?: number; flat_feature?: string; construction?: Construction };
export type Note = { id: string; text: string; position: Point };
type Mark = { id: string; view: string };
type Positioned = Mark & { position: Point };
type EdgeMark = Positioned & { side: "bottom" | "left" | "top" | "right"; fraction: number; hole?: Point | null };
export type EdgeTarget = [Point, Point];
export type Dimension = Mark & { kind: "dimension"; measure: "width" | "height" | "hole_diameter" | "hole_x" | "hole_y" | "edge_length" | "edge_angle";
  hole?: Point | null; edges?: EdgeTarget[]; tolerance?: Point | null; offset: number };
export type GeometricTolerance = EdgeMark & { kind: "geometric_tolerance";
  characteristic: "flatness" | "parallelism" | "perpendicularity" | "position";
  value_mm: number; datums: string[]; diametral: boolean };
export type Annotation = Dimension | GeometricTolerance | (EdgeMark & { kind: "datum"; letter: string })
  | (EdgeMark & { kind: "roughness"; ra_um: number }) | (Positioned & { kind: "balloon"; occurrence: string[] })
  | (Positioned & {kind:"manufacturing_projection"; source_mark:string});
export type DrawingPage = { title: string; paper: "A4" | "A3";
  projection: "first_angle" | "third_angle"; scale: number | null; hidden_lines: boolean;
  dimension_extents: boolean; include_bom?: boolean; include_frame_schedule?: boolean; include_tooling_bom?: boolean; views: View[]; notes: Note[]; annotations?: Annotation[] };
export type Document = DrawingPage & { source: Source | null; additional_pages?: DrawingPage[] };
export type Sheet = { width: number; height: number; scale_label: string;
  views: { id: string; kind: ViewKind; size: Point; scale?: number; projection_center_mm?: Point;
    holes?: { diameter_mm: number; count: number }[];
    hole_anchors?: { center_mm: Point; diameter_mm: number }[];
    edge_anchors?: EdgeTarget[];
    occurrences?: { path: string[]; name: string; item: number; anchor: Point }[] }[];
  bom?: { item: number; name: string; revision: number; quantity: number }[];
  annotations?: { id: string; kind: Annotation["kind"]; view: string; text: string }[];
  additional_pages?: Sheet[];
  lines: { layer: string; annotation?: string; points: Point[]; circle?: { center: Point; radius: number } }[];
  texts: { layer: string; annotation?: string; text: string; position: Point; size: number }[] };

export const formatNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
