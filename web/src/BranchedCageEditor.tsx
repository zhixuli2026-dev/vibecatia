import { useState } from "react";
import example from "../../server/vibecatia/data/three_port_handle.json";
import type { Feature, Point3 } from "./api";

type Edge = [number,number];
type Mark = {edge:Edge; sharpness:number};
type Interface = {quad:number; name:string};
export const threePortHandle = example;

function matching(a:Edge,b:Edge) {
  return (a[0]===b[0] && a[1]===b[1]) || (a[0]===b[1] && a[1]===b[0]);
}

export function BranchedCageEditor({feature, initialEdge, patch, pending, extrude}: {
  feature:Feature; initialEdge?:Edge; patch:(fields:Partial<Feature>)=>void;
  pending:boolean; extrude:(quad:number,distance:number,port?:string)=>Promise<void>;
}) {
  const points=feature.vertices as Point3[];
  const quads=feature.quads as number[][];
  const hard=(feature.crease_edges ?? []) as Edge[];
  const semi=(feature.semi_sharp_edges ?? []) as Mark[];
  const interfaces=(feature.interfaces ?? []) as Interface[];
  const fixed=new Set(interfaces.flatMap(item=>quads[item.quad]));
  const edges=new Map<string,Edge>();
  const rim=new Set<string>();
  for (const [index,quad] of quads.entries()) for (let i=0;i<4;i++) {
    const a=quad[i], b=quad[(i+1)%4];
    const edge:Edge=a<b ? [a,b] : [b,a];
    edges.set(edge.join("-"),edge);
    if (interfaces.some(item=>item.quad===index)) rim.add(edge.join("-"));
  }
  const [edgeKey,setEdgeKey]=useState(initialEdge?.join("-") ?? [...edges.keys()].find(key=>!rim.has(key)) ?? "");
  const [vertex,setVertex]=useState(points.findIndex((_,i)=>!fixed.has(i)));
  const [quad,setQuad]=useState(quads.findIndex((_,i)=>!interfaces.some(item=>item.quad===i)));
  const [distance,setDistance]=useState("10");
  const [port,setPort]=useState("");
  const [error,setError]=useState("");
  const edge=edges.get(edgeKey);
  const level=edge && semi.find(mark=>matching(mark.edge,edge))?.sharpness;
  const mode=edge && hard.some(item=>matching(item,edge)) ? "hard" : level !== undefined ? "semi" : "smooth";
  function crease(kind:string, strength:number) {
    if (!edge) return;
    const hardNext=hard.filter(item=>!matching(item,edge));
    const semiNext=semi.filter(item=>!matching(item.edge,edge));
    if (kind==="hard") hardNext.push(edge);
    if (kind==="semi") semiNext.push({edge,sharpness:strength});
    patch({crease_edges:hardNext,semi_sharp_edges:semiNext});
  }
  return <>
    <fieldset disabled={pending}><legend>笼边造型</legend>
      <label>控制棱<select aria-label="控制棱" value={edgeKey} onChange={e=>setEdgeKey(e.target.value)}>
        {[...edges].map(([key,pair])=><option key={key} value={key}>{pair.join("–")}{rim.has(key) ? "（固定接口）" : ""}</option>)}</select></label>
      <label>折痕类型<select aria-label="折痕类型" disabled={!edge || rim.has(edgeKey)} value={rim.has(edgeKey)?"hard":mode} onChange={e=>crease(e.target.value,level ?? 1)}>
        <option value="smooth">光滑</option><option value="hard">硬折痕</option><option value="semi">半锐折痕</option></select></label>
      {mode==="semi" && <label>半锐折痕级数<input type="number" min=".01" max="4" step="any" value={level}
        onChange={e=>{const n=e.target.valueAsNumber;if(n>0 && n<=4) crease("semi",n);}}/></label>}
    </fieldset>
    <fieldset disabled={pending}><legend>顶点位置</legend><label>笼顶点<select aria-label="笼顶点" value={vertex} onChange={e=>setVertex(Number(e.target.value))}>
      {points.map((_,i)=><option key={i} value={i}>{i}{fixed.has(i)?"（固定接口）":""}</option>)}</select></label>
      {vertex>=0 && points[vertex].map((value,i)=><label key={i}>{"顶点 "+"XYZ"[i]+" mm"}<input type="number" step="any" value={value}
        disabled={fixed.has(vertex)} onChange={e=>{const n=e.target.valueAsNumber;if(Number.isFinite(n)) patch({
          vertices:points.map((pt,j)=>j===vertex ? pt.map((v,k)=>k===i?n:v) : pt)});}}/></label>)}
    </fieldset>
    <fieldset disabled={pending}><legend>挤出新分支</legend>
      <label>起始笼面<select aria-label="起始笼面" value={quad} onChange={e=>setQuad(Number(e.target.value))}>
        {quads.map((corners,i)=><option key={i} value={i} disabled={interfaces.some(item=>item.quad===i)}>
          {i} · 顶点 {corners.join(" / ")}</option>)}</select></label>
      <label>向外挤出 mm<input type="number" value={distance} step="any" onChange={e=>setDistance(e.target.value)}/></label>
      <label>新端口名称（可选）<input value={port} onChange={e=>setPort(e.target.value)}/></label>
      <button type="button" disabled={!(Number(distance)>0) || quad<0 || interfaces.some(item=>item.quad===quad)}
        onClick={async()=>{setError("");try {await extrude(quad,Number(distance),port.trim() || undefined);setPort("");}
          catch(e){setError(e instanceof Error?e.message:String(e));}}}>从笼面挤出分支</button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
    <p>固定接口 {interfaces.map(item=>item.name).join(" / ") || "无"}</p>
  </>;
}
