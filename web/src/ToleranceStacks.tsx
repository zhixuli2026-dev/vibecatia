import { useState } from "react";
import type { FormEvent } from "react";
import type { Point3 } from "./api";
import { VectorFields } from "./MechanismClosure";

type Plane = { instance: string; side?: string; publication?: string };
type Term = { first: Plane; second: Plane; sign: 1 | -1; lower_mm: number; upper_mm: number };
type AngularTolerance = { id: string; instance: string; pivot_mm: Point3; axis_direction: Point3; limits_deg: [number, number] };
export type ToleranceStack = { id: string; name: string; axis: "X" | "Y" | "Z"; terms: Term[]; limits_mm: [number, number];
  axis_direction?: Point3; angular_sources?: AngularTolerance[] };
type Interval = { lower_mm: number; upper_mm: number };
export type StackReport = Interval & { nominal_mm: number; within_limits: boolean;
  terms: (Interval & { value_mm: number; signed_nominal_mm: number })[];
  angular_sources?: (Interval & { id: string; instance: string })[] };

const sides = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const axes = ["X", "Y", "Z"];
const format = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });
const number = (value: number) => format.format(value);
const range = (item: Interval) => `${number(item.lower_mm)} 到 ${number(item.upper_mm)} mm`;
const termFor = (instance: string, axis = "Z"): Term => ({
  first: { instance, side: "-" + axis }, second: { instance, side: "+" + axis }, sign: 1, lower_mm: 0, upper_mm: 0,
});

function NumberField({ label, value, onChange, min, max }: {
  label: string; value: number; onChange: (number: number) => void; min?: number; max?: number;
}) {
  return <label>{label}<input type="number" aria-label={label} value={value} required step="any" min={min} max={max}
    onChange={event => onChange(event.target.valueAsNumber || 0)} /></label>;
}

export function ToleranceStacks({ components, items, reports, disabled, onChange }: {
  components: { id: string; name: string }[]; items: ToleranceStack[]; reports?: Record<string, StackReport>;
  disabled: boolean; onChange: (items: ToleranceStack[]) => void;
}) {
  const [draft, setDraft] = useState<ToleranceStack | null>(null);
  const angleSources = draft?.angular_sources ?? [];
  const referenced = new Set(draft?.terms.flatMap(term => [term.first.instance, term.second.instance]));
  const available = components.filter(component => referenced.has(component.id) && !angleSources.some(source => source.instance === component.id));

  function add() {
    let index = 1;
    while (items.some(item => item.id === "stack" + index)) index += 1;
    setDraft({ id: "stack" + index, name: "公差链 " + index, axis: "Z",
      terms: [termFor(components[0].id)], limits_mm: [0, 1] });
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    if (!draft?.name.trim()) return;
    const saved = { ...draft, name: draft.name.trim() };
    onChange(items.some(item => item.id === saved.id) ? items.map(item => item.id === saved.id ? saved : item) : [...items, saved]);
    setDraft(null);
  }

  function plane(label: string, value: Plane, update: (value: Plane) => void) {
    const named = value.publication !== undefined;
    return <fieldset><legend>{label}</legend>
      <label>组件<select aria-label={label + "组件"} value={value.instance}
        onChange={event => update({ ...value, instance: event.target.value })}>
        {components.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>引用方式<select aria-label={label + "引用方式"} value={named ? "named" : "side"} onChange={event => {
        update(event.target.value === "named" ? { instance: value.instance, publication: "" }
          : { instance: value.instance, side: "+" + draft?.axis });
      }}>
        <option value="side">局部外侧面</option><option value="named">发布平面</option>
      </select></label>
      {named ? <label>发布平面名称<input aria-label={label + "发布平面名称"} value={value.publication} maxLength={64} required
        onChange={event => update({ ...value, publication: event.target.value })} /></label>
        : <label>外侧面<select aria-label={label + "外侧面"} value={value.side} onChange={event => update({ ...value, side: event.target.value })}>
          {sides.map(item => <option key={item}>{item}</option>)}</select></label>}
    </fieldset>;
  }

  return <details className="assembly-inspector-section">
    <summary>装配尺寸与公差链</summary>
    <button type="button" disabled={disabled || items.length >= 16} onClick={add}>新建公差链</button>
    {items.map(item => {
      const report = reports?.[item.id];
      return <section className="drawing-note" key={item.id} aria-label={item.name}>
        <h3>{item.name}</h3>
        {report && <div role="status">
          <p>{report.within_limits ? "符合公差要求" : "超出公差要求"}</p>
          <p>名义值 {number(report.nominal_mm)} mm · 最坏工况 {range(report)}</p>
          <ol>{report.terms.map((entry, index) => <li key={index}>实测 {number(entry.value_mm)} mm · 贡献 {range(entry)}</li>)}</ol>
          {report.angular_sources?.map(entry => <p key={entry.id}>同一组件角度偏差 · {components.find(item => item.id === entry.instance)?.name ?? entry.instance}
            {` · 合并贡献 ${range(entry)}`}</p>)}
        </div>}
        <button type="button" disabled={disabled} onClick={() => setDraft(item)}>编辑 {item.name}</button>
        <button type="button" disabled={disabled} onClick={() => {
          onChange(items.filter(value => value.id !== item.id));
          if (draft?.id === item.id) setDraft(null);
        }}>删除 {item.name}</button>
      </section>;
    })}
    {draft && <form className="inspection-form" onSubmit={apply}>
      <fieldset disabled={disabled}>
        <label>公差链名称<input value={draft.name} maxLength={120} required onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
        <label>计算方向<select aria-label="计算方向" value={draft.axis_direction ? "vector" : draft.axis}
          onChange={event => setDraft(event.target.value === "vector" ? { ...draft, axis_direction: [1, 0, 0] }
            : { ...draft, axis: event.target.value as ToleranceStack["axis"], axis_direction: undefined })}>
          {axes.map(axis => <option key={axis}>{axis}</option>)}<option value="vector">自定义投影方向</option></select></label>
        {draft.axis_direction && <VectorFields title="投影方向" value={draft.axis_direction}
          change={axis_direction => setDraft({ ...draft, axis_direction })} />}
        {draft.terms.map((term, index) => {
          const name = "尺寸 " + (index + 1);
          const change = (patch: Partial<Term>) => setDraft({ ...draft, terms: draft.terms.map((item, i) => i === index ? { ...item, ...patch } : item) });
          return <fieldset className="drawing-note" key={index}><legend>{name}</legend>
            {plane(name + " 起点", term.first, first => change({ first }))}
            {plane(name + " 终点", term.second, second => change({ second }))}
            <label>贡献方向<select aria-label={name + " 贡献方向"} value={term.sign}
              onChange={event => change({ sign: Number(event.target.value) as Term["sign"] })}>
              <option value={1}>加</option><option value={-1}>减</option></select></label>
            <NumberField label={name + " 下偏差 mm"} value={term.lower_mm} min={-1000} max={0} onChange={lower_mm => change({ lower_mm })} />
            <NumberField label={name + " 上偏差 mm"} value={term.upper_mm} min={0} max={1000} onChange={upper_mm => change({ upper_mm })} />
            {draft.terms.length > 1 && <button type="button" onClick={() =>
              setDraft({ ...draft, terms: draft.terms.filter((_, i) => i !== index) })}>移除{ name }</button>}
          </fieldset>;
        })}
        {draft.terms.length < 12 && <button type="button" onClick={() =>
          setDraft({ ...draft, terms: [...draft.terms, termFor(components[0].id, draft.axis)] })}>添加尺寸项</button>}
        {angleSources.map((source, index) => {
          const label = `角度偏差 ${index + 1}`;
          const change = (patch: Partial<AngularTolerance>) => setDraft({ ...draft, angular_sources:
            angleSources.map((item, i) => i === index ? { ...item, ...patch } : item) });
          const options = components.filter(item => item.id === source.instance || available.some(row => row.id === item.id));
          return <fieldset className="drawing-note" key={source.id}><legend>{label}</legend>
            <label>受影响组件<select aria-label={label + " 组件"} value={source.instance}
              onChange={event => change({ instance: event.target.value })}>
              {options.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <VectorFields title={label + " 局部枢轴点"} value={source.pivot_mm} unit=" mm" change={pivot_mm => change({ pivot_mm })} />
            <VectorFields title={label + " 局部旋转轴"} value={source.axis_direction} change={axis_direction => change({ axis_direction })} />
            <NumberField label={label + " 下限 °"} value={source.limits_deg[0]} min={-45} max={0}
              onChange={value => change({ limits_deg: [value, source.limits_deg[1]] })} />
            <NumberField label={label + " 上限 °"} value={source.limits_deg[1]} min={0} max={45}
              onChange={value => change({ limits_deg: [source.limits_deg[0], value] })} />
            <button type="button" onClick={() => setDraft({ ...draft, angular_sources: angleSources.filter(item => item.id !== source.id) })}>
              移除{label}</button>
          </fieldset>;
        })}
        <button type="button" disabled={!available.length || angleSources.length >= 12} onClick={() => {
          let index = 1;
          while (angleSources.some(item => item.id === `angle${index}`)) index += 1;
          setDraft({ ...draft, angular_sources: [...angleSources, { id: `angle${index}`, instance: available[0].id,
            pivot_mm: [0, 0, 0], axis_direction: [0, 0, 1], limits_deg: [-1, 1] }] });
        }}>添加组件角度偏差</button>
        <NumberField label="验收下限 mm" value={draft.limits_mm[0]} onChange={value => setDraft({ ...draft, limits_mm: [value, draft.limits_mm[1]] })} />
        <NumberField label="验收上限 mm" value={draft.limits_mm[1]} min={draft.limits_mm[0]}
          onChange={value => setDraft({ ...draft, limits_mm: [draft.limits_mm[0], value] })} />
        <div className="history-actions">
          <button type="submit">应用公差链</button>
          <button type="button" onClick={() => setDraft(null)}>取消公差链编辑</button>
        </div>
      </fieldset>
    </form>}
  </details>;
}
