import { useState } from "react";
import type { FormEvent } from "react";
import type { Point3 } from "./api";

const labels = { plane: "平面配合", coincident: "点重合", coaxial: "同轴", angle: "轴间角度" };
const sides = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"];
const axes = ["X", "Y", "Z"];
type Kind = keyof typeof labels;
type Reference = { instance: string; side?: string; axis?: string; point?: Point3; origin?: Point3; publication?: string };

export type Mate = { id: string; kind: Kind; first: Reference; second: Reference;
  gap?: number; opposite?: boolean; angle?: number };

export type MateDiagnostics = { degrees_of_freedom: number; status: string; redundant: string[]; conflicts: string[] };

type Props = {
  instances: { id: string; name: string }[]; mates: Mate[]; disabled: boolean;
  diagnostics?: MateDiagnostics; change: (mates: Mate[]) => void;
};

function create(id: string, kind: Kind, first: string, second: string): Mate {
  if (kind === "plane") return { id, kind, first: { instance: first, side: "+Z" }, second: { instance: second, side: "-Z" }, gap: 0, opposite: true };
  if (kind === "coincident") return { id, kind, first: { instance: first, point: [0, 0, 0] }, second: { instance: second, point: [0, 0, 0] } };
  const a: Reference = { instance: first, axis: "Z", origin: [0, 0, 0] };
  const b: Reference = { instance: second, axis: kind === "angle" ? "X" : "Z", origin: [0, 0, 0] };
  return kind === "angle" ? { id, kind, first: a, second: b, angle: 90 } : { id, kind, first: a, second: b, opposite: false };
}

function Numeric({ label, value, update }: { label: string; value: number; update: (value: number) => void }) {
  return <label>{label}<input type="number" step="any" value={value} onChange={event => {
    if (Number.isFinite(event.target.valueAsNumber)) update(event.target.valueAsNumber);
  }} /></label>;
}

export function AssemblyMates({ instances, mates, disabled, diagnostics, change }: Props) {
  const [draft, setDraft] = useState<Mate | null>(null);

  function add() {
    let index = 1;
    while (mates.some(mate => mate.id === `mate${index}`)) index += 1;
    setDraft(create(`mate${index}`, "plane", instances[0].id, instances[1].id));
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    change(mates.some(mate => mate.id === draft.id) ? mates.map(mate => mate.id === draft.id ? draft : mate) : [...mates, draft]);
    setDraft(null);
  }

  function reference(mate: Mate, key: "first" | "second", label: string) {
    const current = mate[key];
    const other = mate[key === "first" ? "second" : "first"].instance;
    const update = (patch: Partial<Reference>) => setDraft({ ...mate, [key]: { ...current, ...patch } });
    const coord = mate.kind === "coincident" ? current.point : mate.kind === "coaxial" ? current.origin : undefined;
    const named = current.publication !== undefined;
    return <fieldset>
      <legend>{label}</legend>
      <label>组件<select aria-label={label + "组件"} value={current.instance}
        onChange={event => update({ instance: event.target.value })}>
        {instances.filter(instance => instance.id !== other).map(instance => <option key={instance.id} value={instance.id}>
          {instance.name} · {instance.id}
        </option>)}
      </select></label>
      <label>引用方式<select aria-label={label + "引用方式"} value={named ? "published" : "local"} onChange={event => {
        const useName = event.target.value === "published";
        update({ publication: useName ? "" : undefined, ...(mate.kind === "plane" ?
          { side: useName ? undefined : key === "first" ? "+Z" : "-Z" } : {}) });
      }}><option value="local">局部几何</option><option value="published">发布几何</option></select></label>
      {named && <label>发布几何名称<input aria-label={label + "发布几何名称"} maxLength={64} required value={current.publication}
        onChange={event => update({ publication: event.target.value })} /></label>}
      {!named && mate.kind === "plane" && <label>外侧面<select aria-label={label + "外侧面"} value={current.side}
        onChange={event => update({ side: event.target.value })}>{sides.map(side => <option key={side}>{side}</option>)}</select></label>}
      {!named && (mate.kind === "coaxial" || mate.kind === "angle") && <label>轴<select aria-label={label + "轴"} value={current.axis}
        onChange={event => update({ axis: event.target.value })}>{axes.map(axis => <option key={axis}>{axis}</option>)}</select></label>}
      {!named && coord && <div className="assembly-vector">{coord.map((value, index) => <Numeric key={index}
        label={axes[index] + " mm"} value={value} update={next => {
          const location: Point3 = [...coord];
          location[index] = next;
          update(mate.kind === "coincident" ? { point: location } : { origin: location });
        }} />)}</div>}
    </fieldset>;
  }

  return <section className="assembly-inspector-section" aria-label="装配配合">
    <div className="section-head"><h2>装配配合</h2><button disabled={disabled || instances.length < 2 || mates.length >= 96}
      onClick={add}>添加配合</button></div>
    {diagnostics && <p role="status">
      {diagnostics.status === "fully_constrained" ? "完全约束" : "欠约束"} · 自由度 {diagnostics.degrees_of_freedom}
    </p>}
    {diagnostics && diagnostics.redundant.length > 0 && <p>冗余 · {diagnostics.redundant.join("、")}</p>}
    {mates.map(mate => <div className="assembly-mate-row" key={mate.id}>
      <span>{mate.id} · {labels[mate.kind]} · {mate.first.instance} / {mate.second.instance}</span>
      <button disabled={disabled} aria-label={`编辑配合 ${mate.id}`} onClick={() => setDraft(mate)}>编辑</button>
      <button disabled={disabled} aria-label={`删除配合 ${mate.id}`} onClick={() => {
        change(mates.filter(item => item.id !== mate.id));
        if (draft?.id === mate.id) setDraft(null);
      }}>删除</button>
    </div>)}
    {draft && instances.some(item => item.id === draft.first.instance) && instances.some(item => item.id === draft.second.instance) && <form onSubmit={apply}>
      <fieldset disabled={disabled} className="assembly-mate-form">
        <legend>{draft.id}</legend>
        <label>配合类型<select aria-label="配合类型" value={draft.kind}
          onChange={event => setDraft(create(draft.id, event.target.value as Kind, draft.first.instance, draft.second.instance))}>
          {Object.entries(labels).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
        </select></label>
        {reference(draft, "first", "第一")}{reference(draft, "second", "第二")}
        {draft.kind === "plane" && <Numeric label="配合间距 mm" value={draft.gap ?? 0} update={gap => setDraft({ ...draft, gap })} />}
        {draft.kind === "angle" && <Numeric label="配合夹角 °" value={draft.angle ?? 90} update={angle => setDraft({ ...draft, angle })} />}
        {(draft.kind === "plane" || draft.kind === "coaxial") && <label className="feature-check">
          <input type="checkbox" checked={draft.opposite} onChange={event => setDraft({ ...draft, opposite: event.target.checked })} />反向法向或轴向
        </label>}
        <div className="history-actions"><button className="primary" type="submit">应用配合</button>
          <button type="button" onClick={() => setDraft(null)}>取消配合编辑</button></div>
      </fieldset>
    </form>}
  </section>;
}
