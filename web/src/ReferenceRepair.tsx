import type { ReferencePick, RepairReport } from "./ConversationReferences";

const labels = {face:"面", edge:"边", vertex:"顶点", feature:"特征", component:"组件", dimension:"尺寸", cage_edge:"控制棱"};
function location(pick:ReferencePick) {
  if (pick.kind==="dimension") return `第 ${pick.page} 页 · ${pick.annotation}`;
  if (pick.kind==="cage_edge") return `${pick.source} · ${pick.vertices.join("–")}`;
  return [pick.path?.join(" / ") ?? pick.source, pick.point?.map(v=>Number(v.toFixed(3))).join(", ")].filter(Boolean).join(" · ");
}

export function ReferenceRepair({report,active,busy,canPick,ready,select,replace,apply,cancel,recheck}:{
  report:RepairReport; active:number|null; busy:boolean; canPick:boolean; ready:boolean;
  select:(index:number)=>void; replace:()=>void; apply:()=>void; cancel:()=>void; recheck:()=>void;
}){
  return <section className="reference-repair" aria-label="核对新版引用">
    <h3>{report.name} · 修订 {report.from_revision} → {report.revision}</h3>
    <ol>{report.items.map((item,index)=><li key={index}>
      <strong>{labels[item.kind]} {index+1}</strong>
      <span>{item.pick ? (item.replaced?"已重选":"已匹配")+" · "+location(item.pick) : item.reason}</span>
      {active===index ? <button type="button" disabled={busy || !canPick} onClick={replace}>采用所选{labels[item.kind]}替换第 {index+1} 项</button>
        : <button type="button" disabled={busy || !ready} onClick={()=>select(index)}>重选第 {index+1} 项</button>}
    </li>)}</ol>
    {active!==null && <p role="status">请在当前修订选一个{labels[report.items[active].kind]}。</p>}
    <div className="conversation-actions">
      <button type="button" disabled={busy || !ready || active!==null || report.items.some(row=>!row.pick)} onClick={apply}>使用这组新版引用</button>
      <button type="button" disabled={busy} onClick={recheck}>重新核对当前修订</button>
      <button type="button" disabled={busy} onClick={cancel}>取消核对</button>
    </div>
  </section>;
}
