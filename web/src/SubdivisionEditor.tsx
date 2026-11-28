import { useState } from "react";
import type { Feature, Point3 } from "./api";

type Station = { x: number; half_profile: [number, number][] };
type Cell = {span: number; column: number; displacement: Point3};

export function gripStations(): Station[] {
  const profile = [[0,9],[7,8],[10,3],[9,-4],[6,-7],[0,-8]];
  return [[0,1],[15,.92],[34,.75],[57,.84],[79,1.1],[90,1]].map(([x,scale]) =>
    ({x, half_profile: profile.map(([y,z]) => [y*scale,z*scale])}));
}

function Millimetres({label, value, update, disabled=false}: {
  label:string; value:number; update:(n:number)=>void; disabled?:boolean;
}) {
  return <label>{label}<input type="number" step="any" required disabled={disabled} value={value}
    onChange={e=>{if (Number.isFinite(e.target.valueAsNumber)) update(e.target.valueAsNumber);}}/></label>;
}

export function SubdivisionEditor({feature,change}: {feature:Feature; change:(field:string, value:unknown)=>void}) {
  const stations = feature.stations as Station[];
  const creases = (feature.crease_columns ?? []) as number[];
  const cells = (feature.refinements ?? []) as Cell[];
  const [section,setSection] = useState(0);
  const [pole,setPole] = useState(0);
  const [span,setSpan] = useState(0);
  const [column,setColumn] = useState(0);
  const station = stations[section] ?? stations[0];
  const profile = station.half_profile;
  const point = profile[pole] ?? profile[0];
  const updateStation = (patch: Partial<Station>) => change("stations",stations.map((s,i) => i===section ? {...s,...patch} : s));
  const updatePoint = (key:number, value:number) => updateStation({half_profile:profile.map((p,i) =>
    i === pole ? [key===0 ? value:p[0],key===1 ? value:p[1]] : p)});
  const cell = cells.find(item => item.span===span && item.column===column);
  const extent = Math.max(1,...profile.flatMap(p=>p.map(Math.abs)))*1.22;
  const ring = [...profile, ...profile.slice(1,-1).reverse().map(([y,z])=>[-y,z])];
  return <>
    <label>控制笼截面<select value={section} onChange={e=>setSection(Number(e.target.value))}>
      {stations.map((s,i)=><option key={i} value={i}>截面 {i+1} · X={s.x} mm</option>)}</select></label>
    <Millimetres label="截面 X mm" value={station.x} update={x=>updateStation({x})}/>
    <svg role="img" aria-label="对称控制笼截面" viewBox={[-extent,-extent,2*extent,2*extent].join(" ")}
      width="100%" height="150">
      <line x1="0" x2="0" y1={-extent} y2={extent} stroke="currentColor" opacity=".35" strokeWidth={extent*.012}/>
      <polygon points={ring.map(([y,z])=>y+","+(-z)).join(" ")} fill="none" stroke="currentColor" strokeWidth={extent*.018}/>
      {profile.map(([y,z],i)=><circle key={i} cx={y} cy={-z} r={extent * (i === pole ? .055 : .032)}
        fill={i===pole ? "#087d91":"currentColor"} onClick={()=>setPole(i)}><title>控制点 {i+1}</title></circle>)}
    </svg>
    <label>截面控制点<select value={pole} onChange={e=>setPole(Number(e.target.value))}>
      {profile.map((_,i)=><option key={i} value={i}>控制点 {i+1}</option>)}</select></label>
    <div className="feature-grid"><Millimetres label="控制点 Y mm" disabled={pole===0 || pole===profile.length-1}
      value={point[0]} update={y=>updatePoint(0,y)}/>
      <Millimetres label="控制点 Z mm" value={point[1]} update={z=>updatePoint(1,z)}/></div>
    <label><input type="checkbox" checked={creases.includes(pole)} onChange={e=>change("crease_columns",
      e.target.checked ? [...creases,pole] : creases.filter(j=>j!==pole))}/>沿此纵棱设置折痕</label>
    <button type="button" disabled={stations.length>=16} onClick={()=>{
      const last = stations.at(-1)!;
      change("stations",[...stations,{...last,x:last.x+(last.x-stations.at(-2)!.x)}]);
      setSection(stations.length);
    }}>挤出末端截面</button>
    <fieldset><legend>局部加密</legend>
      <label>加密区段<select value={span} onChange={e=>setSpan(Number(e.target.value))}>{stations.slice(1).map((_,i)=>
        <option key={i} value={i}>截面 {i+1} 至 {i+2}</option>)}</select></label>
      <label>加密格列<select value={column} onChange={e=>setColumn(Number(e.target.value))}>{profile.slice(1).map((_,i)=>
        <option key={i} value={i}>控制点 {i+1} 至 {i+2}</option>)}</select></label>
      {cell ? <><div className="feature-grid">{cell.displacement.map((v,i)=>
        <Millimetres key={i} label={"加密中心位移 "+"XYZ"[i]+" mm"} value={v} update={n=>change("refinements",
          cells.map(item=>item===cell ? {...item,displacement:item.displacement.map((a,j)=>i===j?n:a)} : item))}/>)}</div>
        <button type="button" onClick={()=>change("refinements",cells.filter(c=>c!==cell))}>移除此格加密</button></> :
        <button type="button" onClick={()=>change("refinements",[...cells,{span,column,displacement:[0,0,0]}])}>细分此格及镜像格</button>}
    </fieldset>
  </>;
}
