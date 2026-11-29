import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import type { DatumAxisReference, Dimension, Document, EdgeReference, Feature, Point3 } from "./api";
import { ShortEdgeCandidates, type InspectEdges } from "./ShortEdgeCandidates";
import { DatumAxisSelect } from "./DatumSelection";
import type { Axis } from "./DatumSelection";
import { QuantityField } from "./FeatureEditor";
import { PlacementEditor, type Placement } from "./PlyPlacement";
import { initialEnergyDrape, initialLaminateZones, LaminateEditor, LaminateEnergyEditor } from "./LaminateEditor";
import type { EnergyDrape, LaminateZone } from "./LaminateEditor";
import { curveKinds, isDatum, kinds, nextFeatureId, sheetSurfaceKinds } from "./model";

type Point = [Dimension, Dimension, Dimension];
type Helix = { radius: Dimension; pitch: Dimension; turns: number; axis: Axis | DatumAxisReference;
  origin: Point; phase: Dimension; left_hand: boolean };
type ScaleStation = { fraction: number; scale: number };
const defaultHelix: Helix = { radius: 10, pitch: 5, turns: 4, axis: "Z", origin: [0, 0, 0], phase: 0, left_hand: false };
const axes = ["X", "Y", "Z"];
const planes = ["XY", "XZ", "YZ"];
const tools = [...curveKinds, ...sheetSurfaceKinds.filter(kind => !["scan_cylinder", "scan_freeform"].includes(kind)), "surface_thicken", "surface_close", "composite_laminate"];
const sides: Record<string, string> = { x_min: "X 最小侧", x_max: "X 最大侧", y_min: "Y 最小侧", y_max: "Y 最大侧",
  z_min: "Z 最小侧", z_max: "Z 最大侧" };
const patchBoundaries = [
  { key: "u_min", label: "U 最小侧边", side: "x_max" },
  { key: "u_max", label: "U 最大侧边", side: "x_min" },
  { key: "v_min", label: "V 最小侧边", side: "y_max" },
  { key: "v_max", label: "V 最大侧边", side: "y_min" },
];
type Boundary = { source: string; continuity?: "g0" | "g1" | "g2" | "g3"; side?: string; edge?: EdgeReference; support_point?: Point3 };
type PanelRetention = { sources: string[]; maximum_deviation: number };
export type SurfaceCapture = { kind: "edge"; receive: (value: EdgeReference) => void } |
  { kind: "closing"; receive: (value: EdgeReference, point: Point3) => void } |
  { kind: "face"; precise?: boolean; receive: (point: Point3, source?: string) => void } |
  { kind: "vertex"; receive: (point: Point3, source: string) => void };

function options(values: string[]) {
  return values.map(value => <option key={value} value={value}>{value}</option>);
}

function starter(kind: string, doc: Document, curve: string, curves: string[], surface: string, surfaces: string[], faces: string[]): Feature {
  const base = { kind, id: nextFeatureId(doc, kind) };
  switch (kind) {
    case "curve": return { ...base, curve_type: "polyline", points: [[0, 0, 0], [30, 0, 0]], closed: false };
    case "curve_extend": return { ...base, curve, end: "end", distance: 5 };
    case "curve_projection": return { ...base, curve, target: faces.at(-1), direction: [0, 0, -1] };
    case "surface_intersection": return { ...base, first: faces.at(-2), second: faces.at(-1) };
    case "surface_extrude": return { ...base, curve, axis: "Y", distance: 20 };
    case "surface_revolve": return { ...base, curve, axis: "Z", origin: [0, 0, 0], angle: 360 };
    case "surface_loft": return { ...base, sections: curves.slice(-2), ruled: false };
    case "surface_sweep": return { ...base, curve, path: curves.find(item => item !== curve) };
    case "surface_fill": return { ...base, curve };
    case "surface_cap": return { ...base, continuity: "g0", tolerance: 0.001 };
    case "surface_join": return { ...base, surfaces: surfaces.slice(-2), tolerance: 0.001 };
    case "surface_blend": return { ...base, first: { source: surfaces.findLast(item => item !== surface), side: "x_max", continuity: "g1" },
      second: { source: surface, side: "x_min", continuity: "g1" }, tension_first: 1, tension_second: 1 };
    case "surface_match": return { ...base, first: { source: surfaces.findLast(item => item !== surface), side: "x_max", continuity: "g2" },
      second: { source: surface, side: "x_min", continuity: "g2" }, plane: "YZ", offset: 5, keep: "top", maximum_deviation: 0.5 };
    case "surface_corner_patch": return { ...base, plane: "XY", ...Object.fromEntries(patchBoundaries.map(({ key, side }, index) =>
      [key, { source: surfaces.slice(-4)[index] ?? surface, side, continuity: "g2" }])) };
    case "surface_heal": return { ...base, fixed: { source: surfaces.findLast(item => item !== surface), side: "x_max" },
      moving: { source: surface, side: "x_min" }, maximum_displacement: 0.05 };
    case "surface_boundary": return { ...base, boundary: { source: surface } };
    case "surface_fillet": return { ...base, boundary: { source: surface }, radius: 1 };
    case "surface_corner": return { ...base, surface, point: [0, 0, 0], radius: 1 };
    case "composite_laminate": return { ...base, surface, zones: initialLaminateZones(), angle_limit_deg: 5, drop_limit_mm: 1 };
    case "surface_control_net": return { ...base, degrees: [3, 3],
      poles: [0, 10, 20, 30].map(x => [0, 10, 20, 30].map(y => [x, y, 0])) };
    case "surface_pole_edit": return { ...base, surface, u: 2, v: 2, displacement: [0, 0, 2] };
    case "surface_region_deform": return { ...base, surface, driver: "X", motion: "Z", amplitude: 1, maximum_deviation: 1 };
    case "surface_reparameterize": return { ...base, surface, u_knots: [0.5] };
    case "surface_remove_faces": return { ...base, surface, points: [[0, 0, 0]] };
    case "surface_develop": return { ...base, surface: surface || faces.at(-1), flat_tolerance_mm: .01 };
    case "surface_extract": case "surface_untrim": case "surface_simplify": case "surface_close": return { ...base, surface };
    case "surface_trim": return { ...base, surface, plane: "YZ", offset: 15, keep: "top" };
    case "surface_extend": return { ...base, surface, side: "u_max", distance: 5 };
    case "surface_offset": return { ...base, surface, distance: 2 };
    default: return { ...base, surface, thickness: 3 };
  }
}

type Props = { document: Document; selected: string; existing?: Feature; initial?: Feature;
  apply: (document: Document, id: string) => void; cancel: () => void;
  capture?: (request: SurfaceCapture) => void; picker?: ReactNode; inspectEdges?: InspectEdges };

export function SurfaceEditor({ document, selected, existing, initial, apply, cancel, capture, picker, inspectEdges }: Props) {
  const inputs = existing ? document.features.slice(0, document.features.findIndex(feature => feature.id === existing.id)) : document.features;
  const exchangeKinds = ["step_import", "iges_import"];
  const curves = inputs.filter(feature => ["sketch", "constrained_sketch", "dxf_import", ...exchangeKinds, ...curveKinds]
    .includes(feature.kind)).map(feature => feature.id);
  const surfaces = inputs.filter(feature => [...sheetSurfaceKinds, ...exchangeKinds].includes(feature.kind)).map(feature => feature.id);
  const faces = inputs.filter(feature => !isDatum(feature) && !curveKinds.includes(feature.kind)).map(feature => feature.id);
  const available = tools.filter(kind => {
    if (kind === "curve" || kind === "surface_control_net") return true;
    if (kind === "surface_develop") return faces.length > 0;
    if (kind === "curve_projection") return curves.length > 0 && faces.length > 0;
    if (kind === "surface_intersection") return faces.length > 1;
    if (kind === "surface_loft" || kind === "surface_sweep") return curves.length > 1;
    if (kind === "surface_blend") return new Set([...curves,...surfaces]).size > 1;
    if (["surface_join", "surface_heal", "surface_match"].includes(kind)) return surfaces.length > 1;
    if (["surface_cap", "surface_boundary", "surface_trim", "surface_extend", "surface_offset", "surface_thicken", "surface_close", "surface_fillet", "surface_pole_edit",
      "surface_extract", "surface_untrim", "surface_simplify", "surface_remove_faces", "surface_reparameterize", "surface_corner", "surface_corner_patch",
      "composite_laminate", "surface_region_deform"].includes(kind)) return surfaces.length > 0;
    if (kind === "surface_fill") return curves.length > 0 || surfaces.length > 0;
    return curves.length > 0;
  });
  const create = (kind: string) => {
    const value = starter(kind, document, curves.includes(selected) ? selected : curves.at(-1) ?? "", curves,
      surfaces.includes(selected) ? selected : surfaces.at(-1) ?? "", surfaces, faces);
    if (kind === "surface_develop" && faces.includes(selected)) return { ...value, surface: selected };
    if (kind === "surface_fill" && !curves.length) return { ...value, curve: undefined, boundaries: [{ source: surfaces[0] }] };
    if (kind === "surface_blend" && surfaces.length < 2) {
      const candidates = [...new Set([...curves,...surfaces])];
      return { ...value, first: {source:candidates.at(-2)}, second:{source:candidates.at(-1)} };
    }
    return value;
  };
  const [feature, setFeature] = useState<Feature>(() => existing ?? initial ?? create("curve"));
  const [keep, setKeep] = useState(false);
  const parameters = Object.keys(document.parameters);
  const change = (key: string, value: unknown) => setFeature(previous => ({ ...previous, [key]: value }));

  function numeric(label: string, value: Dimension, update: (value: Dimension) => void) {
    return <QuantityField label={label} value={value} update={update} parameters={parameters} />;
  }

  function dimension(key: string, label: string, fallback = 0) {
    return numeric(label, (feature[key] as Dimension | undefined) ?? fallback, value => change(key, value));
  }

  function select(key: string, label: string, values: string[], fallback = "", update?: (value: string) => void) {
    return <label>{label}<select aria-label={label} value={String(feature[key] ?? fallback)}
      onChange={event => update ? update(event.target.value) : change(key, event.target.value)}>{options(values)}</select></label>;
  }

  function axis(label: string, fallback: Axis) {
    return <DatumAxisSelect label={label} features={inputs} value={(feature.axis as Axis | DatumAxisReference | undefined) ?? fallback}
      onChange={value => change("axis", value)} />;
  }

  function check(key: string, label: string) {
    return <label className="feature-check"><input type="checkbox" checked={Boolean(feature[key])}
      onChange={event => change(key, event.target.checked)} />{label}</label>;
  }

  function point(title: string, position: Point, update: (position: Point) => void, unit = " mm") {
    return <div className="feature-grid">{position.map((value, axis) => <div key={axis}>
      {numeric(`${title} ${axes[axis]}${unit}`, value, next => {
        const coordinates: Point = [...position];
        coordinates[axis] = next;
        update(coordinates);
      })}
    </div>)}</div>;
  }

  function operands(field: "sections" | "surfaces" | "inner_curves" | "passing_curves", label: string, all: string[], max: number, min = 2) {
    const values = (feature[field] ?? []) as string[];
    const candidate = all.find(item => !values.includes(item));
    return <>
      {values.map((value, index) => <div className="feature-row" key={index}>
        <label>{label} {index + 1}<select aria-label={`${label} ${index + 1}`} value={value} onChange={event => {
          change(field, values.map((entry, position) => position === index ? event.target.value : entry));
        }}>{options(all.filter(item => item === value || !values.includes(item)))}</select></label>
        <button type="button" disabled={values.length <= min} onClick={() => change(field, values.filter((_, position) => position !== index))}>移除</button>
      </div>)}
      <button type="button" disabled={!candidate || values.length >= max} onClick={() => change(field, [...values, candidate])}>添加{label}</button>
    </>;
  }

  function decimal(key: string, label: string, fallback: number, min: number, max: number) {
    return numericInput(label, Number(feature[key] ?? fallback), value => change(key, value), min, max);
  }

  function numericInput(label: string, value: number, update: (value: number) => void, min: number, max: number, step: number | "any" = "any") {
    return <label>{label}<input aria-label={label} type="number" step={step} min={min} max={max} required
      value={value} onChange={event => update(event.target.valueAsNumber || 0)} /></label>;
  }

  function boundary(label: string, value: Boundary, update: (next: Boundary) => void, candidates: string[], order = true) {
    return <fieldset className="feature-fields"><legend>{label}</legend>
      <label>{label}来源<select aria-label={label + "来源"} value={value.source} onChange={event =>
        update({ source: event.target.value, continuity: value.continuity })}>{options(candidates)}</select></label>
      <label>{label}定位<select aria-label={label + "定位"} value={value.edge ? "picked" : value.side ?? "all"}
        onChange={event => update({ ...value, edge: undefined, side: event.target.value === "all" ? undefined : event.target.value })}>
        <option value="all">整条曲线或单面外轮廓</option>
        {Object.entries(sides).map(([side, name]) => <option value={side} key={side}>{name}</option>)}
        {value.edge && <option value="picked" disabled>已拾取精确边</option>}
      </select></label>
      {capture && <div className="feature-row">
        <button type="button" onClick={() => capture({ kind: "edge", receive: edge => {
          if (candidates.includes(edge.source)) update({ source: edge.source, edge, continuity: value.continuity });
        } })}>拾取{label}</button>
        {surfaces.includes(value.source) && <button type="button" onClick={() => capture({ kind: "face", receive: (point, source) => {
          if (source === value.source) update({ ...value, support_point: point });
        } })}>拾取{label}支撑面</button>}
      </div>}
      {value.support_point && <small>支撑面选点 {value.support_point.map(item => item.toFixed(3)).join(" / ")} mm</small>}
      {order && <label>{label}连续性<select aria-label={label + "连续性"} value={value.continuity ?? "g0"}
        onChange={event => update({ ...value, continuity: event.target.value as Boundary["continuity"] })}>
        <option value="g0">G0 位置</option><option value="g1">G1 切向</option><option value="g2">G2 曲率</option>
        {["surface_blend", "surface_match", "surface_corner_patch"].includes(feature.kind) && <option value="g3">G3 曲率变化率</option>}
      </select></label>}
    </fieldset>;
  }

  function fields(): ReactNode {
    switch (feature.kind) {
      case "curve": {
        const values = (feature.points ?? []) as Point[];
        const weights = feature.weights as number[] | undefined;
        const tangents = feature.tangents as Point[] | undefined;
        const control = feature.curve_type === "bezier" || feature.curve_type === "nurbs";
        const resize = (points: Point[], changedWeights?: number[]) => setFeature({ ...feature, points, weights: changedWeights,
          degree: feature.degree === undefined ? undefined : Math.min(Number(feature.degree), points.length - 1) });
        const helix = { ...defaultHelix, ...(feature.helix as Partial<Helix> | undefined) };
        const editHelix = <K extends keyof Helix>(field: K, value: Helix[K]) => change("helix", { ...helix, [field]: value });
        const typeSelector =
          <label>曲线类型<select aria-label="曲线类型" value={String(feature.curve_type ?? "polyline")} onChange={event =>
            setFeature({ ...feature, curve_type: event.target.value, degree: undefined, weights: undefined, tangents: undefined,
              closed: event.target.value === "helix" ? false : feature.closed,
              points: event.target.value === "helix" ? undefined : values.length ? values : [[0, 0, 0], [20, 0, 0]],
              helix: event.target.value === "helix" ? defaultHelix : undefined })}>
            <option value="polyline">折线</option><option value="spline">插值样条</option><option value="bezier">Bézier</option>
            <option value="nurbs">NURBS</option><option value="helix">螺旋线</option></select></label>;
        if (feature.curve_type === "helix") return <>{typeSelector}
          {numeric("螺旋半径 mm", helix.radius, value => editHelix("radius", value))}
          {numeric("每圈节距 mm", helix.pitch, value => editHelix("pitch", value))}
          {numericInput("螺旋圈数", helix.turns, value => editHelix("turns", value), 0.001, 128)}
          <DatumAxisSelect label="螺旋轴" features={document.features} value={helix.axis} onChange={value => editHelix("axis", value)} />
          {typeof helix.axis === "string" && point("螺旋原点", helix.origin, value => editHelix("origin", value))}
          {numeric("起始角 °", helix.phase, value => editHelix("phase", value))}
          <label><input type="checkbox" checked={helix.left_hand} onChange={event => editHelix("left_hand", event.target.checked)} />左旋</label>
        </>;
        return <>{typeSelector}
          <label className="feature-check"><input type="checkbox" checked={Boolean(feature.closed)}
            onChange={event => setFeature({ ...feature, closed: event.target.checked, tangents: undefined })} />闭合曲线</label>
          {feature.curve_type === "nurbs" && numericInput("NURBS 次数", Number(feature.degree ?? Math.min(3, values.length - 1)),
            value => change("degree", value), 1, Math.min(12, values.length - 1), 1)}
          {control && <label className="feature-check"><input type="checkbox" checked={!!weights}
            onChange={event => change("weights", event.target.checked ? values.map(() => 1) : undefined)} />设置权重</label>}
          {feature.curve_type === "spline" && !feature.closed && <label className="feature-check"><input type="checkbox" checked={!!tangents}
            onChange={event => change("tangents", event.target.checked ? [[1, 0, 0], [1, 0, 0]] : undefined)} />指定两端切向</label>}
          {tangents?.map((value, i) => <fieldset key={i}>{point(i ? "终点切向" : "起点切向", value, next =>
            change("tangents", tangents.map((item, axis) => axis === i ? next : item)), "")}</fieldset>)}
          {values.map((position, index) => <fieldset key={index}>
            <legend>点 {index + 1}</legend>
            {point(`点 ${index + 1}`, position, next => change("points", values.map((entry, i) => i === index ? next : entry)))}
            {weights && numericInput(`点 ${index + 1} 权重`, weights[index], newWeight =>
              change("weights", weights.map((item, i) => i === index ? newWeight : item)), 0.000001, 1000)}
            <button type="button" disabled={values.length <= 2} onClick={() => resize(values.filter((_, i) => i !== index),
              weights?.filter((_, i) => i !== index))}>移除点</button>
          </fieldset>)}
          <button type="button" disabled={values.length >= (feature.curve_type === "bezier" ? 26 : 128)}
            onClick={() => resize([...values, [0, 0, 0]], weights && [...weights, 1])}>添加曲线点</button>
        </>;
      }
      case "curve_extend": return <>{select("curve", "源曲线", curves)}
        <label>延伸端<select aria-label="延伸端" value={String(feature.end ?? "end")} onChange={event => change("end", event.target.value)}>
          <option value="start">起点</option><option value="end">终点</option>
        </select></label>
        {dimension("distance", "延伸长度 mm", 5)}</>;
      case "curve_projection": return <>{select("curve", "源曲线", curves)}{select("target", "投影目标", faces)}
        {point("方向", (feature.direction as Point | undefined) ?? [0, 0, -1], value => change("direction", value), "")}</>;
      case "surface_intersection": return <>{select("first", "第一面", faces)}{select("second", "第二面", faces)}</>;
      case "surface_extrude": return <>{select("curve", "截面曲线", curves)}{axis("拉伸轴", "Y")}
        {dimension("distance", "曲面拉伸距离 mm", 20)}</>;
      case "surface_revolve": return <>{select("curve", "截面曲线", curves)}{axis("旋转轴", "Z")}
        {typeof feature.axis !== "object" && point("轴原点", (feature.origin as Point | undefined) ?? [0, 0, 0], value => change("origin", value))}
        {dimension("angle", "旋转角 °", 360)}</>;
      case "surface_loft": {
        const guides = feature.guides as [string, string] | undefined;
        const possible = curves.filter(item => !(feature.sections as string[]).includes(item));
        return <>{operands("sections", "截面曲线", curves, 12)}
          {!guides && check("ruled", "直纹放样")}
          <label className="feature-check"><input type="checkbox" checked={!!guides} disabled={!guides && possible.length < 2}
            onChange={event => setFeature({ ...feature, guides: event.target.checked ? possible.slice(0, 2) : undefined, ruled: false })} />使用双导轨</label>
          {guides?.map((guide, index) => <label key={index}>导轨 {index + 1}<select aria-label={`导轨 ${index + 1}`} value={guide}
            onChange={event => change("guides", guides.map((item, i) => i === index ? event.target.value : item))}>
            {options(possible.filter(item => item !== guides[1 - index]))}</select></label>)}
          {guides && decimal("tolerance", "导轨放样偏差 mm", 0.01, 0.00001, 1)}
        </>;
      }
      case "surface_sweep": {
        const scale = feature.scale as [number, number] | undefined;
        const stations = feature.scale_stations as ScaleStation[] | undefined;
        function station(index: number, changeTo: Partial<ScaleStation>) {
          change("scale_stations", stations?.map((item, i) => i === index ? { ...item, ...changeTo } : item));
        }
        const unused = curves.filter(id => id !== feature.curve && id !== feature.path);
        return <>{select("curve", "截面曲线", curves)}{select("path", "路径曲线", curves)}
          <label className="feature-check"><input type="checkbox" checked={!!feature.guide} disabled={!feature.guide && !unused.length}
            onChange={event => setFeature({ ...feature, guide: event.target.checked ? unused[0] : undefined,
              frame: undefined, binormal: undefined, scale: undefined, scale_stations: undefined })} />使用辅助边界导轨</label>
          {feature.guide ? select("guide", "辅助导轨", unused) : <>
            <label>截面定向<select aria-label="截面定向" value={String(feature.frame ?? "corrected")} onChange={event =>
              setFeature({ ...feature, frame: event.target.value, binormal: event.target.value === "binormal" ? [0, 1, 0] : undefined })}>
              <option value="corrected">修正 Frenet</option><option value="frenet">Frenet</option><option value="binormal">固定副法向</option>
            </select></label>
            {feature.binormal && point("副法向", feature.binormal as Point, value => change("binormal", value), "")}
            <label className="feature-check"><input type="checkbox" checked={!!scale} onChange={event =>
              setFeature({ ...feature, scale: event.target.checked ? [1, 1] : undefined, scale_stations: undefined })} />线性缩放规律</label>
            {scale && <>{numericInput("起点比例", scale[0], value => change("scale", [value, scale[1]]), 0.001, 20)}
              {numericInput("终点比例", scale[1], value => change("scale", [scale[0], value]), 0.001, 20)}</>}
            <label><input type="checkbox" checked={!!stations} onChange={event => setFeature({ ...feature, scale: undefined,
              scale_stations: event.target.checked ? [0, .5, 1].map(fraction => ({ fraction, scale: 1 })) : undefined })} />分站缩放规律</label>
            {stations?.map((item, index) => <fieldset key={index}><legend>截面站 {index + 1}</legend>
              {index > 0 && index < stations.length - 1 && numericInput(`站 ${index + 1} 弧长比例`, item.fraction,
                value => station(index, { fraction: value }), 0, 1)}
              {numericInput(`站 ${index + 1} 截面比例`, item.scale, value => station(index, { scale: value }), .001, 20)}
              {index > 0 && index < stations.length - 1 && <button type="button"
                onClick={() => change("scale_stations", stations.filter((_, i) => i !== index))}>移除站 {index + 1}</button>}
            </fieldset>)}
            {stations && <button type="button" disabled={stations.length >= 32} onClick={() => {
              const a = stations.at(-2)!, b = stations.at(-1)!;
              change("scale_stations", [...stations.slice(0, -1), { fraction: (a.fraction + b.fraction) / 2, scale: (a.scale + b.scale) / 2 }, b]);
            }}>添加截面站</button>}
          </>}
        </>;
      }
      case "surface_fill": {
        const entries = (feature.boundaries ?? []) as Boundary[];
        const points = (feature.passing_points ?? []) as Point[];
        const candidates = [...new Set([...curves, ...surfaces])];
        return <>
          <label>填面方式<select aria-label="填面方式" value={feature.boundaries ? "supported" : "wire"} onChange={event => {
            const supported = event.target.value === "supported";
            setFeature({ ...feature, curve: supported ? undefined : curves[0],
              boundaries: supported ? [{ source: surfaces[0] ?? curves[0] }] : undefined });
          }}><option value="wire" disabled={!curves.length}>闭合线框</option><option value="supported">多条边与支撑面</option></select></label>
          {feature.boundaries ? <>{entries.map((entry, index) => <div key={index}>
            {boundary(`填充边 ${index + 1}`, entry, next => change("boundaries", entries.map((item, i) => i === index ? next : item)), candidates)}
            <button type="button" disabled={entries.length <= 1} onClick={() => change("boundaries", entries.filter((_, i) => i !== index))}>移除填充边</button>
          </div>)}<button type="button" disabled={entries.length >= 32} onClick={() =>
            change("boundaries", [...entries, { source: surfaces[0] ?? curves[0] }])}>添加填充边</button></> : select("curve", "闭合边界", curves)}
          {operands("inner_curves", "内环", curves, 8, 0)}
          {operands("passing_curves", "通过曲线", curves, 8, 0)}
          {points.map((value, index) => <fieldset key={index}>
            {point(`通过点 ${index + 1}`, value, next => change("passing_points", points.map((item, i) => i === index ? next : item)))}
            <button type="button" onClick={() => change("passing_points", points.filter((_, i) => i !== index))}>移除通过点</button>
          </fieldset>)}
          <button type="button" disabled={points.length >= 8} onClick={() => change("passing_points", [...points, [0, 0, 0]])}>添加通过点</button>
          {decimal("tolerance", "填面位置容差 mm", 0.001, 0.000001, 0.1)}
        </>;
      }
      case "surface_cap": {
        const edge = feature.edge as EdgeReference | undefined;
        return <>
          <p>{edge ? "开口所在曲面 · " + edge.source : "在待修补的开口上拾取一条边。"}</p>
          {capture && <button type="button" onClick={() => capture({ kind:"edge", receive:value=>change("edge", value) })}>
            {edge ? "重选开口边" : "拾取开口边"}</button>}
          {!capture && !edge && <p>先保存带有开边的曲面，再拾取。</p>}
          <label>修补方式<select aria-label="修补方式" value={String(feature.construction ?? "fill")}
            onChange={event=>change("construction",event.target.value)}>
            <option value="fill">按接边连续性填补</option><option value="support">沿原支撑面恢复</option>
          </select></label>
          {feature.construction !== "support" && select("continuity","补片接边连续性",["g0","g1","g2"],"g0")}
          {decimal("tolerance","补片缝合容差 mm",0.001,0.000001,0.1)}
        </>;
      }
      case "surface_join": return <>{operands("surfaces", "曲面", surfaces, 32)}
        {decimal("tolerance", "缝合容差 mm", 0.000001, 0.0000001, 1)}
        <label className="feature-check"><input type="checkbox" checked={feature.angle_tolerance != null}
          onChange={event => change("angle_tolerance", event.target.checked ? 0.1 : undefined)} />检查缝合边切向</label>
        {feature.angle_tolerance != null && decimal("angle_tolerance", "缝合角度容差 °", 0.1, 0.000001, 30)}
      </>;
      case "surface_corner_patch": {
        const mode = String(feature.projection_mode ?? "aligned");
        const panels = (feature.panels as [number, number] | undefined) ?? [1, 1];
        const retention = feature.retention as PanelRetention | undefined;
        const supports = patchBoundaries.map(({ key }) => (feature[key] as Boundary).source);
        const references = surfaces.filter(item => !supports.includes(item) || retention?.sources.includes(item));
        return <>
        {select("plane", "补片投影平面", planes, "XY")}
        <label>开口投影<select aria-label="开口投影" value={mode}
          onChange={event => change("projection_mode", event.target.value)}>
          <option value="aligned">轴向矩形</option><option value="curved">四边曲线轮廓</option>
        </select></label>
        <p>{mode === "curved" ? "拾取依次相接的四条开口边，U 和 V 各选一组对边。"
          : "按投影平面的两条坐标轴依次指定开口四边。"}</p>
        {patchBoundaries.map(({ key, label }) => <div key={key}>{boundary(label, feature[key] as Boundary, value => change(key, value), surfaces)}</div>)}
        {panels.map((count, index) => <div key={index}>{numericInput(`${index === 0 ? "U" : "V"} 向补片数量`, count,
          value => change("panels", panels.map((current, axis) => axis === index ? value : current)), 1, 4, 1)}</div>)}
        {(references.length >= 2 || retention) && <fieldset className="feature-fields">
          <legend>联动调整已有曲面</legend>
          <label className="feature-check"><input type="checkbox" checked={!!retention} onChange={event => change("retention",
            event.target.checked ? { sources: [], maximum_deviation: 0.1 } : undefined)} />参考原面</label>
          {retention && <>
            <fieldset className="feature-fields"><legend>原面至少选择两张</legend>
              {references.map(item => <label key={item} className="feature-check">
                <input type="checkbox" checked={retention.sources.includes(item)}
                  disabled={retention.sources.length >= 16 && !retention.sources.includes(item)}
                  onChange={event => change("retention", { ...retention, sources: event.target.checked
                    ? [...retention.sources, item] : retention.sources.filter(source => source !== item) })} />{item}
              </label>)}
            </fieldset>
            {numericInput("联动最大允许偏差 mm", retention.maximum_deviation,
              value => change("retention", { ...retention, maximum_deviation: value }), 0.000001, 10)}
          </>}
        </fieldset>}
        {decimal("position_tolerance", "补片位置容差 mm", 0.001, 0.000001, 0.1)}
        {decimal("angle_tolerance", "补片角度容差 °", 0.1, 0.000001, 10)}
        {decimal("curvature_tolerance", "补片曲率容差 1/mm", 0.001, 0.000001, 1)}
        {patchBoundaries.some(({ key }) => (feature[key] as Boundary).continuity === "g3") &&
          decimal("curvature_gradient_tolerance", "补片曲率变化率容差 1/mm²", 0.0001, 0.000000001, 1)}
      </>;
      }
      case "surface_blend": case "surface_match": {
        const matching = feature.kind === "surface_match";
        const candidates = matching ? surfaces : [...new Set([...surfaces, ...curves])];
        const pairs = (feature.coupling_points ?? []) as {first:number;second:number}[];
        const closing = feature.closing_points as {first:Point3;second:Point3;plane_anchor?:"first"|"second"} | undefined;
        const spine = feature.spine as {use:"first"|"second"|"curve";source?:string} | undefined;
        const developable = feature.developable as {start?:string;end?:string;max_gaussian_per_mm2?:number;flat_tolerance_mm?:number} | undefined;
        const hasChain = ["first_chain","second_chain"].some(key=>(feature[key] as Boundary[] | undefined)?.length);
        function extraEdges(side:"first"|"second",title:string) {
          const key=side+"_chain";
          const values=(feature[key] ?? []) as Boundary[];
          return <fieldset><legend>{title}边链</legend>
            {values.map((item,i)=><div key={i}>
              {boundary(title+"续段 "+(i+1),item,value=>change(key,values.map((b,j)=>j===i?value:b)),candidates)}
              <button type="button" onClick={()=>change(key,values.filter((_,j)=>j!==i))}>移除{title}续段 {i+1}</button>
              {i>0 && <button type="button" onClick={()=>{const ordered=[...values];
                [ordered[i],ordered[i-1]]=[ordered[i-1],ordered[i]];change(key,ordered);}}>上移{title}续段 {i+1}</button>}
            </div>)}
            <button type="button" disabled={values.length>=15} onClick={()=>{
              const current=(feature[side] as Boundary);
              const used=new Set([current.source,...values.map(b=>b.source)]);
              change(key,[...values,{source:candidates.find(name=>!used.has(name)) ?? current.source,
                continuity:current.continuity ?? "g0"}]);
            }}>添加{title}续段</button>
          </fieldset>;
        }
        function tensionLaw(side:"first"|"second", title:string) {
          const key=side+"_law";
          const law=feature[key] as {kind:"linear"|"smoothstep"|"cosine_cycle";end:number} | undefined;
          return <><label>{title}张力规律<select aria-label={title+"张力规律"} value={law?.kind ?? "constant"}
            onChange={e=>change(key,e.target.value==="constant" ? undefined : {
              kind:e.target.value,end:law?.end ?? Number(feature["tension_"+side] ?? 1)})}>
            <option value="constant">恒定</option><option value="linear">线性</option><option value="smoothstep">S 形</option>
            <option value="cosine_cycle">周期变化</option>
          </select></label>
          {law && <label>{title}{law.kind==="cosine_cycle"?"半周张力":"末端张力"}<input type="number" step="any" min="0.000001" max="3" required
            value={law.end} onChange={e=>change(key,{...law,end:e.target.valueAsNumber || 0})}/></label>}</>;
        }
        return <>{boundary(matching ? "固定边" : "第一边", feature.first as Boundary, value => change("first", value), candidates)}
        {boundary(matching ? "待匹配边" : "第二边", feature.second as Boundary, value => change("second", value), candidates)}
        {!matching && !developable && <>{extraEdges("first","第一边")}{extraEdges("second","第二边")}</>}
        {!matching && <label>截面配对<select aria-label="截面配对" value={spine?"spine":developable?"developable":"arc"}
          onChange={e=>{
            const mode=e.target.value;
            if(mode==="arc") setFeature({...feature,spine:undefined,developable:undefined,
              closing_points:closing ? {first:closing.first,second:closing.second} : undefined});
            else setFeature({...feature,spine:mode==="spine"?{use:"first"}:undefined,
              developable:mode==="developable"?{}:undefined,closing_points:mode==="developable"?undefined:closing,
              coupling_points:undefined,first_law:undefined,second_law:undefined,
              tension_first:1,tension_second:1,reverse_second:undefined});
          }}>
          <option value="arc">按边界弧长</option><option value="spine">按脊线法平面</option>
          <option value="developable" disabled={hasChain}>可展直纹面</option>
        </select></label>}
        {developable && <fieldset><legend>可展直纹面</legend>
          {(["start","end"] as const).map(key=><label key={key}>可展{key==="start"?"起端":"终端"}
            <select value={developable[key] ?? "both"} onChange={e=>change("developable",{...developable,[key]:e.target.value})}>
              <option value="both">连接两端点</option><option value="free_first">释放第一边端点</option>
              <option value="free_second">释放第二边端点</option>
            </select></label>)}
          {numericInput("允许的绝对高斯曲率 1/mm²",developable.max_gaussian_per_mm2 ?? 1e-7,
            v=>change("developable",{...developable,max_gaussian_per_mm2:v}),1e-12,.01)}
          <label><input type="checkbox" checked={developable.flat_tolerance_mm !== undefined}
            onChange={e=>change("developable",{...developable,flat_tolerance_mm:e.target.checked ? .01 : undefined})} />
            生成可展板展开图</label>
          {developable.flat_tolerance_mm !== undefined && numericInput("展开轮廓公差 mm",developable.flat_tolerance_mm,
            v=>change("developable",{...developable,flat_tolerance_mm:v}),.001,1)}
        </fieldset>}
        {spine && <fieldset><legend>脊线</legend>
          <label>脊线取自<select aria-label="脊线取自" value={spine.use}
            onChange={e=>change("spine",e.target.value==="curve"?{use:"curve",source:curves.at(-1)}:{use:e.target.value})}>
            <option value="first">第一边</option><option value="second">第二边</option>
            <option value="curve" disabled={!curves.length}>独立曲线</option>
          </select></label>
          {spine.use==="curve" && <label>脊线曲线<select aria-label="脊线曲线" value={spine.source}
            onChange={e=>change("spine",{use:"curve",source:e.target.value})}>{options(curves)}</select></label>}
          <p>{hasChain ? "每张分片在边链接头处结束。作为脊线的边链各段在接头处相切。整圈接管可在同一截面拾取两端的起缝点。" : "每个截面连接法平面与两条边的交点。开放边须覆盖两端。闭合边可指定同一法平面内的两个起缝点。"}</p>
        </fieldset>}
        {!matching && !developable && <fieldset><legend>闭合轮廓起缝</legend>
          <label><input type="checkbox" checked={!!closing} onChange={e=>change("closing_points",
            e.target.checked ? {first:[0,0,0],second:[0,0,0]} : undefined)}/>指定起缝点</label>
          {spine && closing && <label>起缝法平面定位<select aria-label="起缝法平面定位" value={closing.plane_anchor ?? "both"}
            onChange={e=>change("closing_points",{...closing,plane_anchor:e.target.value==="both" ? undefined : e.target.value})}>
            <option value="both">两个起缝点精确共面</option>
            <option value="first">第一点定位，第二点选择交点分支</option>
            <option value="second">第二点定位，第一点选择交点分支</option>
          </select></label>}
          {closing && (["first","second"] as const).map((side,i)=>{
            const title=i===0?"第一边起缝点":"第二边起缝点";
            return <div key={side}>
              {capture && <button type="button" onClick={()=>capture({kind:"closing",receive:(edge,p)=>{
                if (!candidates.includes(edge.source)) return;
                if (hasChain) {
                  change("closing_points",{...closing,[side]:p});
                  return;
                }
                const previous=feature[side] as Boundary;
                setFeature({...feature,[side]:{...previous,source:edge.source,edge,side:undefined,
                  support_point:previous.source===edge.source ? previous.support_point : undefined},
                  closing_points:{...closing,[side]:p}});
              }})}>拾取{title}</button>}
              <div className="feature-grid">{(["X","Y","Z"] as const).map((axis,j)=>
                <label key={axis}>{title} {axis} mm<input type="number" step="any" required
                  value={closing[side][j]} onChange={event=>{const p:Point3=[...closing[side]];
                    p[j]=event.target.valueAsNumber || 0; change("closing_points",{...closing,[side]:p});}}/></label>)}</div>
            </div>;
          })}
        </fieldset>}
        {matching && <>
          {select("plane", "匹配带切割平面", planes, "YZ")}
          {dimension("offset", "匹配带切割偏移 mm", 5)}
          <label>匹配带保留侧<select aria-label="匹配带保留侧" value={String(feature.keep ?? "top")}
            onChange={event => change("keep", event.target.value)}>
            <option value="top">正向</option><option value="bottom">负向</option>
          </select></label>
          {decimal("maximum_deviation", "匹配带最大允许偏差 mm", 0.5, 0.000001, 10)}
        </>}
        {!spine && <label>第二边方向<select aria-label="第二边方向" value={feature.reverse_second == null ? "auto" : String(feature.reverse_second)}
          onChange={event => change("reverse_second", event.target.value === "auto" ? undefined : event.target.value === "true")}>
          <option value="auto">自动配对</option><option value="false">正向</option><option value="true">反向</option>
        </select></label>}
        {!spine && !developable && <>{decimal("tension_first", "第一边张力", 1, 0.000001, 3)}{decimal("tension_second", "第二边张力", 1, 0.000001, 3)}
        {tensionLaw("first","第一边")}{tensionLaw("second","第二边")}
        <fieldset><legend>两边弧长对应</legend>
          {pairs.map((pair,i)=><div className="feature-row" key={i}>{(["first","second"] as const).map((side,k)=>
            <label key={side}>对应点 {i+1} · 第{k+1}边比例
              <input type="number" aria-label={`对应点 ${i+1} 第${k+1}边比例`} min="0.000001" max=".999999" step="any" required
                value={pair[side]} onChange={e=>change("coupling_points",pairs.map((p,j)=>j===i?
                  {...p,[side]:e.target.valueAsNumber || 0}:p))}/></label>)}
            <button type="button" onClick={()=>change("coupling_points",pairs.filter((_,j)=>j!==i))}>移除对应点 {i+1}</button>
          </div>)}
          {!!pairs.length && <p>沿配对方向从 0 到 1 量取弧长比例。两侧的对应点应依次递增。</p>}
          <button type="button" disabled={pairs.length>=16} onClick={()=>{
            const last=pairs.at(-1);
            change("coupling_points",[...pairs,{first:((last?.first ?? 0)+1)/2,second:((last?.second ?? 0)+1)/2}]);
          }}>添加对应点</button>
        </fieldset></>}
        {decimal("position_tolerance", "桥接位置容差 mm", 0.001, 0.000001, 0.1)}
        {decimal("angle_tolerance", "桥接角度容差 °", 0.1, 0.000001, 10)}
        {decimal("curvature_tolerance", "桥接曲率容差 1/mm", 0.001, 0.000001, 1)}
        {[(feature.first as Boundary).continuity, (feature.second as Boundary).continuity].includes("g3") &&
          decimal("curvature_gradient_tolerance", "桥接曲率变化率容差 1/mm²", 0.0001, 0.000000001, 1)}
        </>;
      }
      case "surface_heal": {
        const fixed = feature.fixed as Boundary, moving = feature.moving as Boundary;
        const reference = feature.rigid_reference as { fixed: Boundary; moving: Boundary } | undefined;
        const frozen = feature.frozen_boundary as Boundary | undefined;
        return <>{boundary("固定边", fixed, value => change("fixed", value), surfaces, false)}
          {boundary("移动边", moving, value => setFeature({ ...feature, moving: value,
            rigid_reference: reference && { ...reference, moving: value.source === moving.source ? reference.moving : { source: value.source } },
            frozen_boundary: frozen && (value.source === moving.source ? frozen : {source:value.source}),
          }), surfaces, false)}
          <label className="feature-check"><input type="checkbox" checked={!!frozen} disabled={!!reference}
            onChange={event => change("frozen_boundary", event.target.checked ? {source:moving.source} : undefined)} />
            冻结移动片体上的边</label>
          {frozen && boundary("冻结边", frozen, value => change("frozen_boundary", value), [moving.source], false)}
          <label className="feature-check"><input type="checkbox" checked={!!reference} disabled={!!frozen}
            onChange={event => change("rigid_reference", event.target.checked
              ? { fixed: { source: fixed.source }, moving: { source: moving.source } } : undefined)} />双边刚性对齐</label>
          {reference && <>
            {boundary("辅助固定边", reference.fixed, value => change("rigid_reference", { ...reference, fixed: value }),
              surfaces.filter(source => source !== moving.source), false)}
            {boundary("辅助移动边", reference.moving, value => change("rigid_reference", { ...reference, moving: value }),
              [moving.source], false)}
          </>}
          {decimal("maximum_displacement", "最大修复位移 mm", 0.05, 0.0000001, 10)}
        </>;
      }
      case "surface_boundary": return boundary("边界", feature.boundary as Boundary, value => change("boundary", value), surfaces, false);
      case "surface_corner": return <>{select("surface", "待过渡曲面壳", surfaces)}
        {capture && <button type="button" onClick={() => capture({ kind: "vertex", receive: (point, source) => {
          if (surfaces.includes(source)) setFeature({ ...feature, surface: source, point });
        } })}>拾取共用角点</button>}
        {point("共用角点", feature.point as Point, value => change("point", value))}
        {dimension("radius", "三面角半径 mm", 1)}
      </>;
      case "composite_laminate": {
        const drape = feature.spherical_drape as { seed: [number, number]; samples: number;
          maximum_shear_deg: number; maximum_strain_percent: number } | undefined;
        const energy = feature.energy_drape as EnergyDrape | undefined;
        const zones = feature.zones as LaminateZone[];
        return <>
        {select("surface", "铺层支撑面", surfaces, "", surface => setFeature({ ...feature, surface, point: undefined }))}
        {capture && <button type="button" onClick={() => capture({ kind: "face", receive: (point, source) => {
          if (source && surfaces.includes(source)) setFeature({ ...feature, surface: source, point });
        } })}>拾取铺层支撑面</button>}
        {check("inward", "朝支撑面内侧铺层")}
        {decimal("angle_limit_deg", "跨区角度变化限值 °", 5, 0, 90)}
        {decimal("drop_limit_mm", "跨区厚度变化限值 mm", 1, 0, 100)}
        {decimal("minimum_drop_spacing_mm", "同区最小减层间距 mm", 0, 0, 100000)}
        <label className="feature-check"><input type="checkbox" checked={!!drape} onChange={event =>
          setFeature({ ...feature, energy_drape: undefined, spherical_drape: event.target.checked ? { seed: [0.5, 0.5], samples: 17,
            maximum_shear_deg: 15, maximum_strain_percent: 8 } : undefined })} />启用球面铺放</label>
        {drape && <fieldset className="feature-fields"><legend>球面铺放设置</legend>
          {drape.seed.map((value, index) => <div key={index}>{numericInput(`铺放起点 ${"UV"[index]} 比例`, value, next =>
            change("spherical_drape", { ...drape, seed: drape.seed.map((position, axis) => axis === index ? next : position) }), 0, 1)}</div>)}
          {numericInput("最大铺放剪切角 °", drape.maximum_shear_deg, maximum_shear_deg =>
            change("spherical_drape", { ...drape, maximum_shear_deg }), 0.000001, 90)}
          {numericInput("最大纱线应变 %", drape.maximum_strain_percent, maximum_strain_percent =>
            change("spherical_drape", { ...drape, maximum_strain_percent }), 0.000001, 100)}
          {numericInput("铺放每方向样点", drape.samples, samples => change("spherical_drape", { ...drape, samples }), 9, 41, 1)}
        </fieldset>}
        <label className="feature-check"><input type="checkbox" checked={!!energy} disabled={!curves.length}
          onChange={event => setFeature({ ...feature, spherical_drape: undefined,
            energy_drape: event.target.checked ? initialEnergyDrape(curves[0]) : undefined })} />启用能量铺放</label>
        {energy && <LaminateEnergyEditor value={energy} guides={curves} zones={zones} change={value => change("energy_drape", value)} />}
        <PlacementEditor value={feature.placement as Placement|undefined} prior={inputs} parameters={parameters} change={v=>change("placement",v)}/>
        <LaminateEditor zones={zones} parameters={parameters} change={next => {
          const ids = new Set(next.map(zone => zone.id));
          setFeature({ ...feature, zones: next, energy_drape: energy && { ...energy,
            cuts: energy.cuts.filter(cut => ids.has(cut.zone)),
            laps: energy.laps.filter(lap => ids.has(lap.source_zone) && ids.has(lap.receiving_zone)),
          } });
        }} />
      </>;
      }
      case "surface_fillet": return <>{boundary("公共边", feature.boundary as Boundary, value => change("boundary", value), surfaces, false)}
        {dimension("radius", "起始圆角半径 mm", 1)}
        <label className="feature-check"><input type="checkbox" checked={feature.end_radius != null}
          onChange={event => change("end_radius", event.target.checked ? feature.radius : undefined)} />使用可变半径</label>
        {feature.end_radius != null && dimension("end_radius", "终止圆角半径 mm", 1)}
      </>;
      case "surface_control_net": {
        const poles = feature.poles as Point[][];
        const degrees = feature.degrees as [number, number];
        const periodic = (feature.periodic ?? [false, false]) as [boolean, boolean];
        const weights = feature.weights as number[][] | undefined;
        function resize(rows: Point[][], nextWeights?: number[][]) {
          setFeature({ ...feature, poles: rows, weights: nextWeights,
            degrees: [Math.min(rows.length - 1, degrees[0]), Math.min(rows[0].length - 1, degrees[1])] });
        }
        return <>
          {(["U", "V"] as const).map((axis, i) => <label key={axis}><input type="checkbox" checked={periodic[i]}
            onChange={event => change("periodic", periodic.map((item, j) => i === j ? event.target.checked : item))} />{axis} 周期控制网</label>)}
          {numericInput("U 次数", degrees[0], value => change("degrees", [value, degrees[1]]), 1, Math.min(12, poles.length - 1), 1)}
          {numericInput("V 次数", degrees[1], value => change("degrees", [degrees[0], value]), 1, Math.min(12, poles[0].length - 1), 1)}
          <label className="feature-check"><input type="checkbox" checked={!!weights} onChange={event =>
            change("weights", event.target.checked ? poles.map(row => row.map(() => 1)) : undefined)} />设置控制点权重</label>
          {poles.map((row, u) => <details key={u}>
            <summary>控制网 U{u + 1}</summary>
            {row.map((value, v) => <fieldset key={v}>
              {point(`控制点 ${u + 1}-${v + 1}`, value, next => change("poles", poles.map((items, i) =>
                i === u ? items.map((item, j) => j === v ? next : item) : items)))}
              {weights && numericInput(`控制点 ${u + 1}-${v + 1} 权重`, weights[u][v], next => change("weights",
                weights.map((items, i) => i === u ? items.map((item, j) => j === v ? next : item) : items)), 0.000001, 1000)}
            </fieldset>)}
          </details>)}
          <div className="feature-row">
            <button type="button" disabled={poles.length >= 16} onClick={() => resize([...poles, poles[0].map((_, j) => [poles.length * 10, j * 10, 0])],
              weights && [...weights, poles[0].map(() => 1)])}>添加 U 行</button>
            <button type="button" disabled={poles.length <= 2} onClick={() => resize(poles.slice(0, -1), weights?.slice(0, -1))}>移除末行</button>
            <button type="button" disabled={poles[0].length >= 16} onClick={() => resize(poles.map((row, i) => [...row, [i * 10, row.length * 10, 0]]),
              weights?.map(row => [...row, 1]))}>添加 V 列</button>
            <button type="button" disabled={poles[0].length <= 2} onClick={() => resize(poles.map(row => row.slice(0, -1)),
              weights?.map(row => row.slice(0, -1)))}>移除末列</button>
          </div>
        </>;
      }
      case "surface_pole_edit": return <>{select("surface", "源曲面", surfaces)}
        {numericInput("U 控制点编号", Number(feature.u), value => change("u", value), 1, 128, 1)}
        {numericInput("V 控制点编号", Number(feature.v), value => change("v", value), 1, 128, 1)}
        {point("控制点位移", feature.displacement as Point, value => change("displacement", value))}
      </>;
      case "surface_reparameterize": {
        const bounds = feature.bounds as number[] | undefined;
        return <>
          {select("surface", "源曲面", surfaces, "", surface => setFeature({ ...feature, surface, point: undefined }))}
          {capture && <button type="button" onClick={() => capture({ kind: "face", receive: (point, source) => {
            if (source && surfaces.includes(source)) setFeature({ ...feature, surface: source, point });
          } })}>拾取源曲面</button>}
          {feature.point != null && point("面内点", feature.point as Point, value => change("point", value))}
          {(["u", "v"] as const).map(direction => {
            const axis = direction.toUpperCase(), degreeKey = direction + "_degree", knotKey = direction + "_knots";
            const degree = feature[degreeKey] as number | undefined;
            const knots = (feature[knotKey] ?? []) as number[];
            return <fieldset className="feature-fields" key={direction}><legend>{axis} 方向</legend>
              <label className="feature-check"><input type="checkbox" checked={degree !== undefined}
                onChange={event => change(degreeKey, event.target.checked ? 4 : undefined)} />指定 {axis} 次数</label>
              {degree !== undefined && numericInput(axis + " 目标次数", degree, value => change(degreeKey, value), 1, 12, 1)}
              {knots.map((value, index) => <div className="feature-row" key={index}>
                {numericInput(`${axis} 节点 ${index + 1} 比例`, value, next => change(knotKey,
                  knots.map((item, i) => i === index ? next : item)), 0.0000001, 0.9999999)}
                <button type="button" aria-label={`移除 ${axis} 节点 ${index + 1}`} onClick={() =>
                  change(knotKey, knots.filter((_, i) => i !== index))}>移除</button>
              </div>)}
              <button type="button" disabled={knots.length >= 16} onClick={() => change(knotKey,
                [...knots, ((knots.at(-1) ?? 0) + 1) / 2])}>添加 {axis} 节点</button>
            </fieldset>;
          })}
          <label className="feature-check"><input type="checkbox" checked={!!bounds}
            onChange={event => change("bounds", event.target.checked ? [0, 1, 0, 1] : undefined)} />设置 UV 参数范围</label>
          {bounds && ["U 下界", "U 上界", "V 下界", "V 上界"].map((label, index) =>
            <div key={label}>{numericInput(label, bounds[index], value => change("bounds", bounds.map((item, i) => i === index ? value : item)),
              -1000000, 1000000)}</div>)}
        </>;
      }
      case "surface_extract": case "surface_develop": case "surface_untrim": return <>{select("surface", "源曲面", feature.kind === "surface_untrim" ? surfaces : faces)}
        {feature.kind === "surface_develop" && numericInput("展开轮廓公差 mm", Number(feature.flat_tolerance_mm ?? .01),
          value => change("flat_tolerance_mm", value), .001, 1)}
        {capture && <button type="button" onClick={() => capture({ kind: "face", precise: feature.kind === "surface_develop", receive: (point, source) => {
          if (source && (feature.kind === "surface_untrim" ? surfaces : faces).includes(source)) setFeature({ ...feature, surface: source, point });
        } })}>拾取源曲面</button>}
        <label className="feature-check"><input type="checkbox" checked={feature.point != null}
          onChange={event => change("point", event.target.checked ? [0, 0, 0] : undefined)} />指定面内点</label>
        {!!feature.point && point("面内点", feature.point as Point, value => change("point", value))}
        {feature.kind === "surface_develop" && <>
          <label className="feature-check"><input type="checkbox" checked={feature.seam_point != null}
            onChange={e => change("seam_point", e.target.checked ? feature.point ?? [0, 0, 0] : undefined)} />指定卷板切缝</label>
          {!!feature.seam_point && <>
            {point("切缝见证点", feature.seam_point as Point, value => change("seam_point", value))}
            {capture && <button type="button" onClick={() => capture({kind:"face", precise:true, receive:(hit,source) => {
              if (source === feature.surface) change("seam_point",hit);
            }})}>拾取切缝位置</button>}
          </>}
        </>}
      </>;
      case "surface_simplify": {
        const protectedEdges = (feature.protected_edges ?? []) as EdgeReference[];
        const threshold = feature.short_edge_length as Dimension | undefined;
        const freeze = (edge:EdgeReference) => {
          if (edge.source === feature.surface && !protectedEdges.some(item => JSON.stringify(item) === JSON.stringify(edge))) {
            change("protected_edges", [...protectedEdges, edge]);
          }
        };
        return <>
          {select("surface", "源曲面", surfaces, "", surface => setFeature({...feature, surface, protected_edges:undefined}))}
          <label>简化方式<select aria-label="简化方式" value={threshold == null ? "faces" : "edges"} onChange={e =>
            setFeature({...feature, short_edge_length:e.target.value === "edges" ? .1 : undefined, protected_edges:undefined})}>
            <option value="faces">合并同底层曲面</option><option value="edges">处理短边并保留分面</option></select></label>
          {threshold != null && <>
            {dimension("short_edge_length","短边最大长度 mm",.1)}
            {inspectEdges && <ShortEdgeCandidates key={JSON.stringify([feature.surface,threshold])} frozen={protectedEdges}
              query={offset=>inspectEdges(String(feature.surface),threshold,offset)} freeze={freeze} />}
            {capture && <button type="button" disabled={protectedEdges.length >= 32} onClick={() =>
              capture({kind:"edge",receive:freeze})}>在三维中拾取冻结边</button>}
            {protectedEdges.map((edge,i)=><div className="feature-row" key={JSON.stringify(edge)}>
              <span>{edge.source} · 冻结边 {i+1}</span>
              <button type="button" onClick={()=>change("protected_edges",protectedEdges.filter((_,j)=>j !== i))}>解冻边 {i+1}</button>
            </div>)}
          </>}
        </>;
      }
      case "surface_close": return select("surface", "源曲面", surfaces);
      case "surface_remove_faces": {
        const points = feature.points as Point[];
        return <>{select("surface", "源曲面", surfaces)}
          {points.map((value, index) => <fieldset key={index}>
            {point(`删除面 ${index + 1} 选点`, value, next => change("points", points.map((item, i) => i === index ? next : item)))}
            {capture && <button type="button" onClick={() => capture({ kind: "face", receive: (next, source) => {
              if (source === feature.surface) change("points", points.map((item, i) => i === index ? next : item));
            } })}>拾取删除面 {index + 1}</button>}
            <button type="button" disabled={points.length < 2} onClick={() => change("points", points.filter((_, i) => i !== index))}>移除此选点</button>
          </fieldset>)}
          <button type="button" disabled={points.length >= 16} onClick={() => change("points", [...points, [0, 0, 0]])}>添加删除面</button>
        </>;
      }
      case "surface_trim": return <>{select("surface", "源曲面", surfaces.filter(id => id !== feature.tool))}
        <label>分割方式<select aria-label="分割方式" value={feature.tool ? "surface" : "plane"} onChange={event => {
          const tool = event.target.value === "surface" ? [...faces, ...curves].find(id => id !== feature.surface) : undefined;
          setFeature({ ...feature, tool, witness: tool ? [0, 0, 0] : undefined, witnesses: undefined, keep_all: undefined });
        }}><option value="plane">基准平面</option>
          <option value="surface" disabled={!faces.concat(curves).some(id => id !== feature.surface)}>切割面与保留点</option>
        </select></label>
        {feature.tool ? <>{select("tool", "切割对象", [...new Set([...faces, ...curves])].filter(id => id !== feature.surface))}
          <label>保留区域<select aria-label="保留区域" value={feature.keep_all ? "all" : feature.witnesses ? "multiple" : "single"}
            onChange={event => setFeature({ ...feature, keep_all: event.target.value === "all" || undefined,
              witness: event.target.value === "single" ? [0, 0, 0] : undefined,
              witnesses: event.target.value === "multiple" ? [[0, 0, 0], [0, 0, 0]] : undefined })}>
            <option value="single">一个区域</option><option value="multiple">多个指定区域</option><option value="all">所有分割结果</option>
          </select></label>
          {!feature.keep_all && !feature.witnesses && point("保留点", (feature.witness as Point | undefined) ?? [0, 0, 0], value => change("witness", value))}
          {(feature.witnesses as Point[] | undefined)?.map((value, index, all) => <fieldset key={index}>
            {point(`保留点 ${index + 1}`, value, next => change("witnesses", all.map((item, i) => i === index ? next : item)))}
            <button type="button" disabled={all.length <= 2} onClick={() => change("witnesses", all.filter((_, i) => i !== index))}>移除此保留点</button>
          </fieldset>)}
          {!!feature.witnesses && <button type="button" disabled={(feature.witnesses as Point[]).length >= 8}
            onClick={() => change("witnesses", [...(feature.witnesses as Point[]), [0, 0, 0]])}>添加保留点</button>}
          </> : <>
          {select("plane", "分割平面", planes, "YZ")}{dimension("offset", "分割偏移 mm", 15)}
          <label>保留侧<select aria-label="保留侧" value={String(feature.keep ?? "top")} onChange={event => change("keep", event.target.value)}>
            <option value="top">正向</option><option value="bottom">负向</option></select></label>
        </>}</>;
      case "surface_extend": return <>{select("surface", "源曲面", surfaces)}
        <label>延伸边界<select aria-label="延伸边界" value={String(feature.side ?? "u_max")} onChange={event => change("side", event.target.value)}>
          <option value="u_min">U 下限</option><option value="u_max">U 上限</option>
          <option value="v_min">V 下限</option><option value="v_max">V 上限</option>
        </select></label>
        {dimension("distance", "延伸长度 mm", 5)}</>;
      case "surface_offset": return <>{select("surface", "源曲面", surfaces)}{dimension("distance", "法向偏置 mm", 2)}</>;
      case "surface_region_deform": {
        const pole = feature.periodic_pole as [number, number] | undefined;
        return <>
        {select("surface", "联动变形源曲面", surfaces)}
        <label><input type="checkbox" checked={!!pole} onChange={event =>
          change("periodic_pole", event.target.checked ? [1, 1] : undefined)} />周期面局部控制点改形</label>
        {pole ? <>{numericInput("周期控制点 U", pole[0], value => change("periodic_pole", [value, pole[1]]), 1, 100000, 1)}
          {numericInput("周期控制点 V", pole[1], value => change("periodic_pole", [pole[0], value]), 1, 100000, 1)}</> :
        <label>位移幅值变化轴<select value={String(feature.driver ?? "X")} onChange={event => {
          const driver = event.target.value;
          setFeature({ ...feature, driver, motion: (feature.motion ?? "Z") === driver ? (driver === "Z" ? "X" : "Z") : feature.motion });
        }}>{options(["X", "Y", "Z"])}</select></label>}
        {select("motion", "位移方向轴", ["X", "Y", "Z"].filter(axis => !!pole || axis !== feature.driver), "Z")}
        {decimal("amplitude", "变形幅值 mm", 1, -1000, 1000)}
        {decimal("maximum_deviation", "全域允许位移 mm", 1, 0.000001, 1000)}
        <label>共享接缝校验<select aria-label="共享接缝校验" value={String(feature.continuity ?? "preserve")}
          onChange={event => change("continuity", event.target.value)}>
          <option value="preserve">维持原接缝</option><option value="g2">G2 曲率连续</option><option value="g3">G3 曲率变化率连续</option>
        </select></label>
      </>;
      }
      default: return <>{select("surface", "源曲面", surfaces)}{dimension("thickness", "加厚 mm", 3)}</>;
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const features = existing ? document.features.map(item => item.id === existing.id ? feature : item) : [...document.features, feature];
    const sources = [feature.kind === "surface_match" ? undefined : feature.first, feature.second, feature.boundary, feature.moving, feature.edge,
      ...((feature.first_chain ?? []) as Boundary[]), ...((feature.second_chain ?? []) as Boundary[]),
      ...((feature.boundaries ?? []) as Boundary[])].map(item => typeof item === "object" && item ? (item as Boundary).source : item);
    const spine = feature.spine as {source?:string} | undefined;
    const inputs = [feature.curve, feature.path, feature.guide, spine?.source, feature.surface, feature.tool, ...sources,
      ...((feature.sections ?? feature.surfaces ?? []) as string[]), ...((feature.guides ?? []) as string[]),
      ...((feature.inner_curves ?? []) as string[]), ...((feature.passing_curves ?? []) as string[])];
    const retention = feature.retention as PanelRetention | undefined;
    const previousOutputs = existing || (feature.kind === "surface_develop" && document.outputs.length > 0) ? document.outputs : document.outputs.filter(id => keep || !inputs.includes(id)).concat(feature.id);
    const outputs = retention ? previousOutputs.filter(id => !retention.sources.includes(id)) : previousOutputs;
    apply({ ...document, features, outputs }, feature.id);
  }

  return <section className="feature-editor" aria-label="线框与曲面编辑器">
    <header className="section-head"><h2>{existing ? "编辑 " + existing.id : "线框与曲面"}</h2><button onClick={cancel}>关闭曲面编辑器</button></header>
    {picker}
    <form onSubmit={submit}>
      {existing ? <p>{kinds[feature.kind]}</p> : <label>线框或曲面命令<select aria-label="线框或曲面命令" value={feature.kind}
        onChange={event => setFeature(create(event.target.value))}>
        {available.map(kind => <option key={kind} value={kind}>{kinds[kind]}</option>)}
      </select></label>}
      <div className="feature-fields">{fields()}</div>
      {!existing && !["curve", "surface_corner_patch", "surface_develop"].includes(feature.kind) && <label className="feature-check"><input type="checkbox" checked={keep}
        onChange={event => setKeep(event.target.checked)} />保留源几何可见</label>}
      <button type="submit" className="primary" disabled={(feature.kind === "surface_cap" && !feature.edge) || (!!feature.retention && (feature.retention as PanelRetention).sources.length < 2) ||
        (feature.kind === "surface_region_deform" && ((!feature.periodic_pole && feature.driver === feature.motion) || feature.amplitude === 0))}>应用曲面命令</button>
    </form>
  </section>;
}
