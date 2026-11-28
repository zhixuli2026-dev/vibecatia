import { useState } from "react";
import type { FormEvent } from "react";
import type { EdgeReference, Feature, HoleCenter, PlanarFaceReference, Point3, PortConnector, Publication, PublishedFrame } from "./api";
import { faceLabel, isDatum } from "./model";
import { nextId } from "./SketchEntities";

const labels = { plane: "平面", axis: "轴线", point: "点", datum: "原生基准", circular_edge: "圆边中心或轴线",
  feature_hole: "参数化孔位" };
const axes = ["X", "Y", "Z"] as const;
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });

function ConnectorEditor({ initial, apply, close, disabled }: {
  initial?: PortConnector; apply: (connector?: PortConnector) => void; close: () => void; disabled: boolean;
}) {
  const [kind, setKind] = useState<PortConnector["kind"]>(initial?.kind ?? "pipe");
  const [standard, setStandard] = useState(initial?.standard ?? "");
  const [nominal, setNominal] = useState(initial?.kind === "pipe" ? initial.nominal_mm : 10);
  const [pinsText, setPins] = useState(initial?.kind === "electrical" ? initial.pins.join(", ") : "");
  const pins = pinsText.split(/[,，]/).map(value => value.trim()).filter(Boolean);
  const ready = !!standard.trim() && (kind === "pipe" ? nominal > 0 && nominal <= 10000
    : pins.length > 0 && pins.length <= 64 && pins.length === new Set(pins).size && pins.every(pin => pin.length <= 40));
  return <fieldset className="feature-fields" disabled={disabled}>
    <legend>发布轴接头</legend>
    <label>接头类型<select aria-label="接头类型" value={kind} onChange={event => setKind(event.target.value as PortConnector["kind"])}>
      <option value="pipe">管路</option><option value="electrical">电气</option>
    </select></label>
    <label>接头标准<input aria-label="接头标准" value={standard} maxLength={64} onChange={event => setStandard(event.target.value)} /></label>
    {kind === "pipe" ? <label>公称尺寸 mm<input aria-label="接头公称尺寸 mm" type="number" min={0.001} max={10000} step="any"
      value={nominal} onChange={event => setNominal(event.target.valueAsNumber || 0)} /></label> :
      <label>针脚列表<input aria-label="接头针脚" placeholder="用逗号分隔针脚" value={pinsText} onChange={event => setPins(event.target.value)} /></label>}
    <div className="history-actions">
      <button type="button" disabled={!ready} onClick={() => apply(kind === "pipe"
        ? { kind, standard: standard.trim(), nominal_mm: nominal } : { kind, standard: standard.trim(), pins })}>应用接头规格</button>
      {initial && <button type="button" onClick={() => apply()}>移除接头规格</button>}
      <button type="button" onClick={close}>关闭接头规格</button>
    </div>
  </fieldset>;
}

export function Publications({ values, frames, face, edge, features, disabled, update }: {
  values: Record<string, Publication>; frames?: Record<string, PublishedFrame>; face?: PlanarFaceReference; edge?: EdgeReference;
  features: Feature[];
  disabled: boolean; update: (publications: Record<string, Publication>, feature?: Feature) => void;
}) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Publication["kind"]>("plane");
  const [coordinates, setCoordinates] = useState<Point3>([0, 0, 0]);
  const [axis, setAxis] = useState<typeof axes[number]>("Z");
  const [datum, setDatum] = useState("");
  const [hole, setHole] = useState("");
  const [holePosition, setHolePosition] = useState(0);
  const [edgeComponent, setEdgeComponent] = useState<"point" | "axis">("point");
  const [component, setComponent] = useState<NonNullable<Extract<Publication, { kind: "datum" }>["component"]>>("XY");
  const [error, setError] = useState("");
  const [editingConnector, setEditingConnector] = useState("");
  const validName = /^[\p{L}\p{N}_. -]{1,64}$/u;
  const count = Object.keys(values).length;
  const available = features.filter(isDatum);
  const source = available.find(item => item.id === datum) ?? available[0];
  const holes = features.filter(feature => feature.kind === "holes");
  const drilling = holes.find(feature => feature.id === hole) ?? holes[0];
  const positions = (drilling?.centers as HoleCenter[] | undefined) ?? [];
  const index = positions[holePosition] ? holePosition : 0;
  const circular = edge && "rim" in edge ? edge : undefined;
  const missing = (kind === "plane" && !face) || (kind === "datum" && !source) || (kind === "circular_edge" && !circular) ||
    (kind === "feature_hole" && !positions.length);

  function save(event: FormEvent) {
    event.preventDefault();
    const title = name.trim();
    if (!validName.test(title)) {
      setError("名称须为 1–64 个字符，可以使用汉字、字母、数字、点、横线和下划线。");
      return;
    }
    if (missing) return;
    if (count >= 64 && !Object.hasOwn(values, title)) return;
    if (kind === "feature_hole" && drilling) {
      const selected = positions[index];
      const center = Array.isArray(selected) ? nextId(positions.flatMap(item => Array.isArray(item) ? [] : [item.id]), "hole") : selected.id;
      const feature = Array.isArray(selected) ? { ...drilling,
        centers: positions.map((item, position) => position === index ? { id: center, point: selected } : item) } : undefined;
      update({ ...values, [title]: { kind, source: drilling.id, center, component: edgeComponent } }, feature);
      setName(""); setError("");
      return;
    }
    const previous = values[title];
    const entry: Publication = kind === "plane" && face ? { kind, reference: face } :
      kind === "axis" ? { kind, origin: coordinates, direction: axis, connector: previous?.kind === "axis" ? previous.connector : undefined } :
      kind === "datum" && source ? { kind, source: source.id, component: source.kind === "coordinate_system" ? component : null } :
      kind === "circular_edge" && circular ? { kind, component: edgeComponent, reference: circular } :
      { kind: "point", position: coordinates };
    update({ ...values, [title]: entry });
    setName(""); setError("");
  }

  return <details className="inspection-card">
    <summary>发布几何</summary>
    {Object.entries(values).map(([key, item]) => <div key={key}><div className="feature-row">
      <span>{key} · {labels[item.kind]}{frames?.[key] ? " · " + frames[key].origin.map(value => number.format(value)).join(" / ") + " mm" : ""}
        {item.kind === "axis" && item.connector && " · " + item.connector.standard}</span>
      {item.kind === "axis" && <button type="button" disabled={disabled} onClick={() => setEditingConnector(key)}>配置接头 {key}</button>}
      <button type="button" disabled={disabled} onClick={() => {
        const next = { ...values }; delete next[key]; update(next);
      }} aria-label={"移除发布 " + key}>移除</button>
    </div>
    {item.kind === "axis" && editingConnector === key && <ConnectorEditor initial={item.connector} disabled={disabled}
      apply={connector => { update({ ...values, [key]: { ...item, connector } }); setEditingConnector(""); }}
      close={() => setEditingConnector("")} />}
    </div>)}
    <form className="inspection-form" onSubmit={save}>
      <fieldset disabled={disabled}>
        <label>发布名称<input aria-label="发布名称" value={name} maxLength={64} required
          onChange={event => { setName(event.target.value); setError(""); }} /></label>
        <label>几何类型<select aria-label="几何类型" value={kind} onChange={event => setKind(event.target.value as Publication["kind"])}>
          {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        {kind === "plane" ? <p>{face ? face.source + " · " + faceLabel(face) : "从已保存零件拾取一个平面。"}</p> :
          kind === "circular_edge" || kind === "feature_hole" ? <>
            {kind === "circular_edge" ? <p>{circular ? circular.source + " · 完整圆边" : "从已保存零件拾取平面上的完整圆边。"}</p> : <>
              <label>源孔特征<select aria-label="源孔特征" value={drilling?.id ?? ""} onChange={event => {
                setHole(event.target.value); setHolePosition(0);
              }}>
                {!drilling && <option value="">先添加孔特征</option>}
                {holes.map(feature => <option key={feature.id}>{feature.id}</option>)}
              </select></label>
              {positions.length > 0 && <label>孔位<select aria-label="发布孔位" value={index}
                onChange={event => setHolePosition(Number(event.target.value))}>
                {positions.map((item, position) => <option key={position} value={position}>
                  孔 {position + 1}{Array.isArray(item) ? "" : " · " + item.id}
                </option>)}
              </select></label>}
            </>}
            <label>发布分量<select aria-label={kind === "circular_edge" ? "发布圆边分量" : "发布孔位分量"} value={edgeComponent}
              onChange={event => setEdgeComponent(event.target.value as typeof edgeComponent)}>
              <option value="point">圆心</option><option value="axis">轴线</option>
            </select></label></> :
          kind === "datum" ? <><label>发布基准<select aria-label="发布基准" value={source?.id ?? ""} onChange={event => setDatum(event.target.value)}>
            {!source && <option value="">先建立原生基准</option>}
            {available.map(item => <option key={item.id}>{item.id}</option>)}
          </select></label>
          {source?.kind === "coordinate_system" && <label>发布分量<select aria-label="发布分量" value={component}
            onChange={event => setComponent(event.target.value as typeof component)}>
            {["XY", "XZ", "YZ", "X", "Y", "Z", "origin"].map(value => <option key={value}>{value}</option>)}
          </select></label>}</> :
          axes.map((label, index) => <label key={label}>{label} 坐标 mm
            <input type="number" step="any" required aria-label={label + " 坐标 mm"} value={coordinates[index]}
              onChange={event => {
                const point: Point3 = [...coordinates]; point[index] = event.target.valueAsNumber || 0; setCoordinates(point);
              }} /></label>)}
        {kind === "axis" && <label>轴向<select aria-label="轴向" value={axis} onChange={event => setAxis(event.target.value as typeof axis)}>
          {axes.map(value => <option key={value}>{value}</option>)}</select></label>}
        <button disabled={!name.trim() || missing}>
          {Object.hasOwn(values, name.trim()) ? "更新发布几何" : "添加发布几何"}
        </button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
  </details>;
}
