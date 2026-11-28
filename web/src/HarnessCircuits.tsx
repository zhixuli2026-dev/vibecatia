import { useState } from "react";
import type { RouteDefinition } from "./RoutingPanel";
import { BoardEditor, Formboard, type BoardReport, type BoardSettings, type BoardTerminal } from "./HarnessFormboard";

type Segment = { route: string; wire: string };
export type Circuit = { id: string; name: string; segments: Segment[];formboard?:BoardSettings };
export type CircuitReport = { branch_count: number; cut_length_mm: number;
  formboard?:BoardReport;
  terminals: { instance: string; pin: string; degree: number }[] };

const number = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 7 });
const keyOf = (segment: Segment) => `${segment.route}/${segment.wire}`;

export function HarnessCircuits({ routes, circuits, reports, disabled, change, downloadBoard }: {
  routes: RouteDefinition[]; circuits: Circuit[]; reports?: Record<string, CircuitReport>;
  disabled: boolean; change: (items: Circuit[]) => void;
  downloadBoard?:(id:string)=>void;
}) {
  const [draft, setDraft] = useState<Circuit | null>(null);
  const used = new Set(circuits.filter(item => item.id !== draft?.id).flatMap(item => item.segments.map(keyOf)));
  const candidates = routes.flatMap(route => route.kind === "harness" ? route.wires.map(wire => ({
    route: route.id, wire: wire.id, label: `${route.name} · ${wire.id}`, pins: `${wire.first_pin} → ${wire.second_pin}`,
    ends:[{instance:route.first.instance,pin:wire.first_pin},{instance:route.second.instance,pin:wire.second_pin}],
  })) : []);
  const terminals=new Map<string,BoardTerminal>();
  for (const option of candidates) {
    if (!draft?.segments.some(s=>s.route===option.route && s.wire===option.wire)) continue;
    for(const end of option.ends) {
      const key=JSON.stringify([end.instance,end.pin]);
      terminals.set(key,{...end,degree:(terminals.get(key)?.degree ?? 0)+1});
    }
  }

  if (candidates.length < 2 && !circuits.length) return null;
  return <section className="property-group" aria-label="接线回路">
    <h3>接线回路</h3>
    <button type="button" disabled={disabled || circuits.length >= 32 || candidates.length - used.size < 2} onClick={() => {
      let next = 1;
      while (circuits.some(item => item.id === `circuit${next}`)) next += 1;
      setDraft({ id: `circuit${next}`, name: `回路 ${next}`, segments: [] });
    }}>添加接线回路</button>
    {circuits.map(item => <section className="drawing-note" key={item.id} aria-label={item.name}>
      <h4>{item.name}</h4>
      <p>{item.segments.length} 段线芯</p>
      {reports?.[item.id] && <>
        <p>{reports[item.id].branch_count} 处分支 · 总切长 {number.format(reports[item.id].cut_length_mm)} mm</p>
        <ul>{reports[item.id].terminals.filter(terminal => terminal.degree >= 3).map(terminal =>
          <li key={`${terminal.instance}/${terminal.pin}`}>{terminal.instance}/{terminal.pin} · {terminal.degree} 段</li>)}</ul>
        {reports[item.id].formboard && <Formboard board={reports[item.id].formboard!} download={downloadBoard?()=>downloadBoard(item.id):undefined}/>}
      </>}
      <button type="button" disabled={disabled} onClick={() => setDraft(item)}>编辑回路 {item.name}</button>
      <button type="button" disabled={disabled} onClick={() => {
        change(circuits.filter(row => row.id !== item.id));
        if (draft?.id === item.id) setDraft(null);
      }}>删除回路 {item.name}</button>
    </section>)}
    {draft && <form className="inspection-form" onSubmit={event => {
      event.preventDefault();
      if (draft.segments.length < 2 || !draft.name.trim()) return;
      const legs=new Set(draft.segments.map(s=>s.route));
      const circuit = { ...draft, name: draft.name.trim(),formboard:draft.formboard && {
        ...draft.formboard,branches:draft.formboard.branches.filter(b=>legs.has(b.route))} };
      change(circuits.some(row => row.id === circuit.id) ? circuits.map(row => row.id === circuit.id ? circuit : row) : [...circuits, circuit]);
      setDraft(null);
    }}><fieldset disabled={disabled}>
      <legend>选择使用共同针脚连接的线芯</legend>
      <label>回路名称<input aria-label="回路名称" required maxLength={120} value={draft.name}
        onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
      {candidates.map(({ route, wire, label, pins }) => {
        const segment = { route, wire };
        const key = keyOf(segment);
        const selected = draft.segments.some(current => keyOf(current) === key);
        return <label key={key} className="feature-check"><input type="checkbox" aria-label={label} checked={selected}
          disabled={used.has(key) || !selected && draft.segments.length >= 48}
          onChange={event => setDraft({ ...draft, segments: event.target.checked ? [...draft.segments, segment] :
            draft.segments.filter(current => keyOf(current) !== key) })} />{label} · {pins}</label>;
      })}
      {draft.segments.length>=2 && <BoardEditor value={draft.formboard} terminals={[...terminals.values()]}
        branches={[...new Set(draft.segments.map(s=>s.route))]} change={formboard=>setDraft({...draft,formboard})}/>}
      <button type="submit" disabled={draft.segments.length < 2}>采用接线回路</button>
      <button type="button" onClick={() => setDraft(null)}>关闭回路编辑</button>
    </fieldset></form>}
  </section>;
}
