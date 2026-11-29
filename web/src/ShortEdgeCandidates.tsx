import { useState } from "react";
import type { Dimension, EdgeReference, Point3 } from "./api";

export type ShortEdgePage = {total:number; items:{length_mm:number;point_mm:Point3;reference?:EdgeReference}[]};
export type InspectEdges = (surface:string, threshold:Dimension, offset:number)=>Promise<ShortEdgePage>;
const number = new Intl.NumberFormat("zh-CN", {maximumFractionDigits:6});

export function ShortEdgeCandidates({query, frozen, freeze}:{
  query:(offset:number)=>Promise<ShortEdgePage>; frozen:EdgeReference[]; freeze:(edge:EdgeReference)=>void;
}) {
  const [page,setPage] = useState<ShortEdgePage>();
  const [start,setStart] = useState(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function inspect(offset:number) {
    setBusy(true);
    setError("");
    try {
      const result = await query(offset);
      setPage(result);
      setStart(offset);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return <fieldset><legend>检查源曲面的短边</legend>
    <button type="button" disabled={busy} onClick={()=>void inspect(0)}>列出短边</button>
    {busy && <p role="status">正在测量边长…</p>}
    {error && <p role="alert">{error}</p>}
    {page && <>
      <p aria-live="polite">阈值内共 {page.total} 条边</p>
      <ol start={start+1} className="shell-openings">{page.items.map((item,i)=>{
        const ref=item.reference;
        const kept=ref && frozen.some(f=>JSON.stringify(f)===JSON.stringify(ref));
        return <li key={start+i}>
          <span>{number.format(item.length_mm)} mm</span>
          <small>中点 ({item.point_mm.map(n=>number.format(n)).join(", ")}) mm</small>
          {ref ? <button type="button" disabled={kept || frozen.length >= 32} onClick={()=>freeze(ref)}>
            {kept ? "已冻结" : "冻结短边"} {start+i+1}</button> : <small>几何引用不唯一</small>}
        </li>;
      })}</ol>
      {start>0 && <button type="button" disabled={busy} onClick={()=>void inspect(Math.max(0,start-25))}>上一页短边</button>}
      {start+page.items.length<page.total && <button type="button" disabled={busy} onClick={()=>void inspect(start+25)}>下一页短边</button>}
    </>}
  </fieldset>;
}
