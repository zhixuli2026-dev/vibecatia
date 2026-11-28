import { useState, type ReactNode } from "react";
import type { Dimension, EdgeReference, Feature } from "./api";
import { isDatum } from "./model";

type Direct={kind:"dimensions";start_radius:Dimension;end_radius:Dimension;height:Dimension;plane?:string;center?:[Dimension,Dimension,Dimension]};
type Source=string|EdgeReference;
type Rims={kind:"rims";start:Source;end:Source};
export const hopperDimensions=():Direct=>({kind:"dimensions",start_radius:20,end_radius:50,height:40});

export function HopperEditor({feature,prior,picked,update,quantity,renderPicker}:{
  renderPicker?:(accept:(edge:EdgeReference)=>void)=>ReactNode;
  feature:Feature;prior:Feature[];picked?:EdgeReference;update:(next:Feature)=>void;
  quantity:(label:string,value:Dimension,change:(value:Dimension)=>void)=>ReactNode;
}){
  const [slot,setSlot]=useState<"start"|"end"|null>(null);
  const profile=feature.profile as Direct|Rims;
  const setProfile=(profile:Direct|Rims)=>update({...feature,profile});
  const candidates=prior.filter(f=>!isDatum(f) && !["layout_view","xyz_import"].includes(f.kind));
  const sweep=(feature.sweep_angle??360) as Dimension;
  const seamPossible=typeof sweep!=="number" || Math.abs(sweep)===360;
  return <>
    <label>料口定义<select value={profile.kind} onChange={e=>setProfile(e.target.value==="dimensions"?hopperDimensions():
      {kind:"rims",start:picked??candidates[0]?.id,end:candidates.at(-1)?.id??""})}>
      <option value="dimensions">输入两端内半径与高度</option><option value="rims" disabled={!candidates.length}>关联两个圆形料口</option>
    </select></label>
    {profile.kind==="dimensions"?<>
      <label>起始料口平面<select value={profile.plane??"XY"} onChange={e=>setProfile({...profile,plane:e.target.value})}>
        {["XY","XZ","YZ"].map(p=><option key={p}>{p}</option>)}</select></label>
      <div className="feature-grid">
        {quantity("起始内半径 mm",profile.start_radius,v=>setProfile({...profile,start_radius:v}))}
        {quantity("终止内半径 mm",profile.end_radius,v=>setProfile({...profile,end_radius:v}))}
        {quantity("两料口轴向高度 mm",profile.height,v=>setProfile({...profile,height:v}))}
      </div>
      <details><summary>起始料口圆心</summary><div className="feature-grid">
        {["X","Y","Z"].map((axis,i)=><div key={axis}>{quantity("料口圆心 "+axis+" mm",profile.center?.[i]??0,v=>{
          const center:[Dimension,Dimension,Dimension]=[...(profile.center??[0,0,0])];center[i]=v;setProfile({...profile,center});
        })}</div>)}</div></details>
    </>: (["start","end"] as const).map(key=>{
      const current=profile[key];
      return <div key={key}><label>{key==="start"?"起始圆边":"终止圆边"}
        <select value={typeof current==="string"?current:"@bound"} onChange={e=>setProfile({...profile,[key]:e.target.value==="@picked"?picked:e.target.value})}>
          {typeof current!=="string" && <option value="@bound">已绑定圆边 · {current.source}</option>}
          {picked && <option value="@picked">采用当前三维选边 · {picked.source}</option>}
          {candidates.map(f=><option key={f.id}>{f.id}</option>)}
        </select></label>
        {renderPicker && <button type="button" aria-pressed={slot===key} onClick={()=>setSlot(slot===key?null:key)}>
          {key==="start"?"在三维中选起始圆边":"在三维中选终止圆边"}</button>}
      </div>;
    })}
    {profile.kind==="rims" && slot && renderPicker?.(edge=>{
      if(!candidates.some(f=>f.id===edge.source)) throw new Error("请选择料斗之前的料口几何。");
      setProfile({...profile,[slot]:edge});setSlot(null);
    })}
    <div className="feature-grid">
      {quantity("料斗法向板厚 mm",(feature.thickness??2) as Dimension,v=>update({...feature,thickness:v}))}
      {quantity("料斗 K 因子",(feature.k_factor??.4) as Dimension,v=>update({...feature,k_factor:v}))}
      {quantity("料斗卷制角 °",sweep,v=>update({...feature,sweep_angle:v,seam_angle:typeof v==="number" && Math.abs(v)!==360?undefined:feature.seam_angle}))}
    </div>
    {seamPossible && <><label className="feature-check"><input type="checkbox" checked={feature.seam_angle!=null}
      onChange={e=>update({...feature,seam_angle:e.target.checked?0:undefined})}/>指定料斗展开起缝</label>
      {feature.seam_angle!=null && quantity("料斗起缝角 °",feature.seam_angle as Dimension,v=>update({...feature,seam_angle:v}))}</>}
    <label className="feature-check"><input type="checkbox" checked={!!feature.unfolded}
      onChange={e=>update({...feature,unfolded:e.target.checked})}/>展开为扇形平板</label>
  </>;
}
