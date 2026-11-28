import { useState } from "react";
import type { RecognizedSheetReport } from "./api";
import type { ScanSurfaceReport } from "./api";
import { ScanCylinderEditor } from "./ScanCylinderEditor";
import { gripStations, SubdivisionEditor } from "./SubdivisionEditor";
import { BranchedCageEditor, threePortHandle } from "./BranchedCageEditor";
import type { FormEvent, ReactNode } from "react";
import type { DatumAxisReference, DatumPlaneReference, Dimension, Document, EdgeReference, Feature, HoleCenter, PlanarFaceReference, PlaneSupport } from "./api";
import { DatumAxisSelect, DatumPlaneSelect, datumPlanes } from "./DatumSelection";
import type { Axis } from "./DatumSelection";
import { canSupplySolid, faceLabel, isSketch, kinds, nextFeatureId, sheetSurfaceKinds, supportLabel } from "./model";
import { CircularFlangeEditor } from "./CircularFlangeEditor";
import { HopperEditor, hopperDimensions } from "./HopperEditor";
import { RolledWallEditor, rollDimensions } from "./RolledWallEditor";
import { SheetMetalDetails } from "./SheetMetalDetails";
import type { AllowanceRow, SheetCut, SheetPanel } from "./SheetMetalDetails";
import { MoldOpeningEditor } from "./MoldOpeningEditor";
import { MoldEquipmentEditor, toolingBounds, type MoldEquipment } from "./MoldEquipmentEditor";
import type { Measurements, Point3 } from "./api";
import type { Stage } from "./MoldOpeningEditor";

const axes = ["X", "Y", "Z"];
const planes = ["XY", "XZ", "YZ"];
const sides = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const types = ["extrude", "revolve", "loft", "sweep", "holes", "boolean", "transform", "mirror",
  "fillet", "chamfer", "shell", "pocket", "groove", "rib", "draft", "rectangular_pattern", "circular_pattern", "sheet_metal", "sheet_tray", "rolled_wall", "conical_hopper", "circular_flange",
  "sheet_emboss", "mold_tooling", "structural_frame", "recognized_sheet", "scan_cylinder", "scan_freeform", "subdivision_cage", "branched_cage"] as const;
type Kind = typeof types[number];
type Vector = [Dimension, Dimension, Dimension];
type FrameWeld = { id: string; vertex: number; leg: Dimension; length: Dimension };
const skeletons = (items: Feature[]) => items.filter(item => item.kind === "curve" && (item.curve_type ?? "polyline") === "polyline");
type SidePull = { id: string; side: string; origin: Vector; size: Vector; stroke_mm: Dimension; direction?: [number, number, number] };
type PatternDirection = { axis: string; count: number; spacing: Dimension };
type HoleSeat = { kind: "counterbore"; diameter: Dimension; depth: Dimension }
  | { kind: "countersink"; diameter: Dimension; angle: Dimension };
type MetricThread = { nominal_diameter: Dimension; pitch: Dimension; depth: Dimension; left_hand?: boolean };
type FilletStation = { at: number; radius: Dimension };
type SheetHole = { id: string; panel: string; along: Dimension; across: Dimension; diameter: Dimension };
const flangeSides = { x_max: "X 最大边", y_max: "Y 最大边", x_min: "X 最小边", y_min: "Y 最小边" };
type FlangeSide = keyof typeof flangeSides;
const trayCorners = {
  x_min_y_min: { label: "X 最小边 / Y 最小边", sides: ["x_min", "y_min"] },
  x_min_y_max: { label: "X 最小边 / Y 最大边", sides: ["x_min", "y_max"] },
  x_max_y_min: { label: "X 最大边 / Y 最小边", sides: ["x_max", "y_min"] },
  x_max_y_max: { label: "X 最大边 / Y 最大边", sides: ["x_max", "y_max"] },
};
type TrayCorner = keyof typeof trayCorners;
type CornerJoint = { id: string; corner: TrayCorner; setback: Dimension; minimum_clearance: Dimension };
type FormingMaterial = { name: string; modulus_mpa: number; yield_mpa: number; rolling_direction: "X" | "Y";
  parallel_strain_limit: number; transverse_strain_limit: number };
type Flange = { id: string; side: FlangeSide; length: Dimension; start_setback: Dimension; end_setback: Dimension;
  bend: { angle: Dimension; radius: Dimension } };
const flange = (side: FlangeSide): Flange => ({ id: side, side, length: 25, start_setback: 2, end_setback: 2, bend: { angle: 90, radius: 3 } });
type SketchProfile = { kind: "rectangle"; width: Dimension; height: Dimension; center?: [Dimension, Dimension] }
  | { kind: "circle"; diameter: Dimension; center?: [Dimension, Dimension] }
  | { kind: "polygon"; points: [Dimension, Dimension][] };

export function editableFeature(feature?: Feature): boolean {
  return !!feature && (feature.kind === "sketch" || types.includes(feature.kind as Kind));
}

function preferred(ids: string[], selected: string) {
  return ids.includes(selected) ? selected : ids.at(-1) ?? "";
}

function choices(items: string[]) {
  return items.map(item => <option key={item} value={item}>{item}</option>);
}

function starter(type: Kind, document: Document, sketch: string, body: string, sketches: string[],
                 face?: PlanarFaceReference, edge?: EdgeReference): Feature {
  const common = { id: nextFeatureId(document, type), kind: type };
  switch (type) {
    case "extrude": return { ...common, sketch, distance: 6, taper: 0, both: false };
    case "revolve": return { ...common, sketch, axis: "Z", origin: [0, 0, 0], angle: 360 };
    case "loft": return { ...common, sections: sketches.slice(-2), ruled: false };
    case "sweep": return { ...common, sketch, path: [[0, 0, 0], [0, 0, 20]] };
    case "pocket": return { ...common, body, sketch, depth: 4 };
    case "groove": return { ...common, body, sketch, axis: "Z", origin: [0, 0, 0], angle: 360 };
    case "rib": return { ...common, body, support: face?.source === body ? face : { source: body, side: "+Z" },
      offset: 0, points: [[-10, 0], [10, 0]], thickness: 2, height: 5 };
    case "holes": return { ...common, body, diameter: 6, centers: [[0, 0]], depth: null, offset: 0,
      ...(face?.source === body ? { support: face } : { plane: "XY" }) };
    case "boolean": return { ...common, base: body, tool: document.outputs.find(id => id !== body &&
      document.features.some(item => item.id === id && canSupplySolid(item))) ?? "", operation: "union" };
    case "transform": return { ...common, source: body, translation: [10, 0, 0], axis: "Z", angle: 0 };
    case "mirror": return { ...common, source: body, plane: "YZ", offset: 0, keep_original: true };
    case "fillet":
    case "chamfer": return { ...common, body, size: 1, ...(edge?.source === body ? { edge_ref: edge } : { parallel_to: "Z" }) };
    case "shell": return { ...common, body, opening: face?.side ?? "+Z", thickness: 1 };
    case "draft": return { ...common, body, plane: "XY", offset: 0, angle: 5,
      faces: face?.source === body ? [face] : [{ source: body, side: "+X" }, { source: body, side: "-X" }] };
    case "mold_tooling": return { ...common, body, axis: "Z", parting_offset: 0, stock_margin: 4,
      opening_mm: 12, opening_samples: 5, minimum_draft_deg: 1, output: "both" };
    case "structural_frame": return { ...common, skeleton: skeletons(document.features).at(-1)?.id ?? "",
      width: 10, height: 8, wall: 1, normal: [0,0,1], material: "Steel", welds: [] };
    case "recognized_sheet": return { ...common, source: document.features.filter(item => item.kind === "step_import").at(-1)?.id ?? "",
      k_factor: 0.4, open_bends: [], holes: [] };
    case "scan_cylinder": return { ...common, tolerance_mm: .1,
      scans: document.features.filter(item => item.kind === "xyz_import").map(item => ({source:item.id})) };
    case "scan_freeform": {
      const stations = document.features.filter(item => item.kind === "xyz_import").map(item => ({source: item.id}));
      return {...common, plane: "XY", u_range: [-10, 10], v_range: [-10, 10], control_counts: [4, 4],
        scans: stations.slice(0, -1), check_scans: stations.slice(-1), tolerance_mm: .1};
    }
    case "subdivision_cage": return {...common, stations:gripStations(), crease_columns:[], refinements:[]};
    case "branched_cage": return {...common,...threePortHandle,crease_edges:[],semi_sharp_edges:[]};
    case "rectangular_pattern": return { ...common, source: body, directions: [{ axis: "X", count: 2, spacing: 100 }], merge: false };
    case "circular_pattern": return { ...common, source: body, axis: "Z", origin: [0, 0, 0], count: 4, angle: 360, merge: false };
    case "circular_flange": return {...common,attachment:edge?{kind:"edge",edge}:{kind:"face",face:face??{source:body,side:"+Z"},boundary:"outer"},inside_radius:3,straight_length:10,angle:90};
    case "conical_hopper": return {...common,profile:hopperDimensions(),thickness:2,k_factor:.4,sweep_angle:360,seam_angle:0};
    case "rolled_wall": return {...common, profile:edge ? {kind:"edge",source:edge,position:"inner"} : rollDimensions(), width:30,thickness:2,k_factor:.4};
    case "sheet_metal": return { ...common, width: 40, thickness: 2, k_factor: 0.4,
      panels: [{ id: "base", length: 60, bend: { angle: 90, radius: 3 } }, { id: "flange", length: 25 }], holes: [] };
    case "sheet_tray": return { ...common, length: 60, width: 40, thickness: 2, k_factor: 0.4,
      flanges: [flange("x_max"), flange("y_max")] };
    case "sheet_emboss": return { ...common, body: preferred(document.outputs.filter(id => document.features.some(item =>
      item.id === id && ["sheet_tray", "sheet_emboss"].includes(item.kind))), body), center: [30, 20], radius: 10, height: 2 };
  }
}

function replaceOutputs(document: Document, feature: Feature) {
  const consumed = new Set([feature.source, feature.body, feature.base, feature.tool, feature.sketch, feature.skeleton]);
  if (feature.kind === "circular_flange") {
    const support=feature.attachment as {edge?:EdgeReference;face?:PlanarFaceReference};
    consumed.add(support.edge?.source??support.face?.source);
  }
  if (feature.kind === "conical_hopper") {
    const profile=feature.profile as {kind:string;start:string|EdgeReference;end:string|EdgeReference};
    if(profile.kind==="rims") for(const source of [profile.start,profile.end]){
      const id=typeof source==="string"?source:source.source;
      if(document.features.some(f=>f.id===id && isSketch(f))) consumed.add(id);
    }
  }
  if (feature.kind === "rolled_wall") {
    const source=(feature.profile as {source?:string|EdgeReference}).source;
    const id=typeof source === "string" ? source : source?.source;
    if (id && document.features.some(f=>f.id===id && isSketch(f))) consumed.add(id);
  }
  if (feature.kind === "scan_cylinder" || feature.kind === "scan_freeform") {
    for (const scan of [...feature.scans as {source:string}[], ...(feature.check_scans ?? []) as {source:string}[]]) consumed.add(scan.source);
  }
  return document.outputs.filter(output => !consumed.has(output)).concat(feature.id);
}

function Choice({ label, value, options, update }: {
  label: string; value: string; options: string[]; update: (value: string) => void;
}) {
  return <label>{label}<select aria-label={label} value={value} onChange={event => update(event.target.value)}>
    {!value && <option value="">请选择</option>}{choices(options)}
  </select></label>;
}

function Numeric({ label, value, update, integer = false }: {
  label: string; value: number; update: (value: number) => void; integer?: boolean;
}) {
  return <label>{label}<input type="number" step={integer ? 1 : "any"} value={value} required
    onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) update(event.target.valueAsNumber); }} /></label>;
}

export function QuantityField({ label, value, parameters, update }: {
  label: string; value: Dimension; parameters: string[]; update: (value: Dimension) => void;
}) {
  const bound = typeof value !== "number";
  return <div className="feature-dimension">
    {bound ? <span>{label}</span> : <Numeric label={label} value={value} update={update} />}
    {(bound || parameters.length > 0) && <select aria-label={label + "参数"} value={bound ? value.parameter : ""}
      onChange={event => update(event.target.value ? { parameter: event.target.value } : 0)}>
      <option value="">直接输入</option>
      {bound && !parameters.includes(value.parameter) && <option value={value.parameter}>{value.parameter}</option>}
      {choices(parameters)}
    </select>}
  </div>;
}

type Props = {
  document: Document;
  selection: string;
  recognized?: RecognizedSheetReport;
  scanReport?: ScanSurfaceReport;
  cageEdge?:[number,number];
  renderRimPicker?:(accept:(edge:EdgeReference)=>void,title?:string)=>ReactNode;
  extrudeCage:(feature:Feature, quad:number, distance:number, port?:string)=>Promise<Feature>;
  measurements?: Measurements;
  face?: PlanarFaceReference;
  edge?: EdgeReference;
  initialKind?: Kind;
  existing?: Feature;
  apply: (document: Document, id: string) => void;
  cancel: () => void;
};

export function FeatureEditor({ document, selection, recognized, scanReport, cageEdge, renderRimPicker, extrudeCage, measurements, face, edge, initialKind, existing, apply, cancel }: Props) {
  const prior = existing ? document.features.slice(0, document.features.findIndex(item => item.id === existing.id)) : document.features;
  const sketches = prior.filter(isSketch).map(item => item.id);
  const allBodies = prior.filter(canSupplySolid).map(item => item.id);
  const operands = existing ? allBodies : document.outputs.filter(id => allBodies.includes(id));
  const trayBodies = operands.filter(id => prior.some(item => id === item.id && ["sheet_tray", "sheet_emboss"].includes(item.kind)));
  const available = types.filter(type => {
    if (type === "structural_frame") return skeletons(prior).length > 0;
    if (type === "recognized_sheet") return prior.some(item => item.kind === "step_import");
    if (type === "scan_cylinder") return prior.some(item => item.kind === "xyz_import");
    if (type === "scan_freeform") return prior.filter(item => item.kind === "xyz_import").length >= 2;
    if (type === "conical_hopper" || type === "rolled_wall" || type === "sheet_metal" || type === "sheet_tray" || type === "subdivision_cage" || type === "branched_cage") return true;
    if (type === "sheet_emboss") return trayBodies.length > 0;
    if (type === "loft") return sketches.length >= 2;
    if (type === "pocket" || type === "groove") return sketches.length > 0 && operands.length > 0;
    if (type === "extrude" || type === "sweep" || type === "revolve") return sketches.length > 0;
    return operands.length >= (type === "boolean" ? 2 : 1);
  });
  const make = (kind: Kind) => starter(kind, document, preferred(sketches, selection), preferred(operands, selection), sketches, face, edge);
  const [feature, setFeature] = useState<Feature>(() => existing ?? make(initialKind ?? available[0]));
  const [editingTopology,setEditingTopology] = useState(false);
  const parameters = Object.keys(document.parameters);
  const change = (key: string, value: unknown) => setFeature(previous => ({ ...previous, [key]: value }));
  const pick = (key: string, label: string, options: string[], fallback = "") => <Choice label={label}
    value={String(feature[key] ?? fallback)} options={options} update={value => change(key, value)} />;
  const pickAxis = (label: string) => <DatumAxisSelect label={label} features={prior}
    value={(feature.axis as Axis | DatumAxisReference | undefined) ?? "Z"} onChange={value => change("axis", value)} />;
  const pickDatum = (label: string, support?: PlaneSupport) => <DatumPlaneSelect label={label}
    features={prior} value={support} onChange={value => change("support", value)} />;
  const qty = (label: string, value: Dimension, update: (value: Dimension) => void) =>
    <QuantityField label={label} value={value} parameters={parameters} update={update} />;
  const dimension = (key: string, label: string, fallback = 0) =>
    qty(label, (feature[key] as Dimension | undefined) ?? fallback, value => change(key, value));
  const positiveCount = (key: string, label: string, fallback: number) => <Numeric label={label}
    value={Number(feature[key] ?? fallback)} integer update={value => change(key, value)} />;
  const check = (key: string, label: string, fallback = false) => <label className="feature-check">
    <input type="checkbox" checked={Boolean(feature[key] ?? fallback)} onChange={event => change(key, event.target.checked)} />{label}
  </label>;
  const vector = (label: string, values: Dimension[], update: (values: Dimension[]) => void) =>
    <div className="feature-grid">{values.map((value, axis) => <div key={axis}>
      {qty(`${label} ${axes[axis]} mm`, value, next => update(values.map((item, index) => index === axis ? next : item)))}
    </div>)}</div>;

  function submit(event: FormEvent) {
    event.preventDefault();
    const features = existing ? document.features.map(item => item.id === existing.id ? feature : item)
      : [...document.features, feature];
    const outputs = (existing ? document.outputs : replaceOutputs(document, feature))
      .filter(output => feature.kind !== "mold_tooling" || output !== feature.parting_surface);
    apply({ ...document, features, outputs }, feature.id);
  }

  function profiles(key: "profiles" | "openings", title: string) {
    const list = (feature[key] as SketchProfile[] | undefined) ?? [];
    const update = (position: number, shape: SketchProfile) => change(key, list.map((item, index) => index === position ? shape : item));
    return <fieldset>
      <legend>{title}</legend>
      {list.map((shape, position) => <div className="feature-profile" key={position}>
        <strong>{title} {position + 1} · {{ rectangle: "矩形", circle: "圆形", polygon: "多边形" }[shape.kind]}</strong>
        <div className="feature-grid">
          {shape.kind === "rectangle" && <>
            {qty("宽度 mm", shape.width, width => update(position, { ...shape, width }))}
            {qty("高度 mm", shape.height, height => update(position, { ...shape, height }))}
          </>}
          {shape.kind === "circle" && qty("直径 mm", shape.diameter, diameter => update(position, { ...shape, diameter }))}
        </div>
        {shape.kind !== "polygon" ? vector("中心", shape.center ?? [0, 0], center => update(position, {
          ...shape, center: center as [Dimension, Dimension],
        })) : shape.points.map((point, vertex) => <div key={vertex}>
          {vector(`点 ${vertex + 1}`, point, next => update(position, { ...shape,
            points: shape.points.map((item, index) => index === vertex ? next as [Dimension, Dimension] : item) }))}
        </div>)}
        <button type="button" disabled={key === "profiles" && list.length <= 1}
          onClick={() => change(key, list.filter((_, index) => index !== position))}>移除轮廓</button>
      </div>)}
      <div className="feature-profile-actions">
        <button type="button" onClick={() => change(key, [...list, { kind: "rectangle", width: 20, height: 15 }])}>添加矩形{title}</button>
        <button type="button" onClick={() => change(key, [...list, { kind: "circle", diameter: 6 }])}>添加圆形{title}</button>
      </div>
    </fieldset>;
  }

  function sheetHoles(panelIds: string[]) {
    const holes = (feature.holes ?? []) as SheetHole[];
    const updateHole = (id: string, patch: Partial<SheetHole>) => change("holes", holes.map(hole => hole.id === id ? { ...hole, ...patch } : hole));
    return <>
          {holes.map(hole => <fieldset key={hole.id}>
            <legend>通孔 {hole.id}</legend>
            <div className="feature-grid">
              <Choice label="板段" value={hole.panel} options={panelIds} update={panel => updateHole(hole.id, { panel })} />
              {qty("沿板段 mm", hole.along, along => updateHole(hole.id, { along }))}
              {qty("横向 mm", hole.across, across => updateHole(hole.id, { across }))}
              {qty("孔径 mm", hole.diameter, diameter => updateHole(hole.id, { diameter }))}
            </div>
            <button type="button" onClick={() => change("holes", holes.filter(item => item.id !== hole.id))}>移除通孔</button>
          </fieldset>)}
          <button type="button" disabled={!panelIds.length || holes.length >= 64} onClick={() => {
            let index = 1;
            while (holes.some(hole => hole.id === `hole${index}`)) index += 1;
            change("holes", [...holes, { id: `hole${index}`, panel: panelIds[0], along: 20, across: 20, diameter: 6 }]);
          }}>添加板段通孔</button>
    </>;
  }

  function fields(): ReactNode {
    switch (feature.kind) {
      case "sketch": {
        const support = feature.support as PlaneSupport | undefined;
        return <>{support ? <p>基准面 · {supportLabel(support)}</p> : pick("plane", "草图平面", planes, "XY")}
          {pickDatum("草图基准", support)}
          {dimension("offset", "草图偏移 mm")}{profiles("profiles", "外轮廓")}{profiles("openings", "内轮廓")}</>;
      }
      case "extrude": {
        const termination = feature.up_to as PlanarFaceReference | DatumPlaneReference | undefined;
        const basis = datumPlanes(prior)[0];
        const attached = termination && "kind" in termination;
        return <>{pick("sketch", "截面草图", sketches)}
          <label>终止方式<select aria-label="终止方式" value={termination ? "face" : "distance"} onChange={event => {
            const next = { ...feature };
            if (event.target.value === "face") {
              delete next.distance;
              next.both = false;
              next.up_to = face ?? (allBodies.length ? { source: allBodies[0], side: "+Z" } : { kind: "datum_plane", ...basis });
            } else {
              delete next.up_to;
              next.distance = 6;
            }
            setFeature(next);
          }}><option value="distance">指定距离</option><option value="face" disabled={!allBodies.length && !basis}>到指定面</option></select></label>
          {termination ? <>
            {attached ? <p>{supportLabel(termination)}</p> : <>
              <Choice label="终止面实体" value={termination.source} options={allBodies} update={source => change("up_to", { ...termination, source })} />
              {termination.side ? <Choice label="终止面方向" value={termination.side} options={sides}
                update={side => change("up_to", { source: termination.source, side })} /> : <p>{faceLabel(termination)}</p>}
            </>}
            <DatumPlaneSelect label="终止基准" features={prior} value={termination}
              onChange={value => change("up_to", value ?? termination)} />
          </> : <>{dimension("distance", "拉伸距离 mm", 6)}{check("both", "对称拉伸")}</>}
          {dimension("taper", "拔模角 °")}</>;
      }
      case "revolve": return <>{pick("sketch", "截面草图", sketches)}{pickAxis("旋转轴")}
        {dimension("angle", "旋转角 °", 360)}{typeof feature.axis !== "object" &&
          vector("轴起点", (feature.origin as Vector | undefined) ?? [0, 0, 0], value => change("origin", value))}</>;
      case "pocket": return <>{pick("body", "目标实体", operands)}{pick("sketch", "切除截面", sketches)}
        <label>切除终止方式<select aria-label="切除终止方式" value={feature.depth === null ? "through" : "blind"}
          onChange={event => change("depth", event.target.value === "through" ? null : 4)}>
          <option value="blind">指定深度</option><option value="through">贯穿实体</option>
        </select></label>
        {feature.depth !== null && dimension("depth", "切除深度 mm", 4)}</>;
      case "groove": return <>{pick("body", "目标实体", operands)}{pick("sketch", "切除截面", sketches)}
        {pickAxis("旋转轴")}{dimension("angle", "切除角度 °", 360)}
        {typeof feature.axis !== "object" && vector("轴起点", (feature.origin as Vector | undefined) ?? [0, 0, 0], value => change("origin", value))}</>;
      case "rib": {
        const support = feature.support as PlaneSupport | undefined;
        const basis = !support ? "plane" : "kind" in support ? "linked" : "face";
        return <><Choice label="目标实体" value={String(feature.body)} options={operands} update={body =>
          setFeature({ ...feature, body, support: basis === "face" ? { source: body, side: "+Z" } : support })} />
          <label>筋基准<select aria-label="筋基准" value={basis} onChange={event =>
            setFeature({ ...feature, support: event.target.value === "face" ?
              (face?.source === feature.body ? face : { source: feature.body, side: "+Z" }) : undefined })}>
            <option value="face">实体支撑面</option><option value="plane">全局基准平面</option>
            {basis === "linked" && <option value="linked">关联或固定基准</option>}
          </select></label>
          {support ? <p>支撑面 · {supportLabel(support)}</p> : pick("plane", "筋平面", planes, "XY")}
          {pickDatum("筋基准平面", support)}
          {dimension("offset", "基准偏移 mm")}
          {(feature.points as [Dimension, Dimension][]).map((point, index, all) => <fieldset key={index}>
            <legend>端点 {index + 1}</legend>
            {point.map((value, coordinate) => <div key={coordinate}>{qty(`端点 ${index + 1} ${axes[coordinate]} mm`, value, next =>
              change("points", all.map((other, position) => position === index ?
                other.map((entry, axis) => axis === coordinate ? next : entry) : other)))}</div>)}
          </fieldset>)}
          {dimension("thickness", "筋厚 mm", 2)}{dimension("height", "筋高 mm", 5)}</>;
      }
      case "loft": {
        const sections = feature.sections as string[];
        const unused = sketches.find(item => !sections.includes(item));
        return <>{sections.map((section, position) => <div className="feature-row" key={position}>
          <Choice label={`截面 ${position + 1}`} value={section} options={sketches.filter(item => item === section || !sections.includes(item))}
            update={value => change("sections", sections.map((item, index) => index === position ? value : item))} />
          <button type="button" disabled={sections.length <= 2} onClick={() => change("sections", sections.filter((_, i) => i !== position))}>移除</button>
        </div>)}
        <button type="button" disabled={!unused || sections.length === 12} onClick={() => change("sections", [...sections, unused])}>添加截面</button>
        {check("ruled", "直纹放样")}</>;
      }
      case "sweep": {
        const points = feature.path as Vector[];
        return <>{pick("sketch", "截面草图", sketches)}
          {points.map((point, position) => <fieldset key={position}>
            <legend>路径点 {position + 1}</legend>
            {vector("坐标", point, value => change("path", points.map((item, index) => index === position ? value : item)))}
            <button type="button" disabled={points.length <= 2} onClick={() => change("path", points.filter((_, i) => i !== position))}>移除路径点</button>
          </fieldset>)}
          <button type="button" disabled={points.length === 64} onClick={() => change("path", [...points, [0, 0, 0]])}>添加路径点</button></>;
      }
      case "holes": {
        const holeCenters = feature.centers as HoleCenter[];
        const support = feature.support as PlaneSupport | undefined;
        const seat = feature.seat as HoleSeat | undefined;
        const thread = feature.thread as MetricThread | undefined;
        return <>{pick("body", "目标实体", operands)}{dimension("diameter", "孔径 mm", 6)}
          {support ? <p>基准面 · {supportLabel(support)}</p> : pick("plane", "孔平面", planes, "XY")}
          {pickDatum("孔基准平面", support)}
          {dimension("offset", "孔平面偏移 mm")}
          <label className="feature-check"><input type="checkbox" checked={feature.depth != null}
            onChange={event => change("depth", event.target.checked ? 3 : null)} />盲孔</label>
          {feature.depth != null && dimension("depth", "孔深 mm", 3)}
          <label className="feature-check"><input type="checkbox" checked={!!thread}
            onChange={event => change("thread", event.target.checked ? { nominal_diameter: 8, pitch: 1.25,
              depth: feature.depth ?? 6 } : undefined)} />公制内螺纹</label>
          {thread && <fieldset><legend>螺纹规格</legend>
            {qty("公称直径 mm", thread.nominal_diameter, nominal_diameter => change("thread", { ...thread, nominal_diameter }))}
            {qty("螺距 mm", thread.pitch, pitch => change("thread", { ...thread, pitch }))}
            {qty("有效螺纹深 mm", thread.depth, depth => change("thread", { ...thread, depth }))}
            <label className="feature-check"><input type="checkbox" checked={!!thread.left_hand}
              onChange={event => change("thread", { ...thread, left_hand: event.target.checked })} />左旋</label>
          </fieldset>}
          <label>孔口形式<select aria-label="孔口形式" value={seat?.kind ?? "plain"} onChange={event => {
            const kind = event.target.value;
            if (kind === "counterbore") change("seat", { kind, diameter: 10, depth: 2 });
            else if (kind === "countersink") change("seat", { kind, diameter: 10, angle: 90 });
            else change("seat", undefined);
          }}><option value="plain">普通孔口</option><option value="counterbore">圆柱沉孔</option><option value="countersink">锥形沉头孔</option></select></label>
          {seat && qty("沉孔直径 mm", seat.diameter, diameter => change("seat", { ...seat, diameter }))}
          {seat?.kind === "counterbore" && qty("沉孔深度 mm", seat.depth, depth => change("seat", { ...seat, depth }))}
          {seat?.kind === "countersink" && qty("沉头夹角 °", seat.angle, angle => change("seat", { ...seat, angle }))}
          {holeCenters.map((point, position) => <fieldset key={Array.isArray(point) ? position : point.id}>
            <legend>孔中心 {position + 1}{Array.isArray(point) ? "" : " · " + point.id}</legend>
            {vector("中心", Array.isArray(point) ? point : point.point, value => change("centers", holeCenters.map((item, index) =>
              index === position ? Array.isArray(item) ? value : { ...item, point: value } : item)))}
            <button type="button" disabled={holeCenters.length <= 1} onClick={() => change("centers", holeCenters.filter((_, i) => i !== position))}>移除孔中心</button>
          </fieldset>)}
          <button type="button" onClick={() => change("centers", [...holeCenters, [0, 0]])}>添加孔中心</button></>;
      }
      case "boolean": return <>{pick("base", "基础实体", operands)}{pick("tool", "工具实体", operands)}
        <label>布尔操作<select aria-label="布尔操作" value={String(feature.operation)} onChange={event => change("operation", event.target.value)}>
          <option value="union">合并</option><option value="cut">切除</option><option value="intersect">相交</option>
        </select></label></>;
      case "transform": return <>{pick("source", "源实体", operands)}{pickAxis("旋转轴")}
        {dimension("angle", "旋转角 °")}{vector("平移", (feature.translation as Vector | undefined) ?? [0, 0, 0], value => change("translation", value))}</>;
      case "mirror": {
        const support = feature.support as PlaneSupport | undefined;
        return <>{pick("source", "源实体", operands)}{support ? <p>{supportLabel(support)}</p> : pick("plane", "镜像平面", planes, "YZ")}
          {pickDatum("镜像基准", support)}
          {dimension("offset", "镜像平面偏移 mm")}{check("keep_original", "保留源实体", true)}</>;
      }
      case "fillet":
      case "chamfer": {
        const stations = (feature.stations ?? []) as FilletStation[];
        return <>
        <Choice label="目标实体" options={operands} value={String(feature.body)} update={body => setFeature({
          ...feature, body, edge_ref: undefined, parallel_to: feature.parallel_to ?? "Z", end_radius: undefined, stations: undefined,
        })} />
        {feature.edge_ref ? <div className="feature-row"><span>已绑定选中的几何边</span><button type="button" onClick={() =>
          setFeature({ ...feature, edge_ref: undefined, parallel_to: "Z", end_radius: undefined, stations: undefined })}>改用方向边组</button></div> : <>
          {pick("parallel_to", "边组平行轴", axes)}
          {edge?.source === feature.body && <button type="button" onClick={() => setFeature({
            ...feature, edge_ref: edge, parallel_to: undefined,
          })}>使用选中的几何边</button>}
        </>}
        {dimension("size", feature.kind === "fillet" ? "圆角半径 mm" : "倒角宽度 mm", 1)}
        {feature.kind === "fillet" && !!feature.edge_ref && <label className="feature-check"><input type="checkbox"
          checked={feature.end_radius != null} onChange={event => setFeature({ ...feature,
            end_radius: event.target.checked ? feature.size : undefined, stations: undefined })} />变半径圆角</label>}
        {feature.end_radius != null && <>
          {dimension("end_radius", "终点半径 mm")}
          {stations.map((point, i) => <fieldset key={i}><legend>半径控制点 {i + 1}</legend>
            <Numeric label={`沿边位置 ${i + 1}（0–1）`} value={point.at}
              update={at => change("stations", stations.map((s, j) => j === i ? { ...s, at } : s))} />
            {qty(`控制半径 ${i + 1} mm`, point.radius,
              radius => change("stations", stations.map((s, j) => j === i ? { ...s, radius } : s)))}
            <button type="button" onClick={() => change("stations", stations.filter((_, j) => i !== j))}>移除控制点</button>
          </fieldset>)}
          <button type="button" disabled={stations.length >= 16} onClick={() => change("stations",
            [...stations, { at: ((stations.at(-1)?.at ?? 0) + 1) / 2, radius: feature.size }])}>添加半径控制点</button>
        </>}</>;
      }
      case "shell": return <>{pick("body", "目标实体", operands)}{pick("opening", "敞开方向", sides, "+Z")}
        {dimension("thickness", "壁厚 mm", 1)}</>;
      case "draft": {
        const faces = feature.faces as PlanarFaceReference[];
        const support = feature.support as PlaneSupport | undefined;
        return <><Choice label="目标实体" options={operands} value={String(feature.body)} update={body => setFeature({
          ...feature, body, faces: [{ source: body, side: "+X" }],
        })} />
          <fieldset><legend>拔模面</legend>{sides.map(side => <label key={side} className="feature-check">
            <input type="checkbox" aria-label={"拔模面 " + side} checked={faces.some(item => item.side === side)}
              onChange={event => change("faces", event.target.checked ? [...faces, { source: feature.body, side }]
                : faces.filter(item => item.side !== side))} />{side}</label>)}
            {faces.filter(item => !item.side).map((item, index) => <button type="button" key={index}
              onClick={() => change("faces", faces.filter(value => value !== item))}>移除 {faceLabel(item)}</button>)}
            {face?.source === feature.body && <button type="button"
              disabled={faces.some(item => JSON.stringify(item) === JSON.stringify(face))}
              onClick={() => change("faces", [...faces, face])}>加入选中面</button>}
          </fieldset>
          {support ? <p>{supportLabel(support)}</p> : pick("plane", "全局中性平面", planes, "XY")}
          {pickDatum("拔模中性基准", support)}
          {dimension("offset", "中性面偏移 mm")}{dimension("angle", "拔模角 °", 5)}</>;
      }
      case "rectangular_pattern": {
        const directions = feature.directions as PatternDirection[];
        const patch = (position: number, input: Partial<PatternDirection>) => change("directions",
          directions.map((item, index) => index === position ? { ...item, ...input } : item));
        return <>{pick("source", "源实体", operands)}
          {directions.map((direction, position) => <fieldset key={position}>
            <legend>方向 {position + 1}</legend>
            <div className="feature-grid">
              <Choice label="阵列轴" value={direction.axis} options={axes} update={axis => patch(position, { axis })} />
              <Numeric label="实例数" value={direction.count} integer update={count => patch(position, { count })} />
              {qty("间距 mm", direction.spacing, spacing => patch(position, { spacing }))}
            </div>
            {position === 1 && <button type="button" onClick={() => change("directions", directions.slice(0, 1))}>移除第二方向</button>}
          </fieldset>)}
          {directions.length === 1 && <button type="button" onClick={() => change("directions", [...directions,
            { axis: axes.find(axis => axis !== directions[0].axis), count: 2, spacing: 100 }])}>添加第二方向</button>}
          {check("merge", "合并相交实体")}</>;
      }
      case "circular_pattern": return <>{pick("source", "源实体", operands)}{pickAxis("阵列轴")}
        {typeof feature.axis !== "object" && vector("轴起点", (feature.origin as Vector | undefined) ?? [0, 0, 0], value => change("origin", value))}
        {positiveCount("count", "实例数", 4)}{dimension("angle", "总角度 °", 360)}{check("merge", "合并相交实体")}</>;
      case "sheet_emboss": return <>{pick("body", "压凸基板", trayBodies)}
        {vector("压凸中心", feature.center as Dimension[], value => change("center", value))}
        {dimension("radius", "压凸外半径 mm", 10)}{dimension("height", "压凸高度 mm", 2)}
        <label className="feature-check"><input type="checkbox" checked={feature.radius_y != null}
          onChange={event => change("radius_y", event.target.checked ? 8 : undefined)} />使用椭圆压凸</label>
        {feature.radius_y != null && dimension("radius_y", "压凸 Y 向外半径 mm", 8)}
      </>;
      case "structural_frame": {
        const welds = (feature.welds ?? []) as FrameWeld[];
        const source = prior.find(item => item.id === feature.skeleton);
        const corners = ((source?.points ?? []) as Vector[]).map((_, i) => i)
          .filter((i, _, values) => source?.closed || (i > 0 && i < values.length-1));
        const remaining = corners.filter(i => !welds.some(weld => weld.vertex === i));
        const update = (index: number, patch: Partial<FrameWeld>) =>
          change("welds", welds.map((weld, i) => index === i ? { ...weld, ...patch } : weld));
        return <>{pick("skeleton", "型材骨架", skeletons(prior).map(item => item.id))}
          {dimension("width", "截面宽 mm", 10)}{dimension("height", "截面高 mm", 8)}{dimension("wall", "管壁厚 mm", 1)}
          <label>型材材料<input value={String(feature.material ?? "Steel")} required onChange={event => change("material", event.target.value)} /></label>
          {((feature.normal ?? [0,0,1]) as number[]).map((value, axis, normal) => <Numeric key={axis} label={"截面高度方向 " + axes[axis]} value={value}
            update={next => change("normal", normal.map((old, i) => i === axis ? next : old))} />)}
          {welds.map((weld, i) => <fieldset key={weld.id}><legend>{weld.id} · 角焊缝</legend>
            <label>骨架顶点<select aria-label={weld.id + " 骨架顶点"} value={weld.vertex} onChange={event => update(i, { vertex: Number(event.target.value) })}>
              {corners.filter(n => n === weld.vertex || remaining.includes(n)).map(n => <option value={n} key={n}>顶点 {n + 1}</option>)}</select></label>
            {qty(weld.id + " 焊脚 mm", weld.leg, leg => update(i, { leg }))}
            {qty(weld.id + " 焊长 mm", weld.length, length => update(i, { length }))}
            <button type="button" onClick={() => change("welds", welds.filter((_, j) => j !== i))}>移除 {weld.id}</button>
          </fieldset>)}
          <button type="button" disabled={!remaining.length} onClick={() => {
            let serial = 1;
            while (welds.some(weld => weld.id === "weld" + serial)) serial++;
            change("welds", [...welds, { id: "weld" + serial, vertex: remaining[0], leg: 3, length: 6 }]);
          }}>添加角焊缝</button></>;
      }
      case "mold_tooling": {
        const equipment = feature.equipment as MoldEquipment | undefined;
        const opening = (feature.opening_direction ?? axes.map(axis=>axis===(feature.axis ?? "Z") ? 1 : 0)) as Point3;
        const bounds = !existing && document.outputs.length===1 && document.outputs[0]===feature.body && measurements?.minimum ?
          toolingBounds(measurements.minimum, measurements.size, Number(feature.stock_margin), opening) :
          measurements?.molds?.[feature.id]?.equipment?.stock_bounds_mm;
        const pulls = (feature.side_pulls ?? []) as SidePull[];
        const surfaces = prior.filter(item => [...sheetSurfaceKinds, "step_import", "iges_import"].includes(item.kind)).map(item => item.id);
        const sideOptions = sides.filter(side => feature.opening_direction || side[1] !== (feature.axis ?? "Z"));
        const updatePull = (index: number, patch: Partial<SidePull>) => change("side_pulls", pulls.map((item, i) =>
          i === index ? { ...item, ...patch } : item));
        const directionFields = (label: string, values: [number, number, number], update: (values: [number, number, number]) => void) =>
          <div className="feature-grid">{values.map((value, index) => <label key={index}>{label} {axes[index]}
            <input type="number" step="any" required value={value} onChange={event => {
              const next: [number, number, number] = [...values];
              next[index] = event.target.valueAsNumber || 0;
              update(next);
            }} />
          </label>)}</div>;
        return <>
        {pick("body", "待制模零件", operands)}
        <label className="feature-check"><input type="checkbox" checked={!!feature.opening_direction}
          onChange={event => change("opening_direction", event.target.checked ? [0, 0, 1] : undefined)} />使用斜向开模</label>
        {feature.opening_direction ? directionFields("开模向量", feature.opening_direction as [number, number, number],
          value => change("opening_direction", value)) : <label>开模轴<select aria-label="开模轴" value={String(feature.axis ?? "Z")} onChange={event => change("axis", event.target.value)}>
          {axes.map(axis => <option key={axis}>{axis}</option>)}
        </select></label>}
        {!!surfaces.length && <label>分型几何<select aria-label="分型几何" value={String(feature.parting_surface ?? "")}
          onChange={event => change("parting_surface", event.target.value || undefined)}>
          <option value="">坐标平面</option>{choices(surfaces)}</select></label>}
        {!feature.parting_surface && dimension("parting_offset", "分型面坐标 mm", 0)}
        {dimension("stock_margin", "模具毛坯余量 mm", 4)}
        {dimension("opening_mm", "开模行程 mm", 12)}
        {positiveCount("opening_samples", "开模样点数", 5)}
        <MoldEquipmentEditor equipment={equipment} bounds={bounds} change={value=>{
          change("equipment",value);
          if(!value) change("equipment_member",undefined);
        }}/>
        <label>最小拔模角 °<input aria-label="最小拔模角 °" type="number" min={0} max={45} step="any" required
          value={Number(feature.minimum_draft_deg ?? 1)} onChange={event => change("minimum_draft_deg", event.target.valueAsNumber || 0)} /></label>
        <label>输出模具<select aria-label="输出模具" value={String(feature.output ?? "both")} onChange={event => change("output", event.target.value)}>
          <option value="both">{equipment ? "完整模架" : "凸模与凹模"}</option><option value="core">仅凸模</option><option value="cavity">仅凹模</option>
          {!!pulls.length && <option value="inserts">仅侧抽芯</option>}
        </select></label>
        {equipment && <label>单独导出模架件<select value={String(feature.equipment_member ?? "")} onChange={event=>change("equipment_member",event.target.value || undefined)}>
          <option value="">按输出模具设置</option>{choices(["core","cavity","top_clamp","lower_clamp","left_rail","right_rail","retainer",
            ...[1,2,3,4].map(i=>"guide_"+i),...equipment.ejectors.map(pin=>"pin_"+pin.id),...pulls.map(pull=>"slide_"+pull.id)])}</select></label>}
        {pulls.map((item, index) => {
          const label = `侧抽芯 ${index + 1}`;
          return <fieldset key={item.id}><legend>{label}</legend>
            <label>{item.direction ? "毛坯出口侧" : "退出方向"}<select aria-label={label + " 退出方向"} value={item.side}
              onChange={event => updatePull(index, { side: event.target.value })}>
              {[...new Set([item.side, ...sideOptions])].map(side => <option key={side}>{side}</option>)}
            </select></label>
            <label className="feature-check"><input type="checkbox" checked={!!item.direction} onChange={event =>
              updatePull(index, { direction: event.target.checked
                ? axes.map(axis => axis === item.side[1] ? (item.side[0] === "+" ? 1 : -1) : 0) as [number, number, number]
                : undefined })} />{label} 设置斜退向量</label>
            {item.direction && directionFields(label + " 斜退向量", item.direction, direction => updatePull(index, { direction }))}
            {vector(label + " 选区起点", item.origin, values => updatePull(index, { origin: values as Vector }))}
            {vector(label + " 选区尺寸", item.size, values => updatePull(index, { size: values as Vector }))}
            {qty(label + " 退出行程 mm", item.stroke_mm, stroke_mm => updatePull(index, { stroke_mm }))}
            <button type="button" onClick={() => {
              change("side_pulls", pulls.filter((_, i) => i !== index));
              change("opening_sequence", ((feature.opening_sequence ?? []) as Stage[]).flatMap(({ co_moves, ...stage }) => {
                const [first, ...remaining] = [stage, ...(co_moves ?? [])].filter(move => move.component !== item.id);
                return first ? [{ ...first, co_moves: remaining }] : [];
              }));
              change("opening_interlocks", ((feature.opening_interlocks ?? []) as { component: string; requires: string }[])
                .filter(rule => rule.component !== item.id && rule.requires !== item.id));
              if (pulls.length === 1 && feature.output === "inserts") change("output", "both");
            }}>移除{label}</button>
          </fieldset>;
        })}
        <button type="button" disabled={pulls.length >= 6} onClick={() => {
          let index = 1;
          while (pulls.some(item => item.id === `slide${index}`)) index += 1;
          change("side_pulls", [...pulls, { id: `slide${index}`, side: sideOptions[0], origin: [0, -5, 0], size: [30, 10, 10], stroke_mm: 15 }]);
        }}>添加侧抽芯</button>
        <MoldOpeningEditor feature={feature} components={[...pulls.map(item => ({ id: item.id, stroke: item.stroke_mm })),
          { id: "halves", stroke: (feature.opening_mm ?? 12) as Dimension }]} change={change} quantity={qty} />
      </>;
      }
      case "sheet_tray": {
        const flanges = feature.flanges as Flange[];
        const joints = (feature.corner_joints ?? []) as CornerJoint[];
        const material = feature.process as FormingMaterial | undefined;
        const remaining = (Object.keys(flangeSides) as FlangeSide[]).filter(side => !flanges.some(item => item.side === side));
        const eligibleCorners = (Object.keys(trayCorners) as TrayCorner[]).filter(corner =>
          trayCorners[corner].sides.every(side => flanges.some(item => item.side === side)));
        const unused = eligibleCorners.filter(corner => !joints.some(joint => joint.corner === corner));
        const update = (index: number, patch: Partial<Flange>) => change("flanges", flanges.map((item, row) =>
          row === index ? { ...item, ...patch } : item));
        return <>
          {dimension("length", "基板长度 mm", 60)}{dimension("width", "基板宽度 mm", 40)}
          {dimension("thickness", "板厚 mm", 2)}{dimension("k_factor", "K 因子", 0.4)}
          {flanges.map((item, index) => <fieldset key={item.id}>
            <legend>法兰 {index + 1}</legend>
            <label>折弯基板边<select aria-label={`法兰 ${index + 1} 基板边`} value={item.side}
              onChange={event => update(index, { side: event.target.value as FlangeSide })}>
              {[item.side, ...remaining].map(side => <option key={side} value={side}>{flangeSides[side]}</option>)}
            </select></label>
            {qty(`法兰 ${index + 1} 直段 mm`, item.length, length => update(index, { length }))}
            {qty(`法兰 ${index + 1} 起端避让 mm`, item.start_setback, start_setback => update(index, { start_setback }))}
            {qty(`法兰 ${index + 1} 末端避让 mm`, item.end_setback, end_setback => update(index, { end_setback }))}
            {qty(`法兰 ${index + 1} 内弯半径 mm`, item.bend.radius, radius => update(index, { bend: { ...item.bend, radius } }))}
            {qty(`法兰 ${index + 1} 折弯角 °`, item.bend.angle, angle => update(index, { bend: { ...item.bend, angle } }))}
            <button type="button" disabled={flanges.length < 2} onClick={() => change("flanges", flanges.filter((_, row) => index !== row))}>移除此法兰</button>
          </fieldset>)}
          <button type="button" disabled={!remaining.length} onClick={() => change("flanges", [...flanges, flange(remaining[0])])}>添加侧边法兰</button>
          {joints.map((joint, index) => {
            const name = "角接 " + (index + 1);
            const patch = (value: Partial<CornerJoint>) => change("corner_joints", joints.map((item, i) => i === index ? { ...item, ...value } : item));
            return <fieldset key={joint.id}><legend>{name}</legend>
              <label>基板角<select aria-label={name + " 基板角"} value={joint.corner}
                onChange={event => patch({ corner: event.target.value as TrayCorner })}>
                {[joint.corner, ...unused].map(value => <option value={value} key={value}>{trayCorners[value].label}</option>)}
              </select></label>
              {qty(name + " 双侧避让 mm", joint.setback, setback => patch({ setback }))}
              {qty(name + " 要求最小间隙 mm", joint.minimum_clearance, minimum_clearance => patch({ minimum_clearance }))}
              <button type="button" onClick={() => change("corner_joints", joints.filter((_, i) => i !== index))}>移除{name}</button>
            </fieldset>;
          })}
          <button type="button" disabled={!unused.length} onClick={() => {
            let index = 1;
            while (joints.some(item => item.id === "corner" + index)) index += 1;
            change("corner_joints", [...joints, { id: "corner" + index, corner: unused[0], setback: 3, minimum_clearance: 4 }]);
          }}>添加角接</button>
          <label className="feature-check"><input type="checkbox" checked={!!material} onChange={event => change("process", event.target.checked
            ? { name: "钢板", modulus_mpa: 210000, yield_mpa: 250, rolling_direction: "X", parallel_strain_limit: 0.18, transverse_strain_limit: 0.3 }
            : undefined)} />评估折弯开裂和回弹</label>
          {material && <fieldset><legend>板材与轧制方向</legend>
            <label>板材名称<input aria-label="板材名称" value={material.name} maxLength={80} required
              onChange={event => change("process", { ...material, name: event.target.value })} /></label>
            <label>轧制方向<select aria-label="轧制方向" value={material.rolling_direction}
              onChange={event => change("process", { ...material, rolling_direction: event.target.value })}>
              <option value="X">基板 X</option><option value="Y">基板 Y</option>
            </select></label>
            {([["modulus_mpa", "板材弹性模量 MPa", 0.01, 1000000], ["yield_mpa", "板材屈服强度 MPa", 0.001, 100000],
              ["parallel_strain_limit", "顺轧方向应变限值", 0.000001, 1], ["transverse_strain_limit", "横轧方向应变限值", 0.000001, 1]] as const)
              .map(([key, label, min, max]) => <label key={key}>{label}
                <input aria-label={label} type="number" min={min} max={max} step="any" required value={material[key]}
                  onChange={event => change("process", { ...material, [key]: event.target.valueAsNumber || 0 })} /></label>)}
          </fieldset>}
        </>;
      }
      case "subdivision_cage": return <SubdivisionEditor feature={feature} change={change}/>;
      case "branched_cage": return <BranchedCageEditor feature={feature} initialEdge={cageEdge}
        pending={editingTopology} extrude={async (quad,distance,port) => {
          setEditingTopology(true);
          try { setFeature(await extrudeCage(feature,quad,distance,port)); }
          finally { setEditingTopology(false); }
        }}
        patch={fields=>setFeature(previous=>({...previous,...fields}))}/>;
      case "scan_freeform":
      case "scan_cylinder": return <ScanCylinderEditor feature={feature} report={scanReport}
        sources={prior.filter(item=>item.kind === "xyz_import")} change={change}/>;
      case "recognized_sheet": {
        const opened = (feature.open_bends ?? []) as string[];
        const report = feature.source === existing?.source ? recognized : undefined;
        return <>{pick("source", "导入的折弯实体", prior.filter(item => item.kind === "step_import").map(item => item.id))}
          {dimension("k_factor", "K 因子", 0.4)}
          {report ? <><p>已识别 {report.panels.length} 个板段 · 板厚 {report.thickness_mm.toFixed(3)} mm</p>
            {report.panels.filter(panel => panel.bend).map(panel => <label className="feature-check" key={panel.id}>
              <input type="checkbox" checked={opened.includes(panel.id)} onChange={event => change("open_bends",
                event.target.checked ? [...opened, panel.id] : opened.filter(id => id !== panel.id))} />
              展开折弯 {panel.id}</label>)}
            {sheetHoles(report.panels.map(panel => panel.id))}</> :
            <p>应用并预览识别结果，再编辑此特征可选择局部展开的折弯和加工板段。</p>}
        </>;
      }
      case "circular_flange": return <CircularFlangeEditor feature={feature} bodies={allBodies} picked={edge} update={setFeature} quantity={qty} renderPicker={renderRimPicker}/>;
      case "conical_hopper": return <HopperEditor renderPicker={renderRimPicker} feature={feature} prior={prior} picked={edge} update={setFeature} quantity={qty}/>;
      case "rolled_wall": return <RolledWallEditor feature={feature} prior={prior} picked={edge} update={setFeature} quantity={qty}/>;
      case "sheet_metal": {
        const panels = feature.panels as SheetPanel[];
        const holes = (feature.holes as SheetHole[] | undefined) ?? [];
        const cuts = (feature.cuts as SheetCut[] | undefined) ?? [];
        const rows = (feature.allowance_table as AllowanceRow[] | undefined) ?? [];
        const updatePanel = (id: string, patch: Partial<SheetPanel>) => change("panels", panels.map(panel => panel.id === id ? { ...panel, ...patch } : panel));
        const last = panels.at(-1)!;
        return <>{dimension("width", "板宽 mm", 40)}{dimension("thickness", "板厚 mm", 2)}
          {!rows.length && dimension("k_factor", "K 因子", 0.4)}
          {panels.map(panel => <fieldset key={panel.id}>
            <legend>板段 {panel.id}</legend>
            <div className="feature-grid">
              {qty("切点间长度 mm", panel.length, length => updatePanel(panel.id, { length }))}
              {panel.bend && <>
                {qty("折弯内半径 mm", panel.bend.radius, radius => updatePanel(panel.id, { bend: { ...panel.bend!, radius } }))}
                {qty("折弯角 °", panel.bend.angle, angle => updatePanel(panel.id, { bend: { ...panel.bend!, angle } }))}
              </>}
            </div>
          </fieldset>)}
          <button type="button" disabled={panels.length >= 12 || cuts.some(cut => cut.kind === "corner_relief" && cut.end === "end")}
            onClick={() => {
            let index = 1;
            while (panels.some(panel => panel.id === `panel${index}`)) index += 1;
            change("panels", [...panels.slice(0, -1), { ...last, bend: { angle: 90, radius: 3 } }, { id: `panel${index}`, length: 25 }]);
          }}>添加折弯和板段</button>
          <button type="button" disabled={panels.length < 2 || holes.some(hole => hole.panel === last.id) ||
            cuts.some(cut => cut.panel === last.id || (cut.kind === "bend_relief" && cut.panel === panels.at(-2)?.id))} onClick={() => {
            change("panels", panels.slice(0, -1).map((panel, index) => index === panels.length - 2 ? { ...panel, bend: null } : panel));
          }}>移除最后板段</button>
          {sheetHoles(panels.map(panel => panel.id))}
          <SheetMetalDetails panels={panels} thickness={(feature.thickness as Dimension | undefined) ?? 2} cuts={cuts} rows={rows}
            changeCuts={next => change("cuts", next)} changeRows={next => change("allowance_table", next)} quantity={qty} />
        </>;
      }
    }
  }

  return <section className="feature-editor" aria-label="实体特征编辑器">
    <header className="section-head"><h2>{existing ? "编辑 " + existing.id : "添加实体特征"}</h2>
      <button onClick={cancel}>关闭特征编辑器</button></header>
    <form onSubmit={submit}>
      {existing ? <p>{kinds[feature.kind]}</p> : <label>特征类型<select aria-label="特征类型" value={feature.kind} disabled={editingTopology}
        onChange={event => setFeature(make(event.target.value as Kind))}>
        {available.map(kind => <option key={kind} value={kind}>{kinds[kind]}</option>)}
      </select></label>}
      <div className="feature-fields">{fields()}</div>
      <button className="primary" type="submit" disabled={editingTopology || (feature.kind === "boolean" && feature.base === feature.tool)}>应用特征</button>
    </form>
  </section>;
}
