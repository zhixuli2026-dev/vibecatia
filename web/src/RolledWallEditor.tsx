import type { ReactNode } from "react";
import type { Dimension, EdgeReference, Feature } from "./api";
import { isDatum } from "./model";

type Dimensions = {kind:"dimensions";inner_radius:Dimension;sweep_angle:Dimension;start_angle?:Dimension;
  plane?:string;center?:[Dimension,Dimension,Dimension]};
type EdgeProfile = {kind:"edge";source:string|EdgeReference;position?:"inner"|"middle"|"outer"};
type Profile = Dimensions | EdgeProfile;
type RollWindow = {id:string;start_angle:Dimension;sweep_angle:Dimension;axial_start:Dimension;axial_end:Dimension};
export const rollDimensions=():Dimensions=>({kind:"dimensions",inner_radius:20,sweep_angle:270});

export function RolledWallEditor({feature,prior,picked,update,quantity}:{
  feature:Feature; prior:Feature[]; picked?:EdgeReference; update:(next:Feature)=>void;
  quantity:(label:string,value:Dimension,change:(value:Dimension)=>void)=>ReactNode;
}) {
  const profile=feature.profile as Profile;
  const candidates=prior.filter(f=>!isDatum(f) && !["layout_view","xyz_import"].includes(f.kind));
  const selected=picked && candidates.some(f=>f.id===picked.source) ? picked : undefined;
  const windows=(feature.windows??[]) as RollWindow[];
  const setWindows=(items:RollWindow[])=>update({...feature,windows:items});
  function addWindow() {
    let n=1;
    while(windows.some(item=>item.id==="window"+n)) n++;
    setWindows([...windows,{id:"window"+n,start_angle:10,sweep_angle:20,axial_start:6,axial_end:14}]);
  }
  const setProfile=(next:Profile)=>update({...feature,profile:next});
  const dim=(key:string,title:string,fallback:number)=>quantity(title,(feature[key] as Dimension)??fallback,v=>update({...feature,[key]:v}));
  const canSetSeam=profile.kind==="edge" || typeof profile.sweep_angle!=="number" || Math.abs(profile.sweep_angle)===360;
  return <>
    <label>卷壁轮廓<select value={profile.kind} onChange={e=>update({...feature,seam_angle:undefined,
      profile:e.target.value==="dimensions"?rollDimensions():{kind:"edge",source:selected??candidates[0]?.id,position:"inner"}})}>
      <option value="dimensions">用尺寸定义圆弧</option>
      <option value="edge" disabled={!candidates.length}>从现有圆或圆弧生成</option>
    </select></label>
    {profile.kind==="dimensions" ? <>
      <label>卷壁轮廓平面<select value={profile.plane??"XY"} onChange={e=>setProfile({...profile,plane:e.target.value})}>
        {["XY","XZ","YZ"].map(p=><option key={p}>{p}</option>)}</select></label>
      <div className="feature-grid">
        {quantity("卷壁内半径 mm",profile.inner_radius,v=>setProfile({...profile,inner_radius:v}))}
        {quantity("卷壁圆心角 °",profile.sweep_angle,v=>update({...feature,profile:{...profile,sweep_angle:v},
          seam_angle:typeof v==="number" && Math.abs(v)!==360 ? undefined : feature.seam_angle}))}
        {quantity("圆弧起始角 °",profile.start_angle??0,v=>setProfile({...profile,start_angle:v}))}
      </div>
      <details><summary>卷壁圆心坐标</summary><div className="feature-grid">
        {["X","Y","Z"].map((axis,i)=><div key={axis}>{quantity("圆心 "+axis+" mm",profile.center?.[i]??0,v=>{
          const center:[Dimension,Dimension,Dimension]=[...(profile.center??[0,0,0])];
          center[i]=v;setProfile({...profile,center});
        })}</div>)}
      </div></details>
    </> : <>
      <label>圆边来源<select value={typeof profile.source==="string"?profile.source:"@bound"}
        onChange={e=>setProfile({...profile,source:e.target.value==="@picked" && selected ? selected : e.target.value})}>
        {typeof profile.source!=="string" && <option value="@bound">已绑定圆边 · {profile.source.source}</option>}
        {selected && <option value="@picked">采用当前三维选边 · {selected.source}</option>}
        {candidates.map(f=><option key={f.id} value={f.id}>{f.id}</option>)}</select></label>
      <label>轮廓位于板厚<select value={profile.position??"inner"} onChange={e=>setProfile({...profile,position:e.target.value as EdgeProfile["position"]})}>
        <option value="inner">内侧</option><option value="middle">厚度中面</option><option value="outer">外侧</option></select></label>
    </>}
    <div className="feature-grid">{dim("width","卷壁轴向宽度 mm",30)}{dim("thickness","卷壁板厚 mm",2)}{dim("k_factor","卷壁 K 因子",.4)}</div>
    {canSetSeam && <><label className="feature-check"><input type="checkbox" checked={feature.seam_angle!=null}
      onChange={e=>update({...feature,seam_angle:e.target.checked?0:undefined})}/>指定整圈展开起缝</label>
      {feature.seam_angle!=null && dim("seam_angle","沿轮廓的起缝角 °",0)}</>}
    <label className="feature-check"><input type="checkbox" checked={!!feature.reverse_width}
      onChange={e=>update({...feature,reverse_width:e.target.checked})}/>反向延伸板宽</label>
    {windows.map((item,index)=>{
      const change=(key:keyof RollWindow,value:Dimension)=>setWindows(windows.map((w,i)=>i===index?{...w,[key]:value}:w));
      return <fieldset key={index}><legend>卷壁窗口 {index+1}</legend>
        <label>窗口标识<input value={item.id} onChange={e=>setWindows(windows.map((w,i)=>i===index?{...w,id:e.target.value}:w))}/></label>
        <div className="feature-grid">
          {quantity("相对轮廓起点的起始角 °",item.start_angle,v=>change("start_angle",v))}
          {quantity("窗口角宽 °",item.sweep_angle,v=>change("sweep_angle",v))}
          {quantity("轴向起点 mm",item.axial_start,v=>change("axial_start",v))}
          {quantity("轴向终点 mm",item.axial_end,v=>change("axial_end",v))}
        </div>
        <button type="button" onClick={()=>setWindows(windows.filter((_,i)=>i!==index))}>移除窗口</button>
      </fieldset>;
    })}
    <button type="button" disabled={windows.length>=32} onClick={addWindow}>添加卷壁窗口</button>
    <label className="feature-check"><input type="checkbox" checked={!!feature.unfolded}
      onChange={e=>update({...feature,unfolded:e.target.checked})}/>展开为平板实体</label>
  </>;
}
