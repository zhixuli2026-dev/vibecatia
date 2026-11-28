import { useState } from "react";

type XY = [number,number];
type Curve = {kind:"line"|"arc";first:XY;second:XY;length_mm:number;center?:XY;radius_mm?:number;sweep_deg?:number};
type Branch = {route:string;wire:string;from:[string,string];to:[string,string];entry_deg:number;exit_deg:number;
  centerline_mm:number;cut_length_mm:number;minimum_bend_radius_mm:number|null;curves:Curve[]};
export type BoardSettings = {root_instance:string;root_pin:string;clearance_mm:number;junction_mm:number;peg_diameter_mm:number;
  branches:{route:string;heading_deg:number;mirrored?:boolean}[]};
export type BoardReport = {status:"clear"|"overlap";issues:{first:string;second:string;gap_mm:number;point_mm:XY}[];branches:Branch[];
  terminals:{instance:string;pin:string;point_mm:XY}[];pegs:{route:string;center:XY;diameter_mm:number}[]};
export type BoardTerminal = {instance:string;pin:string;degree:number};
const decimal=new Intl.NumberFormat("zh-CN",{maximumFractionDigits:3});

function field(title:string,n:number,change:(v:number)=>void,min?:number,max?:number) {
  return <label>{title}<input aria-label={title} type="number" step="any" required min={min} max={max} value={Number.isFinite(n)?n:""}
    onChange={event=>change(event.target.valueAsNumber)}/></label>;
}

export function BoardEditor({value,terminals,branches,change}:{
  value?:BoardSettings;terminals:BoardTerminal[];branches:string[];change:(settings?:BoardSettings)=>void;
}) {
  const sorted=[...terminals].sort((a,b)=>b.degree-a.degree || a.instance.localeCompare(b.instance) || a.pin.localeCompare(b.pin));
  const toggle=<label className="feature-check"><input type="checkbox" disabled={!value && !sorted.length} checked={!!value} onChange={e=>{
    if(e.target.checked){const root=sorted[0];change({root_instance:root.instance,root_pin:root.pin,clearance_mm:1,junction_mm:5,peg_diameter_mm:2,branches:[]});}
    else change();
  }}/>生成等长钉板</label>;
  if(!value) return toggle;
  const terminalKey=(instance:string,pin:string)=>JSON.stringify([instance,pin]);
  return <fieldset><legend>分支展平</legend>{toggle}
    <label>钉板根针脚<select aria-label="钉板根针脚" value={terminalKey(value.root_instance,value.root_pin)} onChange={e=>{
      const [root_instance,root_pin]=JSON.parse(e.target.value);change({...value,root_instance,root_pin});
    }}>{!sorted.some(t=>t.instance===value.root_instance && t.pin===value.root_pin) &&
      <option value={terminalKey(value.root_instance,value.root_pin)}>原根针脚已移除，请重新选择</option>}
      {sorted.map(t=><option key={terminalKey(t.instance,t.pin)} value={terminalKey(t.instance,t.pin)}>{t.instance}/{t.pin}</option>)}</select></label>
    <div className="feature-grid">{field("分支净距 mm",value.clearance_mm,n=>change({...value,clearance_mm:n}),0)}
      {field("接头共束长度 mm",value.junction_mm,n=>change({...value,junction_mm:n}),0)}
      {field("弯头板钉直径 mm",value.peg_diameter_mm,n=>change({...value,peg_diameter_mm:n}),.001)}</div>
    {branches.map(route=>{
      const item=value.branches.find(b=>b.route===route);
      function update(heading_deg:number,mirrored=false) {
        change({...value!,branches:[...value!.branches.filter(b=>b.route!==route),{route,heading_deg,mirrored}]});
      }
      return <div key={route}><label className="feature-check"><input type="checkbox" checked={!!item} onChange={e=>{
        if(e.target.checked) update(0); else change({...value,branches:value.branches.filter(b=>b.route!==route)});
      }}/>{route} 指定板上朝向</label>{item && <div className="feature-grid">
        {field(route+" 朝向 °",item.heading_deg,n=>update(n,item.mirrored),-360,360)}
        <label className="feature-check"><input type="checkbox" checked={!!item.mirrored}
          onChange={e=>update(item.heading_deg,e.target.checked)}/>{route} 镜像弯曲方向</label></div>}</div>;
    })}
  </fieldset>;
}

function path(branch:Branch) {
  const start=branch.curves[0].first;
  return "M "+start.join(" ")+" "+branch.curves.map(c=>c.kind==="line"?"L "+c.second.join(" "):
    "A "+c.radius_mm+" "+c.radius_mm+" 0 "+(Math.abs(c.sweep_deg!)>180?1:0)+" "+(c.sweep_deg!>0?1:0)+" "+c.second.join(" ")).join(" ");
}

export function Formboard({board,download}: {board:BoardReport;download?:()=>void}) {
  const [focus,setFocus]=useState("");
  const points=board.branches.flatMap(b=>b.curves.flatMap(c=>c.center?
    [c.first,c.second,[c.center[0]+c.radius_mm!,c.center[1]+c.radius_mm!],[c.center[0]-c.radius_mm!,c.center[1]-c.radius_mm!]]:[c.first,c.second]));
  const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
  const bounds=[Math.min(...xs)-10,-Math.max(...ys)-10,Math.max(...xs)-Math.min(...xs)+30,Math.max(...ys)-Math.min(...ys)+20];
  const scale=Math.max(bounds[2],bounds[3])/100;
  return <section aria-label="线束钉板"><h4>{board.status==="clear"?"钉板净距通过":"钉板分支重叠"}</h4>
    <svg role="img" aria-label="等长钉板图" viewBox={bounds.join(" ")} width="100%">
      <g transform="scale(1 -1)" fill="none">
        {board.branches.map(b=><path key={b.route} d={path(b)} stroke={focus===b.route?"#b64b16":"#186a70"} strokeWidth={scale*(focus===b.route?1.3:.7)}/>)}
        {board.pegs.map((peg,i)=><circle key={i} cx={peg.center[0]} cy={peg.center[1]} r={peg.diameter_mm/2} stroke="#52656c" strokeWidth={scale*.45}/>)}
        {board.issues.map((issue,i)=><circle key={i} cx={issue.point_mm[0]} cy={issue.point_mm[1]} r={2.2*scale} stroke="#b44731" strokeWidth={scale*.65}/>)}
      </g>
      {board.terminals.map(t=><text key={t.instance+"/"+t.pin} x={t.point_mm[0]+scale} y={-t.point_mm[1]-scale}
        fill="currentColor" fontSize={scale*3}>{t.instance}/{t.pin}</text>)}
    </svg>
    {board.issues.map(i=><p key={i.first+"/"+i.second}>{i.first} / {i.second} · 表面净距 {decimal.format(i.gap_mm)} mm</p>)}
    {board.branches.map(b=><p key={b.route}><button type="button" aria-pressed={focus===b.route} onClick={()=>setFocus(focus===b.route?"":b.route)}>
      {b.route}</button> {b.from.join("/")} → {b.to.join("/")} · 束长 {decimal.format(b.centerline_mm)} mm · 切长 {decimal.format(b.cut_length_mm)} mm
      {b.minimum_bend_radius_mm!==null && " · 弯曲半径 "+decimal.format(b.minimum_bend_radius_mm)+" mm"}
      {focus===b.route && " · 板上起止切向 "+decimal.format(b.entry_deg)+"° / "+decimal.format(b.exit_deg)+"°"}</p>)}
    {download && <button type="button" disabled={board.status!=="clear"} onClick={download}>下载等长钉板 DXF</button>}
  </section>;
}
