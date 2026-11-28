import { useState } from "react";
import type { FormEvent } from "react";
import type { DatumPointReference, Dimension, Document, Feature, LayoutAnchor, LayoutView, LinkedDatum, PlanarFaceReference, PlaneSupport } from "./api";
import { DatumPlaneSelect } from "./DatumSelection";
import { QuantityField } from "./FeatureEditor";
import { datumKinds, kinds, nextFeatureId, supportLabel } from "./model";

type Vector = [Dimension, Dimension, Dimension];
type Point = Vector | DatumPointReference;
type Kind = typeof datumKinds[number];
const axes = ["X", "Y", "Z"];

function start(document: Document, kind: Kind): Feature {
  const common = { id: nextFeatureId(document, kind), kind };
  if (kind === "datum_point") return { ...common, position: [0, 0, 0] };
  if (kind === "datum_axis") return { ...common, start: [0, 0, 0], end: [0, 0, 10] };
  if (kind === "coordinate_system") return { ...common, origin: [0, 0, 0], x_direction: [1, 0, 0], z_direction: [0, 0, 1] };
  return { ...common, plane: "XY", offset: 0, tilt: 0, about: "X" };
}

export function DatumEditor({ document, existing, face, apply, cancel }: {
  document: Document; existing?: Feature; face?: PlanarFaceReference; apply: (feature: Feature) => void; cancel: () => void;
}) {
  const [datum, setDatum] = useState<Feature>(() => existing ?? start(document, "datum_plane"));
  const prior = existing ? document.features.slice(0, document.features.indexOf(existing)) : document.features;
  const parameters = Object.keys(document.parameters);
  const points = prior.filter(feature => feature.kind === "datum_point" || feature.kind === "coordinate_system");
  const kind = datum.kind as Kind;
  const support = datum.support as PlaneSupport | undefined;
  const linked = datum.link as LinkedDatum | undefined;
  const layout = datum.layout as LayoutAnchor | undefined;
  const layoutAnchors = prior.filter((f): f is LayoutView => f.kind === "layout_view").flatMap(view =>
    view.instances.flatMap(instance => (view.details.find(d => d.id === instance.detail)?.holes ?? []).map(hole =>
      ({source: view.id, instance: instance.id, hole: hole.id}))));
  const anchorName = (a: LayoutAnchor) => [a.source, a.instance, a.hole].join("/");
  const through = datum.through as [Point, Point, Point] | undefined;
  const planeOrigin = datum.origin as Point | undefined;

  function change(key: string, value: unknown) { setDatum(previous => ({ ...previous, [key]: value })); }

  function vector(label: string, value: Vector, update: (value: Vector) => void, unit = "mm") {
    return <fieldset><legend>{label}</legend>{value.map((entry, index) =>
      <QuantityField key={index} label={`${label} ${axes[index]}${unit && " " + unit}`} value={entry}
        parameters={parameters} update={next => {
          const coordinates: Vector = [...value];
          coordinates[index] = next; update(coordinates);
        }} />)}
    </fieldset>;
  }

  function point(label: string, value: Point, update: (point: Point) => void) {
    return <fieldset><legend>{label}</legend>
      {points.length > 0 && <label>{label}来源<select aria-label={label + "来源"} value={Array.isArray(value) ? "" : value.source}
        onChange={event => update(event.target.value ? { kind: "datum_point", source: event.target.value } : [0, 0, 0])}>
        <option value="">输入坐标</option>{points.map(item => <option key={item.id}>{item.id}</option>)}
      </select></label>}
      {Array.isArray(value) && vector(label, value, update)}
    </fieldset>;
  }

  function submit(event: FormEvent) { event.preventDefault(); apply(datum); }

  return <section className="feature-editor" aria-label="基准编辑器">
    <header className="section-head"><h2>{existing ? "编辑基准" : "新建基准"}</h2><button onClick={cancel}>关闭基准编辑</button></header>
    <form className="feature-fields" onSubmit={submit}>
      <label>基准类型<select aria-label="基准类型" value={kind} disabled={!!existing}
        onChange={event => setDatum(start(document, event.target.value as Kind))}>
        {datumKinds.map(item => <option key={item} value={item}>{kinds[item]}</option>)}
      </select></label>
      {linked && <p>来自发布基准「{linked.publication}」 · 修订 {linked.revision}。在关联基准面板修改或断开来源。</p>}
      {kind === "datum_point" && !linked && (layoutAnchors.length > 0 || layout) && <label>点的来源
        <select aria-label="点的来源" value={layout ? anchorName(layout) : ""} onChange={e => {
          const anchor = layoutAnchors.find(a => anchorName(a) === e.target.value);
          setDatum({...datum, layout: anchor, position: anchor ? undefined : [0, 0, 0]});
        }}><option value="">输入坐标</option>{layoutAnchors.map(a => <option key={anchorName(a)}>{anchorName(a)}</option>)}
          {layout && !layoutAnchors.some(a => anchorName(a) === anchorName(layout)) && <option>{anchorName(layout)}</option>}
        </select></label>}
      {kind === "datum_point" && !linked && !layout && vector("点坐标", datum.position as Vector, value => change("position", value))}
      {kind === "datum_axis" && !linked && <>
        {point("起点", datum.start as Point, value => change("start", value))}
        {point("终点", datum.end as Point, value => change("end", value))}
      </>}
      {kind === "coordinate_system" && <>
        {point("坐标系原点", datum.origin as Point, value => change("origin", value))}
        {vector("X 方向", datum.x_direction as Vector, value => change("x_direction", value), "")}
        {vector("Z 方向", datum.z_direction as Vector, value => change("z_direction", value), "")}
      </>}
      {kind === "datum_plane" && <>
        <label>建面方式<select aria-label="建面方式" value={through ? "points" : "plane"} onChange={event => {
          setDatum({ ...datum, support: undefined, origin: undefined,
            through: event.target.value === "points" ? [[0, 0, 0], [10, 0, 0], [0, 10, 0]] : undefined });
        }}><option value="plane">基准面偏置或倾斜</option><option value="points">通过三点</option></select></label>
        {through ? through.map((value, index) => <div key={index}>{point("定面点 " + (index + 1), value, next =>
          change("through", through.map((old, position) => position === index ? next : old)))}</div>) : <>
          {support ? <p>{supportLabel(support)}</p> : <label>全局参照平面<select aria-label="全局参照平面"
            value={String(datum.plane ?? "XY")} onChange={event => change("plane", event.target.value)}>
            <option>XY</option><option>XZ</option><option>YZ</option>
          </select></label>}
          {face && <button type="button" onClick={() => change("support", face)}>采用拾取平面</button>}
          {support && <button type="button" onClick={() => change("support", undefined)}>恢复全局参照</button>}
          <DatumPlaneSelect label="参照基准平面" features={prior} value={support} onChange={value => change("support", value)} />
          <label className="feature-check"><input type="checkbox" checked={!!planeOrigin} onChange={event =>
            change("origin", event.target.checked ? [0, 0, 0] : undefined)} />指定平面原点</label>
          {planeOrigin && point("平面原点", planeOrigin, value => change("origin", value))}
        </>}
        <QuantityField label="基准偏移 mm" value={datum.offset as Dimension ?? 0}
          parameters={parameters} update={value => change("offset", value)} />
        <QuantityField label="基准倾角 °" value={datum.tilt as Dimension ?? 0}
          parameters={parameters} update={value => change("tilt", value)} />
        <label>局部旋转轴<select aria-label="局部旋转轴" value={String(datum.about ?? "X")} onChange={event => change("about", event.target.value)}>
          <option>X</option><option>Y</option>
        </select></label>
      </>}
      {!linked && <div className="history-actions"><button className="primary">应用基准</button></div>}
    </form>
  </section>;
}
