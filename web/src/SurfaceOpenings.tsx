import type { EdgeReference, Point3 } from "./api";

export type Opening = { edges:number[]; length_mm:number; center_mm?:Point3; closed:boolean; edge?:EdgeReference; seed_index?:number };
const length = new Intl.NumberFormat("zh-CN", {maximumFractionDigits:4});

export function OpeningList({items, busy, locate, act, action}:{
  items:Opening[]; busy:boolean; locate?:(item:Opening)=>void; act?:(item:Opening)=>void; action:string;
}) {
  if(!items.length)return null;
  return <ol className="shell-openings" aria-label="开口边界">
    {items.map((item,i)=><li key={i}>
      <span>{item.closed ? "闭环" : "分支或未闭合"} · {item.edges.length} 条边 · {length.format(item.length_mm)} mm</span>
      {item.center_mm && <small>包围盒中心 ({item.center_mm.map(v=>length.format(Math.abs(v)<.00005?0:v)).join(", ")}) mm</small>}
      {(locate || act && item.edge) && <div className="conversation-actions">
      {locate && <button type="button" disabled={busy} onClick={()=>locate(item)}>定位开口 {i+1}</button>}
      {act && item.edge && item.closed && <button type="button" disabled={busy} onClick={()=>act(item)}>{action} {i+1}</button>}
      </div>}
    </li>)}
  </ol>;
}
