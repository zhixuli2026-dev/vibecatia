import { useState } from "react";
import type { FormEvent } from "react";
import type { Point3 } from "./api";
import { HarnessCircuits } from "./HarnessCircuits";
import type { Circuit, CircuitReport } from "./HarnessCircuits";

type Port = { instance: string; publication: string; reversed?: boolean };
type Wire = { id: string; first_pin: string; second_pin: string; area_mm2: number; termination_extra_mm: number };
type Route = { id: string; name: string; first: Port; second: Port; diameter_mm: number;
  bend_radius_mm: number; lead_mm: number; clearance_mm: number; via: Point3[]; obstacles: string[] };
export type RouteDefinition = Route & ({ kind: "pipe"; wall_mm: number } | { kind: "harness"; wires: Wire[] });
export type RouteReport = { start_mm: Point3; end_mm: Point3; via_mm: Point3[]; length_mm: number;
  diameter_mm: number; bend_count: number; minimum_bend_radius_mm: number | null; minimum_clearance_mm?: number; bore_mm?: number;
  wires?: { id: string; first_pin: string; second_pin: string; length_mm: number }[]; fill_ratio?: number };

const wireAt = (index: number): Wire => ({ id: "wire" + index, first_pin: "A" + index, second_pin: "B" + index,
  area_mm2: 0.5, termination_extra_mm: 5 });
const numeric = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });

function Numeric({ label, value, onChange, min }: { label: string; value: number; onChange: (value: number) => void; min?: number }) {
  return <label>{label}<input type="number" aria-label={label} required step="any" min={min} value={value}
    onChange={event => onChange(event.target.valueAsNumber || 0)} /></label>;
}

function download(id: string, revision: number, routes: RouteDefinition[], reports: Record<string, RouteReport>,
  circuits: Circuit[], circuitReports?: Record<string, CircuitReport>) {
  const json = JSON.stringify({ assembly_id: id, revision, routes, measurements: reports,
    ...(circuits.length ? { circuits, circuit_measurements: circuitReports } : {}) }, null, 2);
  const file = URL.createObjectURL(new Blob([json], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = file;
  link.download = `routing-r${revision}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(file), 1000);
}

export function RoutingPanel({ components, items, reports, disabled, change, assembly, revision, dirty,
  circuits, circuitReports, changeCircuits, downloadBoard }: {
  components: { id: string; name: string }[]; items: RouteDefinition[]; reports?: Record<string, RouteReport>;
  disabled: boolean; change: (items: RouteDefinition[]) => void; assembly: string; revision: number; dirty: boolean;
  circuits: Circuit[]; circuitReports?: Record<string, CircuitReport>; changeCircuits: (circuits: Circuit[]) => void;
  downloadBoard?:(id:string)=>void;
}) {
  const [draft, setDraft] = useState<RouteDefinition | null>(null);

  function create() {
    let next = 1;
    while (items.some(item => item.id === "route" + next)) next += 1;
    setDraft({ kind: "pipe", id: "route" + next, name: "路线 " + next, first: { instance: components[0].id, publication: "" },
      second: { instance: components[1].id, publication: "", reversed: true },
      diameter_mm: 4, wall_mm: 0.5, lead_mm: 20, bend_radius_mm: 10, clearance_mm: 3, via: [], obstacles: [] });
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    if (!draft?.name.trim()) return;
    const next = { ...draft, name: draft.name.trim() };
    change(items.some(item => item.id === next.id) ? items.map(item => item.id === next.id ? next : item) : [...items, next]);
    setDraft(null);
  }

  function kind(next: RouteDefinition["kind"]) {
    if (!draft || next === draft.kind) return;
    if (draft.kind === "pipe") {
      const { wall_mm, ...common } = draft;
      setDraft({ ...common, kind: "harness", wires: [wireAt(1)] });
    } else {
      const { wires, ...common } = draft;
      setDraft({ ...common, kind: "pipe", wall_mm: 0.5 });
    }
  }

  return <details className="assembly-inspector-section">
    <summary>管路与线束</summary>
    <button type="button" disabled={disabled || items.length >= 16} onClick={create}>添加管路或线束</button>
    {!!reports && !dirty && <button type="button" onClick={() => download(assembly, revision, items, reports, circuits, circuitReports)}>下载连接清单</button>}
    {items.map(item => {
      const report = reports?.[item.id];
      const related = circuits.filter(circuit => circuit.segments.some(segment => segment.route === item.id));
      return <section key={item.id} className="drawing-note" aria-label={item.name}>
        <h3>{item.name}</h3>
        {report && <div role="status">
          <p>{numeric.format(report.length_mm)} mm · {report.bend_count} 处弯曲
            {report.minimum_clearance_mm !== undefined && ` · 最小间隙 ${numeric.format(report.minimum_clearance_mm)} mm`}</p>
          {report.wires && <ul>{report.wires.map(wire => <li key={wire.id}>{wire.id} · {wire.first_pin} → {wire.second_pin} ·
            {numeric.format(wire.length_mm)} mm</li>)}</ul>}
        </div>}
        <button type="button" disabled={disabled} onClick={() => setDraft({ ...item, via: item.via ?? [], obstacles: item.obstacles ?? [] })}>编辑 {item.name}</button>
        {related.length > 0 && <p>用于回路 {related.map(circuit => circuit.name).join("、")}</p>}
        <button type="button" disabled={disabled || related.length > 0} onClick={() => {
          change(items.filter(route => route.id !== item.id));
          if (draft?.id === item.id) setDraft(null);
        }}>删除 {item.name}</button>
      </section>;
    })}
    <HarnessCircuits routes={items} circuits={circuits} reports={circuitReports} disabled={disabled} change={changeCircuits} downloadBoard={downloadBoard}/>
    {draft && <form className="inspection-form" onSubmit={apply}>
      <fieldset disabled={disabled}>
        <label>路线名称<input aria-label="路线名称" required maxLength={120} value={draft.name}
          onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
        <label>路线类型<select aria-label="路线类型" value={draft.kind} onChange={event => kind(event.target.value as RouteDefinition["kind"])}>
          <option value="pipe">管路</option><option value="harness">线束</option></select></label>
        {(["first", "second"] as const).map((field, index) => {
          const name = index === 0 ? "起点" : "终点";
          const port = draft[field];
          return <fieldset key={field}><legend>{name}端口</legend>
            <label>组件<select aria-label={name + "端口组件"} value={port.instance} onChange={event => {
              const instance = event.target.value;
              setDraft({ ...draft, [field]: { ...port, instance, publication: "" }, obstacles: draft.obstacles.filter(id => id !== instance) });
            }}>
              {components.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}</select></label>
            <label>发布轴名称<input aria-label={name + "发布轴名称"} value={port.publication} required maxLength={64}
              onChange={event => setDraft({ ...draft, [field]: { ...port, publication: event.target.value } })} /></label>
            <label className="feature-check"><input type="checkbox" checked={!!port.reversed}
              onChange={event => setDraft({ ...draft, [field]: { ...port, reversed: event.target.checked } })} />反向{name}端口</label>
          </fieldset>;
        })}
        {([["diameter_mm", "外径 mm", 0.001], ["bend_radius_mm", "最小弯曲半径 mm", 0.001],
          ["lead_mm", "端口导入长 mm", 0.001], ["clearance_mm", "避让净距 mm", 0]] as const)
          .map(([field, label, min]) => <Numeric key={field} label={label} value={draft[field]} min={min}
            onChange={value => setDraft({ ...draft, [field]: value })} />)}
        {draft.kind === "pipe" ? <Numeric label="管壁厚度 mm" value={draft.wall_mm} min={0.001} onChange={wall_mm => setDraft({ ...draft, wall_mm })} />
          : <>
            {draft.wires.map((wire, index) => {
              const name = "线芯 " + (index + 1);
              const update = (patch: Partial<Wire>) => setDraft({ ...draft, wires: draft.wires.map((item, i) => i === index ? { ...item, ...patch } : item) });
              return <fieldset key={wire.id}><legend>{name}</legend>
                {(["first_pin", "second_pin"] as const).map((pin, side) => <label key={pin}>{name} {side === 0 ? "起点针脚" : "终点针脚"}
                  <input required maxLength={40} value={wire[pin]} onChange={event => update({ [pin]: event.target.value })} /></label>)}
                <Numeric label={name + " 截面积 mm²"} value={wire.area_mm2} min={0.001} onChange={area_mm2 => update({ area_mm2 })} />
                <Numeric label={name + " 单端余量 mm"} value={wire.termination_extra_mm} min={0}
                  onChange={termination_extra_mm => update({ termination_extra_mm })} />
                {draft.wires.length > 1 && <button type="button" onClick={() => setDraft({ ...draft, wires: draft.wires.filter(item => item.id !== wire.id) })}>
                  移除{name}</button>}
              </fieldset>;
            })}
            <button type="button" disabled={draft.wires.length >= 32} onClick={() => {
              let index = 1;
              while (draft.wires.some(wire => wire.id === "wire" + index)) index += 1;
              setDraft({ ...draft, wires: [...draft.wires, wireAt(index)] });
            }}>添加线芯</button>
          </>}
        <fieldset><legend>避让组件</legend>
          {components.filter(item => item.id !== draft.first.instance && item.id !== draft.second.instance).map(item =>
            <label className="feature-check" key={item.id}><input type="checkbox" checked={draft.obstacles.includes(item.id)}
              onChange={event => setDraft({ ...draft, obstacles: event.target.checked ? [...draft.obstacles, item.id]
                : draft.obstacles.filter(id => id !== item.id) })} />避让 {item.name}</label>)}
        </fieldset>
        {draft.via.map((point, index) => <fieldset key={index}><legend>途经点 {index + 1}</legend>
          {point.map((value, axis) => <Numeric key={axis} label={`途经点 ${index + 1} ${"XYZ"[axis]} mm`} value={value} onChange={coordinate => {
            const next: Point3 = [...point]; next[axis] = coordinate;
            setDraft({ ...draft, via: draft.via.map((item, i) => i === index ? next : item) });
          }} />)}
          <button type="button" onClick={() => setDraft({ ...draft, via: draft.via.filter((_, i) => i !== index) })}>移除途经点 {index + 1}</button>
        </fieldset>)}
        <button type="button" disabled={draft.via.length >= 12} onClick={() => setDraft({ ...draft, via: [...draft.via, [0, 0, 0]] })}>添加途经点</button>
        <div className="history-actions">
          <button type="submit" disabled={draft.first.instance === draft.second.instance}>应用路线</button>
          <button type="button" onClick={() => setDraft(null)}>取消路线编辑</button>
        </div>
      </fieldset>
    </form>}
  </details>;
}
