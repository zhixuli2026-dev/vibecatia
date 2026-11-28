import { useState } from "react";
import { Api, type Dimension, type Feature, type PlyPlacementReport, type Point3 } from "./api";
import { QuantityField } from "./FeatureEditor";

type Nominal = [Dimension,Dimension,Dimension] | {kind:"datum_point";source:string};
type Target = {id:string;nominal:Nominal;measured_mm:Point3};
export type Placement = {tool:string;tolerance_mm:number;chord_mm:number;targets:Target[]};
const axes = ["X","Y","Z"];
const initialPoints:Point3[]=[[0,0,0],[50,0,0],[0,50,0]];
const decimals = new Intl.NumberFormat("zh-CN",{maximumFractionDigits:3});

function numberField(name:string,value:number,update:(n:number)=>void,min?:number,max?:number) {
  return <label key={name}>{name}<input type="number" required min={min} max={max} step="any"
    value={Number.isFinite(value)?value:""} onChange={event=>update(event.target.valueAsNumber)}/></label>;
}

export function PlacementEditor({value,prior,parameters,change}:{
  value?:Placement;prior:Feature[];parameters:string[];change:(next?:Placement)=>void;
}) {
  const datums=prior.filter(f=>f.kind==="datum_point" || f.kind==="coordinate_system");
  const toggle=<label className="feature-check"><input type="checkbox" checked={!!value} onChange={event=>{
    if(!event.target.checked) {change();return;}
    change({tool:"tool1",tolerance_mm:.1,chord_mm:.05,targets:initialPoints.map((p,i)=>({id:"T"+(i+1),nominal:p,measured_mm:p}))});
  }}/>设置铺贴工装</label>;
  if(!value) return toggle;
  const set=(patch:Partial<Placement>)=>change({...value,...patch});
  return <fieldset><legend>铺贴工装配准</legend>{toggle}
    <p>录入至少三个不共线的靶标。每个靶标需要模型名义位置与工装上的实测坐标。</p>
    <label>工装编号<input required value={value.tool} onChange={e=>set({tool:e.target.value})}/></label>
    <div className="feature-grid">{numberField("靶标配准容差 mm",value.tolerance_mm,n=>set({tolerance_mm:n}),.000001,10)}
      {numberField("投影弦高 mm",value.chord_mm,n=>set({chord_mm:n}),.001,2)}</div>
    {value.targets.map((target,i)=>{
      const label="靶标 "+(i+1);
      const edit=(patch:Partial<Target>)=>set({targets:value.targets.map((v,j)=>i===j?{...v,...patch}:v)});
      return <fieldset key={i}><legend>{label}</legend>
        <label>{label} 编号<input required value={target.id} onChange={e=>edit({id:e.target.value})}/></label>
        <label>{label} 名义来源<select value={Array.isArray(target.nominal)?"":target.nominal.source} onChange={e=>{
          const source=e.target.value;
          edit({nominal:source?{kind:"datum_point",source}:[0,0,0]});
        }}><option value="">坐标输入</option>{datums.map(f=><option key={f.id}>{f.id}</option>)}</select></label>
        {Array.isArray(target.nominal) && <div className="feature-grid">{target.nominal.map((v,axis)=>
          <QuantityField key={axis} label={label+" 名义 "+axes[axis]+" mm"} value={v} parameters={parameters} update={n=>{
            if(!Array.isArray(target.nominal)) return;
            const nominal:[Dimension,Dimension,Dimension]=[...target.nominal];nominal[axis]=n;edit({nominal});
          }}/>)}</div>}
        <div className="feature-grid">{target.measured_mm.map((n,axis)=>numberField(label+" 实测 "+axes[axis]+" mm",n,v=>{
          const measured_mm:Point3=[...target.measured_mm];measured_mm[axis]=v;edit({measured_mm});
        }))}</div>
        {value.targets.length>3 && <button type="button" onClick={()=>set({targets:value.targets.filter((_,j)=>j!==i)})}>移除{label}</button>}
      </fieldset>;
    })}
    <button type="button" disabled={value.targets.length>=16} onClick={()=>{
      let i=1;while(value.targets.some(t=>t.id==="T"+i)) i++;
      set({targets:[...value.targets,{id:"T"+i,nominal:[0,0,0],measured_mm:[0,0,0]}]});
    }}>添加工装靶标</button>
  </fieldset>;
}

type Verification = {status:"current"|"outdated"|"invalid"|"withdrawn";reason?:string;file_revision:number;
  current_revision:number;changed_pieces?:string[];registration_changed?:boolean};
type ReleaseActions = {api:Api;root:string;feature:string;revision:number;canExport:boolean;busy:boolean;run:(op:()=>Promise<unknown>)=>Promise<void>};

export function PlyPlacement({report,actions,show}:{
  report:PlyPlacementReport;actions?:ReleaseActions;show?:(paths:Point3[][],point:Point3,label:string)=>void;
}) {
  const [result,setResult]=useState<Verification|null>(null);
  const alignment=report.registration;
  function modelPoint(p:Point3) {
    const delta=p.map((v,i)=>v-alignment.translation_mm[i]);
    return axes.map((_,i)=>delta.reduce((sum,d,j)=>sum+d*alignment.rotation[j][i],0)) as Point3;
  }
  return <section className="measurements" aria-label="铺贴工装与交付">
    <h3>工装 {alignment.tool}</h3>
    <p>{alignment.targets.length} 个靶标 · 最大配准偏差 {decimals.format(alignment.max_residual_mm)} mm</p>
    <ol>{report.pieces.map(p=><li key={p.zone+"/"+p.id}>{p.zone} / {p.id} · {p.material} · {p.angle_deg}°
      {show && <button type="button" onClick={()=>{
        const path=p.outline_mm.map(modelPoint),center=modelPoint(p.anchor_mm);
        const axis=modelPoint(p.anchor_mm.map((n,i)=>n+5*p.warp[i]) as Point3);
        show([[...path,path[0]],[center,axis]],center,p.zone+" / "+p.id);
      }}>查看第 {p.sequence} 步投影</button>}</li>)}</ol>
    {actions && <><div className="feature-row">{([["book.pdf","下载铺贴手册 PDF"],["projection.dxf","下载三维投影 DXF"],
      ["placement.json","下载投影数据 JSON"]] as const).map(([name,title])=><button type="button" key={name}
        disabled={!actions.canExport || actions.busy} onClick={()=>void actions.run(()=>actions.api.download(
          actions.root+"/revisions/"+actions.revision+"/laminates/"+actions.feature+"/placement/"+name,
          actions.feature+"-r"+actions.revision+"-"+name))}>{title}</button>)}</div>
      <label>核对车间投影数据<input type="file" accept="application/json,.json" disabled={actions.busy} onChange={event=>{
        const file=event.target.files?.[0];
        event.target.value="";
        setResult(null);
        if(file) void actions.run(async()=>{
          const data=JSON.parse(await file.text());
          setResult(await actions.api.json<Verification>(actions.root+"/laminates/"+actions.feature+"/placement/check",data));
        });
      }}/></label></>}
    {result && <p role="status">{{current:"当前有效",outdated:"文件已过期",invalid:"文件校验失败",withdrawn:"当前已撤回"}[result.status]}
      · 文件 R{result.file_revision} / 当前 R{result.current_revision} {result.reason}
      {result.registration_changed && " · 工装配准已改变"}
      {!!result.changed_pieces?.length && " · 改动裁片 "+result.changed_pieces.join("、")}</p>}
  </section>;
}
