import { useEffect, useState } from "react";
import type { Api, EdgeReference, Point3 } from "./api";
import type { DesignDestination } from "./DesignConversation";

export type DimensionPick = { kind: "dimension"; page: number; annotation: string };
export type ReferencePick = DimensionPick | {kind:"cage_edge"; source:string; vertices:[number,number]} | { kind: "feature" | "component" | "face" | "edge" | "vertex";
  source?: string; path?: string[]; point?: Point3; normal?: Point3; tolerance?: number; opening_edge?:EdgeReference };
export type ResolvedPick = ReferencePick & { names?: string[]; name?: string; reference?: { source: string; side?: string };
  surface?: { type: string }; point_mm?: Point3; point_on_edge?: Point3; coordinates?: Point3; measured?: { text: string } };
export type DocumentPin = DesignDestination & { revision: number; current_revision?:number; selections: ResolvedPick[]; picks: ReferencePick[] };
export type RepairSource = DesignDestination & { revision: number; picks?: ReferencePick[]; selections?: {kind:ReferencePick["kind"]}[] };
export type RepairReport = DesignDestination & { from_revision:number; revision:number;
  items:{kind:ReferencePick["kind"]; pick?:ReferencePick; reason?:string; replaced?:boolean}[] };
export type DraftPin = DesignDestination & { revision: number; picks: ReferencePick[] };

const kindNames = { part: "零件", assembly: "装配", drawing: "工程图" };
const pickNames = { feature: "特征", component: "组件", face: "面", edge: "边", vertex: "顶点" };

export function pinKey(pin: Pick<DesignDestination, "id" | "kind">) {
  return pin.kind + "/" + pin.id;
}

export function requestPin(pin: DraftPin) {
  const document = pin.kind === "part" ? { project_id: pin.id } : { id: pin.id };
  return { kind: pin.kind, ...document, revision: pin.revision, selections: pin.picks };
}

export function mergePin(pins: DraftPin[], incoming: DraftPin): DraftPin[] {
  const index = pins.findIndex(pin => pinKey(pin) === pinKey(incoming));
  if (index === -1) return [...pins, incoming];
  const previous = pins[index];
  const picks = previous.revision === incoming.revision ? [...previous.picks] : [];
  for (const pick of incoming.picks) {
    if (!picks.some(existing => JSON.stringify(existing) === JSON.stringify(pick))) picks.push(pick);
  }
  return pins.map((pin, i) => i === index ? { ...incoming, picks } : pin);
}

function describe(pick: ResolvedPick) {
  if (pick.kind === "dimension") return `第 ${pick.page} 页 · ${pick.annotation} · ${pick.measured?.text ?? ""}`;
  if (pick.kind === "cage_edge") return `控制棱 ${pick.source} ${pick.vertices.join("–")}`;
  const location = pick.names?.join(" / ") ?? pick.name ?? pick.reference?.source ?? pick.source;
  return [pickNames[pick.kind], location, pick.reference?.side].filter(Boolean).join(" ");
}

export function PinSummary({ pin }: { pin: DocumentPin }) {
  return <><strong>{kindNames[pin.kind]} · {pin.name}</strong> · 修订 {pin.revision}
    {pin.current_revision && pin.current_revision!==pin.revision && <span>当前修订 {pin.current_revision} · 待核对</span>}
    {pin.selections.map((pick, index) => <span key={index}>{describe(pick)}</span>)}</>;
}

export function ReferenceComposer({ api, projectId, destination, pins, editTarget, refreshKey, canPin, busy,
  choose, pin, remove, repair, target, report }: {
  api: Api; projectId: string; destination?: DesignDestination; pins: DocumentPin[]; editTarget: string;
  refreshKey?: string; canPin: boolean; busy: boolean; choose: (item: DesignDestination) => void; pin: () => void;
  remove: (item: DocumentPin) => void; repair:(item:DocumentPin)=>void; target: (key: string) => void; report: (error: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [documents, setDocuments] = useState<DesignDestination[]>([]);
  useEffect(() => {
    if (!expanded) return;
    let current = true;
    const endpoints = { part: "parts", assembly: "assemblies", drawing: "drawings" } as const;
    async function load() {
      const groups = await Promise.all((Object.keys(endpoints) as DesignDestination["kind"][]).map(async kind => {
        const rows = await api.json<{ id: string; name: string; current_revision: number }[]>(
          `/projects/${projectId}/${endpoints[kind]}`);
        return rows.filter(row => row.current_revision > 0).map(row => ({ kind, id: row.id, name: row.name }));
      }));
      if (current) setDocuments(groups.flat());
    }
    void load().catch(error => { if (current) report(String(error)); });
    return () => { current = false; };
  }, [api, projectId, expanded, refreshKey, report]);
  return <div className="conversation-reference-composer">
    <details open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary>引用项目文档{pins.length > 0 && `（${pins.length}）`}</summary>
      <label>参考文档<select aria-label="参考文档" value={destination ? pinKey(destination) : ""} disabled={busy}
        onChange={event => { const item = documents.find(doc => pinKey(doc) === event.target.value); if (item) choose(item); }}>
        <option value="">选择文档</option>{documents.map(item => <option key={pinKey(item)} value={pinKey(item)}>
          {kindNames[item.kind]} · {item.name}</option>)}</select></label>
      <button type="button" disabled={busy || !canPin} onClick={pin}>将当前选区加入本轮</button>
    </details>
    {!!pins.length && <div aria-label="本轮文档引用">
      {pins.map(item => <div key={pinKey(item)} className="conversation-chips"><PinSummary pin={item} />
        <button type="button" disabled={busy} onClick={() => repair(item)}>核对新版引用 {item.name}</button>
        <button type="button" disabled={busy} onClick={() => remove(item)}>移除引用 {item.name}</button></div>)}
      <label>本轮编辑目标<select aria-label="本轮编辑目标" value={editTarget} onChange={event => target(event.target.value)}>
        <option value="">由对话决定</option>{pins.map(item => <option key={pinKey(item)} value={pinKey(item)}>
          {kindNames[item.kind]} · {item.name}</option>)}</select></label>
    </div>}
  </div>;
}
